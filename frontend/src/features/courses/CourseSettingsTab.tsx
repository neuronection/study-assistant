import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { languageDisplayName } from '@neuronection/assistant-ui/languages'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { ErrorBanner } from '@/components/ErrorBanner'
import { TabActionBar } from '@/components/layout/TabActionBar'
import {
  aiKeys,
  assignCourseTask,
  assignCourseTaskDefault,
  getProfilePreferences,
  listCourseTaskDefaults,
  listCourseTasks,
  listModels,
  updateCourse,
  type Course,
} from '@/lib/api'
import { Combobox } from '@/components/ui/combobox'
import { SegmentedControl } from '@/components/motion/SegmentedControl'
import { contentLanguageOptions } from '@/lib/content-language'

const SUB_TABS = ['general', 'tasks'] as const

const CAP_ORDER = ['text', 'vision', 'stt', 'tts'] as const
const REDACTED_OVERRIDE = '__redacted_override__'

type SubTab = (typeof SUB_TABS)[number]

export function CourseSettingsTab({
  courseId,
  course,
}: {
  courseId: string
  course: Course
}) {
  const { t } = useTranslation()
  const [subTab, setSubTab] = useState<SubTab>('general')

  return (
    <div className="space-y-4" data-testid="course-settings-tab">
      <SegmentedControl
        className="mb-2"
        items={SUB_TABS.map((entry) => ({
          value: entry,
          label: t(`courseSettings.sub_${entry}`),
          ariaCurrent: true,
        }))}
        value={subTab}
        onChange={(next) => setSubTab(next as SubTab)}
      />
      {subTab === 'general' ? (
        <GeneralSection courseId={courseId} course={course} />
      ) : (
        <TasksSection courseId={courseId} />
      )}
    </div>
  )
}

function GeneralSection({
  courseId,
  course,
}: {
  courseId: string
  course: Course
}) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const preferences = useQuery({
    queryKey: ['profile-preferences'],
    queryFn: getProfilePreferences,
  })
  const [title, setTitle] = useState(course.title)
  const [description, setDescription] = useState(course.description ?? '')
  const [language, setLanguage] = useState(course.language ?? 'inherit')
  const uiLocale = i18n.resolvedLanguage ?? 'en'
  const profileValue = preferences.data?.ai_language ?? 'auto'
  const profileLabel =
    profileValue === 'auto'
      ? t('settings.languageAuto')
      : languageDisplayName(profileValue, uiLocale)
  const languageDirty = language !== (course.language ?? 'inherit')

  const dirty =
    title.trim() !== course.title ||
    description !== (course.description ?? '') ||
    languageDirty

  const save = useMutation({
    mutationFn: () =>
      updateCourse(courseId, {
        title: title.trim(),
        description,
        ...(languageDirty
          ? { language: language === 'inherit' ? null : language }
          : {}),
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['courses'] })
      await queryClient.invalidateQueries({ queryKey: ['tree'] })
      await queryClient.invalidateQueries({ queryKey: ['node-workspace'] })
    },
  })

  return (
    <div className="space-y-4">
      <TabActionBar
        actions={[
          {
            label: t('courseSettings.save'),
            onAction: () => save.mutate(),
            pending: save.isPending,
            disabled: !dirty || title.trim().length === 0,
            primary: true,
          },
        ]}
      />
      {save.isSuccess && !save.isPending ? (
        <p className="text-success text-xs">{t('courseSettings.saved')}</p>
      ) : null}
      <ErrorBanner message={save.isError ? (save.error as Error).message : null} />
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('courseSettings.generalTitle')}</CardTitle>
          <p className="text-muted-foreground text-xs">{t('courseSettings.generalHint')}</p>
        </CardHeader>
        <CardContent className="space-y-3">
          <label className="block space-y-1">
            <span className="text-sm font-medium">{t('courseSettings.titleLabel')}</span>
            <input
              className="bg-surface border-border w-full rounded-md border px-2 py-1.5 text-sm"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              aria-label={t('courseSettings.titleLabel')}
            />
          </label>
          <label className="block space-y-1">
            <span className="text-sm font-medium">{t('courseSettings.descriptionLabel')}</span>
            <textarea
              className="bg-surface border-border min-h-24 w-full rounded-md border px-2 py-1.5 text-sm"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              aria-label={t('courseSettings.descriptionLabel')}
            />
          </label>
          <div className="block space-y-1">
            <Combobox
              label={t('courseSettings.languageLabel')}
              options={[
                {
                  value: 'inherit',
                  label: t('courseSettings.languageInherit', { language: profileLabel }),
                  group: t('settings.languageAutoGroup'),
                },
                {
                  value: 'auto',
                  label: t('courseSettings.languageAuto'),
                  group: t('settings.languageAutoGroup'),
                },
                ...contentLanguageOptions(uiLocale, t('settings.languageAllGroup')),
              ]}
              value={language}
              onChange={setLanguage}
              placeholder={t('courseSettings.languageLabel')}
              searchPlaceholder={t('settings.languageSearch')}
              searchLabel={t('settings.languageSearch')}
              emptyLabel={t('settings.languageEmpty')}
            />
            <span className="text-muted-foreground text-[11px]">
              {t('courseSettings.languageHint')}
            </span>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

function TasksSection({ courseId }: { courseId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const tasks = useQuery({
    queryKey: ['course-tasks', courseId],
    queryFn: () => listCourseTasks(courseId),
  })
  const defaults = useQuery({
    queryKey: ['course-task-defaults', courseId],
    queryFn: () => listCourseTaskDefaults(courseId),
  })
  const ownershipRows = [
    ...(tasks.data ?? []).map((row) => row.is_owner),
    ...(defaults.data ?? []).map((row) => row.is_owner),
  ]
  const isOwner =
    ownershipRows.length > 0 && ownershipRows.every((owned) => owned === true)
  const systemModels = useQuery({
    queryKey: aiKeys.models('system'),
    queryFn: () => listModels('system'),
  })
  const personalModels = useQuery({
    queryKey: aiKeys.models('user'),
    queryFn: () => listModels('user'),
    enabled: isOwner,
  })
  const mergedModels = Array.from(
    new Map(
      [
        ...(systemModels.data ?? []),
        ...(isOwner ? (personalModels.data ?? []) : []),
      ].map((model) => [String(model.id), model])
    ).values()
  )
  const enabledModels = mergedModels.filter(
    (model) => model.enabled && !model.missing
  )
  const assign = useMutation({
    mutationFn: ({
      task,
      field,
      otherValue,
      modelId,
    }: {
      task: string
      field: 'model' | 'fallback'
      otherValue: string | null
      modelId: string | null
    }) =>
      field === 'model'
        ? assignCourseTask(courseId, task, modelId, otherValue)
        : assignCourseTask(courseId, task, otherValue, modelId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['course-tasks', courseId] })
    },
  })
  const assignDefault = useMutation({
    mutationFn: ({
      requires,
      modelId,
    }: {
      requires: string
      modelId: string | null
    }) => assignCourseTaskDefault(courseId, requires, modelId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['course-task-defaults', courseId] })
      await queryClient.invalidateQueries({ queryKey: ['course-tasks', courseId] })
    },
  })

  const assignable = (requires: string) =>
    enabledModels.filter((model) => model.caps.includes(requires))
  const defaultByCap = new Map(
    (defaults.data ?? []).map((entry) => [entry.requires, entry])
  )
  const visibleTasks = (tasks.data ?? []).filter(
    (task) => task.requires !== 'embeddings' && task.task !== 'embeddings'
  )
  const inheritedLabel = (label: string, scope: string | null) =>
    scope === 'user'
      ? t('courseSettings.inheritedPersonal', { label })
      : t('courseSettings.inheritedInstance', { label })
  const queryLoading =
    tasks.isLoading ||
    defaults.isLoading ||
    systemModels.isLoading ||
    (isOwner && personalModels.isLoading)
  const queryError =
    tasks.error ??
    defaults.error ??
    systemModels.error ??
    (isOwner ? personalModels.error : null)

  return (
    <div className="space-y-2">
      <p className="text-muted-foreground text-sm">{t('courseSettings.tasksHint')}</p>
      <p
        className="text-muted-foreground text-xs"
        data-testid="course-embeddings-note"
      >
        {t('settings.personalEmbeddingsNote')}
      </p>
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
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void tasks.refetch()
              void defaults.refetch()
              void systemModels.refetch()
              if (isOwner) void personalModels.refetch()
            }}
          >
            {t('settings.retry')}
          </Button>
        </div>
      ) : null}
      <ErrorBanner message={assign.isError ? (assign.error as Error).message : null} />
      <ErrorBanner
        message={assignDefault.isError ? (assignDefault.error as Error).message : null}
      />
      <div className="border-border space-y-2 rounded-md border p-3">
        <div>
          <p className="text-sm font-medium">
            {t('settings.defaultModelsTitle')}
          </p>
          <p className="text-muted-foreground text-xs">
            {t('courseSettings.courseDefaultsHint')}
          </p>
        </div>
        {CAP_ORDER.map((requires) => {
          const capLabel = t(`settings.caps.${requires}`)
          const entry = defaultByCap.get(requires)
          const options = assignable(requires)
          const redactedOverride =
            !isOwner &&
            entry?.has_override === true &&
            entry.model_id === null &&
            entry.model_label === null &&
            entry.model_scope === null
          return (
            <div key={requires} className="flex flex-wrap items-center gap-3">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">
                  {capLabel}
                </p>
                {entry?.global_model_label != null && (
                  <p className="text-muted-foreground text-xs">
                    {inheritedLabel(entry.global_model_label, entry.global_model_scope)}
                  </p>
                )}
                {redactedOverride ? (
                  <p className="text-muted-foreground text-xs">
                    {t('courseSettings.redactedModelHint')}
                  </p>
                ) : null}
              </div>
              <select
                className="bg-surface border-border max-w-52 rounded-md border px-2 py-1.5 text-xs"
                value={redactedOverride ? REDACTED_OVERRIDE : entry?.model_id ?? ''}
                onChange={(event) => {
                  const value = event.target.value
                  if (value === REDACTED_OVERRIDE) return
                  assignDefault.mutate({
                    requires,
                    modelId: value === '' ? null : value,
                  })
                }}
                aria-label={capLabel}
              >
                <option value="">{t('settings.unassigned')}</option>
                {redactedOverride ? (
                  <option value={REDACTED_OVERRIDE} disabled>
                    {t('courseSettings.redactedModel')}
                  </option>
                ) : null}
                {options.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.label}
                  </option>
                ))}
              </select>
            </div>
          )
        })}
      </div>
      {visibleTasks.map((task) => {
        const primaryRedacted =
          !isOwner &&
          task.has_override &&
          task.model_id === null &&
          task.model_label === null &&
          task.model_scope === null
        const fallbackRedacted =
          !isOwner &&
          task.has_override &&
          task.fallback_model_id === null &&
          task.fallback_model_label === null &&
          task.fallback_scope === null
        const redactedOverride = primaryRedacted || fallbackRedacted
        return (
        <div
          key={task.task}
          className="border-border rounded-md border px-3 py-2"
        >
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium">
                {task.task}
                <span className="text-muted-foreground ml-2 rounded-full bg-subtle px-2 py-0.5 text-[11px]">
                  {t(`settings.caps.${task.requires}`)}
                </span>
                {assign.isPending ? (
                  <Loader2 className="ml-2 inline size-3 animate-spin" aria-hidden />
                ) : null}
              </p>
              <p className="text-muted-foreground truncate text-xs">{task.description}</p>
              {task.model_id === null && task.global_model_label !== null ? (
                <p className="text-muted-foreground text-[11px]">
                  {inheritedLabel(task.global_model_label, task.global_model_scope)}
                </p>
              ) : null}
              {redactedOverride ? (
                <p className="text-muted-foreground text-[11px]">
                  {t('courseSettings.redactedModelHint')}
                </p>
              ) : null}
            </div>
            <select
              className="bg-surface border-border max-w-52 rounded-md border px-2 py-1.5 text-xs"
              value={primaryRedacted ? REDACTED_OVERRIDE : task.model_id ?? ''}
              onChange={(event) => {
                const value = event.target.value
                if (value === REDACTED_OVERRIDE) return
                assign.mutate({
                  task: task.task,
                  field: 'model',
                  otherValue: task.fallback_model_id,
                  modelId: value === '' ? null : value,
                })
              }}
              aria-label={t('courseSettings.modelAria', { task: task.task })}
            >
              <option value="">
                {task.global_model_label !== null
                  ? t('settings.inheritDefault')
                  : t('settings.unassigned')}
              </option>
              {primaryRedacted ? (
                <option value={REDACTED_OVERRIDE} disabled>
                  {t('courseSettings.redactedModel')}
                </option>
              ) : null}
              {assignable(task.requires).map((model) => (
                <option key={model.id} value={model.id}>
                  {model.label}
                </option>
              ))}
            </select>
            <select
              className="bg-surface border-border max-w-52 rounded-md border px-2 py-1.5 text-xs"
              value={fallbackRedacted ? REDACTED_OVERRIDE : task.fallback_model_id ?? ''}
              onChange={(event) => {
                const value = event.target.value
                if (value === REDACTED_OVERRIDE) return
                assign.mutate({
                  task: task.task,
                  field: 'fallback',
                  otherValue: task.model_id,
                  modelId: value === '' ? null : value,
                })
              }}
              aria-label={t('courseSettings.fallbackAria', { task: task.task })}
            >
              <option value="">
                {task.global_fallback_model_label !== null
                  ? t('settings.inheritDefault')
                  : t('settings.unassigned')}
              </option>
              {fallbackRedacted ? (
                <option value={REDACTED_OVERRIDE} disabled>
                  {t('courseSettings.redactedModel')}
                </option>
              ) : null}
              {assignable(task.requires).map((model) => (
                <option key={model.id} value={model.id}>
                  {model.label}
                </option>
              ))}
            </select>
          </div>
        </div>
        )
      })}
    </div>
  )
}
