import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, Eye, FileText, AudioLines, ListChecks, Volume2, Wrench } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import type { CapabilityDescriptor } from '@/components/ui/capability-chips'
import {
  ModelRegistry,
  type ModelRegistryDraft,
  type ModelRegistryModel,
  type ModelRegistryPatch,
} from '@/components/ui/model-registry'
import {
  aiKeys,
  createModel,
  deleteModel,
  listModels,
  listProviders,
  listRemoteModels,
  updateModel,
  type AiScope,
} from '@/lib/api'
import { useConfirm } from '@/lib/use-confirm'

const MODEL_CAPS = ['text', 'vision', 'tools', 'embeddings', 'stt', 'tts', 'decision'] as const
/** Standalone kinds: selecting one makes the model exactly that kind —
 * chat caps combine, standalone kinds replace everything (D4 in the form). */
const STANDALONE_CAPS = ['embeddings', 'stt', 'tts', 'decision'] as const
const REASONING_EFFORT_OPTIONS = ['none', 'low', 'medium', 'high', 'max', 'xhigh'] as const
const CAP_ICONS = {
  text: FileText,
  vision: Eye,
  tools: Wrench,
  embeddings: Database,
  stt: AudioLines,
  tts: Volume2,
  decision: ListChecks,
} as const

export function ModelsTab({ scope }: { scope: AiScope }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const personal = scope === 'user'
  const providers = useQuery({
    queryKey: aiKeys.providers(scope),
    queryFn: () => listProviders(scope),
  })
  const models = useQuery({
    queryKey: aiKeys.models(scope),
    queryFn: () => listModels(scope),
  })
  const [expandedProviderId, setExpandedProviderId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [confirm, confirmElement] = useConfirm()
  const autoExpanded = useRef(false)

  useEffect(() => {
    if (!autoExpanded.current && !expandedProviderId && providers.data?.length) {
      autoExpanded.current = true
      setExpandedProviderId(String(providers.data[0].id))
    }
  }, [expandedProviderId, providers.data])

  const providerId = expandedProviderId
  const remote = useQuery({
    queryKey: aiKeys.remoteModels(scope, expandedProviderId ?? ''),
    queryFn: () => listRemoteModels(providerId!, scope),
    enabled: providerId !== null,
    retry: false,
  })

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: aiKeys.models(scope) })
    await queryClient.invalidateQueries({ queryKey: aiKeys.tasks(scope) })
    await queryClient.invalidateQueries({ queryKey: aiKeys.taskDefaults(scope) })
  }

  const normalizeCaps = (caps: string[]) =>
    personal ? caps.filter((cap) => cap !== 'embeddings') : caps

  const handleAdd = async (pid: string, draft: ModelRegistryDraft) => {
    setError(null)
    try {
      await createModel(
        {
          provider_id: pid,
          external_id: draft.externalId,
          label: draft.label ?? null,
          caps: normalizeCaps(draft.caps),
          enabled: true,
          reasoning_effort: draft.reasoningEffort || null,
          temperature: draft.temperature ?? null,
          max_tokens: draft.maxTokens ?? null,
          decision_transport: draft.decisionTransport ?? null,
        },
        scope
      )
      await refresh()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const handleAddAll = async (pid: string, drafts: ModelRegistryDraft[]) => {
    setError(null)
    const BATCH = 20
    try {
      for (let offset = 0; offset < drafts.length; offset += BATCH) {
        await Promise.all(
          drafts.slice(offset, offset + BATCH).map((draft) =>
            createModel(
              {
                provider_id: pid,
                external_id: draft.externalId,
                caps: normalizeCaps(draft.caps),
                enabled: true,
                temperature: draft.temperature ?? null,
                max_tokens: draft.maxTokens ?? null,
              },
              scope
            )
          )
        )
      }
      await refresh()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const handleUpdate = async (model: ModelRegistryModel, patch: ModelRegistryPatch) => {
    setError(null)
    try {
      await updateModel(
        model.id,
        {
          ...(patch.label !== undefined ? { label: patch.label } : {}),
          ...(patch.caps !== undefined ? { caps: normalizeCaps(patch.caps) } : {}),
          ...(patch.reasoningEffort !== undefined
            ? { reasoning_effort: patch.reasoningEffort || null }
            : {}),
          ...(patch.temperature !== undefined ? { temperature: patch.temperature } : {}),
          ...(patch.maxTokens !== undefined ? { max_tokens: patch.maxTokens } : {}),
          ...(patch.decisionTransport !== undefined
            ? { decision_transport: patch.decisionTransport || null }
            : {}),
        },
        scope
      )
      await refresh()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const handleDelete = async (model: ModelRegistryModel) => {
    const ok = await confirm({
      title: t('settings.deleteModel'),
      description: t('settings.confirmDeleteModel'),
      confirmLabel: t('settings.deleteModel'),
      cancelLabel: t('common.cancel'),
      destructive: true,
    })
    if (!ok) {
      return
    }
    setError(null)
    try {
      await deleteModel(model.id, scope)
      await refresh()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const availableCaps = MODEL_CAPS.filter((cap) => !personal || cap !== 'embeddings')
  const standaloneCaps = STANDALONE_CAPS.filter((cap) => !personal || cap !== 'embeddings')
  const capDescriptors: CapabilityDescriptor[] = availableCaps.map((cap) => ({
    value: cap,
    label: t(`settings.caps.${cap}`),
    icon: CAP_ICONS[cap],
  }))
  const registryProviders = (providers.data ?? []).map((provider) => ({
    id: String(provider.id),
    name: provider.name,
    type: provider.type,
    baseUrl: provider.base_url ?? undefined,
  }))
  const registryModels: ModelRegistryModel[] = (models.data ?? [])
    .filter((model) => model.enabled)
    .map((model) => ({
      id: String(model.id),
      providerId: String(model.provider_id),
      externalId: model.external_id,
      label: model.label || undefined,
      caps: model.caps,
      enabled: model.enabled,
      reasoningEffort: model.reasoning_effort ?? undefined,
      decisionTransport: model.decision_transport ?? undefined,
      missing: model.missing,
    }))

  return (
    <div className="space-y-4">
      <p className="text-muted-foreground text-sm">
        {personal ? t('settings.personalModelsHint') : t('settings.instanceModelsHint')}
      </p>
      {providers.isLoading || models.isLoading ? (
        <p role="status" className="text-muted-foreground text-sm">
          {t('settings.loadingModels')}
        </p>
      ) : null}
      {providers.isError || models.isError ? (
        <div
          role="alert"
          className="border-danger/40 bg-danger/10 flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs"
        >
          <span className="text-danger">{t('settings.modelsLoadError')}</span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void providers.refetch()
              void models.refetch()
            }}
          >
            {t('settings.retry')}
          </Button>
        </div>
      ) : null}
      <ModelRegistry
        providers={registryProviders}
        models={registryModels}
        caps={capDescriptors}
        expandedProviderId={expandedProviderId}
        onExpandedProviderChange={setExpandedProviderId}
        remoteModels={remote.data?.map((remoteModel) => ({
          id: remoteModel.external_id,
          caps: remoteModel.caps.filter((cap) => !personal || cap !== 'embeddings'),
        }))}
        remoteState={
          remote.fetchStatus === 'fetching'
            ? 'loading'
            : remote.isError
              ? 'error'
              : 'ready'
        }
        remoteError={remote.isError ? remote.error.message : null}
        onRetryRemote={() => void remote.refetch()}
        onAddModel={(pid, draft) => void handleAdd(pid, draft)}
        onAddAll={(pid, drafts) => void handleAddAll(pid, drafts)}
        onUpdateModel={(model, patch) => void handleUpdate(model, patch)}
        onDeleteModel={(model) => void handleDelete(model)}
        reasoningEffortOptions={[...REASONING_EFFORT_OPTIONS]}
        addLabel={t('settings.addModel')}
        addAllLabel={t('settings.addAllShort')}
        addTitle={t('settings.addModel')}
        editTitle={t('settings.editModel')}
        selectModelLabel={t('settings.model')}
        manualIdToggleLabel={t('settings.manualIdToggle')}
        editLabel={t('settings.editModel')}
        removeLabel={t('settings.deleteModel')}
        missingLabel={t('settings.missing')}
        capsLabel={t('settings.modelCaps')}
        capsHint={t('settings.modelCapsHint')}
        standaloneCaps={[...standaloneCaps]}
        standaloneLabel={t('settings.modelCapsStandalone')}
        capImplications={{ vision: ['text'], tools: ['text'] }}
        defaultCaps={(provider) =>
          provider.type === 'decision' ? ['decision'] : ['text', 'vision', 'tools']
        }
        modifiersLabel={t('settings.capsModifiers')}
        kindStepLabel={t('settings.modelKindStep')}
        changeKindLabel={t('settings.modelChangeKind')}
        kindDescriptions={{
          text: t('settings.modelKindText'),
          stt: t('settings.modelKindStt'),
          tts: t('settings.modelKindTts'),
          ...(personal ? {} : { embeddings: t('settings.modelKindEmbeddings') }),
          decision: t('settings.modelKindDecision'),
        }}
        decisionTransport="systemone"
        decisionTransportLabel={t('settings.modelTransport')}
        useCatalogLabel={t('settings.useCatalog')}
        providerContextLabel={t('settings.modelProvider')}
        searchPlaceholder={t('settings.searchModels')}
        searchLabel={t('settings.searchModels')}
        emptyProviderLabel={t('settings.noModels')}
        remoteEmptyLabel={t('settings.noModelMatches')}
        remoteLoadingLabel={t('settings.loadingModels')}
        retryLabel={t('settings.retry')}
        customOptionLabel={t('settings.customOption')}
        temperatureLabel={t('settings.temperature')}
        maxTokensLabel={t('settings.maxTokens')}
        labelLabel={t('settings.modelLabel')}
        reasoningEffortLabel={t('settings.modelReasoningEffort')}
        saveLabel={t('settings.save')}
        cancelLabel={t('settings.cancel')}
        addDraftLabel={t('settings.addModel')}
        providersEmptyLabel={t('settings.noProvidersFirst')}
      />
      {error ? <p className="text-danger text-xs">{error}</p> : null}
      {confirmElement}
    </div>
  )
}
