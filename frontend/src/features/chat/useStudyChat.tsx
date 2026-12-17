import { useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useTranslation } from 'react-i18next'

import { useChatStream } from '@/components/ui/chat-core'
import { createStudyChatTransport, type StudyChatTransport } from '@/features/chat/chatTransport'
import {
  classifySendFailure,
  type SelectionFailure,
} from '@/features/chat/selection/selectionErrors'
import { useSelectionStore } from '@/features/library/selectionStore'
import type {
  ChatAttachmentInput,
  ChatMessage,
  SelectionTurnAccepted,
  SelectionTurnPayload,
} from '@/lib/api'
import { UNAUTHENTICATED_EVENT } from '@/lib/api/client'
import { getWsClient } from '@/lib/ws-client'
import { WsTopic } from '@/lib/constants'
import { useChatStore } from '@/lib/chat-store'
import {
  EVIDENCE_APPROVAL_TTL_MS,
  newClientOperationId,
} from '@/lib/selectionLabel'

export const PROFILE_CHANGED_EVENT = 'sa:profile-changed'
export const MAX_PENDING_SELECTION_SENDS = 4
export const SELECTION_RETRY_TTL_MS = EVIDENCE_APPROVAL_TTL_MS
export const PENDING_TURN_TIMEOUT_MS = 120000

export interface SelectionTurnRequest extends SelectionTurnPayload {
  sessionPublicId?: string | null
  composerId?: string | null
}

export type SelectionSendOutcome =
  | {
      status: 'accepted'
      sessionId: string
      userMessage: ChatMessage
      jobId: string
    }
  | {
      status: 'busy'
      reason: 'stream' | 'capacity'
    }
  | {
      status: 'failed'
      recordId: string | null
      failure: SelectionFailure
    }

export interface PendingSelectionSend {
  id: string
  sessionId: string
  status: 'sending' | 'transient' | 'ambiguous'
  code: string | null
  requestId: string | null
  retryAfterSeconds: number | null
  createdAt: number
  expiresAt: number
  attempts: number
  composerAlive: boolean
}

export interface SelectionSendNotice {
  id: string
  code: string
  requestId: string | null
  createdAt: number
}

interface InternalSelectionSend {
  id: string
  payload: SelectionTurnPayload
  sessionPublicId: string | null
  composerId: string | null
  status: 'sending' | 'transient' | 'ambiguous'
  code: string | null
  requestId: string | null
  retryAfterSeconds: number | null
  createdAt: number
  expiresAt: number
  attempts: number
  previousSessionId: string | null
}

function useStudyChatStream(propSessionId: string | null) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [sessionId, setSessionId] = useState(propSessionId)
  const sessionIdRef = useRef<string | null>(sessionId)
  sessionIdRef.current = sessionId
  const adoptingRef = useRef<string | null>(null)
  const subscriptionRef = useRef<{ id: string; unsubscribe: () => void } | null>(
    null,
  )

  useEffect(() => {
    if (sessionIdRef.current !== propSessionId) {
      sessionIdRef.current = propSessionId
      setSessionId(propSessionId)
    }
  }, [propSessionId])

  const transportRef = useRef<StudyChatTransport | null>(null)
  if (transportRef.current === null) {
    transportRef.current = createStudyChatTransport({
      getSessionId: () => sessionIdRef.current,
      phaseLabel: (phase) => t(`chat.phase.${phase}`),
    })
  }

  const stream = useChatStream({ transport: transportRef.current })
  const reset = stream.reset
  const streamStatusRef = useRef(stream.status)
  streamStatusRef.current = stream.status

  const subscribeSession = useCallback((id: string | null) => {
    const current = subscriptionRef.current
    if (current?.id === id) {
      return
    }
    current?.unsubscribe()
    subscriptionRef.current = null
    if (id === null) {
      return
    }
    const unsubscribe = getWsClient().subscribe(WsTopic.chat(id), (payload) => {
      transportRef.current?.push(payload)
    })
    subscriptionRef.current = { id, unsubscribe }
  }, [])

  useEffect(() => {
    subscribeSession(sessionId)
  }, [sessionId, subscribeSession])

  useEffect(
    () => () => {
      subscriptionRef.current?.unsubscribe()
      subscriptionRef.current = null
    },
    [],
  )

  useEffect(() => {
    const adopted = adoptingRef.current
    adoptingRef.current = null
    if (sessionId !== null && adopted === sessionId) {
      return
    }
    reset()
  }, [sessionId, reset])

  useEffect(() => {
    if (stream.status !== 'done' && stream.status !== 'interrupted') {
      return
    }
    const current = sessionIdRef.current
    if (current === null) {
      reset()
      return
    }
    let cancelled = false
    void (async () => {
      await queryClient.invalidateQueries({ queryKey: ['chat-messages', current] })
      if (!cancelled) {
        reset()
      }
    })()
    return () => {
      cancelled = true
    }
  }, [stream.status, queryClient, reset])

  const send = async (text: string, attachments: ChatAttachmentInput[] = []) => {
    transportRef.current?.setAttachments(attachments)
    return stream.send(text)
  }

  const beginEdit = (messageId: string) => {
    transportRef.current?.beginEdit(messageId)
  }

  const beginRegenerate = (messageId: string) => {
    transportRef.current?.beginRegenerate(messageId)
  }

  const restoreSession = useCallback(
    (id: string | null) => {
      adoptingRef.current = null
      sessionIdRef.current = id
      setSessionId(id)
      subscribeSession(id)
    },
    [subscribeSession],
  )

  const adoptSession = useCallback(
    (session: { id: string }) => {
      if (sessionIdRef.current === session.id) {
        adoptingRef.current = session.id
        queueMicrotask(() => {
          if (adoptingRef.current === session.id) {
            adoptingRef.current = null
          }
        })
        subscribeSession(session.id)
        return
      }
      adoptingRef.current = session.id
      sessionIdRef.current = session.id
      setSessionId(session.id)
      subscribeSession(session.id)
    },
    [subscribeSession],
  )

  const aliveComposersRef = useRef<Set<string>>(new Set())
  const recordsRef = useRef<Map<string, InternalSelectionSend>>(new Map())
  const [pendingSelectionSends, setPendingSelectionSends] = useState<
    PendingSelectionSend[]
  >([])
  const [selectionNotices, setSelectionNotices] = useState<SelectionSendNotice[]>(
    [],
  )

  const syncRecords = useCallback(() => {
    const metadata: PendingSelectionSend[] = Array.from(recordsRef.current.values())
      .sort((a, b) => a.createdAt - b.createdAt)
      .map((record) => ({
        id: record.id,
        sessionId: record.payload.sessionId,
        status: record.status,
        code: record.code,
        requestId: record.requestId,
        retryAfterSeconds: record.retryAfterSeconds,
        createdAt: record.createdAt,
        expiresAt: record.expiresAt,
        attempts: record.attempts,
        composerAlive:
          record.composerId !== null &&
          aliveComposersRef.current.has(record.composerId),
      }))
    setPendingSelectionSends(metadata)
  }, [])

  const restoreIfCurrentTarget = useCallback(
    (record: InternalSelectionSend) => {
      if (sessionIdRef.current === record.payload.sessionId) {
        restoreSession(record.previousSessionId ?? null)
      }
    },
    [restoreSession],
  )

  const pruneExpired = useCallback(() => {
    const now = Date.now()
    let changed = false
    for (const [id, record] of recordsRef.current.entries()) {
      if (record.status === 'sending') {
        continue
      }
      if (record.expiresAt <= now) {
        recordsRef.current.delete(id)
        restoreIfCurrentTarget(record)
        changed = true
      }
    }
    if (changed) {
      syncRecords()
    }
  }, [restoreIfCurrentTarget, syncRecords])

  const pruneStalePendingTurns = useCallback(() => {
    const store = useChatStore.getState()
    const now = Date.now()
    const current = sessionIdRef.current
    for (const [id, turn] of Object.entries(store.pendingTurns ?? {})) {
      if (now - turn.startedAt >= PENDING_TURN_TIMEOUT_MS) {
        store.clearPendingTurn(id)
        if (
          id === current &&
          (streamStatusRef.current === 'pending' ||
            streamStatusRef.current === 'streaming')
        ) {
          reset()
        }
      }
    }
  }, [reset])

  useEffect(() => {
    const timer = window.setInterval(() => {
      pruneExpired()
      pruneStalePendingTurns()
    }, 1000)
    return () => window.clearInterval(timer)
  }, [pruneExpired, pruneStalePendingTurns])

  const registerSelectionComposer = useCallback(
    (composerId: string) => {
      aliveComposersRef.current.add(composerId)
      syncRecords()
      return () => {
        aliveComposersRef.current.delete(composerId)
        syncRecords()
      }
    },
    [syncRecords],
  )

  const isBusy = useCallback(
    (ignoreRecordId?: string) =>
      streamStatusRef.current === 'pending' ||
      streamStatusRef.current === 'streaming' ||
      Array.from(recordsRef.current.values()).some(
        (record) =>
          record.id !== ignoreRecordId && record.status === 'sending',
      ),
    [],
  )

  const runSelectionAttempt = useCallback(
    async (
      record: InternalSelectionSend,
      isNewRecord: boolean,
    ): Promise<SelectionSendOutcome> => {
      pruneExpired()
      if (!recordsRef.current.has(record.id)) {
        return {
          status: 'failed',
          recordId: null,
          failure: {
            kind: 'definitive',
            code: 'approval_expired',
            status: 410,
            requestId: null,
            retryAfterSeconds: null,
            resetSession: false,
          },
        }
      }
      if (Date.now() >= record.expiresAt) {
        recordsRef.current.delete(record.id)
        restoreIfCurrentTarget(record)
        syncRecords()
        return {
          status: 'failed',
          recordId: null,
          failure: {
            kind: 'definitive',
            code: 'approval_expired',
            status: 410,
            requestId: null,
            retryAfterSeconds: null,
            resetSession: false,
          },
        }
      }
      if (isBusy(record.id)) {
        if (isNewRecord) {
          recordsRef.current.delete(record.id)
          syncRecords()
        }
        return { status: 'busy', reason: 'stream' }
      }

      const previousStatus = record.status
      record.previousSessionId = sessionIdRef.current
      record.status = 'sending'
      record.attempts += 1
      syncRecords()

      adoptSession({ id: record.payload.sessionId })
      transportRef.current?.beginPendingStreamTurn()
      const displayText =
        record.payload.content.trim().length > 0
          ? record.payload.content
          : 'selection'
      const uiAccepted = await stream.send(displayText)
      if (!uiAccepted) {
        transportRef.current?.cancelPendingStreamTurn()
        restoreIfCurrentTarget(record)
        if (isNewRecord) {
          recordsRef.current.delete(record.id)
        } else {
          record.status = previousStatus
        }
        syncRecords()
        return { status: 'busy', reason: 'stream' }
      }

      let result: SelectionTurnAccepted
      try {
        result = await transportRef.current!.sendSelectionTurn(record.payload)
      } catch (error) {
        stream.reset()
        if (!recordsRef.current.has(record.id)) {
          return {
            status: 'failed',
            recordId: null,
            failure: {
              kind: 'definitive',
              code: 'request_failed',
              status: 0,
              requestId: null,
              retryAfterSeconds: null,
              resetSession: false,
            },
          }
        }
        const failure = classifySendFailure(error)
        restoreIfCurrentTarget(record)
        if (failure.kind !== 'definitive' && Date.now() >= record.expiresAt) {
          recordsRef.current.delete(record.id)
          syncRecords()
          return {
            status: 'failed',
            recordId: null,
            failure: {
              kind: 'definitive',
              code: 'approval_expired',
              status: 410,
              requestId: failure.requestId,
              retryAfterSeconds: null,
              resetSession: false,
            },
          }
        }
        if (failure.kind === 'definitive') {
          recordsRef.current.delete(record.id)
          const composerAlive =
            record.composerId !== null &&
            aliveComposersRef.current.has(record.composerId)
          if (!composerAlive) {
            const notice: SelectionSendNotice = {
              id: newClientOperationId('ntc-'),
              code: failure.code,
              requestId: failure.requestId,
              createdAt: Date.now(),
            }
            setSelectionNotices((current) => [...current.slice(-3), notice])
          }
          syncRecords()
          return { status: 'failed', recordId: null, failure }
        }

        record.status = failure.kind === 'transient' ? 'transient' : 'ambiguous'
        record.code = failure.code
        record.requestId = failure.requestId
        record.retryAfterSeconds = failure.retryAfterSeconds
        syncRecords()
        return { status: 'failed', recordId: record.id, failure }
      }

      if (!recordsRef.current.has(record.id)) {
        stream.reset()
        return {
          status: 'failed',
          recordId: null,
          failure: {
            kind: 'definitive',
            code: 'request_failed',
            status: 0,
            requestId: null,
            retryAfterSeconds: null,
            resetSession: false,
          },
        }
      }

      recordsRef.current.delete(record.id)
      syncRecords()
      const userMessage = result.user_message
      useChatStore.getState().setPendingTurn(record.payload.sessionId, {
        jobId: result.job_id,
        userMessageId: String(userMessage.id),
        startedAt: Date.now(),
      })
      const publicId =
        record.sessionPublicId ??
        useChatStore.getState().session?.publicId ??
        record.payload.sessionId
      useChatStore
        .getState()
        .openSession({ id: record.payload.sessionId, publicId })
      void queryClient.invalidateQueries({
        queryKey: ['chat-messages', record.payload.sessionId],
      })
      void queryClient.invalidateQueries({ queryKey: ['chat-sessions'] })
      return {
        status: 'accepted',
        sessionId: record.payload.sessionId,
        userMessage,
        jobId: result.job_id,
      }
    },
    [
      adoptSession,
      isBusy,
      pruneExpired,
      queryClient,
      restoreIfCurrentTarget,
      stream,
      syncRecords,
    ],
  )

  const sendSelectionTurn = useCallback(
    async (request: SelectionTurnRequest): Promise<SelectionSendOutcome> => {
      pruneExpired()
      if (isBusy()) {
        return { status: 'busy', reason: 'stream' }
      }
      if (recordsRef.current.size >= MAX_PENDING_SELECTION_SENDS) {
        return { status: 'busy', reason: 'capacity' }
      }
      const id = newClientOperationId('pnd-')
      const createdAt = Date.now()
      const record: InternalSelectionSend = {
        id,
        payload: {
          sessionId: request.sessionId,
          content: request.content,
          mode: request.mode,
          intent: request.intent,
          input: request.input,
          retention: request.retention,
          approval_token: request.approval_token,
          client_operation_id: request.client_operation_id,
        },
        sessionPublicId: request.sessionPublicId ?? null,
        composerId: request.composerId ?? null,
        status: 'sending',
        code: null,
        requestId: null,
        retryAfterSeconds: null,
        createdAt,
        expiresAt: createdAt + SELECTION_RETRY_TTL_MS,
        attempts: 0,
        previousSessionId: sessionIdRef.current,
      }
      recordsRef.current.set(id, record)
      syncRecords()
      return runSelectionAttempt(record, true)
    },
    [isBusy, pruneExpired, runSelectionAttempt, syncRecords],
  )

  const retrySelectionSend = useCallback(
    async (recordId: string): Promise<SelectionSendOutcome | null> => {
      pruneExpired()
      const record = recordsRef.current.get(recordId)
      if (record === undefined) {
        return null
      }
      if (Date.now() >= record.expiresAt) {
        recordsRef.current.delete(record.id)
        restoreIfCurrentTarget(record)
        syncRecords()
        return null
      }
      if (isBusy()) {
        return { status: 'busy', reason: 'stream' }
      }
      return runSelectionAttempt(record, false)
    },
    [
      isBusy,
      pruneExpired,
      restoreIfCurrentTarget,
      runSelectionAttempt,
      syncRecords,
    ],
  )

  const abandonSelectionSend = useCallback(
    (recordId: string) => {
      const record = recordsRef.current.get(recordId)
      recordsRef.current.delete(recordId)
      if (record !== undefined) {
        restoreIfCurrentTarget(record)
      }
      syncRecords()
    },
    [restoreIfCurrentTarget, syncRecords],
  )

  const dismissSelectionNotice = useCallback((noticeId: string) => {
    setSelectionNotices((current) =>
      current.filter((notice) => notice.id !== noticeId),
    )
  }, [])

  const clearTransientState = useCallback(() => {
    recordsRef.current.clear()
    setPendingSelectionSends([])
    setSelectionNotices([])
    stream.reset()
    transportRef.current?.clearTransientState()
    restoreSession(null)
    useChatStore.getState().clearPendingSend()
    useChatStore.getState().clearViewerAsk()
    useChatStore.getState().clearSelectionAsk()
    useChatStore.getState().clearPendingTurns()
    useChatStore.getState().setOpen(false)
    useSelectionStore.getState().clearActive()
  }, [restoreSession, stream])

  useEffect(() => {
    const onProfileChange = () => {
      clearTransientState()
    }
    window.addEventListener(PROFILE_CHANGED_EVENT, onProfileChange)
    window.addEventListener(UNAUTHENTICATED_EVENT, onProfileChange)
    return () => {
      window.removeEventListener(PROFILE_CHANGED_EVENT, onProfileChange)
      window.removeEventListener(UNAUTHENTICATED_EVENT, onProfileChange)
    }
  }, [clearTransientState])

  return {
    sessionId,
    stream,
    send,
    beginEdit,
    beginRegenerate,
    adoptSession,
    sendSelectionTurn,
    retrySelectionSend,
    abandonSelectionSend,
    pendingSelectionSends,
    selectionNotices,
    dismissSelectionNotice,
    registerSelectionComposer,
    clearTransientState,
  }
}

export interface StudyChat {
  sessionId: string | null
  stream: ReturnType<typeof useChatStream>
  send: (text: string, attachments?: ChatAttachmentInput[]) => Promise<boolean>
  beginEdit: (messageId: string) => void
  beginRegenerate: (messageId: string) => void
  adoptSession: (session: { id: string }) => void
  sendSelectionTurn: (
    request: SelectionTurnRequest,
  ) => Promise<SelectionSendOutcome>
  retrySelectionSend: (
    recordId: string,
  ) => Promise<SelectionSendOutcome | null>
  abandonSelectionSend: (recordId: string) => void
  pendingSelectionSends: PendingSelectionSend[]
  selectionNotices: SelectionSendNotice[]
  dismissSelectionNotice: (noticeId: string) => void
  registerSelectionComposer: (composerId: string) => () => void
  clearTransientState: () => void
}

const StudyChatContext = createContext<StudyChat | null>(null)

export function StudyChatProvider({
  sessionId,
  children,
}: {
  sessionId: string | null
  children: ReactNode
}) {
  const chat = useStudyChatStream(sessionId)
  return <StudyChatContext.Provider value={chat}>{children}</StudyChatContext.Provider>
}

export function useStudyChatContext(): StudyChat {
  const chat = useContext(StudyChatContext)
  if (chat === null) {
    throw new Error('useStudyChatContext requires a StudyChatProvider ancestor')
  }
  return chat
}
