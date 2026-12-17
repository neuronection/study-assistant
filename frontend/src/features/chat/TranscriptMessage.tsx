import { lazy, Suspense, useMemo, useRef, useState } from 'react'
import { Settings } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import {
  mentionComponents,
  mentionUrlTransform,
  mentionsToMarkdownLinks,
  BlockRenderer,
  SafeMarkdownImage,
} from '@/components/blocks/BlockRenderer'
import type { Block, WidgetBlock } from '@/components/blocks/types'
import { MarkdownSurface } from '@/components/ui/chat-markdown'
import { ChatMessage } from '@/components/ui/chat-message'
import { AssistantAvatar } from '@/features/chat/AssistantAvatar'
import { EntityMention } from '@/features/ai/EntityMention'
import { ProposalCard, type GenerateRequest } from '@/features/ai/ProposalCard'
import { ReadIndicator } from '@/features/ai/ContextPanel'
import { ChatToolCard } from '@/components/ui/chat-tool-card'
import { toolCardProps } from '@/features/chat/tools/registry'
import { normalizeMathFences } from '@/components/editor/markdownFidelity'
import { TraceTimeline } from '@/features/chat/TraceTimeline'
import { hasStructuredBlocks } from '@/features/chat/chatMessages'
import { ReadAloudButton } from '@/components/read-aloud/ReadAloudButton'
import { diffState } from '@/lib/state'
import { patchChatMessageState, type ChatMessage as ChatMessageRow } from '@/lib/api'
import { messageTurnFailure } from '@/lib/api/hand-types'
import type { ChatMessageView } from '@/components/ui/chat-core'

const EvidenceChips = lazy(() =>
  import('@/features/chat/selection/EvidenceInspector').then((module) => ({
    default: module.EvidenceChips,
  })),
)

function MessageBlocks({ message }: { message: ChatMessageRow }) {
  const blocks = (message.blocks ?? [
    { type: 'text', md: message.markdown, mentions: message.mentions },
  ]) as Block[]
  const previousState = useRef<Map<string, Record<string, unknown>> | null>(null)
  if (previousState.current === null) {
    const seed = new Map<string, Record<string, unknown>>()
    for (const block of blocks) {
      if (block.type === 'widget') {
        const widget = block as WidgetBlock
        if (widget.id) {
          seed.set(widget.id, widget.state ?? {})
        }
      }
    }
    previousState.current = seed
  }
  const handleWidgetState = (widgetId: string, next: Record<string, unknown>) => {
    const prev = previousState.current?.get(widgetId) ?? {}
    const delta = diffState(prev, next)
    previousState.current?.set(widgetId, next)
    if (delta.length > 0) {
      void patchChatMessageState(message.id, delta)
    }
  }
  return <BlockRenderer blocks={blocks} onWidgetStateChange={handleWidgetState} />
}

function MessageContent({ message }: { message: ChatMessageRow }) {
  const mentions = useMemo(() => message.mentions ?? [], [message])
  const components = useMemo(() => {
    const base = mentions.length > 0 ? mentionComponents(mentions) : {}
    return {
      ...base,
      img: ({ src, alt }: { src?: string | null; alt?: string | null }) => (
        <SafeMarkdownImage src={src} alt={alt} />
      ),
    }
  }, [mentions])
  if (hasStructuredBlocks(message)) {
    return <MessageBlocks message={message} />
  }
  const value = normalizeMathFences(
    mentions.length > 0 ? mentionsToMarkdownLinks(message.markdown, mentions) : message.markdown
  )
  return (
    <MarkdownSurface
      value={value}
      urlTransform={mentionUrlTransform}
      components={components}
    />
  )
}

function Citations({ message }: { message: ChatMessageRow }) {
  if (message.citations.length === 0) {
    return null
  }
  return (
    <div className="mt-1 flex flex-wrap gap-1">
      {message.citations.map((citation) => (
        <span
          key={citation.index}
          className="bg-subtle text-muted-foreground rounded-full px-2 py-0.5 text-[11px]"
          title={
            citation.evidence_id
              ? `${citation.quote} · ${citation.evidence_id}`
              : citation.quote
          }
        >
          [{citation.index}] {citation.title}
          {citation.handle ? (
            <span className="text-muted-foreground/80"> · {citation.handle}</span>
          ) : citation.evidence_id ? (
            <span className="text-muted-foreground/80"> · {citation.evidence_id}</span>
          ) : null}
        </span>
      ))}
    </div>
  )
}

export function TranscriptMessage({
  message,
  view,
  groupPos,
  actionPending,
  onOpenGenerate,
  onEditResend,
  onRegenerate,
  onSwitchVariant,
  autoSpeak,
  personaChip,
}: {
  message: ChatMessageRow
  view: ChatMessageView
  groupPos?: 'single' | 'start' | 'mid' | 'end'
  actionPending?: boolean
  autoSpeak?: boolean
  personaChip?: string | null
  onOpenGenerate?: (request: GenerateRequest) => void
  onEditResend?: (messageId: string, content: string) => void
  onRegenerate?: (userMessageId: string) => void
  onSwitchVariant?: (messageId: string) => void
}) {
  const { t } = useTranslation()
  const isUser = message.role === 'user'
  const [copied, setCopied] = useState(false)
  const [editing, setEditing] = useState(false)
  const [editDraft, setEditDraft] = useState('')

  const copyMessage = async () => {
    try {
      await navigator.clipboard.writeText(message.markdown)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }
  const startEdit = () => {
    setEditDraft(message.markdown)
    setEditing(true)
  }
  const submitEdit = () => {
    const content = editDraft.trim()
    if (content.length > 0 && onEditResend && !actionPending) {
      onEditResend(message.id, content)
    }
    setEditing(false)
  }

  const turnFailed = !isUser ? messageTurnFailure(message.state) : null

  const readAloud = !isUser ? (
    <ReadAloudButton markdown={message.markdown} autoPlay={autoSpeak} />
  ) : null
  const meta =
    hasMessageMeta(message) || readAloud !== null || Boolean(personaChip) ? (
      <span className="flex flex-wrap items-center gap-2">
        {readAloud}
        {personaChip ? (
          <span
            data-testid="persona-turn-chip"
            className="bg-subtle text-muted-foreground inline-flex max-w-full items-center gap-1 rounded-full px-2 py-0.5 text-[11px]"
          >
            <bdi className="truncate">{personaChip}</bdi>
          </span>
        ) : null}
        {hasMessageMeta(message) ? <TranscriptMessageMeta message={message} /> : null}
      </span>
    ) : undefined

  return (
    <ChatMessage
      role={view.role}
      design="flat"
      avatar={
        !isUser && (groupPos === undefined || groupPos === 'single' || groupPos === 'start')
          ? <AssistantAvatar />
          : undefined
      }
      status={turnFailed !== null ? 'error' : 'done'}
      content={turnFailed !== null ? null : <MessageContent message={message} />}
      meta={meta}
      error={
        turnFailed !== null
          ? {
              code: turnFailed.code,
              message: turnFailed.detail,
              retryable: message.parent_id != null,
            }
          : undefined
      }
      editing={
        turnFailed === null && editing
          ? {
              value: editDraft,
              onValueChange: setEditDraft,
              onSubmit: submitEdit,
              onCancel: () => setEditing(false),
              submitDisabled: actionPending || editDraft.trim().length === 0,
            }
          : false
      }
      actions={
        turnFailed !== null
          ? {
              onRegenerate:
                message.parent_id != null &&
                onRegenerate !== undefined &&
                !actionPending
                  ? () => onRegenerate(message.parent_id!)
                  : undefined,
            }
          : {
              onCopy: () => void copyMessage(),
              onEdit:
                isUser && onEditResend !== undefined && !actionPending
                  ? startEdit
                  : undefined,
              onRegenerate:
                !isUser && onRegenerate !== undefined && message.parent_id != null && !actionPending
                  ? () => onRegenerate(message.parent_id!)
                  : undefined,
            }
      }
      variants={view.variants}
      onSelectVariant={(id) => onSwitchVariant?.(id)}
      chips={
        isUser && (message.mentions ?? []).length > 0 ? (
          <>
            {(message.mentions ?? []).map((mention) => (
              <EntityMention key={mention.ref} mention={mention} />
            ))}
          </>
        ) : undefined
      }
      labels={{
        copy: copied ? t('chat.msg.copied') : t('chat.msg.copy'),
        edit: t('chat.msg.edit'),
        regenerate: t('chat.msg.retry'),
        save: t('chat.msg.saveAndResend'),
        cancel: t('chat.msg.cancelEdit'),
        ariaLabel: t('chat.msg.edit'),
        variantOf: (index, count) => t('chat.msg.variantOf', { index, count }),
        previous: t('chat.msg.previousVariant'),
        next: t('chat.msg.nextVariant'),
      }}
    >
      {turnFailed !== null && turnFailed.code === 'ai_not_configured' ? (
        <a
          href="/settings?tab=ai&section=providers"
          className="text-danger border-danger/60 hover:bg-danger/10 inline-flex items-center gap-1 self-start rounded-md border px-2 py-1 text-xs font-medium transition-colors"
        >
          <Settings className="size-3.5" aria-hidden />
          {t('chat.openAiSettings')}
        </a>
      ) : null}
      {!isUser && (message.tool_calls ?? []).length > 0 ? (
        <>
          {(message.tool_calls ?? []).map((tool, index) => (
            <ChatToolCard
              key={`${tool.name}-${tool.argument}-${index}`}
              {...toolCardProps(tool, t)}
            />
          ))}
        </>
      ) : null}
      {!isUser
        ? (message.proposals ?? []).map((proposal) => (
            <ProposalCard key={proposal.id} proposal={proposal} onOpenGenerate={onOpenGenerate} />
          ))
        : null}
      {(message.evidence ?? []).length > 0 ? (
        <Suspense fallback={null}>
          <EvidenceChips links={message.evidence ?? []} />
        </Suspense>
      ) : null}
    </ChatMessage>
  )
}

function localizedWarning(
  warning: string,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const unsupported = /^Unsupported citation\(s\) (.+?) were not among/i.exec(warning)
  if (unsupported !== null) {
    return t('chat.warnings.unsupportedCitations', {
      detail: unsupported[1] ?? '',
    })
  }
  if (/semantic search is on/i.test(warning)) {
    return t('chat.warnings.semanticSearchFallback')
  }
  if (/suggested action\(s\) dropped/i.test(warning)) {
    return t('chat.warnings.actionsDropped')
  }
  return t('chat.warnings.generic')
}

export function hasMessageMeta(message: ChatMessageRow): boolean {
  const isUser = message.role === 'user'
  return (
    (!isUser && message.grounded === false) ||
    (message.warnings ?? []).length > 0 ||
    (!isUser && (message.reads ?? []).length > 0) ||
    (!isUser && message.citations.length > 0) ||
    (!isUser && message.trace !== null && message.trace !== undefined)
  )
}

export function TranscriptMessageMeta({ message }: { message: ChatMessageRow }) {
  const { t } = useTranslation()
  const isUser = message.role === 'user'
  const warnings = message.warnings ?? []
  const reads = isUser ? [] : (message.reads ?? [])
  const notGrounded = !isUser && message.grounded === false
  const showCitations = !isUser && message.citations.length > 0
  const showTrace = !isUser && message.trace !== null && message.trace !== undefined
  if (
    !notGrounded &&
    warnings.length === 0 &&
    reads.length === 0 &&
    !showCitations &&
    !showTrace
  ) {
    return null
  }
  return (
    <>
      {notGrounded ? (
        <p className="text-muted-foreground flex items-center gap-1 text-[11px] italic">
          {t('chat.notGrounded')}
        </p>
      ) : null}
      {warnings.length > 0 ? (
        <div className="flex flex-col gap-1" role="alert">
          {warnings.map((warning, index) => (
            <p key={index} className="text-warning flex items-start gap-1 text-[11px]">
              {localizedWarning(warning, t)}
            </p>
          ))}
        </div>
      ) : null}
      {reads.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {reads.map((read) => (
            <ReadIndicator key={read.ref} read={read} />
          ))}
        </div>
      ) : null}
      {showCitations ? <Citations message={message} /> : null}
      {showTrace ? (
        <TraceTimeline trace={message.trace!} toolCalls={message.tool_calls ?? []} />
      ) : null}
    </>
  )
}
