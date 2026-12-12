import {
  ArrowLeft,
  Archive,
  Copy,
  Eye,
  FilePen,
  Lock,
  Save,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmationModal } from '@/components/ui/confirmation-modal'
import { PanelModal } from '@/components/ui/panel-modal'
import { SettingsPageHeader } from '@/components/ui/settings-page-header'
import { Spinner } from '@/components/ui/spinner'
import { SwitchRow } from '@/components/ui/switch-row'
import { TemplatePromptField } from '@/components/ui/template-prompt-field'
import { ToolAccessMatrix } from '@/components/ui/tool-access-matrix'
import {
  ApiError,
  archiveAdminPersona,
  createAdminPersona,
  createPersona,
  deletePersona,
  duplicatePersona,
  getAdminPersona,
  getAdminPersonaDefault,
  getAdminPersonaDiff,
  getPersonaDefault,
  getPersonaDetail,
  listPersonaToolCatalog,
  lockAdminPersonaDefault,
  moveAdminPersonaToDraft,
  previewPersona,
  publishAdminPersona,
  restoreAdminPersonaVersion,
  setAdminPersonaDefault,
  setPersonaDefault,
  updateAdminPersona,
  updatePersona,
  type PersonaDetail,
  type PersonaDiff,
  type PersonaPreview,
  type PersonaToolCatalogEntry,
  type PersonaVersion,
} from '@/lib/api'

import {
  analyzePrompt,
  dirtySnapshot,
  errorCode,
  initialResponseLanguage,
  localeName,
  normalizeActivation,
  PERSONA_ACCENTS,
  PERSONA_ICONS,
  PERSONA_VARIABLES,
  promptIsValid,
  selectableTools,
  selectedToolKeys,
  SUPPORTED_LOCALES,
  toolGroup,
  toolRulesForSave,
  validActivation,
} from './personaTypes'

interface PersonaLocaleDraft {
  locale: string
  name: string
  description: string
  language_notes: string
}

interface PersonaSkillDraft {
  skill_key: string
  skill_version_id?: string | null
  activation: string
  variables?: Record<string, unknown>
  priority?: number
}

interface FormState {
  name: string
  description: string
  icon: string
  accent: string
  copyable: boolean
  prompt: string
  responseLanguage: string
  languageNotes: string
  locales: PersonaLocaleDraft[]
  skills: PersonaSkillDraft[]
}

type ConfirmKind = 'delete' | 'archive' | 'draft' | 'leave' | 'restore'

export interface PersonaEditorProps {
  /** Null creates a new persona in the requested scope. */
  personaId: string | null
  scope: 'user' | 'system'
  onBack: () => void
  onSaved?: (persona: PersonaDetail | null) => void
}

function initialForm(detail: PersonaDetail | null): FormState {
  const version = detail?.current_version ?? detail?.latest_version ?? null
  return {
    name: detail?.name ?? '',
    description: detail?.description ?? '',
    icon: detail?.icon ?? 'sparkles',
    accent: detail?.accent ?? 'neutral',
    copyable: detail?.copyable ?? true,
    prompt: version?.prompt_template ?? '',
    responseLanguage: initialResponseLanguage(version?.response_language),
    languageNotes: version?.language_notes ?? '',
    locales: (detail?.locales ?? []).map((row) => ({
      locale: row.locale,
      name: row.name,
      description: row.description,
      language_notes: row.language_notes,
    })),
    skills: (detail?.skills ?? []).map((row) => ({
      skill_key: row.skill_key,
      skill_version_id: row.skill_version_id ?? null,
      activation: row.activation,
      variables: row.variables,
      priority: row.priority,
    })),
  }
}

function snapshot(form: FormState): string {
  return dirtySnapshot({
    ...form,
    locales: form.locales.filter((row) => row.name.trim() !== ''),
    skills: form.skills.map((row) => ({ ...row, activation: normalizeActivation(row.activation) })),
  })
}

function toolLabel(
  key: string,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  return t(`settings.personas.tool.${key}`, { defaultValue: key })
}

/** Full-page persona editor (plan 87b §11.2; UX spec §4). */
export function PersonaEditor({ personaId, scope, onBack, onSaved }: PersonaEditorProps) {
  const { t } = useTranslation()
  const admin = scope === 'system'

  const detailQuery = useQuery({
    queryKey: ['persona-detail', scope, personaId],
    queryFn: () =>
      personaId === null
        ? Promise.resolve(null)
        : admin
          ? getAdminPersona(personaId)
          : getPersonaDetail(personaId),
    enabled: personaId !== null,
  })
  const catalogQuery = useQuery({
    queryKey: ['persona-tool-catalog'],
    queryFn: listPersonaToolCatalog,
    staleTime: 60_000,
  })
  const defaultQuery = useQuery({
    queryKey: ['persona-default', scope],
    queryFn: admin ? getAdminPersonaDefault : getPersonaDefault,
    staleTime: 30_000,
  })

  const loading =
    (personaId !== null && detailQuery.isLoading) || catalogQuery.isLoading

  if (personaId !== null && detailQuery.isError) {
    return (
      <div className="space-y-4">
        <Button variant="ghost" size="sm" onClick={onBack}>
          <ArrowLeft aria-hidden />
          {t('settings.personas.back')}
        </Button>
        <p role="alert" className="text-danger text-sm">
          {t('settings.personas.loadError')}
        </p>
        <Button variant="outline" size="sm" onClick={() => void detailQuery.refetch()}>
          {t('settings.personas.retry')}
        </Button>
      </div>
    )
  }

  if (loading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <Button variant="ghost" size="sm" onClick={onBack}>
          <ArrowLeft aria-hidden />
          {t('settings.personas.back')}
        </Button>
        <div className="flex items-center gap-2 text-sm">
          <Spinner label={t('settings.personas.loading')} />
          {t('settings.personas.loading')}
        </div>
      </div>
    )
  }

  return (
    <PersonaEditorForm
      key={`${scope}:${personaId ?? 'new'}`}
      detail={detailQuery.data ?? null}
      catalog={catalogQuery.data ?? []}
      defaultInfo={defaultQuery.data ?? null}
      scope={scope}
      onBack={onBack}
      onSaved={onSaved}
    />
  )
}

interface FormProps {
  detail: PersonaDetail | null
  catalog: PersonaToolCatalogEntry[]
  defaultInfo: { persona_id?: string | null; locked: boolean; scope: string } | null
  scope: 'user' | 'system'
  onBack: () => void
  onSaved?: (persona: PersonaDetail | null) => void
}

function PersonaEditorForm({
  detail,
  catalog,
  defaultInfo,
  scope,
  onBack,
  onSaved,
}: FormProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const admin = scope === 'system'
  const [form, setForm] = useState<FormState>(() => initialForm(detail))
  const [baseline, setBaseline] = useState(() => snapshot(initialForm(detail)))
  const [toolsSelected, setToolsSelected] = useState<string[]>(() =>
    selectedToolKeys(catalog, detail?.tools),
  )
  const [toolsDirty, setToolsDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [defaultBusy, setDefaultBusy] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [duplicateName, setDuplicateName] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<{ kind: ConfirmKind; version?: number } | null>(
    null,
  )
  const [preview, setPreview] = useState<PersonaPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [publishOpen, setPublishOpen] = useState(false)
  const [publishDiff, setPublishDiff] = useState<PersonaDiff | null>(null)
  const [changeNote, setChangeNote] = useState('')
  const [publishError, setPublishError] = useState<string | null>(null)
  const [publishing, setPublishing] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const current = form.locales
  const analysis = analyzePrompt(form.prompt)
  const trimmedName = form.name.trim()
  const nameError =
    trimmedName === ''
      ? t('settings.personas.nameRequired')
      : trimmedName.length > 40
        ? t('settings.personas.nameTooLong')
        : duplicateName
  const descriptionError =
    form.description.length > 120 ? t('settings.personas.descriptionTooLong') : null
  const notesError =
    form.languageNotes.length > 500 ? t('settings.personas.notesTooLong') : null
  const activationError = form.skills.some((skill) => !validActivation(skill.activation))
    ? t('settings.personas.activationUnsupported')
    : null
  const localeError = form.locales.some(
    (row) =>
      (row.name.trim() !== '' || row.description.trim() !== '' || row.language_notes.trim() !== '') &&
      (row.name.trim() === '' ||
        !(SUPPORTED_LOCALES as readonly string[]).includes(row.locale)),
  )
    ? t('settings.personas.localeInvalid')
    : null
  const unavailableSelected = useMemo(
    () =>
      selectableTools(catalog).filter(
        (entry) => !entry.available && toolsSelected.includes(entry.tool_key),
      ),
    [catalog, toolsSelected],
  )
  const toolsBlocked = unavailableSelected.length > 0
  const dirty = snapshot(form) !== baseline || toolsDirty
  const formValid =
    nameError === null &&
    descriptionError === null &&
    notesError === null &&
    promptIsValid(analysis) &&
    activationError === null &&
    localeError === null &&
    !toolsBlocked
  const canSave = dirty && formValid && !busy
  const isDefault = detail !== null && defaultInfo?.persona_id === detail.id
  const defaultLocked = defaultInfo?.locked === true && !admin

  const setField = useCallback(<K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((previous) => ({ ...previous, [key]: value }))
    setSaveError(null)
    setDuplicateName(null)
  }, [])

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['personas'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-detail'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-default'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-bootstrap'] })
  }, [queryClient])

  const handleSave = useCallback(async () => {
    if (!canSave) return
    setBusy(true)
    setSaveError(null)
    setDuplicateName(null)
    setNotice(null)
    const payload = {
      name: trimmedName,
      description: form.description.trim(),
      icon: form.icon,
      accent: form.accent,
      copyable: form.copyable,
      prompt_template: form.prompt,
      response_language: form.responseLanguage,
      language_notes: form.languageNotes,
      locales: form.locales
        .filter((row) => row.name.trim() !== '')
        .map((row) => ({
          locale: row.locale,
          name: row.name.trim(),
          description: row.description,
          language_notes: row.language_notes,
        })),
      skills: form.skills.map((skill) => ({
        skill_key: skill.skill_key,
        skill_version_id: skill.skill_version_id ?? null,
        activation: normalizeActivation(skill.activation),
        variables: skill.variables ?? {},
        priority: skill.priority ?? 0,
      })),
    }
    const rules = toolsDirty
      ? toolRulesForSave(catalog, detail?.tools, toolsSelected)
      : undefined
    try {
      let saved: PersonaDetail
      if (detail === null) {
        const create = {
          ...payload,
          tools: rules ?? [],
        }
        saved = admin
          ? await createAdminPersona(create)
          : await createPersona(create)
      } else {
        const patch = { ...payload, ...(rules !== undefined ? { tools: rules } : {}) }
        saved = admin
          ? await updateAdminPersona(detail.id, patch)
          : await updatePersona(detail.id, patch)
      }
      invalidate()
      setBaseline(snapshot({ ...form, name: trimmedName }))
      setToolsDirty(false)
      onSaved?.(saved)
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        errorCode(error.detail) === 'duplicate_name'
      ) {
        setDuplicateName(t('settings.personas.duplicateName'))
      } else if (
        error instanceof ApiError &&
        error.status === 422 &&
        errorCode(error.detail) === 'unknown_variable'
      ) {
        setSaveError(t('settings.personas.unknownVariableSave'))
      } else {
        setSaveError(
          error instanceof Error && error.message
            ? error.message
            : t('settings.personas.saveError'),
        )
      }
    } finally {
      setBusy(false)
    }
  }, [
    admin,
    canSave,
    catalog,
    detail,
    form,
    invalidate,
    onSaved,
    t,
    toolsDirty,
    toolsSelected,
    trimmedName,
  ])

  // Ctrl/Cmd+S saves; the ref keeps the listener stable across renders.
  const saveRef = useRef<() => void>(() => undefined)
  saveRef.current = handleSave
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        saveRef.current()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  useEffect(() => {
    if (!dirty) return
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])

  const handleBack = () => {
    if (dirty) {
      setConfirm({ kind: 'leave' })
      return
    }
    onBack()
  }

  const handlePreview = async () => {
    setPreviewing(true)
    setSaveError(null)
    try {
      if (detail !== null) {
        const result = await previewPersona(detail.id, {
          sample: {
            user: { first_name: 'Sam', display_name: 'Sam' },
            course: { name: 'Biology', type: 'course' },
            locale: 'en',
            response_language: form.responseLanguage,
          },
          prompt_template: form.prompt,
          language_notes: form.languageNotes,
          response_language: form.responseLanguage,
        })
        setPreview(result)
      } else {
        const local = analyzePrompt(form.prompt)
        setPreview({
          rendered_persona_layer: form.prompt,
          token_estimate: Math.max(0, Math.ceil(local.bytes / 4)),
          unknown_variables: local.unknown,
          error: null,
          fallback: false,
        })
      }
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.previewError'))
    } finally {
      setPreviewing(false)
    }
  }

  const makeDefault = async () => {
    if (detail === null) return
    setDefaultBusy(true)
    try {
      if (admin) {
        await setAdminPersonaDefault(detail.id, defaultInfo?.locked ?? false)
      } else {
        await setPersonaDefault(detail.id)
      }
      setNotice(t('settings.personas.defaultSet', { name: detail.name }))
      invalidate()
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setDefaultBusy(false)
    }
  }

  const toggleLock = async (locked: boolean) => {
    setDefaultBusy(true)
    try {
      await lockAdminPersonaDefault(locked)
      invalidate()
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setDefaultBusy(false)
    }
  }

  const openPublish = async () => {
    if (detail === null) return
    setSaveError(null)
    setPublishError(null)
    try {
      const version = detail.latest_version?.version ?? detail.current_version?.version ?? 1
      const diff = await getAdminPersonaDiff(detail.id, version)
      setPublishDiff(diff)
      setChangeNote('')
      setPublishOpen(true)
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.publishError'))
    }
  }

  const confirmPublish = async () => {
    if (detail === null || publishDiff === null) return
    if (changeNote.trim() === '') {
      setPublishError(t('settings.personas.changeNoteRequired'))
      return
    }
    setPublishing(true)
    setPublishError(null)
    try {
      await publishAdminPersona(detail.id, {
        change_note: changeNote.trim(),
        confirm_diff_hash: publishDiff.diff_hash,
      })
      setPublishOpen(false)
      invalidate()
      onSaved?.(null)
    } catch (error) {
      setPublishError(error instanceof Error ? error.message : t('settings.personas.publishError'))
    } finally {
      setPublishing(false)
    }
  }

  const runConfirm = async () => {
    if (confirm === null) return
    if (confirm.kind === 'leave') {
      setConfirm(null)
      onBack()
      return
    }
    if (detail === null) {
      setConfirm(null)
      return
    }
    setBusy(true)
    try {
      if (confirm.kind === 'delete') {
        await deletePersona(detail.id)
        invalidate()
        setConfirm(null)
        onBack()
      } else if (confirm.kind === 'archive') {
        await archiveAdminPersona(detail.id)
        invalidate()
        setConfirm(null)
        onSaved?.(null)
      } else if (confirm.kind === 'draft') {
        await moveAdminPersonaToDraft(detail.id)
        invalidate()
        setConfirm(null)
        onSaved?.(null)
      } else if (confirm.kind === 'restore' && confirm.version !== undefined) {
        await restoreAdminPersonaVersion(detail.id, confirm.version)
        invalidate()
        setConfirm(null)
        onSaved?.(null)
      }
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.saveError'))
      setConfirm(null)
    } finally {
      setBusy(false)
    }
  }

  const duplicate = async () => {
    if (detail === null) return
    setBusy(true)
    try {
      const copy = await duplicatePersona(detail.id)
      invalidate()
      setNotice(
        t('settings.personas.duplicated', {
          name: copy.name,
          tools:
            copy.dropped_tools !== undefined && copy.dropped_tools.length > 0
              ? copy.dropped_tools.join(', ')
              : '—',
        }),
      )
      onBack()
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
    }
  }

  const addLocale = (locale: string) => {
    if (form.locales.some((row) => row.locale === locale)) return
    setField('locales', [
      ...form.locales,
      { locale, name: '', description: '', language_notes: '' },
    ])
  }

  const updateLocale = (locale: string, patch: Partial<PersonaLocaleDraft>) => {
    setField(
      'locales',
      form.locales.map((row) => (row.locale === locale ? { ...row, ...patch } : row)),
    )
  }

  const removeLocale = (locale: string) => {
    setField(
      'locales',
      form.locales.filter((row) => row.locale !== locale),
    )
  }

  const availableLocales = SUPPORTED_LOCALES.filter(
    (locale) => !form.locales.some((row) => row.locale === locale),
  )

  const toolItems = useMemo(
    () =>
      selectableTools(catalog).map((entry) => ({
        key: entry.tool_key,
        label: toolLabel(entry.tool_key, t),
        description:
          entry.reason !== null && entry.reason !== undefined ? entry.reason : undefined,
        group: t(`settings.personas.toolGroup.${toolGroup(entry.category)}`),
        risk: 'read' as const,
        available: entry.available,
        reason: entry.available
          ? undefined
          : entry.reason ?? t('settings.personas.toolUnavailable'),
      })),
    [catalog, t],
  )

  return (
    <div className="space-y-4" data-testid="persona-editor">
      <SettingsPageHeader
        icon={admin ? Lock : Sparkles}
        title={
          detail === null ? t('settings.personas.new') : t('settings.personas.editTitle')
        }
        description={
          admin ? t('settings.personas.adminDescription') : t('settings.personas.description')
        }
        scopeLabel={
          admin ? t('settings.personas.scope.system') : t('settings.personas.scope.user')
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="ghost" size="sm" onClick={handleBack}>
              <ArrowLeft aria-hidden />
              {t('settings.personas.back')}
            </Button>
            <Button
              size="sm"
              loading={busy}
              disabled={!canSave}
              onClick={() => void handleSave()}
            >
              <Save aria-hidden />
              {busy ? t('settings.personas.saving') : t('settings.personas.save')}
            </Button>
          </div>
        }
      />

      {saveError ? (
        <p role="alert" className="text-danger text-sm">
          {saveError}
        </p>
      ) : null}
      {notice ? (
        <p role="status" className="text-success text-sm">
          {notice}
        </p>
      ) : null}

      <h2 className="sr-only">
        {detail === null ? t('settings.personas.new') : t('settings.personas.editTitle')}
      </h2>

      <form
        className="max-w-3xl space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          void handleSave()
        }}
      >
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('settings.personas.basics')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1 text-sm">
                <span className="font-medium">{t('settings.personas.name')}</span>
                <input
                  className="bg-surface border-border w-full rounded-md border px-3 py-2"
                  value={form.name}
                  maxLength={40}
                  aria-invalid={nameError !== null}
                  aria-describedby="persona-name-hint"
                  onChange={(event) => setField('name', event.target.value)}
                />
              </label>
              <label className="space-y-1 text-sm">
                <span className="font-medium">{t('settings.personas.descriptionLabel')}</span>
                <input
                  className="bg-surface border-border w-full rounded-md border px-3 py-2"
                  value={form.description}
                  maxLength={120}
                  onChange={(event) => setField('description', event.target.value)}
                />
              </label>
            </div>
            <p id="persona-name-hint" className="text-muted-foreground text-xs">
              {t('settings.personas.nameHint')}
            </p>
            {nameError ? (
              <p role="alert" className="text-danger text-xs">
                {nameError}
              </p>
            ) : null}
            {descriptionError ? (
              <p role="alert" className="text-danger text-xs">
                {descriptionError}
              </p>
            ) : null}

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1 text-sm">
                <span className="font-medium">{t('settings.personas.icon')}</span>
                <select
                  className="bg-surface border-border w-full rounded-md border px-3 py-2"
                  value={form.icon}
                  onChange={(event) => setField('icon', event.target.value)}
                >
                  {PERSONA_ICONS.map((icon) => (
                    <option key={icon} value={icon}>
                      {icon}
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1 text-sm">
                <span className="font-medium">{t('settings.personas.accent')}</span>
                <select
                  className="bg-surface border-border w-full rounded-md border px-3 py-2"
                  value={form.accent}
                  onChange={(event) => setField('accent', event.target.value)}
                >
                  {PERSONA_ACCENTS.map((accent) => (
                    <option key={accent} value={accent}>
                      {accent}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <SwitchRow
              label={t('settings.personas.copyable')}
              checked={form.copyable}
              onCheckedChange={(checked) => setField('copyable', checked)}
              currentValue={t('settings.personas.copyableHint')}
            />
          </CardContent>
        </Card>

        <TemplatePromptField
          value={form.prompt}
          onChange={(value) => setField('prompt', value)}
          variables={PERSONA_VARIABLES}
          maxLength={8192}
          softMax={4000}
          label={t('settings.personas.instructions')}
          hint={t('settings.personas.instructionsHint')}
          rows={10}
        />

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('settings.personas.responseTitle')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <label className="space-y-1 text-sm">
              <span className="font-medium">{t('settings.personas.replyLanguage')}</span>
              <select
                className="bg-surface border-border w-full rounded-md border px-3 py-2"
                value={form.responseLanguage}
                onChange={(event) => setField('responseLanguage', event.target.value)}
              >
                <option value="auto">{t('settings.personas.auto')}</option>
                {SUPPORTED_LOCALES.map((code) => (
                  <option key={code} value={code}>
                    {localeName(code)}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span className="font-medium">{t('settings.personas.languageNotes')}</span>
              <textarea
                className="bg-surface border-border w-full rounded-md border px-3 py-2"
                rows={3}
                maxLength={500}
                value={form.languageNotes}
                aria-invalid={notesError !== null}
                onChange={(event) => setField('languageNotes', event.target.value)}
              />
            </label>
            {notesError ? (
              <p role="alert" className="text-danger text-xs">
                {notesError}
              </p>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('settings.personas.toolsTitle')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.toolsHint')}
            </p>
            {toolsBlocked ? (
              <div role="alert" className="border-warning/40 bg-warning/10 rounded-md border p-3 text-xs">
                <p className="font-medium">{t('settings.personas.toolLost')}</p>
                <ul className="mt-1 space-y-1">
                  {unavailableSelected.map((entry) => (
                    <li key={entry.tool_key} className="flex items-center gap-2">
                      <span>{toolLabel(entry.tool_key, t)}</span>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          setToolsSelected((previous) =>
                            previous.filter((key) => key !== entry.tool_key),
                          )
                          setToolsDirty(true)
                        }}
                      >
                        {t('settings.personas.removeTool')}
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {toolItems.length === 0 ? (
              <p className="text-muted-foreground text-xs">
                {t('settings.personas.toolsEmpty')}
              </p>
            ) : (
              <ToolAccessMatrix
                items={toolItems}
                selected={toolsSelected}
                onChange={(next) => {
                  setToolsSelected(next)
                  setToolsDirty(true)
                }}
                onSetGroup={(group, checked) => {
                  const keys = toolItems
                    .filter((item) => item.group === group && item.available !== false)
                    .map((item) => item.key)
                  setToolsSelected((previous) =>
                    checked
                      ? [...new Set([...previous, ...keys])]
                      : previous.filter((key) => !keys.includes(key)),
                  )
                  setToolsDirty(true)
                }}
                labels={{
                  alwaysAvailable: t('settings.personas.alwaysAvailable'),
                  alwaysAvailableReason: t('settings.personas.alwaysAvailableReason'),
                  unavailable: t('settings.personas.toolUnavailable'),
                  requiresApproval: t('settings.personas.requiresApproval'),
                  riskRead: t('settings.personas.riskRead'),
                  riskExternal: t('settings.personas.riskExternal'),
                  riskNeedsApproval: t('settings.personas.riskNeedsApproval'),
                  riskAlwaysApproval: t('settings.personas.riskAlwaysApproval'),
                  riskPhi: t('settings.personas.riskPhi'),
                  empty: t('settings.personas.toolsEmpty'),
                  staleGroup: t('settings.personas.staleGroup'),
                  staleReason: t('settings.personas.staleReason'),
                  remove: t('settings.personas.removeTool'),
                  removeTool: (label) =>
                    t('settings.personas.removeToolNamed', { name: label }),
                }}
              />
            )}
          </CardContent>
        </Card>

        {form.skills.length > 0 ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">{t('settings.personas.skillsTitle')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="text-muted-foreground text-xs">
                {t('settings.personas.skillsHint')}
              </p>
              {activationError ? (
                <p role="alert" className="text-danger text-xs">
                  {activationError}
                </p>
              ) : null}
              <fieldset className="space-y-2">
                <legend className="text-xs font-semibold uppercase tracking-wide">
                  {t('settings.personas.skillsLegend')}
                </legend>
                {form.skills.map((skill) => (
                  <label
                    key={skill.skill_key}
                    className="flex flex-wrap items-center justify-between gap-2 text-sm"
                  >
                    <span>{skill.skill_key}</span>
                    <select
                      className="bg-surface border-border rounded-md border px-2 py-1.5"
                      value={validActivation(skill.activation) ? skill.activation : ''}
                      onChange={(event) =>
                        setField(
                          'skills',
                          form.skills.map((entry) =>
                            entry.skill_key === skill.skill_key
                              ? { ...entry, activation: event.target.value }
                              : entry,
                          ),
                        )
                      }
                    >
                      {!validActivation(skill.activation) ? (
                        <option value="">{t('settings.personas.activationUnsupportedOption')}</option>
                      ) : null}
                      <option value="always">{t('settings.personas.activationAlways')}</option>
                      <option value="off">{t('settings.personas.activationOff')}</option>
                    </select>
                  </label>
                ))}
              </fieldset>
            </CardContent>
          </Card>
        ) : null}

        <details className="border-border bg-surface rounded-lg border p-3">
          <summary className="cursor-pointer text-sm font-medium">
            {t('settings.personas.localesTitle')}
          </summary>
          <div className="mt-3 space-y-3">
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.localesHint')}
            </p>
            {localeError ? (
              <p role="alert" className="text-danger text-xs">
                {localeError}
              </p>
            ) : null}
            {current.length === 0 ? (
              <p className="text-muted-foreground text-xs">
                {t('settings.personas.localesEmpty')}
              </p>
            ) : (
              current.map((row) => (
                <fieldset
                  key={row.locale}
                  className="border-border rounded-md border p-3"
                >
                  <legend className="px-1 text-xs font-semibold">
                    {localeName(row.locale)}{' '}
                    <span className="text-muted-foreground">({row.locale})</span>
                  </legend>
                  <div className="space-y-2">
                    <label className="block space-y-1 text-xs">
                      <span>{t('settings.personas.localeName')}</span>
                      <input
                        className="bg-surface border-border w-full rounded-md border px-2 py-1.5"
                        value={row.name}
                        maxLength={80}
                        onChange={(event) =>
                          updateLocale(row.locale, { name: event.target.value })
                        }
                      />
                    </label>
                    <label className="block space-y-1 text-xs">
                      <span>{t('settings.personas.localeDescription')}</span>
                      <input
                        className="bg-surface border-border w-full rounded-md border px-2 py-1.5"
                        value={row.description}
                        maxLength={160}
                        onChange={(event) =>
                          updateLocale(row.locale, { description: event.target.value })
                        }
                      />
                    </label>
                    <label className="block space-y-1 text-xs">
                      <span>{t('settings.personas.localeNotes')}</span>
                      <textarea
                        className="bg-surface border-border w-full rounded-md border px-2 py-1.5"
                        rows={2}
                        maxLength={500}
                        value={row.language_notes}
                        onChange={(event) =>
                          updateLocale(row.locale, { language_notes: event.target.value })
                        }
                      />
                    </label>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => removeLocale(row.locale)}
                    >
                      {t('settings.personas.removeLocale')}
                    </Button>
                  </div>
                </fieldset>
              ))
            )}
            {availableLocales.length > 0 ? (
              <label className="flex flex-wrap items-end gap-2 text-xs">
                <span className="space-y-1">
                  <span className="block font-medium">
                    {t('settings.personas.addLocale')}
                  </span>
                  <select
                    aria-label={t('settings.personas.addLocale')}
                    className="bg-surface border-border rounded-md border px-2 py-1.5"
                    defaultValue=""
                    onChange={(event) => {
                      if (event.target.value !== '') addLocale(event.target.value)
                      event.target.value = ''
                    }}
                  >
                    <option value="">{t('settings.personas.chooseLocale')}</option>
                    {availableLocales.map((code) => (
                      <option key={code} value={code}>
                        {localeName(code)}
                      </option>
                    ))}
                  </select>
                </span>
              </label>
            ) : null}
          </div>
        </details>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('settings.personas.preview')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              loading={previewing}
              onClick={() => void handlePreview()}
            >
              <Eye aria-hidden />
              {t('settings.personas.previewButton')}
            </Button>
            {preview !== null ? (
              <div
                role="region"
                aria-label={t('settings.personas.previewTitle')}
                className="bg-subtle rounded-md p-3 text-xs"
              >
                <p className="text-muted-foreground">
                  {t('settings.personas.tokenEstimate', {
                    count: preview.token_estimate,
                  })}
                </p>
                {preview.unknown_variables !== undefined &&
                preview.unknown_variables.length > 0 ? (
                  <p role="alert" className="text-danger">
                    {t('settings.personas.unknownVariables', {
                      variables: preview.unknown_variables.join(', '),
                    })}
                  </p>
                ) : null}
                <pre className="mt-2 whitespace-pre-wrap break-words">
                  {preview.rendered_persona_layer || t('settings.personas.previewEmpty')}
                </pre>
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('settings.personas.defaultTitle')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <SwitchRow
              label={
                admin
                  ? t('settings.personas.adminDefault')
                  : t('settings.personas.makeDefault')
              }
              checked={isDefault}
              onCheckedChange={(checked) => {
                if (checked) void makeDefault()
              }}
              disabled={isDefault || defaultLocked || defaultBusy || detail === null}
              currentValue={
                isDefault
                  ? t('settings.personas.isDefaultHint')
                  : defaultLocked
                    ? t('settings.personas.defaultLocked')
                    : undefined
              }
            />
            {admin ? (
              <SwitchRow
                label={t('settings.personas.lockDefault')}
                checked={defaultInfo?.locked === true}
                onCheckedChange={(checked) => void toggleLock(checked)}
                disabled={defaultBusy}
                currentValue={t('settings.personas.lockHint')}
              />
            ) : null}
          </CardContent>
        </Card>

        {admin && detail !== null ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">{t('settings.personas.lifecycleTitle')}</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                onClick={() => void openPublish()}
                disabled={detail.status === 'archived'}
              >
                <Upload aria-hidden />
                {t('settings.personas.publish')}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setConfirm({ kind: 'draft' })}
                disabled={detail.status === 'draft'}
              >
                <FilePen aria-hidden />
                {t('settings.personas.moveToDraft')}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setConfirm({ kind: 'archive' })}
                disabled={detail.status === 'archived'}
              >
                <Archive aria-hidden />
                {t('settings.personas.archive')}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => void duplicate()}
                disabled={!detail.copyable}
              >
                <Copy aria-hidden />
                {t('settings.personas.duplicate')}
              </Button>
            </CardContent>
          </Card>
        ) : null}

        {!admin && detail !== null ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">{t('settings.personas.lifecycleTitle')}</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => void duplicate()}
                disabled={!detail.copyable}
              >
                <Copy aria-hidden />
                {t('settings.personas.duplicate')}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="destructive"
                onClick={() => setConfirm({ kind: 'delete' })}
              >
                <Trash2 aria-hidden />
                {t('settings.personas.delete')}
              </Button>
            </CardContent>
          </Card>
        ) : null}

        {admin && detail !== null && (detail.versions ?? []).length > 0 ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">{t('settings.personas.versionsTitle')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {(detail.versions ?? []).map((version: PersonaVersion) => (
                <div
                  key={version.id}
                  className="border-border flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs"
                >
                  <span>
                    {t('settings.personas.versionLabel', { version: version.version })}
                    {version.is_current ? (
                      <span className="ml-2 rounded-full bg-subtle px-2 py-0.5">
                        {t('settings.personas.currentVersion')}
                      </span>
                    ) : null}
                  </span>
                  <span className="text-muted-foreground">
                    {version.created_at.slice(0, 10)}
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => setConfirm({ kind: 'restore', version: version.version })}
                  >
                    {t('settings.personas.restoreVersion')}
                  </Button>
                </div>
              ))}
            </CardContent>
          </Card>
        ) : null}
      </form>

      <ConfirmationModal
        open={confirm !== null}
        onOpenChange={(open) => {
          if (!open) setConfirm(null)
        }}
        title={
          confirm?.kind === 'delete'
            ? t('settings.personas.deleteTitle')
            : confirm?.kind === 'archive'
              ? t('settings.personas.archiveTitle')
              : confirm?.kind === 'draft'
                ? t('settings.personas.moveToDraftTitle')
                : confirm?.kind === 'restore'
                  ? t('settings.personas.restoreTitle')
                  : t('settings.personas.leaveTitle')
        }
        description={
          confirm?.kind === 'delete'
            ? t('settings.personas.deleteHint')
            : confirm?.kind === 'archive'
              ? t('settings.personas.archiveHint')
              : confirm?.kind === 'draft'
                ? t('settings.personas.moveToDraftHint')
                : confirm?.kind === 'restore'
                  ? t('settings.personas.restoreHint')
                  : t('settings.personas.leaveHint')
        }
        confirmLabel={
          confirm?.kind === 'delete'
            ? t('settings.personas.delete')
            : confirm?.kind === 'archive'
              ? t('settings.personas.archive')
              : confirm?.kind === 'draft'
                ? t('settings.personas.moveToDraft')
                : confirm?.kind === 'restore'
                  ? t('settings.personas.restoreVersion')
                  : t('settings.personas.leaveConfirm')
        }
        cancelLabel={t('settings.personas.cancel')}
        destructive={confirm?.kind === 'delete' || confirm?.kind === 'leave'}
        busy={busy}
        onConfirm={() => void runConfirm()}
      />

      <PanelModal
        open={publishOpen}
        onOpenChange={setPublishOpen}
        title={t('settings.personas.publishTitle')}
        description={t('settings.personas.publishHint', {
          version: publishDiff?.to_version ?? 1,
        })}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setPublishOpen(false)}>
              {t('settings.personas.cancel')}
            </Button>
            <Button loading={publishing} onClick={() => void confirmPublish()}>
              <Upload aria-hidden />
              {t('settings.personas.publishConfirm')}
            </Button>
          </div>
        }
      >
        <div className="space-y-3">
          {publishDiff !== null ? (
            <div>
              <p className="text-xs font-medium">{t('settings.personas.diffTitle')}</p>
              <pre className="bg-subtle mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md p-2 text-xs">
                {publishDiff.prompt || t('settings.personas.diffEmpty')}
              </pre>
            </div>
          ) : null}
          <label className="block space-y-1 text-sm">
            <span className="font-medium">{t('settings.personas.changeNote')}</span>
            <textarea
              className="bg-surface border-border w-full rounded-md border px-3 py-2"
              rows={3}
              value={changeNote}
              maxLength={500}
              onChange={(event) => setChangeNote(event.target.value)}
            />
          </label>
          {publishError ? (
            <p role="alert" className="text-danger text-xs">
              {publishError}
            </p>
          ) : null}
        </div>
      </PanelModal>
    </div>
  )
}
