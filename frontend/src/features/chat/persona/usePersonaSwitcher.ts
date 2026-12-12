import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  Brain,
  Flame,
  GraduationCap,
  PenLine,
  Sparkles,
  Target,
  type LucideIcon,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { findLocaleOption } from '@neuronection/assistant-ui/languages'
import type {
  PersonaAccent,
  PersonaItem,
  PersonaScope,
} from '@/components/ui/persona-switcher'
import {
  ApiError,
  duplicatePersona,
  getPersonaBootstrap,
  getPersonaDefault,
  isProfileSettled,
  setPersonaDefault,
  switchSessionPersona,
  type ChatMessage,
} from '@/lib/api'
import { useOnlineStatus } from '@/lib/use-online'

export type PersonaSwitchMode =
  | 'idle'
  | 'pending'
  | 'queued'
  | 'applying'
  | 'blocked-hitl'
  | 'forbidden'
  | 'unavailable'
  | 'error'

export interface PersonaNotice {
  tone: 'info' | 'warning' | 'danger'
  text: string
}

export interface UsePersonaSwitcherOptions {
  sessionId: string | null
  /** The conversation pin from the session row (null means "use the default"). */
  sessionPersonaId: string | null
  messages: ChatMessage[] | undefined
  sending: boolean
  onStop?: () => void
}

const ICONS: Record<string, LucideIcon> = {
  sparkles: Sparkles,
  'graduation-cap': GraduationCap,
  target: Target,
  'pen-line': PenLine,
  pen: PenLine,
  book: BookOpen,
  brain: Brain,
  flame: Flame,
}

const ACCENTS: PersonaAccent[] = ['primary', 'ai', 'success', 'warning', 'neutral']

function personaIcon(name: string | undefined): LucideIcon {
  return (name !== undefined && ICONS[name]) || Sparkles
}

function personaAccent(accent: string | undefined): PersonaAccent {
  return (ACCENTS as string[]).includes(accent ?? '') ? (accent as PersonaAccent) : 'neutral'
}

function replyLanguageName(tag: string): string {
  return findLocaleOption(tag)?.nativeName ?? tag
}

function errorCode(error: unknown): string | null {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (detail !== null && typeof detail === 'object' && 'code' in detail) {
      return String((detail as { code: unknown }).code)
    }
  }
  return null
}

function hasPendingProposal(messages: ChatMessage[] | undefined): boolean {
  return (messages ?? []).some((message) =>
    (message.proposals ?? []).some((proposal) => proposal.status === 'proposed'),
  )
}

export function usePersonaSwitcher({
  sessionId,
  sessionPersonaId,
  messages,
  sending,
  onStop,
}: UsePersonaSwitcherOptions) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const online = useOnlineStatus()

  const settled = isProfileSettled()
  const bootstrap = useQuery({
    queryKey: ['persona-bootstrap', sessionId ?? 'new'],
    queryFn: () => getPersonaBootstrap(sessionId),
    enabled: settled,
    staleTime: 15_000,
    // Keep the current rows while the session key changes (new-chat adoption)
    // so the header identity does not unmount and shift.
    placeholderData: (previous) => previous,
  })
  const enabled = bootstrap.isError || bootstrap.data?.enabled === true
  const defaults = useQuery({
    queryKey: ['persona-defaults'],
    queryFn: getPersonaDefault,
    enabled: settled && bootstrap.data?.enabled === true,
    staleTime: 30_000,
  })

  const pendingHitl = useMemo(() => hasPendingProposal(messages), [messages])

  const [pending, setPending] = useState<{ id: string; previousId: string | null } | null>(
    null,
  )
  const [queuedId, setQueuedId] = useState<string | null>(null)
  const [overrideId, setOverrideId] = useState<string | null>(null)
  const [lastAttempt, setLastAttempt] = useState<PersonaItem | null>(null)
  const [mode, setMode] = useState<PersonaSwitchMode>('idle')
  const [notice, setNotice] = useState<PersonaNotice | null>(null)

  const defaultId = bootstrap.data?.default?.id ?? null
  const defaultScope = defaults.data?.scope ?? 'none'
  const defaultLocked = defaults.data?.locked ?? false
  const canSetDefault = !defaultLocked

  const items = useMemo(() => {
    const list: PersonaItem[] = (bootstrap.data?.personas ?? []).map((persona) => {
      const responseLanguage = persona.current_version?.response_language
      return {
        id: persona.id,
        name: persona.name,
        description: persona.description || undefined,
        scope: (persona.scope === 'user' ? 'user' : 'organization') as PersonaScope,
        icon: personaIcon(persona.icon),
        accent: personaAccent(persona.accent),
        isDefault: persona.id === defaultId,
        defaultLocked:
          persona.id === defaultId && defaultScope === 'system' && defaultLocked,
        rowLocked: persona.scope === 'system',
        copyable: persona.copyable,
        archived: persona.status === 'archived',
        unavailable: false,
        replyLanguage:
          responseLanguage !== undefined && responseLanguage !== 'auto'
            ? replyLanguageName(responseLanguage)
            : undefined,
      }
    })
    // The bootstrap `pinned` persona is the one server-side visibility proof
    // for an archived system row that the published list no longer carries.
    const pinned = bootstrap.data?.pinned
    if (pinned !== null && pinned !== undefined && !list.some((item) => item.id === pinned.id)) {
      list.push({
        id: pinned.id,
        name: pinned.name,
        description: pinned.description || undefined,
        scope: (pinned.scope === 'user' ? 'user' : 'organization') as PersonaScope,
        icon: personaIcon(pinned.icon),
        accent: personaAccent(pinned.accent),
        rowLocked: pinned.scope === 'system',
        copyable: pinned.copyable,
        archived: pinned.status === 'archived',
        unavailable: false,
      })
    }
    // A tombstoned/foreign pin is absent from both lists: show it so the
    // trigger still names the conversation's persona and send stays blocked.
    if (sessionPersonaId !== null && !list.some((item) => item.id === sessionPersonaId)) {
      const known = bootstrap.data?.pinned?.id === sessionPersonaId
      if (!known && bootstrap.data?.enabled === true) {
        list.push({
          id: sessionPersonaId,
          name: t('chat.personas.deletedName'),
          scope: 'user',
          icon: Sparkles,
          accent: 'neutral',
          unavailable: true,
        })
      }
    }
    return list
  }, [
    bootstrap.data?.personas,
    bootstrap.data?.pinned,
    bootstrap.data?.enabled,
    defaultId,
    defaultLocked,
    defaultScope,
    sessionPersonaId,
    t,
  ])

  const nameById = useMemo(() => {
    const map = new Map<string, string>()
    for (const item of items) {
      map.set(item.id, item.name)
    }
    return map
  }, [items])

  const resolvedBaseId = sessionPersonaId ?? defaultId
  const currentId = pending !== null ? pending.previousId : (overrideId ?? resolvedBaseId)
  const currentPersona = useMemo(
    () => items.find((item) => item.id === currentId) ?? null,
    [items, currentId],
  )
  const pendingPersona = useMemo(
    () => (pending !== null ? (items.find((item) => item.id === pending.id) ?? null) : null),
    [items, pending],
  )
  const queuedPersona = useMemo(
    () => (queuedId !== null ? (items.find((item) => item.id === queuedId) ?? null) : null),
    [items, queuedId],
  )

  const pinnedDeleted =
    sessionPersonaId !== null &&
    bootstrap.isFetched &&
    bootstrap.data?.enabled === true &&
    !items.some((item) => item.id === sessionPersonaId && item.unavailable !== true)
  // A pending choice is already pinned server-side (or will be before the
  // first send on a new chat), so it clears the tombstone block immediately.
  const blockSend = pinnedDeleted && pending === null

  const handleError = useCallback((error: unknown) => {
    const code = errorCode(error)
    if (code === 'pending_hitl') {
      setMode('blocked-hitl')
      return
    }
    if (code === 'persona_unavailable' || code === 'personas_disabled') {
      setMode('unavailable')
      return
    }
    if (code === 'persona_not_found' || code === 'persona_denied') {
      setMode('forbidden')
      return
    }
    setMode('error')
  }, [])

  const invalidatePersona = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['persona-bootstrap'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-defaults'] })
    void queryClient.invalidateQueries({ queryKey: ['chat-sessions'] })
  }, [queryClient])

  const apply = useCallback(
    async (persona: PersonaItem) => {
      if (!online) {
        return
      }
      setNotice(null)
      setLastAttempt(persona)
      if (sessionId === null) {
        setPending({ id: persona.id, previousId: defaultId })
        setMode('pending')
        return
      }
      setMode('applying')
      try {
        await switchSessionPersona(sessionId, persona.id)
        const previousId =
          pending !== null ? pending.previousId : (overrideId ?? sessionPersonaId ?? defaultId)
        setOverrideId(null)
        setPending({ id: persona.id, previousId })
        setMode('pending')
        invalidatePersona()
      } catch (error) {
        handleError(error)
      }
    },
    [
      online,
      sessionId,
      defaultId,
      pending,
      overrideId,
      sessionPersonaId,
      invalidatePersona,
      handleError,
    ],
  )

  // A switch picked while a turn streams applies when the reply finishes
  // (and once connectivity returns, never silently dropped).
  useEffect(() => {
    if (!online || sending || queuedId === null) {
      return
    }
    const queued = items.find((item) => item.id === queuedId) ?? null
    setQueuedId(null)
    if (queued !== null) {
      void apply(queued)
    }
  }, [online, sending, queuedId, items, apply])

  // A pending HITL gate clears once the proposal is resolved.
  useEffect(() => {
    if (!pendingHitl && mode === 'blocked-hitl') {
      setMode(pending !== null ? 'pending' : 'idle')
    }
  }, [pendingHitl, mode, pending])

  const lastSessionRef = useRef(sessionId)
  useEffect(() => {
    const previous = lastSessionRef.current
    if (previous === sessionId) {
      return
    }
    lastSessionRef.current = sessionId
    // The first chat row is created from this panel: carry the pre-session
    // choice across the null → id adoption so `pinForNewSession` can apply it.
    if (previous === null && sessionId !== null) {
      return
    }
    setPending(null)
    setQueuedId(null)
    setOverrideId(null)
    setLastAttempt(null)
    setMode('idle')
    setNotice(null)
  }, [sessionId])

  const select = useCallback(
    (persona: PersonaItem) => {
      if (!online || persona.archived === true || persona.unavailable === true) {
        return
      }
      if (sending) {
        setQueuedId(persona.id)
        setMode('queued')
        return
      }
      if (pendingHitl) {
        setMode('blocked-hitl')
        return
      }
      void apply(persona)
    },
    [online, sending, pendingHitl, apply],
  )

  const stopAndSwitch = useCallback(() => {
    const queued = queuedId !== null ? (items.find((item) => item.id === queuedId) ?? null) : null
    if (queued === null) {
      return
    }
    setQueuedId(null)
    onStop?.()
    void apply(queued)
  }, [queuedId, items, onStop, apply])

  const undo = useCallback(async () => {
    if (pending === null) {
      setMode('idle')
      return
    }
    if (sessionId === null) {
      setPending(null)
      setMode('idle')
      return
    }
    const target = pending.previousId ?? defaultId
    if (target === null) {
      setPending(null)
      setMode('idle')
      return
    }
    setMode('applying')
    try {
      await switchSessionPersona(sessionId, target)
      setOverrideId(null)
      setPending(null)
      setLastAttempt(null)
      setMode('idle')
      invalidatePersona()
    } catch (error) {
      handleError(error)
    }
  }, [pending, sessionId, defaultId, invalidatePersona, handleError])

  const commitAfterSend = useCallback(() => {
    if (pending !== null) {
      setOverrideId(pending.id)
      setPending(null)
      setLastAttempt(null)
      setMode('idle')
    }
  }, [pending])

  /** Pin the pre-session choice right after the first chat row is created. */
  const pinForNewSession = useCallback(
    async (newSessionId: string): Promise<boolean> => {
      if (pending === null) {
        return true
      }
      try {
        await switchSessionPersona(newSessionId, pending.id)
        invalidatePersona()
        return true
      } catch (error) {
        handleError(error)
        return false
      }
    },
    [pending, invalidatePersona, handleError],
  )

  const makeDefault = useCallback(
    async (persona: PersonaItem) => {
      if (!canSetDefault) {
        return
      }
      try {
        await setPersonaDefault(persona.id)
        invalidatePersona()
        setNotice({
          tone: 'info',
          text: t('chat.personas.defaultSet', { name: persona.name }),
        })
      } catch (error) {
        handleError(error)
      }
    },
    [canSetDefault, invalidatePersona, t, handleError],
  )

  const duplicate = useCallback(
    async (persona: PersonaItem) => {
      try {
        const copy = await duplicatePersona(persona.id)
        invalidatePersona()
        const dropped = copy.dropped_tools ?? []
        setNotice(
          dropped.length > 0
            ? {
                tone: 'warning',
                text: t('chat.personas.duplicateDropped', {
                  name: copy.name,
                  tools: dropped.join(', '),
                }),
              }
            : {
                tone: 'info',
                text: t('chat.personas.duplicated', { name: copy.name }),
              },
        )
      } catch (error) {
        handleError(error)
      }
    },
    [invalidatePersona, t, handleError],
  )

  const switchToDefault = useCallback(() => {
    const target =
      defaultId !== null
        ? (items.find((item) => item.id === defaultId) ?? null)
        : (items.find((item) => item.isDefault === true) ?? null)
    if (target !== null) {
      void apply(target)
    }
  }, [defaultId, items, apply])

  const retrySwitch = useCallback(() => {
    void bootstrap.refetch()
    void defaults.refetch()
    if (lastAttempt !== null) {
      void apply(lastAttempt)
    } else {
      setMode('idle')
    }
  }, [bootstrap, defaults, lastAttempt, apply])

  const retryList = useCallback(() => {
    void bootstrap.refetch()
    void defaults.refetch()
  }, [bootstrap, defaults])

  return {
    enabled,
    loading: bootstrap.isLoading,
    error: bootstrap.isError ? t('chat.personas.error.list') : null,
    offline: !online,
    applying: mode === 'applying',
    personas: items,
    currentId,
    currentPersona,
    pendingId: pending?.id ?? null,
    pendingPersona,
    queuedPersona,
    mode,
    notice,
    canSetDefault,
    blockSend,
    archivedName:
      currentPersona?.archived === true && pending === null ? currentPersona.name : null,
    pendingHitl,
    select,
    undo,
    stopAndSwitch,
    makeDefault,
    duplicate,
    switchToDefault,
    retrySwitch,
    retryList,
    commitAfterSend,
    pinForNewSession,
    dismissNotice: () => setNotice(null),
    personaNameForId: (id: string | null | undefined) =>
      id !== null && id !== undefined ? (nameById.get(id) ?? null) : null,
  }
}

export type UsePersonaSwitcher = ReturnType<typeof usePersonaSwitcher>
