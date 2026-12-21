import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'

import { getActiveProfile, listMcpClients, type EvidenceOut } from '@/lib/api'
import { getCurrentUser } from '@/lib/auth-session'

function originCreatedVia(via: string, t: TFunction): string {
  switch (via) {
    case 'study_ui':
      return t('proposals.createdVia.study_ui')
    case 'desktop':
      return t('proposals.createdVia.desktop')
    case 'external_harness':
      return t('proposals.createdVia.external_harness')
    default:
      return via.trim().length > 0 ? via : t('chat.evidence.clientUnavailable')
  }
}

export function EvidenceOriginChip({
  evidence,
  testId = 'evidence-origin-chip',
}: {
  evidence: Pick<EvidenceOut, 'client_binding_id' | 'created_via'>
  testId?: string
}) {
  const { t } = useTranslation()
  const bindingId = evidence.client_binding_id ?? null
  const userId = getCurrentUser()?.id ?? 'anonymous'
  const profileId = getActiveProfile() ?? 'no-profile'
  const bindingsQuery = useQuery({
    queryKey: ['mcp-clients', userId, profileId],
    queryFn: listMcpClients,
    enabled: bindingId !== null,
    retry: false,
    staleTime: 30_000,
  })
  const label = (() => {
    if (bindingId === null) {
      return originCreatedVia(evidence.created_via, t)
    }
    if (bindingsQuery.isLoading) {
      return t('chat.evidence.originLoading')
    }
    if (bindingsQuery.isError) {
      return t('chat.evidence.clientUnavailable')
    }
    const binding = bindingsQuery.data?.find((item) => item.id === bindingId)
    if (binding === undefined) {
      return t('chat.evidence.clientUnavailable')
    }
    const custom = binding.client_label?.trim()
    return custom && custom.length > 0 ? custom : binding.client_id
  })()
  return (
    <span
      data-testid={testId}
      aria-label={t('chat.evidence.originLabel', { origin: label })}
      title={t('chat.evidence.originLabel', { origin: label })}
      className="border-border text-muted-foreground inline-flex max-w-full items-center rounded-full border px-1.5 py-0.5 text-[10px]"
    >
      <bdi className="truncate">{label}</bdi>
    </span>
  )
}
