import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useActiveChatSession } from '@/features/chat/useChatSession'
import {
  PROFILE_CHANGED_EVENT,
  useStudyChatContext,
} from '@/features/chat/useStudyChat'
import {
  createChatSession,
  courseTree,
  isAbortError,
  listChatSessions,
  listCourses,
  previewEvidence,
  type ChatSession,
  type EvidenceInput,
  type EvidencePreviewOut,
  type TurnIntent,
  type TurnMode,
} from '@/lib/api'
import { UNAUTHENTICATED_EVENT } from '@/lib/api/client'
import { useChatStore } from '@/lib/chat-store'
import {
  DEFAULT_EVIDENCE_LABEL,
  THEORY_MAX_EXCLUDED_CHUNKS,
  isSelectionOversized,
  newClientOperationId,
  sanitizeSelectionLabel,
  SELECTION_MAX_TEXT_BYTES,
} from '@/lib/selectionLabel'
import {
  toSourceSelectionPayload,
  type SourceSelectionRef,
} from '@/lib/sourceLocator'
import {
  SelectionSendTimeoutError,
  classifyPreviewFailure,
  type PreviewFailure,
  type SelectionFailure,
} from './selectionErrors'

export type SelectionComposerMode = TurnMode
export type SelectionComposerPhase =
  | 'idle'
  | 'previewing'
  | 'ready'
  | 'sending'
  | 'retryable'
  | 'error'

export interface SelectionComposerSource {
  materialId: string
  title: string
  courseId: string | null
  nodeId: string | null
  extractionVersion?: number | null
  source?: SourceSelectionRef | null
}

export interface UseSelectionComposerOptions {
  open: boolean
  selectionText: string
  source: SelectionComposerSource
  initialIntent: TurnIntent
  onClose: (sent: boolean) => void
}

export interface SelectionComposerSendError {
  failure: SelectionFailure
  attempts: number
}

interface PreviewAttempt {
  seq: number
  courseId: string
  nodeId: string | null
  mode: TurnMode
  intent: TurnIntent
  activeSessionId: string | null
  activeMetaNodeId: string | null
}

interface FreshSessionCache {
  session: ChatSession
  courseId: string
  pendingTreeAnchor: boolean
}

/**
 * Normalize a target node id against the loaded course root. An explicit root
 * id and `null` (root/unassigned) are equivalent only once the root id is
 * known; while the tree is pending comparison stays exact (fail-closed).
 */
export function normalizeNodeTarget(
  nodeId: string | null | undefined,
  rootId: string | null,
): string | null {
  const target = nodeId ?? null
  if (rootId === null) {
    return target
  }
  return target === rootId ? null : target
}

export function sameNodeTarget(
  a: string | null | undefined,
  b: string | null | undefined,
  rootId: string | null,
): boolean {
  if (rootId === null) {
    return (a ?? null) === (b ?? null)
  }
  return normalizeNodeTarget(a, rootId) === normalizeNodeTarget(b, rootId)
}

function sameSessionTarget(
  session: ChatSession,
  courseId: string,
  nodeId: string | null,
  rootId: string | null,
): boolean {
  return (
    session.course_id === courseId &&
    sameNodeTarget(session.node_id ?? null, nodeId ?? null, rootId)
  )
}

function sourcePreviewEchoMatches(
  preview: EvidencePreviewOut,
  source: SourceSelectionRef | null,
): boolean {
  if (source === null) {
    return true
  }
  const evidence = preview.evidence
  if (evidence.source !== 'source_selection') {
    return false
  }
  if (evidence.revision_key !== source.revisionKey) {
    return false
  }
  const locator = evidence.locator
  if (locator === null || locator === undefined) {
    return false
  }
  return (
    locator.coordinate_space === 'source' &&
    locator.revision_id === source.revisionId &&
    locator.revision_key === source.revisionKey &&
    locator.unit_key === source.unitKey &&
    locator.start_byte === source.startByte &&
    locator.end_byte === source.endByte
  )
}

export function useSelectionComposer({
  open,
  selectionText,
  source,
  initialIntent,
  onClose,
}: UseSelectionComposerOptions) {
  const { t } = useTranslation()
  const chat = useStudyChatContext()
  const {
    abandonSelectionSend,
    pendingSelectionSends,
    registerSelectionComposer,
    retrySelectionSend,
    sendSelectionTurn,
  } = chat
  const composerId = useId()
  const activeChat = useActiveChatSession()
  const storeSession = useChatStore((state) => state.session)
  const [question, setQuestion] = useState('')
  const [intent, setIntent] = useState<TurnIntent>(initialIntent)
  const [mode, setMode] = useState<SelectionComposerMode>('fresh')
  const [courseId, setCourseId] = useState<string | null>(source.courseId)
  const [nodeId, setNodeId] = useState<string | null>(source.nodeId)
  const [preview, setPreview] = useState<EvidencePreviewOut | null>(null)
  const [phase, setPhase] = useState<SelectionComposerPhase>('idle')
  const [previewError, setPreviewError] = useState<PreviewFailure | null>(null)
  const [sendError, setSendError] = useState<SelectionComposerSendError | null>(
    null,
  )
  const [busyError, setBusyError] = useState<'stream_busy' | 'retry_capacity' | null>(
    null,
  )
  const [retryRecordId, setRetryRecordId] = useState<string | null>(null)
  const [retryKind, setRetryKind] = useState<'transient' | 'ambiguous' | null>(
    null,
  )
  const [abandonWarning, setAbandonWarning] = useState(false)
  const [retryCloseWarning, setRetryCloseWarning] = useState(false)
  const [excludedChunkIds, setExcludedChunkIds] = useState<string[]>([])
  const [freshSession, setFreshSession] = useState<ChatSession | null>(null)
  const [previewPassageCount, setPreviewPassageCount] = useState(0)

  const previewAbortRef = useRef<AbortController | null>(null)
  const previewSeqRef = useRef(0)
  const approvalTokenRef = useRef<string | null>(null)
  const operationIdRef = useRef<string | null>(null)
  const freshSessionRef = useRef<FreshSessionCache | null>(null)
  const mountedRef = useRef(true)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const retryRecordIdRef = useRef<string | null>(retryRecordId)
  retryRecordIdRef.current = retryRecordId
  const retryRecordSeenRef = useRef<string | null>(null)

  const selectionOversized = isSelectionOversized(selectionText)
  const safeLabel = sanitizeSelectionLabel(source.title, DEFAULT_EVIDENCE_LABEL)
  const sourceSelection = source.source ?? null

  const buildSelectionInput = useCallback(
    (textLabel: string): EvidenceInput => {
      if (sourceSelection !== null) {
        return toSourceSelectionPayload(sourceSelection)
      }
      return { kind: 'text', text: selectionText, label: textLabel }
    },
    [selectionText, sourceSelection],
  )

  const courses = useQuery({
    queryKey: ['courses'],
    queryFn: listCourses,
    enabled: open,
  })
  const sessions = useQuery({
    queryKey: ['chat-sessions'],
    queryFn: () => listChatSessions(),
    enabled: open,
  })
  const tree = useQuery({
    queryKey: ['tree', String(courseId)],
    queryFn: () => courseTree(courseId as string),
    enabled: open && courseId !== null,
  })
  const rootId = tree.data?.[0]?.id ?? null
  const treeReady = courseId === null ? false : tree.data !== undefined
  const treeStateRef = useRef({ rootId, treeReady })
  treeStateRef.current = { rootId, treeReady }
  useEffect(() => {
    if (!open || tree.data === undefined || nodeId === null) {
      return
    }
    if (rootId !== null && sameNodeTarget(nodeId, null, rootId)) {
      setNodeId(null)
    }
  }, [open, tree.data, nodeId, rootId])
  useEffect(() => {
    if (!open || !treeReady) {
      return
    }
    const cached = freshSessionRef.current
    if (cached === null || !cached.pendingTreeAnchor) {
      return
    }
    if (
      rootId !== null &&
      sameNodeTarget(cached.session.node_id ?? null, rootId, rootId)
    ) {
      freshSessionRef.current = { ...cached, pendingTreeAnchor: false }
      return
    }
    freshSessionRef.current = null
    if (!mountedRef.current) {
      return
    }
    previewAbortRef.current?.abort()
    previewAbortRef.current = null
    previewSeqRef.current += 1
    approvalTokenRef.current = null
    operationIdRef.current = null
    setFreshSession(null)
    setPreview(null)
    setPreviewPassageCount(0)
    setPreviewError(null)
    setSendError(null)
    setPhase((current) => (current === 'sending' ? current : 'idle'))
  }, [open, treeReady, rootId])

  const activeSessionId = activeChat.sessionId ?? storeSession?.id ?? null
  const activeMeta = activeSessionId
    ? (sessions.data?.find((session) => session.id === activeSessionId) ?? null)
    : null
  const activeMetaCourseId = activeMeta?.course_id ?? null
  const activeMetaNodeId = activeMeta?.node_id ?? null
  const activePublicId =
    activeChat.session?.public_id ?? activeMeta?.public_id ?? storeSession?.publicId ?? null

  const targetRef = useRef({
    courseId,
    nodeId,
    mode,
    intent,
    activeSessionId,
  })
  targetRef.current = {
    ...targetRef.current,
    courseId,
    nodeId,
    mode,
    intent,
    activeSessionId,
  }

  const continueReasonKey = (() => {
    if (sessions.isLoading || sessions.data === undefined) {
      return 'chat.selection.continue.loadingMetadata'
    }
    if (activeSessionId === null) {
      return 'chat.selection.continue.noActiveSession'
    }
    if (activeMeta === null) {
      return 'chat.selection.continue.missingMetadata'
    }
    if (courseId === null || activeMeta.course_id !== courseId) {
      return 'chat.selection.continue.courseMismatch'
    }
    if (!treeReady) {
      return 'chat.selection.continue.loadingTree'
    }
    if (
      !sameNodeTarget(
        activeMeta.node_id ?? null,
        nodeId ?? null,
        rootId,
      )
    ) {
      return 'chat.selection.continue.nodeMismatch'
    }
    return null
  })()
  const continueAvailable = continueReasonKey === null

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      previewAbortRef.current?.abort()
      previewSeqRef.current += 1
      approvalTokenRef.current = null
      operationIdRef.current = null
    }
  }, [])

  useEffect(
    () => registerSelectionComposer(composerId),
    [registerSelectionComposer, composerId],
  )

  const clearPreviewAndToken = useCallback(() => {
    previewAbortRef.current?.abort()
    previewAbortRef.current = null
    previewSeqRef.current += 1
    approvalTokenRef.current = null
    operationIdRef.current = null
    setPreview(null)
    setPreviewError(null)
    setSendError(null)
    setBusyError(null)
    setPreviewPassageCount(0)
    setRetryCloseWarning(false)
    setPhase('idle')
  }, [])

  const abandonRetry = useCallback(
    (warning: boolean) => {
      const current = retryRecordIdRef.current
      if (current !== null) {
        abandonSelectionSend(current)
        retryRecordSeenRef.current = null
        retryRecordIdRef.current = null
        setRetryRecordId(null)
        setRetryKind(null)
        if (warning) {
          setAbandonWarning(true)
        }
      }
      return current !== null
    },
    [abandonSelectionSend],
  )

  const resetTargetDependentState = useCallback(() => {
    abandonRetry(true)
    previewAbortRef.current?.abort()
    previewAbortRef.current = null
    previewSeqRef.current += 1
    approvalTokenRef.current = null
    operationIdRef.current = null
    freshSessionRef.current = null
    setFreshSession(null)
    setExcludedChunkIds([])
    setPreview(null)
    setPreviewError(null)
    setSendError(null)
    setBusyError(null)
    setPreviewPassageCount(0)
    setRetryCloseWarning(false)
    setPhase('idle')
  }, [abandonRetry])

  useEffect(() => {
    if (!open) {
      return
    }
    abandonRetry(true)
    previewAbortRef.current?.abort()
    previewAbortRef.current = null
    previewSeqRef.current += 1
    approvalTokenRef.current = null
    operationIdRef.current = null
    freshSessionRef.current = null
    setQuestion('')
    setIntent(initialIntent)
    setMode('fresh')
    setCourseId(source.courseId)
    setNodeId(source.nodeId)
    setExcludedChunkIds([])
    setFreshSession(null)
    setAbandonWarning(false)
    setRetryCloseWarning(false)
    setRetryRecordId(null)
    retryRecordSeenRef.current = null
    setRetryKind(null)
    setPreview(null)
    setPreviewError(null)
    setSendError(null)
    setBusyError(null)
    setPreviewPassageCount(0)
    setPhase('idle')
    targetRef.current = {
      courseId: source.courseId,
      nodeId: source.nodeId,
      mode: 'fresh',
      intent: initialIntent,
      activeSessionId: targetRef.current.activeSessionId,
    }
  }, [
    open,
    initialIntent,
    source.courseId,
    source.materialId,
    source.nodeId,
    source.title,
    sourceSelection?.materialId,
    sourceSelection?.revisionId,
    sourceSelection?.revisionKey,
    sourceSelection?.unitKey,
    sourceSelection?.startByte,
    sourceSelection?.endByte,
    selectionText,
    abandonRetry,
  ])

  const activeIdentity = `${activeSessionId ?? ''}:${activeMetaCourseId ?? ''}:${activeMetaNodeId ?? ''}`
  const lastActiveIdentityRef = useRef(activeIdentity)
  useEffect(() => {
    if (lastActiveIdentityRef.current === activeIdentity) {
      return
    }
    lastActiveIdentityRef.current = activeIdentity
    targetRef.current = { ...targetRef.current, activeSessionId }
    if (!open || mode !== 'continue') {
      return
    }
    abandonRetry(true)
    previewAbortRef.current?.abort()
    previewAbortRef.current = null
    previewSeqRef.current += 1
    approvalTokenRef.current = null
    operationIdRef.current = null
    setPreview(null)
    setPreviewError(null)
    setSendError(null)
    setBusyError(null)
    setPreviewPassageCount(0)
    setRetryCloseWarning(false)
    setPhase((current) =>
      current === 'previewing' ||
      current === 'ready' ||
      current === 'retryable' ||
      current === 'error'
        ? 'idle'
        : current,
    )
  }, [activeIdentity, activeSessionId, abandonRetry, mode, open])

  const changeQuestion = useCallback(
    (value: string) => {
      setQuestion(value)
      abandonRetry(true)
      clearPreviewAndToken()
    },
    [abandonRetry, clearPreviewAndToken],
  )

  const changeIntent = useCallback(
    (next: TurnIntent) => {
      if (next === intent) {
        return
      }
      targetRef.current = { ...targetRef.current, intent: next }
      setIntent(next)
      abandonRetry(true)
      clearPreviewAndToken()
    },
    [abandonRetry, clearPreviewAndToken, intent],
  )

  const changeMode = useCallback(
    (next: SelectionComposerMode) => {
      if (next === mode) {
        return
      }
      if (next === 'continue' && !continueAvailable) {
        return
      }
      targetRef.current = { ...targetRef.current, mode: next }
      setMode(next)
      abandonRetry(true)
      clearPreviewAndToken()
      freshSessionRef.current = null
      setFreshSession(null)
    },
    [abandonRetry, clearPreviewAndToken, continueAvailable, mode],
  )

  const changeCourse = useCallback(
    (next: string | null) => {
      if (next === courseId) {
        return
      }
      targetRef.current = {
        ...targetRef.current,
        courseId: next,
        nodeId: null,
        mode: 'fresh',
      }
      setCourseId(next)
      setNodeId(null)
      if (mode === 'continue') {
        setMode('fresh')
      }
      resetTargetDependentState()
    },
    [courseId, mode, resetTargetDependentState],
  )

  const changeTargetNode = useCallback(
    (next: string | null) => {
      if (next === nodeId) {
        return
      }
      targetRef.current = {
        ...targetRef.current,
        nodeId: next,
        mode: 'fresh',
      }
      setNodeId(next)
      if (mode === 'continue') {
        setMode('fresh')
      }
      resetTargetDependentState()
    },
    [mode, nodeId, resetTargetDependentState],
  )

  const isAttemptCurrent = useCallback(
    (attempt: PreviewAttempt, controller: AbortController) => {
      if (previewSeqRef.current !== attempt.seq || controller.signal.aborted) {
        return false
      }
      const current = targetRef.current
      return (
        current.courseId === attempt.courseId &&
        sameNodeTarget(
          current.nodeId ?? null,
          attempt.nodeId ?? null,
          treeStateRef.current.rootId,
        ) &&
        current.mode === attempt.mode &&
        current.intent === attempt.intent &&
        (attempt.mode !== 'continue' ||
          current.activeSessionId === attempt.activeSessionId)
      )
    },
    [],
  )

  const recoverStaleAttempt = useCallback(
    (attempt: PreviewAttempt, controller: AbortController) => {
      if (
        previewSeqRef.current !== attempt.seq ||
        controller.signal.aborted ||
        !mountedRef.current
      ) {
        return
      }
      approvalTokenRef.current = null
      operationIdRef.current = null
      setPreview(null)
      setPreviewError(null)
      setPreviewPassageCount(0)
      setPhase((current) => (current === 'previewing' ? 'idle' : current))
    },
    [],
  )

  const runPreview = useCallback(
    async (
      overrides: {
        intent?: TurnIntent
        excludedIds?: string[]
        mode?: SelectionComposerMode
      } = {},
    ) => {
      const useIntent = overrides.intent ?? intent
      const useMode = overrides.mode ?? mode
      const useExcluded = overrides.excludedIds ?? excludedChunkIds
      if (selectionOversized || courseId === null) {
        return
      }
      if (
        useMode === 'continue' &&
        (!continueAvailable || activeSessionId === null)
      ) {
        return
      }
      const abandoned = abandonRetry(true)
      if (!abandoned) {
        setAbandonWarning(false)
      }
      setRetryCloseWarning(false)
      previewAbortRef.current?.abort()
      const controller = new AbortController()
      previewAbortRef.current = controller
      const seq = previewSeqRef.current + 1
      previewSeqRef.current = seq
      approvalTokenRef.current = null
      setPreview(null)
      setPreviewError(null)
      setSendError(null)
      setBusyError(null)
      setPreviewPassageCount(0)
      setPhase('previewing')
      operationIdRef.current = newClientOperationId('sel-')
      const attempt: PreviewAttempt = {
        seq,
        courseId,
        nodeId: nodeId ?? null,
        mode: useMode,
        intent: useIntent,
        activeSessionId,
        activeMetaNodeId: activeMetaNodeId ?? null,
      }
      try {
        let session: ChatSession
        if (useMode === 'fresh') {
          const { rootId: currentRootId } = treeStateRef.current
          const cachedEntry = freshSessionRef.current
          let reuseCached = false
          if (
            cachedEntry !== null &&
            cachedEntry.courseId === courseId &&
            cachedEntry.session.course_id === courseId
          ) {
            if (currentRootId === null && attempt.nodeId === null) {
              reuseCached = cachedEntry.pendingTreeAnchor
            } else if (currentRootId === null) {
              reuseCached =
                (cachedEntry.session.node_id ?? null) === attempt.nodeId
            } else {
              reuseCached = sameSessionTarget(
                cachedEntry.session,
                courseId,
                attempt.nodeId,
                currentRootId,
              )
            }
          }
          if (reuseCached && cachedEntry !== null) {
            session = cachedEntry.session
          } else {
            const created = await createChatSession(
              courseId,
              attempt.nodeId,
              t('chat.selection.freshSessionTitle'),
            )
            if (!isAttemptCurrent(attempt, controller)) {
              recoverStaleAttempt(attempt, controller)
              return
            }
            const latest = treeStateRef.current
            const courseMatches = created.course_id === courseId
            let nodeBindingOk = false
            if (attempt.nodeId !== null) {
              nodeBindingOk = sameNodeTarget(
                created.node_id ?? null,
                attempt.nodeId,
                latest.rootId,
              )
            } else if (latest.rootId !== null) {
              nodeBindingOk =
                (created.node_id ?? null) === null ||
                created.node_id === latest.rootId
            } else {
              nodeBindingOk = true
            }
            if (!courseMatches || !nodeBindingOk) {
              freshSessionRef.current = null
              approvalTokenRef.current = null
              operationIdRef.current = null
              if (mountedRef.current) {
                setFreshSession(null)
                setPreview(null)
                setPreviewPassageCount(0)
                setPreviewError({
                  kind: 'definitive',
                  code: 'validation_error',
                  status: 0,
                  requestId: null,
                  retryAfterSeconds: null,
                  resetSession: false,
                })
                setPhase('error')
              }
              return
            }
            const pendingTreeAnchor =
              attempt.nodeId === null &&
              latest.rootId === null &&
              !latest.treeReady
            freshSessionRef.current = {
              session: created,
              courseId,
              pendingTreeAnchor,
            }
            if (mountedRef.current) {
              setFreshSession(created)
            }
            session = created
          }
        } else {
          session = {
            id: attempt.activeSessionId as string,
            public_id: activePublicId ?? (attempt.activeSessionId as string),
          } as ChatSession
        }
        if (!isAttemptCurrent(attempt, controller)) {
          recoverStaleAttempt(attempt, controller)
          return
        }
        const response = await previewEvidence(
          {
            chat_session_id: session.id,
            mode: useMode,
            intent: useIntent,
            input: buildSelectionInput(safeLabel),
            retention: 'excerpt',
            question,
            ...(useIntent === 'theory' && useExcluded.length > 0
              ? { exclude_chunk_ids: useExcluded }
              : {}),
          },
          { signal: controller.signal },
        )
        if (!isAttemptCurrent(attempt, controller)) {
          recoverStaleAttempt(attempt, controller)
          return
        }
        const expectedNode =
          useMode === 'fresh'
            ? (session.node_id ?? null)
            : attempt.activeMetaNodeId
        const echoMatches =
          response.chat_session_id === session.id &&
          response.course_id === attempt.courseId &&
          response.mode === useMode &&
          response.intent === useIntent &&
          sameNodeTarget(
            response.node_id ?? null,
            expectedNode,
            treeStateRef.current.rootId,
          ) &&
          sourcePreviewEchoMatches(response, sourceSelection)
        if (!echoMatches) {
          approvalTokenRef.current = null
          operationIdRef.current = null
          setPreview(null)
          setPreviewPassageCount(0)
          setPreviewError({
            kind: 'definitive',
            code: 'validation_error',
            status: 0,
            requestId: null,
            retryAfterSeconds: null,
            resetSession: false,
          })
          setPhase('error')
          return
        }
        approvalTokenRef.current = response.approval_token
        setPreview({ ...response, approval_token: null })
        setPreviewPassageCount(response.theory?.passages?.length ?? 0)
        setPhase('ready')
      } catch (error) {
        if (isAbortError(error) || controller.signal.aborted || previewSeqRef.current !== seq) {
          return
        }
        if (!isAttemptCurrent(attempt, controller)) {
          recoverStaleAttempt(attempt, controller)
          return
        }
        const failure = classifyPreviewFailure(error)
        approvalTokenRef.current = null
        setPreview(null)
        setPreviewPassageCount(0)
        setPreviewError(failure)
        if (failure.resetSession) {
          if (useMode === 'fresh') {
            freshSessionRef.current = null
            setFreshSession(null)
          } else {
            void sessions.refetch()
          }
        }
        setPhase('error')
      }
    },
    [
      abandonRetry,
      activeMetaNodeId,
      activePublicId,
      activeSessionId,
      continueAvailable,
      courseId,
      excludedChunkIds,
      intent,
      isAttemptCurrent,
      mode,
      nodeId,
      question,
      buildSelectionInput,
      recoverStaleAttempt,
      safeLabel,
      selectionOversized,
      sessions,
      sourceSelection,
      t,
    ],
  )

  const removePassage = useCallback(
    (chunkId: string) => {
      if (excludedChunkIds.length >= THEORY_MAX_EXCLUDED_CHUNKS) {
        return
      }
      if (excludedChunkIds.includes(chunkId)) {
        return
      }
      const next = [...excludedChunkIds, chunkId]
      setExcludedChunkIds(next)
      approvalTokenRef.current = null
      setPreview(null)
      setPreviewError(null)
      setSendError(null)
      setPreviewPassageCount(0)
      void runPreview({ excludedIds: next })
    },
    [excludedChunkIds, runPreview],
  )

  const restoreExcluded = useCallback(() => {
    if (excludedChunkIds.length === 0) {
      return
    }
    setExcludedChunkIds([])
    approvalTokenRef.current = null
    setPreview(null)
    setPreviewError(null)
    setSendError(null)
    setPreviewPassageCount(0)
    void runPreview({ excludedIds: [] })
  }, [excludedChunkIds.length, runPreview])

  const finishAccepted = useCallback(() => {
    approvalTokenRef.current = null
    operationIdRef.current = null
    setRetryRecordId(null)
    retryRecordIdRef.current = null
    retryRecordSeenRef.current = null
    setRetryKind(null)
    setPreview(null)
    setSendError(null)
    setPreviewError(null)
    setBusyError(null)
    setRetryCloseWarning(false)
    setAbandonWarning(false)
    setPhase('idle')
    onClose(true)
  }, [onClose])

  const handleSendFailure = useCallback(
    (
      outcome: {
        recordId: string | null
        failure: SelectionFailure
      },
      attempts: number,
    ) => {
      setBusyError(null)
      setRetryCloseWarning(false)
      if (outcome.failure.kind === 'definitive') {
        approvalTokenRef.current = null
        operationIdRef.current = null
        setRetryRecordId(null)
        retryRecordIdRef.current = null
        retryRecordSeenRef.current = null
        setRetryKind(null)
        setSendError({ failure: outcome.failure, attempts })
        setPhase('error')
        if (outcome.failure.resetSession) {
          if (mode === 'fresh') {
            freshSessionRef.current = null
            setFreshSession(null)
          }
          void sessions.refetch()
        }
        return
      }
      setRetryRecordId(outcome.recordId)
      retryRecordIdRef.current = outcome.recordId
      setRetryKind(outcome.failure.kind)
      setSendError({ failure: outcome.failure, attempts })
      setPhase('retryable')
    },
    [mode, sessions],
  )

  const clearExpiredRetry = useCallback(() => {
    approvalTokenRef.current = null
    operationIdRef.current = null
    retryRecordIdRef.current = null
    retryRecordSeenRef.current = null
    setRetryRecordId(null)
    setRetryKind(null)
    setRetryCloseWarning(false)
    setBusyError(null)
    setSendError((current) => ({
      failure: {
        kind: 'definitive',
        code: 'approval_expired',
        status: 410,
        requestId: null,
        retryAfterSeconds: null,
        resetSession: false,
      },
      attempts: current?.attempts ?? 1,
    }))
    if (mountedRef.current) {
      setPhase((current) => (current === 'retryable' ? 'error' : current))
    }
  }, [])

  useEffect(() => {
    if (retryRecordId === null || phase !== 'retryable') {
      return
    }
    const record = pendingSelectionSends.find((entry) => entry.id === retryRecordId)
    if (record === undefined) {
      if (retryRecordSeenRef.current === retryRecordId) {
        clearExpiredRetry()
      }
      return
    }
    retryRecordSeenRef.current = retryRecordId
    if (record.status === 'sending') {
      return
    }
    const remaining = record.expiresAt - Date.now()
    if (remaining <= 0) {
      abandonSelectionSend(retryRecordId)
      clearExpiredRetry()
      return
    }
    const timer = window.setTimeout(() => {
      abandonSelectionSend(retryRecordId)
      clearExpiredRetry()
    }, remaining)
    return () => window.clearTimeout(timer)
  }, [
    abandonSelectionSend,
    clearExpiredRetry,
    pendingSelectionSends,
    phase,
    retryRecordId,
  ])

  const previewEchoValid = (() => {
    if (preview === null || approvalTokenRef.current === null) {
      return false
    }
    if (
      preview.course_id !== courseId ||
      preview.mode !== mode ||
      preview.intent !== intent
    ) {
      return false
    }
    if (!sourcePreviewEchoMatches(preview, sourceSelection)) {
      return false
    }
    if (mode === 'fresh') {
      const cached = freshSessionRef.current
      if (cached === null) {
        return false
      }
      const cachedSession = cached.session
      if (
        cachedSession.id !== preview.chat_session_id ||
        cached.courseId !== courseId ||
        !sameSessionTarget(cachedSession, courseId, nodeId ?? null, rootId)
      ) {
        return false
      }
      const rootTarget =
        cached.pendingTreeAnchor ||
        normalizeNodeTarget(nodeId ?? null, rootId) === null ||
        normalizeNodeTarget(cachedSession.node_id ?? null, rootId) === null
      if (rootTarget && !(treeReady && rootId !== null)) {
        return false
      }
      return sameNodeTarget(
        preview.node_id ?? null,
        cachedSession.node_id ?? null,
        rootId,
      )
    }
    return (
      continueAvailable &&
      activeMeta !== null &&
      preview.chat_session_id === activeSessionId &&
      activeMeta.course_id === courseId &&
      sameNodeTarget(activeMeta.node_id ?? null, nodeId ?? null, rootId) &&
      sameNodeTarget(
        preview.node_id ?? null,
        activeMeta.node_id ?? null,
        rootId,
      )
    )
  })()

  const send = useCallback(async () => {
    const token = approvalTokenRef.current
    if (
      preview === null ||
      token === null ||
      phase !== 'ready' ||
      preview.provider.available !== true ||
      operationIdRef.current === null ||
      !previewEchoValid
    ) {
      return
    }
    if (
      preview.intent === 'theory' &&
      (preview.theory === null ||
        preview.theory === undefined ||
        preview.theory.retrieval_status !== 'ok' ||
        (preview.theory.passages ?? []).length === 0)
    ) {
      return
    }
    const sessionId = preview.chat_session_id
    const sessionPublicId =
      preview.mode === 'fresh'
        ? freshSessionRef.current?.session.id === sessionId
          ? freshSessionRef.current.session.public_id
          : null
        : activePublicId
    setPhase('sending')
    setSendError(null)
    setBusyError(null)
    setRetryCloseWarning(false)
    const outcome = await sendSelectionTurn({
      sessionId,
      sessionPublicId,
      composerId,
      content: preview.question,
      mode: preview.mode as TurnMode,
      intent: preview.intent as TurnIntent,
      input: buildSelectionInput(preview.evidence.safe_label),
      retention: 'excerpt',
      approval_token: token,
      client_operation_id: operationIdRef.current,
    })
    if (!mountedRef.current) {
      return
    }
    if (outcome.status === 'accepted') {
      finishAccepted()
      return
    }
    if (outcome.status === 'busy') {
      setBusyError(
        outcome.reason === 'capacity' ? 'retry_capacity' : 'stream_busy',
      )
      setPhase('ready')
      return
    }
    handleSendFailure(outcome, 1)
  }, [
    activePublicId,
    buildSelectionInput,
    composerId,
    finishAccepted,
    handleSendFailure,
    phase,
    preview,
    previewEchoValid,
    sendSelectionTurn,
  ])

  const retrySend = useCallback(async () => {
    if (retryRecordId === null || phase !== 'retryable') {
      return
    }
    const attempts = (sendError?.attempts ?? 1) + 1
    setPhase('sending')
    setBusyError(null)
    setRetryCloseWarning(false)
    const outcome = await retrySelectionSend(retryRecordId)
    if (!mountedRef.current) {
      return
    }
    if (outcome === null) {
      approvalTokenRef.current = null
      operationIdRef.current = null
      setRetryRecordId(null)
      retryRecordIdRef.current = null
      retryRecordSeenRef.current = null
      setRetryKind(null)
      setSendError({
        failure: {
          kind: 'definitive',
          code: 'approval_expired',
          status: 410,
          requestId: null,
          retryAfterSeconds: null,
          resetSession: false,
        },
        attempts,
      })
      setPhase('error')
      return
    }
    if (outcome.status === 'accepted') {
      finishAccepted()
      return
    }
    if (outcome.status === 'busy') {
      setBusyError(
        outcome.reason === 'capacity' ? 'retry_capacity' : 'stream_busy',
      )
      setPhase('retryable')
      return
    }
    handleSendFailure(outcome, attempts)
  }, [
    finishAccepted,
    handleSendFailure,
    phase,
    retryRecordId,
    retrySelectionSend,
    sendError,
  ])

  const abandonSend = useCallback(() => {
    abandonRetry(false)
    approvalTokenRef.current = null
    operationIdRef.current = null
    setRetryRecordId(null)
    retryRecordIdRef.current = null
    retryRecordSeenRef.current = null
    setRetryKind(null)
    setPreview(null)
    setPreviewError(null)
    setSendError(null)
    setBusyError(null)
    setRetryCloseWarning(false)
    setPhase('idle')
    onClose(false)
  }, [abandonRetry, onClose])

  const prepareManualFallback = useCallback(() => {
    const abandoned = abandonRetry(true)
    approvalTokenRef.current = null
    operationIdRef.current = null
    setRetryCloseWarning(false)
    return abandoned
  }, [abandonRetry])

  const close = useCallback(() => {
    if (phase === 'sending') {
      return false
    }
    if (retryRecordId !== null) {
      setRetryCloseWarning(true)
      return false
    }
    previewAbortRef.current?.abort()
    previewSeqRef.current += 1
    approvalTokenRef.current = null
    operationIdRef.current = null
    setRetryCloseWarning(false)
    onClose(false)
    return true
  }, [onClose, phase, retryRecordId])

  useEffect(() => {
    const onProfileChange = () => {
      abandonRetry(false)
      previewAbortRef.current?.abort()
      previewAbortRef.current = null
      previewSeqRef.current += 1
      approvalTokenRef.current = null
      operationIdRef.current = null
      freshSessionRef.current = null
      setFreshSession(null)
      setPreview(null)
      setPreviewError(null)
      setSendError(null)
      setBusyError(null)
      setRetryRecordId(null)
      retryRecordIdRef.current = null
      retryRecordSeenRef.current = null
      setRetryKind(null)
      setAbandonWarning(false)
      setRetryCloseWarning(false)
      setExcludedChunkIds([])
      setPreviewPassageCount(0)
      setPhase('idle')
      onCloseRef.current(false)
    }
    window.addEventListener(PROFILE_CHANGED_EVENT, onProfileChange)
    window.addEventListener(UNAUTHENTICATED_EVENT, onProfileChange)
    return () => {
      window.removeEventListener(PROFILE_CHANGED_EVENT, onProfileChange)
      window.removeEventListener(UNAUTHENTICATED_EVENT, onProfileChange)
    }
  }, [abandonRetry])

  const hasApproval = approvalTokenRef.current !== null
  const canSend =
    phase === 'ready' &&
    hasApproval &&
    previewEchoValid &&
    preview !== null &&
    preview.provider.available === true &&
    !selectionOversized &&
    (preview.intent !== 'theory' ||
      (preview.theory?.retrieval_status === 'ok' &&
        (preview.theory?.passages?.length ?? 0) > 0))
  const featureDisabled =
    previewError?.code === 'feature_disabled' ||
    sendError?.failure.code === 'feature_disabled'

  return {
    question,
    intent,
    mode,
    courseId,
    nodeId,
    selectedNodeId: nodeId,
    effectiveTargetNodeId: nodeId ?? rootId,
    rootId,
    preview,
    previewPassageCount,
    phase,
    previewError,
    sendError,
    busyError,
    retryRecordId,
    retryKind,
    abandonWarning,
    retryCloseWarning,
    excludedChunkIds,
    freshSession,
    clientOperationId: operationIdRef.current,
    selectionOversized,
    safeLabel,
    courses: courses.data ?? [],
    sessionsLoading: sessions.isLoading,
    activeSessionId,
    activePublicId,
    continueAvailable,
    continueReasonKey,
    featureDisabled,
    hasApproval,
    canSend,
    setQuestion: changeQuestion,
    setIntent: changeIntent,
    setMode: changeMode,
    setCourseId: changeCourse,
    setNodeId: changeTargetNode,
    runPreview,
    removePassage,
    restoreExcluded,
    send,
    retrySend,
    abandonSend,
    prepareManualFallback,
    close,
    announcement: t('chat.selection.liveSummary', {
      mode: t(`chat.selection.mode.${mode}`),
      intent: t(`chat.selection.intent.${intent}`),
      passages: previewPassageCount,
    }),
  }
}

export { SelectionSendTimeoutError, SELECTION_MAX_TEXT_BYTES }
