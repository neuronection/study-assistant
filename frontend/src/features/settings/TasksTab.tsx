import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AudioLines,
  ChevronDown,
  Database,
  FileText,
  Eye,
  Languages,
  ListChecks,
  MessageSquare,
  Network,
  PenLine,
  Puzzle,
  ScanText,
  ShieldCheck,
  Sparkles,
  Tag,
  Volume2,
  Wrench,
  X,
} from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { beautifyId } from '@neuronection/assistant-ui/fuzzy'
import type { LucideIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { ModelPickerProvider } from '@/components/ui/model-picker'
import { ModelPicker } from '@/components/ui/model-picker'
import {
  TaskAssignmentPicker,
  type TaskAssignmentSection,
} from '@/components/ui/task-assignment-picker'
import {
  aiKeys,
  assignTask,
  assignTaskDefault,
  getCosts,
  listModels,
  listProviders,
  listPresets,
  listTaskDefaults,
  listTasks,
  type AiScope,
  type DefaultTaskView,
  type TaskView,
} from '@/lib/api'
import { formatMonth, formatNumber } from '@/lib/format'

const CONSEQUENCE: Record<string, string> = {
  embeddings: 'semantic search is off (FTS-only)',
  concepts: 'concept extraction is unavailable',
}

const ALL_CAP_ORDER = ['text', 'vision', 'embeddings', 'stt', 'tts'] as const

function defaultLabel(entry: DefaultTaskView | undefined): string | null {
  if (!entry) return null
  const personal = entry as {
    effective_model_label?: string | null
    inherited_model_label?: string | null
  }
  return entry.model_label ?? personal.effective_model_label ?? personal.inherited_model_label ?? null
}

function inheritedTaskLabel(task: TaskView | undefined): string | null {
  if (!task) return null
  const personal = task as {
    inherited_model_label?: string | null
    effective_model_label?: string | null
  }
  return (
    personal.inherited_model_label ??
    personal.effective_model_label ??
    task.default_model_label ??
    task.model_label
  )
}

function resolvedSource(entry: DefaultTaskView | TaskView | undefined): string | null {
  if (!entry) return null
  const meta = entry as { resolved_source?: string | null; inherited_scope?: string | null }
  return meta.resolved_source ?? meta.inherited_scope ?? null
}
const DEFAULT_PREFIX = 'default:'
const DECISION_SLOTS = [
  'decision:tool-dispatch',
  'decision:boolean-gate',
  'decision:choice',
  'decision:score',
] as const
const DECISION_ICONS = {
  'decision:tool-dispatch': Wrench,
  'decision:boolean-gate': ShieldCheck,
  'decision:choice': Languages,
  'decision:score': Tag,
} as const
const CAP_ICONS = { text: FileText, vision: Eye, tools: Wrench, embeddings: Database, stt: AudioLines, tts: Volume2, decision: Sparkles }
const TASK_ICONS: Record<string, typeof ListChecks> = {
  quizgen: ListChecks,
  exgen: Puzzle,
  chat: MessageSquare,
  ocr: ScanText,
  drawing_ocr: ScanText,
  image_ocr: ScanText,
  embeddings: Database,
  concepts: Network,
  description: FileText,
  compose: PenLine,
  editor_transform: Sparkles,
  persona_localize: Sparkles,
  transcribe: AudioLines,
  material_translate: Languages,
}

interface DecisionKindRowProps {
  slot: string
  label: string
  description: string
  icon: LucideIcon
  catalog: ModelPickerProvider[]
  modelValue: string | null
  /** Short muted state word ("Inherited") for the unset picker trigger. */
  inheritLabel: string
  /** Small detail line under the description (e.g. "Defaults to {model}"). */
  meta?: React.ReactNode
  clearLabel: string
  disabled: boolean
  onAssign: (slot: string, modelId: string | null) => void
}

/**
 * One Decision kinds group kind row (plan 29 / ADR-0036 D4, uniform
 * family ruling): a single-picker task-assignment row — empty *is* the
 * inherit state (the backend resolves the Default decision model), and
 * the trigger reads the short muted state word ("Inherited"); the
 * resolution detail rides an optional meta line under the description.
 * No explicit "Inherits — …" entry in the model list, no fallback picker
 * (fallback data stays in the backend untouched; the UI stops offering
 * it). X clears back to inherit. Composed app-side from the library
 * `ModelPicker placeholder` primitive; `TaskAssignmentPicker` is
 * untouched.
 */
function DecisionKindRow({
  slot,
  label,
  description,
  icon: Icon,
  catalog,
  modelValue,
  inheritLabel,
  meta,
  clearLabel,
  disabled,
  onAssign,
}: DecisionKindRowProps) {
  return (
    <div className="flex flex-col gap-2 rounded-[var(--as-radius-lg)] border border-[var(--as-border)] bg-[var(--as-surface-raised)] p-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-[var(--as-radius)] bg-[var(--as-muted)] text-[var(--as-muted-fg)]">
          <Icon className="size-4" aria-hidden />
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[var(--as-fg)]">{label}</p>
          <p className="truncate text-xs text-[var(--as-muted-fg)]">{description}</p>
          {meta ? <p className="truncate text-xs text-[var(--as-muted-fg)]">{meta}</p> : null}
        </div>
      </div>
      <div className="flex items-center gap-1.5 self-center">
        <ModelPicker
          providers={catalog}
          value={modelValue ?? ''}
          placeholder={inheritLabel}
          onChange={(modelId) => onAssign(slot, modelId)}
          disabled={disabled}
          clearable={false}
          label={label}
          hideLabel
          className="w-52"
        />
        {modelValue ? (
          <button
            type="button"
            aria-label={`${clearLabel} — ${label}`}
            disabled={disabled}
            onClick={() => onAssign(slot, null)}
            className="cursor-pointer rounded-[var(--as-radius-sm)] p-1.5 text-[var(--as-muted-fg)] transition-colors hover:bg-[var(--as-muted)] hover:text-[var(--as-fg)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--as-focus-ring)] disabled:pointer-events-none disabled:opacity-50"
          >
            <X className="size-4" aria-hidden />
          </button>
        ) : null}
      </div>
    </div>
  )
}

export function TasksTab({ scope }: { scope: AiScope }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const personal = scope === 'user'
  const providersQ = useQuery({
    queryKey: aiKeys.providers(scope),
    queryFn: () => listProviders(scope),
  })
  const models = useQuery({
    queryKey: aiKeys.models(scope),
    queryFn: () => listModels(scope),
  })
  const systemModels = useQuery({
    queryKey: aiKeys.models('system'),
    queryFn: () => listModels('system'),
    enabled: personal,
  })
  const tasks = useQuery({
    queryKey: aiKeys.tasks(scope),
    queryFn: () => listTasks(scope),
  })
  const defaults = useQuery({
    queryKey: aiKeys.taskDefaults(scope),
    queryFn: () => listTaskDefaults(scope),
  })
  const costs = useQuery({
    queryKey: aiKeys.costs(),
    queryFn: getCosts,
    enabled: !personal,
  })
  const presetsQ = useQuery({
    queryKey: aiKeys.presets(scope),
    queryFn: () => listPresets(scope),
  })
  const [error, setError] = useState<string | null>(null)
  const CAP_ORDER = ALL_CAP_ORDER.filter((cap) => !personal || cap !== 'embeddings')

  // The family's basic decision default: the first canonical preset (in
  // presetOrder) declaring one — a display-level suggestion for the empty
  // decision default, never an assignment.
  const decisionSuggestion = (() => {
    for (const preset of Object.values(presetsQ.data ?? {})) {
      if (preset.decision_default) {
        return { model: preset.decision_default, provider: preset.name }
      }
    }
    return null
  })()

  const modelSources = personal
    ? [...(models.data ?? []), ...(systemModels.data ?? [])]
    : (models.data ?? [])
  const uniqueModels = Array.from(
    new Map(modelSources.map((model) => [String(model.id), model])).values()
  )
  const enabledModels = uniqueModels.filter((model) => model.enabled && !model.missing)
  const providerNames = new Map(
    (providersQ.data ?? []).map((provider) => [provider.id, provider.name])
  )
  const modelLabels = new Map(
    uniqueModels.map((model) => [String(model.id), model.label || model.external_id])
  )
  const catalog = Object.values(
    enabledModels.reduce<Record<string, ModelPickerProvider>>((acc, model) => {
      acc[model.provider_id] = acc[model.provider_id] ?? {
        id: String(model.provider_id),
        name:
          providerNames.get(model.provider_id) ??
          (personal
            ? `${t('settings.instanceProviderName')} #${model.provider_id}`
            : `#${model.provider_id}`),
        models: [],
      }
      acc[model.provider_id].models.push({
        id: String(model.id),
        name: model.label || model.external_id,
        capabilities: model.caps,
      })
      return acc
    }, {})
  )
  // Decision pickers offer only decision-declaring models (slot
  // separation, ADR-0032 D4).
  const decisionCatalog = catalog
    .map((provider) => ({
      ...provider,
      models: provider.models.filter((model) => model.capabilities?.includes('decision')),
    }))
    .filter((provider) => provider.models.length > 0)

  const assign = useMutation({
    mutationFn: ({ task, modelId }: { task: string; modelId: string | null }) =>
      assignTask(task, modelId, null, scope),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: aiKeys.tasks(scope) })
    },
    onError: (err: Error) => setError(err.message),
  })
  const assignDefault = useMutation({
    mutationFn: ({
      requires,
      modelId,
      fallbackModelId,
    }: {
      requires: string
      modelId: string | null
      fallbackModelId: string | null
    }) => assignTaskDefault(requires, modelId, fallbackModelId, scope),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: aiKeys.tasks(scope) })
      await queryClient.invalidateQueries({ queryKey: aiKeys.taskDefaults(scope) })
    },
    onError: (err: Error) => setError(err.message),
  })

  const costByTask = new Map(
    (costs.data?.per_task ?? []).map((entry) => [entry.task, entry])
  )
  const defaultByCap = new Map(
    (defaults.data ?? [])
      .filter((entry) => !personal || entry.requires !== 'embeddings')
      .map((entry) => [entry.requires, entry])
  )
  const taskList = (tasks.data ?? []).filter(
    (task) =>
      !personal || (task.requires !== 'embeddings' && task.task !== 'embeddings')
  )

  const value: Record<string, string | null> = {}
  // ADR-0037: capability defaults are single-slot — kind rows are
  // single-picker too (uniform ruling): empty = inherit, no UI fallback.
  for (const slot of DECISION_SLOTS) {
    const entry = defaultByCap.get(slot)
    value[slot] = entry?.model_id != null ? String(entry.model_id) : null
  }
  const decisionDefaultEntry = defaultByCap.get('decision')
  value[`${DEFAULT_PREFIX}decision`] =
    decisionDefaultEntry?.model_id != null ? String(decisionDefaultEntry.model_id) : null
  for (const task of taskList) {
    value[task.task] = task.model_id != null ? String(task.model_id) : null
  }

  const handleAssign = (taskId: string, modelId: string | null) => {
    setError(null)
    const id = modelId
    if (taskId.startsWith(DEFAULT_PREFIX) || taskId.startsWith('decision:')) {
      const requires = taskId.startsWith(DEFAULT_PREFIX)
        ? taskId.slice(DEFAULT_PREFIX.length)
        : taskId
      const entry = defaultByCap.get(requires)
      assignDefault.mutate({
        requires,
        modelId: id,
        // Fallback data stays in the backend untouched — the API round-
        // trips whatever is stored; the UI just stops offering a picker.
        fallbackModelId:
          entry?.fallback_model_id ?? null,
      })
    } else {
      assign.mutate({ task: taskId, modelId: id })
    }
  }

  // Presentation ruling (2026-10-14): the unset kind trigger reads the
  // short muted state word ("Inherited"); the detail — the model the
  // `decision` default resolves to for that kind, surfaced by the API —
  // moves to a "Defaults to {model}" meta line, honestly absent when
  // nothing resolves. Empty *is* the inherit state; there is no explicit
  // inherit entry in the model list.
  const defaultsToMeta = (slot: string): string | null => {
    const resolved = defaultByCap.get(slot)?.resolved_inherit_label ?? null
    return resolved ? t('settings.defaultsTo', { model: resolved }) : null
  }

  // D7 "Simplify": only when all four kinds resolve to one model and the
  // default is empty — a suggestion, never automatic.
  const simplifyModelId = (() => {
    if (decisionDefaultEntry?.model_id != null) return null
    let resolved: string | null = null
    for (const slot of DECISION_SLOTS) {
      const entry = defaultByCap.get(slot)
      const kindModel =
        entry?.model_id != null
          ? String(entry.model_id)
          : entry?.fallback_model_id != null
            ? String(entry.fallback_model_id)
            : null
      if (kindModel === null) return null
      if (resolved === null) {
        resolved = kindModel
      } else if (resolved !== kindModel) {
        return null
      }
    }
    return resolved
  })()

  const sharedPickerProps = {
    providers: catalog,
    value,
    onAssign: handleAssign,
    primaryLabel: t('settings.primaryPicker'),
    primaryInfo: t('settings.primaryInfo'),
    fallbackInfo: t('settings.fallbackInfo'),
    clearLabel: t('settings.clearAssignment'),
    disabled: assign.isPending || assignDefault.isPending,
  } as const

  const defaultsSection: TaskAssignmentSection = {
    id: 'defaults',
    label: t('settings.defaultModelsTitle'),
    description: t('settings.defaultModelsHint'),
    // ADR-0037: capability defaults are single-slot — one picker per row,
    // no fallback pickers (the Decision kinds rows are single-picker too:
    // uniform family ruling, empty = inherit).
    tasks: [
      ...CAP_ORDER.map((cap) => ({
        id: `${DEFAULT_PREFIX}${cap}`,
        label: t(`settings.caps.${cap}`),
        requires: cap,
        icon: CAP_ICONS[cap],
      })),
      // The decision default rides the uniform section like every other
      // capability default (ADR-0036 §4, post-landing owner ruling): same
      // row machinery, same endpoint, same `default:` id convention —
      // the picker's own `requires` filter narrows it to decision-capable
      // models.
      {
        id: `${DEFAULT_PREFIX}decision`,
        label: t('settings.decisionDefaultLabel'),
        requires: 'decision',
        icon: CAP_ICONS.decision,
      },
    ],
  }

  const overridesSection: TaskAssignmentSection = {
    id: 'overrides',
    label: t('settings.taskOverrides'),
    tasks: taskList.map((task) => ({
      id: task.task,
      label: beautifyId(task.task),
      description: t(`settings.taskDescriptions.${task.task}`, {
        defaultValue: task.description,
      }),
      requires: task.requires,
      icon: TASK_ICONS[task.task],
    })),
  }

  const decisionDefaultEmpty = decisionDefaultEntry?.model_id == null
  const overrideCount =
    taskList.filter((task) => task.model_id != null).length +
    DECISION_SLOTS.filter((slot) => defaultByCap.get(slot)?.model_id != null).length

  const personalDefaultMeta = (taskId: string): React.ReactNode => {
    if (!personal || !taskId.startsWith(DEFAULT_PREFIX)) return null
    const requires = taskId.slice(DEFAULT_PREFIX.length)
    const entry = defaultByCap.get(requires)
    if (!entry || entry.model_id != null) return null
    const label = defaultLabel(entry)
    if (label === null) {
      return (
        <p className="text-warning text-[11px]" data-testid={`personal-default-unassigned-${requires}`}>
          {t('settings.personalDefaultUnassigned')}
        </p>
      )
    }
    const source = resolvedSource(entry)
    const fromPersonal = source?.startsWith('user') === true
    return (
      <p className="text-[11px] text-[var(--as-muted-fg)]" data-testid={`personal-default-inherited-${requires}`}>
        {t(
          fromPersonal
            ? 'settings.inheritedFromYourPersonal'
            : 'settings.inheritedFromInstance',
          { label }
        )}
      </p>
    )
  }

  const queryLoading =
    tasks.isLoading ||
    defaults.isLoading ||
    models.isLoading ||
    providersQ.isLoading ||
    (personal && systemModels.isLoading)
  const queryError =
    tasks.error ?? defaults.error ?? models.error ?? providersQ.error ?? (personal ? systemModels.error : null)
  const retryQueries = () => {
    void tasks.refetch()
    void defaults.refetch()
    void models.refetch()
    void providersQ.refetch()
    if (personal) void systemModels.refetch()
  }

  return (
    <div className="space-y-2">
      <p className="text-muted-foreground text-sm">
        {personal ? t('settings.personalTasksHint') : t('settings.tasksHint')}
      </p>
      {personal ? (
        <p
          className="text-muted-foreground text-xs"
          data-testid="personal-embeddings-note"
        >
          {t('settings.personalEmbeddingsNote')}
        </p>
      ) : null}
      {queryLoading ? (
        <p role="status" className="text-muted-foreground text-sm">
          {t('settings.loadingTasks')}
        </p>
      ) : null}
      {queryError ? (
        <div
          role="alert"
          className="border-danger/40 bg-danger/10 flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs"
        >
          <span className="text-danger">{t('settings.tasksLoadError')}</span>
          <Button variant="outline" size="sm" onClick={retryQueries}>
            {t('settings.retry')}
          </Button>
        </div>
      ) : null}
      {!personal && costs.data && costs.data.total_micros > 0 ? (
        <p className="text-muted-foreground text-xs">
          <a className="underline underline-offset-2" href="/settings?tab=data">
            {t('settings.costSummary', {
              total: formatNumber(costs.data.total_micros / 1_000_000, 2),
              month: formatMonth(costs.data.month),
            })}
          </a>
        </p>
      ) : null}
      {error ? <p className="text-danger text-xs">{error}</p> : null}
      <TaskAssignmentPicker
        sections={[defaultsSection]}
        {...sharedPickerProps}
        renderMeta={(task) => {
          const personalMeta = personalDefaultMeta(task.id)
          // Per-row context for the decision default row only: the
          // empty-default hint + the canonical preset suggestion, and the
          // D7 "Simplify" chip — a suggestion, never automatic.
          if (task.id !== `${DEFAULT_PREFIX}decision`) {
            return personalMeta
          }
          return (
            <div className="space-y-1">
              {personalMeta}
              {decisionDefaultEmpty ? (
                <p className="text-xs text-[var(--as-muted-fg)]">
                  {t('settings.decisionDefaultsEmptyHint')}
                  {decisionSuggestion
                    ? ' ' +
                      t('settings.suggestedDecisionDefault', {
                        model: decisionSuggestion.model,
                        provider: decisionSuggestion.provider,
                      })
                    : ''}
                </p>
              ) : null}
              {simplifyModelId !== null ? (
                <button
                  type="button"
                  className="justify-self-start rounded-full bg-subtle px-2.5 py-1 text-[11px] text-[var(--as-fg)] transition-colors hover:bg-[var(--as-muted)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--as-focus-ring)] disabled:opacity-50"
                  disabled={assignDefault.isPending}
                  onClick={() => {
                    setError(null)
                    assignDefault.mutate({
                      requires: 'decision',
                      modelId: simplifyModelId,
                      fallbackModelId: null,
                    })
                  }}
                >
                  {t('settings.decisionSimplifyUseAsDefault', {
                    model: modelLabels.get(simplifyModelId) ?? simplifyModelId,
                  })}
                </button>
              ) : null}
            </div>
          )
        }}
      />
      {/* ADR-0070: per-task overrides (decision kinds + specialist tasks) are
          advanced, collapsed by default in every scope. */}
      <details
        className="group rounded-[var(--as-radius-lg)] border border-[var(--as-border)] bg-[var(--as-surface-raised)]"
        data-testid="task-overrides-advanced"
      >
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2">
          <span className="text-sm font-semibold text-[var(--as-fg)]">
            {t('settings.advancedTitle')}
          </span>
          <span className="flex items-center gap-2 text-xs text-[var(--as-muted-fg)]">
            {t('settings.advancedCount', { count: overrideCount })}
            <ChevronDown className="size-4 transition-transform group-open:rotate-180" aria-hidden />
          </span>
        </summary>
        <div className="space-y-3 border-t border-[var(--as-border)] p-3">
          <p className="text-xs text-[var(--as-muted-fg)]">{t('settings.advancedHint')}</p>
      <div className="flex flex-col gap-2">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-[var(--as-muted-fg)]">
            {t('settings.decisionKindsTitle')}
          </p>
          <p className="mt-0.5 text-xs text-[var(--as-muted-fg)]">
            {t('settings.decisionGroupPrivacy')}
          </p>
        </div>
        {DECISION_SLOTS.map((slot) => (
          <DecisionKindRow
            key={slot}
            slot={slot}
            label={t(`settings.decisionSlots.${slot.slice('decision:'.length)}`)}
            description={t(
              `settings.decisionSlots.${slot.slice('decision:'.length)}Description`
            )}
            icon={DECISION_ICONS[slot]}
            catalog={decisionCatalog}
            modelValue={value[slot] ?? null}
            inheritLabel={t('settings.inherited')}
            meta={value[slot] == null ? defaultsToMeta(slot) : undefined}
            clearLabel={t('settings.clearAssignment')}
            disabled={assign.isPending || assignDefault.isPending}
            onAssign={handleAssign}
          />
        ))}
      </div>
      <TaskAssignmentPicker
        sections={[overridesSection]}
        {...sharedPickerProps}
        renderMeta={(task) => {
          const info = taskList.find((entry) => entry.task === task.id)
          if (!info) {
            return null
          }
          const cost = costByTask.get(info.task)
          if (personal) {
            const inherited = inheritedTaskLabel(info)
            const source = resolvedSource(info)
            const fromPersonal = source?.startsWith('user') === true
            return (
              <div className="space-y-0.5">
                <p>
                  <span className="text-muted-foreground rounded-full bg-subtle px-2 py-0.5 text-[11px]">
                    {info.requires}
                  </span>
                </p>
                {info.model_id === null ? (
                  inherited && inherited !== info.model_label ? (
                    <p className="text-muted-foreground text-[11px]">
                      {t(
                        fromPersonal
                          ? 'settings.inheritedFromYourPersonal'
                          : 'settings.inheritedFromInstance',
                        { label: inherited }
                      )}
                    </p>
                  ) : (
                    <p
                      className="text-warning text-[11px]"
                      data-testid={`personal-task-unassigned-${info.task}`}
                    >
                      {t('settings.personalTaskUnassigned')}
                    </p>
                  )
                ) : null}
              </div>
            )
          }
          const effectivelyUnassigned =
            info.model_id === null && info.default_model_label === null
          return (
            <div className="space-y-0.5">
              <p>
                <span className="text-muted-foreground rounded-full bg-subtle px-2 py-0.5 text-[11px]">
                  {info.requires}
                </span>
              </p>
              {info.inherits_default && info.default_model_label ? (
                <p className="text-muted-foreground text-[11px]">
                  {t('settings.inheritedFromDefault', { label: info.default_model_label })}
                </p>
              ) : null}
              {effectivelyUnassigned && CONSEQUENCE[info.task] ? (
                <p className="text-warning text-[11px]">
                  {t('settings.unassignedNudge', { consequence: CONSEQUENCE[info.task] })}
                </p>
              ) : null}
              {cost && cost.calls > 0 ? (
                <p className="text-[11px] text-muted-foreground">
                  {t('settings.taskSpend', {
                    cost: formatNumber(cost.cost_micros / 1_000_000, 3),
                    calls: cost.calls,
                  })}
                </p>
              ) : null}
            </div>
          )
        }}
      />
        </div>
      </details>
    </div>
  )
}
