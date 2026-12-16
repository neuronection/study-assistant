import {
  ArrowLeft,
  Archive,
  ChevronRight,
  Copy,
  Eye,
  FilePen,
  Lock,
  RotateCcw,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { localeOptions } from '@neuronection/assistant-ui/languages'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmationModal } from '@/components/ui/confirmation-modal'
import {
  Modal,
  ModalBody,
  ModalContent,
  ModalFooter,
  ModalHeader,
  ModalDescription,
  ModalTitle,
} from '@/components/ui/modal'
import {
  PersonaAccentPicker,
  PersonaAvatarPicker,
  PersonaIconPicker,
  PersonaResponseLanguageField,
  PersonaTagEditor,
  PERSONA_DESCRIPTION_MAX,
  PERSONA_LOCALE_DESCRIPTION_MAX,
  PERSONA_LOCALE_LANGUAGE_NOTES_MAX,
  PERSONA_LOCALE_NAME_MAX,
  PERSONA_LANGUAGE_NOTES_MAX,
  PERSONA_MAX_TAGS,
  PERSONA_NAME_MAX,
  PERSONA_PROMPT_HARD_MAX,
  PERSONA_PROMPT_SOFT_MAX,
  type PersonaMediaValue,
  type PersonaTag,
  type PersonaUploadContext,
} from '@/components/ui/persona-fields'
import {
  PersonaLocalesEditor,
  type PersonaLocaleRow,
} from '@/components/ui/persona-locales'
import {
  PersonaPublishDialog,
  PersonaVersionHistory,
  type PersonaVersion as SharedPersonaVersion,
} from '@/components/ui/persona-version-history'
import { SettingsPageHeader } from '@/components/ui/settings-page-header'
import { Spinner } from '@/components/ui/spinner'
import { SwitchRow } from '@/components/ui/switch-row'
import { TemplatePromptField } from '@/components/ui/template-prompt-field'
import { TextDiffView } from '@/components/ui/text-diff-view'
import { ToolAccessMatrix } from '@/components/ui/tool-access-matrix'
import {
  ApiError,
  archiveAdminPersona,
  createAdminPersona,
  createPersona,
  deletePersona,
  discardAdminPersonaDraft,
  duplicateAdminPersona,
  duplicatePersona,
  getAdminPersona,
  getAdminPersonaDefault,
  getAdminPersonaDiff,
  getPersonaBootstrap,
  getPersonaDefault,
  getPersonaDetail,
  listPersonaToolCatalog,
  localizeAdminPersona,
  localizePersona,
  lockAdminPersonaDefault,
  moveAdminPersonaToDraft,
  previewAdminPersona,
  previewPersona,
  publishAdminPersona,
  restoreAdminPersonaVersion,
  reviewAdminPersonaLocale,
  reviewPersonaLocale,
  setAdminPersonaDefault,
  setPersonaDefault,
  updateAdminPersona,
  updatePersona,
  uploadPersonaMedia,
  PERSONA_MEDIA_UPLOAD_MAX_BYTES,
  type PersonaDetail,
  type PersonaDiff,
  type PersonaPreview,
  type PersonaToolCatalogEntry,
  type PersonaVersion as PersonaVersionOut,
} from '@/lib/api'
import { getCurrentUser } from '@/lib/auth-session'
import {
  asPersonaAccent,
  personaAvatarPayload,
  personaAvatarValue,
  personaIcon,
  personaTagsFromApi,
  personaTagsToApi,
  PERSONA_ICON_KEYS,
} from '@/lib/personaCatalog'

import {
  analyzePrompt,
  dirtySnapshot,
  errorCode,
  initialResponseLanguage,
  isSupportedLocale,
  isValidLocaleCode,
  localeName,
  normalizeActivation,
  PERSONA_VARIABLES,
  promptIsValid,
  selectableTools,
  selectedToolKeys,
  SUPPORTED_LOCALES,
  toolGroup,
  toolRuleMode,
  toolRulesForSave,
} from './personaTypes'
import {
  buildPersonaContractPreview,
  buildPersonaPatchPayload,
  buildPersonaPublishPayload,
  buildPersonaSavePayload,
} from './personaPayload'
import {
  personaMediaUploadErrorKey,
  personaMediaUploadFallbackEligible,
  personaUploadImageError,
} from './personaMediaUpload'

interface PersonaLocaleDraft {
  locale: string
  name: string
  description: string
  language_notes: string
  source?: 'authored' | 'machine'
  reviewed_at?: string | null
  reviewed_by?: string | null
  stale?: boolean | null
  status?: string
  revision?: number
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
  avatar: PersonaMediaValue
  tags: PersonaTag[]
  copyable: boolean
  prompt: string
  responseLanguage: string
  defaultLocale: string
  languageNotes: string
  locales: PersonaLocaleDraft[]
  skills: PersonaSkillDraft[]
}

type ConfirmKind = 'delete' | 'archive' | 'draft' | 'discard' | 'leave' | 'restore' | 'reset'
type SummarySection = 'languages' | 'tools' | 'tool-rules' | 'skills' | 'generation'
type SummaryKey = SummarySection | 'preview-json'

const SUMMARY_IDS: Record<SummaryKey, string> = {
  languages: 'persona-section-languages',
  tools: 'persona-section-tools',
  'tool-rules': 'persona-section-tool-rules',
  skills: 'persona-section-skills',
  generation: 'persona-section-generation',
  'preview-json': 'persona-section-preview-json',
}

function sectionKeyFromHash(hash: string): SummaryKey | null {
  const value = hash.replace(/^#/, '')
  if (!value) return null
  return (
    (Object.keys(SUMMARY_IDS) as SummaryKey[]).find(
      (key) => SUMMARY_IDS[key] === value || key === value,
    ) ?? null
  )
}

function currentHashSection(): SummaryKey | null {
  try {
    return typeof window === 'undefined'
      ? null
      : sectionKeyFromHash(window.location.hash)
  } catch {
    return null
  }
}

interface ConfirmState {
  kind: ConfirmKind
  version?: number
  versionId?: string
}

export type PersonaSavedReason =
  | 'save'
  | 'publish'
  | 'archive'
  | 'draft'
  | 'restore'
  | 'duplicate'
  | 'discard'

export interface PersonaEditorProps {
  /** Null creates a new persona in the requested scope. */
  personaId: string | null
  scope: 'user' | 'system'
  onBack: () => void
  onSaved?: (persona: PersonaDetail | null, reason?: PersonaSavedReason) => void
  /** Force a read-only view (system rows from the personal list also become read-only automatically). */
  readOnly?: boolean
}

function initialForm(detail: PersonaDetail | null): FormState {
  const version = detail?.current_version ?? detail?.latest_version ?? null
  const identity = detail?.draft ?? detail
  return {
    name: identity?.name ?? '',
    description: identity?.description ?? '',
    icon: identity?.icon ?? 'sparkles',
    accent: asPersonaAccent(identity?.accent),
    avatar: personaAvatarValue(identity?.avatar),
    tags: personaTagsFromApi(identity?.tags),
    copyable: identity?.copyable ?? true,
    prompt: version?.prompt_template ?? '',
    responseLanguage: initialResponseLanguage(version?.response_language),
    defaultLocale: version?.default_locale ?? 'en',
    languageNotes: version?.language_notes ?? '',
    locales: (detail?.locales ?? []).map((row) => ({
      locale: row.locale,
      name: row.name,
      description: row.description,
      language_notes: row.language_notes,
      source: row.source === 'machine' ? 'machine' : 'authored',
      reviewed_at: row.reviewed_at ?? null,
      reviewed_by: row.reviewed_by ?? null,
      stale: row.stale ?? null,
      status: row.status,
      revision: row.revision,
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

function savedLocales(form: FormState): PersonaLocaleDraft[] {
  return form.locales.filter((row) => row.name.trim() !== '')
}

function snapshot(form: FormState): string {
  return dirtySnapshot({
    name: form.name.trim(),
    description: form.description.trim(),
    icon: form.icon,
    accent: form.accent,
    avatar: personaAvatarPayload(form.avatar),
    tags: personaTagsToApi(form.tags),
    copyable: form.copyable,
    prompt: form.prompt,
    responseLanguage: form.responseLanguage,
    defaultLocale: form.defaultLocale,
    languageNotes: form.languageNotes,
    locales: savedLocales(form).map((row) => ({
      locale: row.locale,
      name: row.name.trim(),
      description: row.description,
      language_notes: row.language_notes,
      source: row.source ?? 'authored',
    })),
    skills: form.skills.map((row) => ({
      ...row,
      activation: normalizeActivation(row.activation),
    })),
  })
}

function toolLabel(
  key: string,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  return t(`settings.personas.tool.${key}`, { defaultValue: key })
}

function formatOverflow(items: string[], max: number): string {
  if (items.length === 0) return ''
  const head = items.slice(0, max).join(', ')
  return items.length > max ? `${head} +${items.length - max}` : head
}

function DisclosureRow({
  id,
  title,
  summary,
  open,
  onToggle,
  children,
}: {
  id: string
  title: string
  summary: string
  open: boolean
  onToggle: () => void
  children: ReactNode
}) {
  const contentId = `${id}-content`
  return (
    <section
      id={id}
      className="border-border bg-surface scroll-mt-4 rounded-lg border"
      data-testid={`persona-summary-${id}`}
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={onToggle}
        className="hover:bg-secondary/50 focus-visible:outline-ring flex min-h-11 w-full items-center gap-3 rounded-lg px-3 py-2.5 text-start text-sm focus-visible:outline-2 focus-visible:outline-offset-2 motion-reduce:transition-none"
      >
        <span className="text-foreground font-medium">{title}</span>
        <span className="text-muted-foreground ms-auto flex min-w-0 items-center gap-1 text-xs">
          <bdi className="truncate">{summary}</bdi>
        </span>
        <ChevronRight
          aria-hidden
          className={`size-4 shrink-0 motion-safe:transition-transform ${
            open ? 'rotate-90' : ''
          }`}
        />
      </button>
      {open ? (
        <div id={contentId} className="border-border space-y-3 border-t px-3 py-3">
          {children}
        </div>
      ) : null}
    </section>
  )
}

function parseUnifiedDiff(prompt: string): { original: string; suggested: string } {
  const original: string[] = []
  const suggested: string[] = []
  for (const line of prompt.split(/\r?\n/)) {
    if (
      line.startsWith('--- ') ||
      line.startsWith('+++ ') ||
      line.startsWith('@@')
    ) {
      continue
    }
    if (line.startsWith('+')) {
      suggested.push(line.slice(1))
    } else if (line.startsWith('-')) {
      original.push(line.slice(1))
    } else {
      const text = line.startsWith(' ') ? line.slice(1) : line
      original.push(text)
      suggested.push(text)
    }
  }
  return { original: original.join('\n'), suggested: suggested.join('\n') }
}

function diffSummaryKeys(diff: PersonaDiff | null): string[] {
  if (diff === null) return []
  const keys: string[] = []
  const changed = (value: unknown) => {
    if (value === null || value === undefined) return false
    if (typeof value === 'object' && 'before' in value && 'after' in value) {
      return JSON.stringify((value as { before: unknown }).before) !==
        JSON.stringify((value as { after: unknown }).after)
    }
    return false
  }
  if (changed(diff.identity)) keys.push('identity')
  if (changed(diff.media)) keys.push('media')
  if (changed(diff.locales)) keys.push('locales')
  if (changed(diff.default_locale)) keys.push('defaultLocale')
  return keys
}

/** Full-page persona editor (plan 87b §11.2; plan 246 §2/§3; UX spec §4). */
export function PersonaEditor({
  personaId,
  scope,
  onBack,
  onSaved,
  readOnly,
}: PersonaEditorProps) {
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
  const bootstrapQuery = useQuery({
    queryKey: ['persona-bootstrap'],
    queryFn: () => getPersonaBootstrap(),
    staleTime: 60_000,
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
      localizeAvailability={{
        available: bootstrapQuery.data?.localize_available === true,
        reason: bootstrapQuery.data
          ? (bootstrapQuery.data.localize_disabled_reason ?? null)
          : 'disabled',
      }}
      scope={scope}
      readOnly={readOnly}
      onBack={onBack}
      onSaved={onSaved}
    />
  )
}

interface LocalizeAvailability {
  available: boolean
  reason: 'disabled' | 'unassigned' | null
}

interface FormProps {
  detail: PersonaDetail | null
  catalog: PersonaToolCatalogEntry[]
  defaultInfo: { persona_id?: string | null; locked: boolean; scope: string } | null
  localizeAvailability: LocalizeAvailability
  scope: 'user' | 'system'
  readOnly?: boolean
  onBack: () => void
  onSaved?: (persona: PersonaDetail | null, reason?: PersonaSavedReason) => void
}

function PersonaEditorForm({
  detail,
  catalog,
  defaultInfo,
  localizeAvailability,
  scope,
  readOnly: readOnlyProp,
  onBack,
  onSaved,
}: FormProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const admin = scope === 'system'
  const [localDetail, setLocalDetail] = useState<PersonaDetail | null>(detail)
  const activeDetail = localDetail ?? detail
  const [form, setForm] = useState<FormState>(() => initialForm(detail))
  const [baseline, setBaseline] = useState(() => snapshot(initialForm(detail)))
  const [toolsSelected, setToolsSelected] = useState<string[]>(() =>
    selectedToolKeys(catalog, detail?.tools),
  )
  const [initialToolsSelected, setInitialToolsSelected] = useState<string[]>(() =>
    selectedToolKeys(catalog, detail?.tools),
  )
  const [busy, setBusy] = useState(false)
  const [defaultBusy, setDefaultBusy] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [duplicateName, setDuplicateName] = useState<string | null>(null)
  const [savedState, setSavedState] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmState | null>(null)
  const [preview, setPreview] = useState<PersonaPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [publishOpen, setPublishOpen] = useState(false)
  const [publishDiff, setPublishDiff] = useState<PersonaDiff | null>(null)
  const [changeNote, setChangeNote] = useState('')
  const [publishError, setPublishError] = useState<string | null>(null)
  const [publishing, setPublishing] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [activeLocaleState, setActiveLocaleState] = useState<string>(
    () => form.locales[0]?.locale ?? form.defaultLocale,
  )
  const [reviewBusy, setReviewBusy] = useState(false)
  const [reviewError, setReviewError] = useState<string | null>(null)
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null)
  const [versionDiff, setVersionDiff] = useState<PersonaDiff | null>(null)
  const [versionDiffError, setVersionDiffError] = useState<string | null>(null)
  const [versionsLoading, setVersionsLoading] = useState(false)
  const [restoringVersionId, setRestoringVersionId] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [mediaNotice, setMediaNotice] = useState<string | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [generateDialogOpen, setGenerateDialogOpen] = useState(false)
  const [generateTargets, setGenerateTargets] = useState<string[]>([])
  const [generateOverwriteAck, setGenerateOverwriteAck] = useState(false)
  const [generatingLocale, setGeneratingLocale] = useState<string | null>(null)
  const [generationErrors, setGenerationErrors] = useState<Record<string, string>>({})
  const [generationStatus, setGenerationStatus] = useState('')
  const [publishReviewAck, setPublishReviewAck] = useState(false)
  const [openSections, setOpenSections] = useState<Record<SummaryKey, boolean>>(() => {
    const initial: Record<SummaryKey, boolean> = {
      languages: true,
      tools: true,
      'tool-rules': false,
      skills: false,
      generation: false,
      'preview-json': false,
    }
    const target = currentHashSection()
    if (target) initial[target] = true
    return initial
  })
  const lastHashKeyRef = useRef<SummaryKey | null>(currentHashSection())
  const scrollSeqRef = useRef(0)
  const [scrollTarget, setScrollTarget] = useState<{
    key: SummaryKey
    seq: number
  } | null>(() => {
    const target = currentHashSection()
    return target ? { key: target, seq: 0 } : null
  })

  useEffect(() => {
    const applyHash = () => {
      const target = sectionKeyFromHash(window.location.hash)
      if (target !== null) {
        lastHashKeyRef.current = target
        setOpenSections((previous) =>
          previous[target] ? previous : { ...previous, [target]: true },
        )
        scrollSeqRef.current += 1
        setScrollTarget({ key: target, seq: scrollSeqRef.current })
        return
      }
      const previous = lastHashKeyRef.current
      if (previous !== null) {
        lastHashKeyRef.current = null
        setOpenSections((state) => ({ ...state, [previous]: false }))
      }
    }
    window.addEventListener('hashchange', applyHash)
    window.addEventListener('popstate', applyHash)
    return () => {
      window.removeEventListener('hashchange', applyHash)
      window.removeEventListener('popstate', applyHash)
    }
  }, [])

  useEffect(() => {
    if (scrollTarget === null) return
    const element = document.getElementById(SUMMARY_IDS[scrollTarget.key])
    if (!element) return
    if (typeof element.scrollIntoView === 'function') {
      element.scrollIntoView({ block: 'start' })
    }
    setScrollTarget(null)
  }, [scrollTarget, openSections])

  useEffect(() => {
    if (copyState === 'idle') return
    const timer = window.setTimeout(() => setCopyState('idle'), 2500)
    return () => window.clearTimeout(timer)
  }, [copyState])

  const toggleSection = (key: SummaryKey) => {
    const nextOpen = !openSections[key]
    setOpenSections((previous) => ({ ...previous, [key]: nextOpen }))
    try {
      if (typeof window !== 'undefined' && window.history?.pushState) {
        const currentHash = window.location.hash
        const currentKey = sectionKeyFromHash(currentHash)
        const hashMatches = currentKey === key || currentHash === `#${key}`
        const base = `${window.location.pathname}${window.location.search}`
        const nextHash = nextOpen
          ? `#${SUMMARY_IDS[key]}`
          : hashMatches
            ? ''
            : currentHash
        const nextUrl = `${base}${nextHash}`
        const currentUrl = `${base}${currentHash}`
        if (nextUrl !== currentUrl) {
          window.history.pushState(null, '', nextUrl)
          lastHashKeyRef.current = nextOpen ? key : hashMatches ? null : lastHashKeyRef.current
        } else if (nextOpen) {
          lastHashKeyRef.current = key
        } else if (hashMatches) {
          lastHashKeyRef.current = null
        }
      }
    } catch {
      void 0
    }
  }

  const readOnly =
    readOnlyProp === true ||
    (scope === 'user' && activeDetail !== null && activeDetail.scope === 'system')

  const trimmedName = form.name.trim()
  const nameError =
    trimmedName === ''
      ? t('settings.personas.nameRequired')
      : trimmedName.length > PERSONA_NAME_MAX
        ? t('settings.personas.nameTooLong')
        : duplicateName
  const descriptionError =
    form.description.length > PERSONA_DESCRIPTION_MAX
      ? t('settings.personas.descriptionTooLong')
      : null
  const notesError =
    form.languageNotes.length > PERSONA_LANGUAGE_NOTES_MAX
      ? t('settings.personas.notesTooLong')
      : null
  const defaultLocaleError =
    isValidLocaleCode(form.defaultLocale)
      ? null
      : t('settings.personas.localeInvalid')
  const localeError = form.locales.some((row) => {
    const touched =
      row.name.trim() !== '' ||
      row.description.trim() !== '' ||
      row.language_notes.trim() !== ''
    if (!touched) return false
    return (
      row.name.trim() === '' ||
      row.name.length > PERSONA_LOCALE_NAME_MAX ||
      row.description.length > PERSONA_LOCALE_DESCRIPTION_MAX ||
      row.language_notes.length > PERSONA_LOCALE_LANGUAGE_NOTES_MAX ||
      !isValidLocaleCode(row.locale)
    )
  })
    ? t('settings.personas.localeInvalid')
    : null
  const tagsError =
    form.tags.length > PERSONA_MAX_TAGS
      ? t('settings.personas.tagsTooMany', { max: PERSONA_MAX_TAGS })
      : null
  const analysis = analyzePrompt(form.prompt)
  const unavailableSelected = useMemo(
    () =>
      selectableTools(catalog).filter(
        (entry) => !entry.available && toolsSelected.includes(entry.tool_key),
      ),
    [catalog, toolsSelected],
  )
  const toolsBlocked = unavailableSelected.length > 0
  const toolsChanged =
    JSON.stringify([...toolsSelected].sort()) !==
    JSON.stringify([...initialToolsSelected].sort())
  const dirty = snapshot(form) !== baseline || toolsChanged
  const formValid =
    nameError === null &&
    descriptionError === null &&
    notesError === null &&
    defaultLocaleError === null &&
    localeError === null &&
    tagsError === null &&
    promptIsValid(analysis) &&
    !toolsBlocked
  const canSave = !readOnly && dirty && formValid && !busy && !conflict
  const isDefault = activeDetail !== null && defaultInfo?.persona_id === activeDetail.id
  const defaultLocked = defaultInfo?.locked === true && !admin
  const draftPending =
    admin && activeDetail !== null && activeDetail.status === 'published' && activeDetail.draft != null

  const activeLocale = form.locales.some((row) => row.locale === activeLocaleState)
    ? activeLocaleState
    : (form.locales[0]?.locale ?? form.defaultLocale)
  const activeLocaleDraft = form.locales.find((row) => row.locale === activeLocale) ?? null
  const publishReviewLocales = useMemo(
    () =>
      (activeDetail?.locales ?? [])
        .filter(
          (row) =>
            row.source === 'machine' &&
            (!row.reviewed_at || row.stale === true),
        )
        .map((row) => row.locale),
    [activeDetail?.locales],
  )

  useEffect(() => {
    if (!formValid && dirty) setSavedState(false)
  }, [dirty, formValid])

  const setField = useCallback(<K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((previous) => ({ ...previous, [key]: value }))
    setSaveError(null)
    setDuplicateName(null)
    setSavedState(false)
    setConflict(false)
  }, [])

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['personas'] })
    void queryClient.invalidateQueries({ queryKey: ['admin-personas'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-detail'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-default'] })
    void queryClient.invalidateQueries({ queryKey: ['persona-bootstrap'] })
  }, [queryClient])

  const syncFromSaved = useCallback(
    (saved: PersonaDetail) => {
      const nextForm = initialForm(saved)
      setLocalDetail(saved)
      setForm(nextForm)
      setBaseline(snapshot(nextForm))
      const nextTools = selectedToolKeys(catalog, saved.tools)
      setToolsSelected(nextTools)
      setInitialToolsSelected(nextTools)
      setSavedState(true)
      setConflict(false)
      setActiveLocaleState((current) =>
        nextForm.locales.some((row) => row.locale === current)
          ? current
          : (nextForm.locales[0]?.locale ?? nextForm.defaultLocale),
      )
    },
    [catalog],
  )

  const handleSave = useCallback(async () => {
    if (!canSave) return
    setBusy(true)
    setSaveError(null)
    setDuplicateName(null)
    setNotice(null)
    setSavedState(false)
    const payload = buildPersonaSavePayload(form)
    const rules = toolsChanged
      ? toolRulesForSave(
          catalog,
          activeDetail?.tools,
          toolsSelected,
          initialToolsSelected,
        )
      : undefined
    try {
      let saved: PersonaDetail
      if (activeDetail === null) {
        const create = {
          ...payload,
          tools: rules ?? [],
        }
        saved = admin
          ? await createAdminPersona(create)
          : await createPersona(create)
      } else {
        const expectedRevision = admin
          ? (activeDetail.draft?.revision ?? 0)
          : (activeDetail.current_version?.version ??
            activeDetail.latest_version?.version ??
            1)
        const patch = buildPersonaPatchPayload(form, {
          rules,
          expectedRevision,
        })
        saved = admin
          ? await updateAdminPersona(activeDetail.id, patch)
          : await updatePersona(activeDetail.id, patch)
      }
      syncFromSaved(saved)
      invalidate()
      onSaved?.(saved, 'save')
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        errorCode(error.detail) === 'duplicate_name'
      ) {
        setDuplicateName(t('settings.personas.duplicateName'))
      } else if (
        error instanceof ApiError &&
        error.status === 409 &&
        errorCode(error.detail) === 'diff_changed'
      ) {
        setConflict(true)
        setSaveError(t('settings.personas.staleError'))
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
    activeDetail,
    admin,
    canSave,
    catalog,
    form,
    invalidate,
    onSaved,
    syncFromSaved,
    t,
    toolsChanged,
    toolsSelected,
    initialToolsSelected,
  ])

  const uploadHandler = useCallback(
    async (file: File, context: PersonaUploadContext) => {
      setMediaNotice(null)
      try {
        if (file.size > PERSONA_MEDIA_UPLOAD_MAX_BYTES) {
          throw new ApiError('persona media exceeds the 5 MiB limit', 413, {
            code: 'payload_too_large',
            message: 'persona media exceeds the 5 MiB limit',
          })
        }
        return await uploadPersonaMedia(file, context.kind, {
          onProgress: context.onProgress,
        })
      } catch (error) {
        setMediaNotice(
          t(`settings.personas.mediaUploadError.${personaMediaUploadErrorKey(error)}`),
        )
        if (personaMediaUploadFallbackEligible(error)) {
          throw error
        }
        throw personaUploadImageError(error)
      }
    },
    [t],
  )

  const resetForm = useCallback(() => {
    const next = initialForm(activeDetail)
    setForm(next)
    setBaseline(snapshot(next))
    const nextTools = selectedToolKeys(catalog, activeDetail?.tools)
    setToolsSelected(nextTools)
    setInitialToolsSelected(nextTools)
    setSaveError(null)
    setDuplicateName(null)
    setSavedState(false)
    setConflict(false)
    setCompareOpen(false)
    setNotice(null)
    setMediaNotice(null)
  }, [activeDetail, catalog])

  const reloadConflict = useCallback(async () => {
    if (activeDetail === null) return
    setBusy(true)
    setSaveError(null)
    try {
      const fresh = admin
        ? await getAdminPersona(activeDetail.id)
        : await getPersonaDetail(activeDetail.id)
      syncFromSaved(fresh)
      invalidate()
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.saveError'))
    } finally {
      setBusy(false)
    }
  }, [activeDetail, admin, invalidate, syncFromSaved, t])

  // Ctrl/Cmd+S saves; the ref keeps the listener stable across renders.
  const saveRef = useRef<() => void>(() => undefined)
  saveRef.current = () => void handleSave()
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
    if (dirty && !readOnly) {
      setConfirm({ kind: 'leave' })
      return
    }
    onBack()
  }

  const handlePreview = async () => {
    setPreviewing(true)
    setSaveError(null)
    try {
      if (activeDetail !== null) {
        const previewPayload = {
          sample: {
            user: { first_name: 'Sam', display_name: 'Sam' },
            course: { name: 'Biology', type: 'course' },
            locale: 'en',
            response_language: form.responseLanguage,
          },
          prompt_template: form.prompt,
          language_notes: form.languageNotes,
          response_language: form.responseLanguage,
        }
        const result = admin
          ? await previewAdminPersona(activeDetail.id, previewPayload)
          : await previewPersona(activeDetail.id, previewPayload)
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
    if (activeDetail === null) return
    setDefaultBusy(true)
    try {
      if (admin) {
        await setAdminPersonaDefault(activeDetail.id, defaultInfo?.locked ?? false)
      } else {
        await setPersonaDefault(activeDetail.id)
      }
      setNotice(t('settings.personas.defaultSet', { name: activeDetail.name }))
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
    if (activeDetail === null) return
    setSaveError(null)
    setPublishError(null)
    setPublishReviewAck(false)
    try {
      const version =
        activeDetail.current_version?.version ??
        activeDetail.latest_version?.version ??
        1
      const diff = await getAdminPersonaDiff(activeDetail.id, version)
      setPublishDiff(diff)
      setChangeNote('')
      setPublishOpen(true)
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.publishError'))
    }
  }

  const confirmPublish = async () => {
    if (activeDetail === null || publishDiff === null) return
    if (changeNote.trim() === '') {
      setPublishError(t('settings.personas.changeNoteRequired'))
      return
    }
    if (publishReviewLocales.length > 0 && !publishReviewAck) {
      setPublishError(t('settings.personas.publishReviewRequired'))
      return
    }
    setPublishing(true)
    setPublishError(null)
    try {
      await publishAdminPersona(
        activeDetail.id,
        buildPersonaPublishPayload(
          changeNote,
          publishDiff.diff_hash,
          activeDetail.draft?.revision,
        ),
      )
      setPublishOpen(false)
      invalidate()
      setNotice(t('settings.personas.published'))
      onSaved?.(null, 'publish')
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        errorCode(error.detail) === 'diff_changed'
      ) {
        setPublishError(t('settings.personas.publishStale'))
        invalidate()
      } else {
        setPublishError(
          error instanceof Error ? error.message : t('settings.personas.publishError'),
        )
      }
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
    if (confirm.kind === 'reset') {
      setConfirm(null)
      resetForm()
      return
    }
    if (activeDetail === null) {
      setConfirm(null)
      return
    }
    if (confirm.kind === 'restore') setRestoringVersionId(confirm.versionId ?? null)
    setBusy(true)
    try {
      if (confirm.kind === 'delete') {
        await deletePersona(activeDetail.id)
        invalidate()
        setConfirm(null)
        onBack()
      } else if (confirm.kind === 'archive') {
        await archiveAdminPersona(activeDetail.id)
        invalidate()
        setConfirm(null)
        onSaved?.(null, 'archive')
      } else if (confirm.kind === 'draft') {
        await moveAdminPersonaToDraft(activeDetail.id)
        invalidate()
        setConfirm(null)
        onSaved?.(null, 'draft')
      } else if (confirm.kind === 'discard') {
        const saved = await discardAdminPersonaDraft(activeDetail.id)
        syncFromSaved(saved)
        invalidate()
        setConfirm(null)
        setNotice(t('settings.personas.draftDiscarded'))
        onSaved?.(saved, 'discard')
      } else if (confirm.kind === 'restore' && confirm.version !== undefined) {
        await restoreAdminPersonaVersion(activeDetail.id, confirm.version)
        invalidate()
        setConfirm(null)
        onSaved?.(null, 'restore')
      }
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('settings.personas.saveError'))
      setConfirm(null)
    } finally {
      setBusy(false)
      setRestoringVersionId(null)
    }
  }

  const duplicate = async () => {
    if (activeDetail === null) return
    setBusy(true)
    try {
      const copy = admin
        ? await duplicateAdminPersona(activeDetail.id)
        : await duplicatePersona(activeDetail.id)
      invalidate()
      const dropped = copy.dropped_tools ?? []
      setNotice(
        t('settings.personas.duplicated', {
          name: copy.name,
          tools: dropped.length > 0 ? dropped.join(', ') : '—',
        }),
      )
      onSaved?.(copy, 'duplicate')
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
      {
        locale,
        name: '',
        description: '',
        language_notes: '',
        source: 'authored',
        revision: 1,
      },
    ])
    setActiveLocaleState(locale)
  }

  const updateLocale = (locale: string, patch: Partial<PersonaLocaleRow>) => {
    setField(
      'locales',
      form.locales.map((row) =>
        row.locale === locale
          ? {
              ...row,
              ...(patch.name !== undefined ? { name: patch.name } : {}),
              ...(patch.description !== undefined
                ? { description: patch.description }
                : {}),
              ...(patch.languageNotes !== undefined
                ? { language_notes: patch.languageNotes }
                : {}),
            }
          : row,
      ),
    )
  }

  const removeLocale = (locale: string) => {
    setField(
      'locales',
      form.locales.filter((row) => row.locale !== locale),
    )
  }

  const generateCandidates = useMemo(() => {
    const codes: string[] = [...SUPPORTED_LOCALES]
    for (const row of form.locales) {
      if (isValidLocaleCode(row.locale)) codes.push(row.locale.trim())
    }
    if (isValidLocaleCode(activeLocale)) codes.push(activeLocale.trim())
    const source = form.defaultLocale.trim()
    return [...new Set(codes)].filter(
      (code) => code !== source && isValidLocaleCode(code),
    )
  }, [activeLocale, form.defaultLocale, form.locales])

  const generateOverwriteTargets = generateTargets.filter((code) => {
    const row = form.locales.find((entry) => entry.locale === code)
    return (
      row !== undefined &&
      (row.name.trim() !== '' ||
        row.description.trim() !== '' ||
        row.language_notes.trim() !== '')
    )
  })

  const localizeErrorText = useCallback(
    (error: unknown) => {
      const code = error instanceof ApiError ? errorCode(error.detail) : null
      switch (code) {
        case 'localize_disabled':
          return t('settings.personas.generateError.disabled')
        case 'localize_unassigned':
          return t('settings.personas.generateError.unassigned')
        case 'localize_rate_limited':
          return t('settings.personas.generateError.rateLimited')
        case 'localize_budget_exceeded':
          return t('settings.personas.generateError.budget')
        case 'localize_in_progress':
          return t('settings.personas.generateError.inProgress')
        case 'localize_provider_error':
          return t('settings.personas.generateError.provider')
        case 'localize_invalid_output':
          return t('settings.personas.generateError.invalidOutput')
        case 'localize_invalid_request':
          return t('settings.personas.generateError.invalidRequest')
        default:
          return t('settings.personas.generateError.generic')
      }
    },
    [t],
  )

  const applyLocalizations = useCallback(
    (
      items: {
        locale: string
        name: string
        description: string
        language_notes: string
      }[],
    ) => {
      setForm((previous) => {
        const nextLocales = previous.locales.map((row) => ({ ...row }))
        for (const item of items) {
          if (item.locale === previous.defaultLocale.trim()) continue
          const index = nextLocales.findIndex((row) => row.locale === item.locale)
          const existing = index >= 0 ? nextLocales[index] : undefined
          const nextRow: PersonaLocaleDraft = {
            locale: item.locale,
            name: item.name,
            description: item.description,
            language_notes: item.language_notes,
            source: 'machine',
            reviewed_at: null,
            reviewed_by: null,
            stale: false,
            revision: existing?.revision ?? 1,
            status: existing?.status ?? 'draft',
          }
          if (index >= 0) nextLocales[index] = nextRow
          else nextLocales.push(nextRow)
        }
        return { ...previous, locales: nextLocales }
      })
      setSaveError(null)
      setDuplicateName(null)
      setSavedState(false)
      setConflict(false)
    },
    [],
  )

  const openGenerateDialog = useCallback(
    (preselected?: string[]) => {
      if (readOnly || !localizeAvailability.available || generatingLocale !== null) return
      const source = form.defaultLocale.trim()
      const seeds = (
        preselected !== undefined && preselected.length > 0
          ? preselected
          : [activeLocale]
      ).filter((code) => code !== source && isValidLocaleCode(code))
      const candidates = new Set(generateCandidates)
      const initial = [...new Set(seeds.filter((code) => candidates.has(code)))].slice(0, 5)
      setGenerateTargets(initial)
      setGenerateOverwriteAck(false)
      setGenerateDialogOpen(true)
    },
    [
      activeLocale,
      form.defaultLocale,
      generateCandidates,
      generatingLocale,
      localizeAvailability.available,
      readOnly,
    ],
  )

  const runGenerate = useCallback(
    async (targets: string[]) => {
      if (readOnly || !localizeAvailability.available || generatingLocale !== null) return
      const sourceLocale = form.defaultLocale.trim()
      const validTargets = [...new Set(targets)]
        .filter((code) => code !== sourceLocale && isValidLocaleCode(code))
        .slice(0, 5)
      if (validTargets.length === 0) return
      setGenerateDialogOpen(false)
      setGenerationErrors((previous) => {
        const next = { ...previous }
        for (const locale of validTargets) delete next[locale]
        return next
      })
      const requestBase = {
        source_locale: sourceLocale,
        source: {
          name: form.name.trim(),
          description: form.description,
          language_notes: form.languageNotes,
        },
        ...(activeDetail !== null ? { persona_id: activeDetail.id } : {}),
      }
      for (const locale of validTargets) {
        setGeneratingLocale(locale)
        setGenerationStatus(
          t('settings.personas.generatingLocale', { locale: localeName(locale) }),
        )
        try {
          const response = admin
            ? await localizeAdminPersona({
                ...requestBase,
                target_locales: [locale],
              })
            : await localizePersona({
                ...requestBase,
                target_locales: [locale],
              })
          applyLocalizations(response.localizations)
          setGenerationErrors((previous) => {
            const next = { ...previous }
            delete next[locale]
            return next
          })
          setGenerationStatus(
            t('settings.personas.generatedLocale', { locale: localeName(locale) }),
          )
        } catch (error) {
          const message = localizeErrorText(error)
          setGenerationErrors((previous) => ({ ...previous, [locale]: message }))
          setGenerationStatus('')
        }
      }
      setGeneratingLocale(null)
    },
    [
      activeDetail,
      admin,
      applyLocalizations,
      form.defaultLocale,
      form.description,
      form.languageNotes,
      form.name,
      generatingLocale,
      localizeAvailability.available,
      localizeErrorText,
      readOnly,
      t,
    ],
  )

  const handleReviewLocale = async () => {
    if (activeDetail === null || activeLocaleDraft === null) return
    setReviewBusy(true)
    setReviewError(null)
    try {
      const updated = admin
        ? await reviewAdminPersonaLocale(activeDetail.id, activeLocaleDraft.locale)
        : await reviewPersonaLocale(activeDetail.id, activeLocaleDraft.locale)
      setForm((previous) => ({
        ...previous,
        locales: previous.locales.map((row) =>
          row.locale === updated.locale
            ? {
                ...row,
                source: updated.source === 'machine' ? 'machine' : 'authored',
                reviewed_at: updated.reviewed_at ?? null,
                reviewed_by: updated.reviewed_by ?? null,
                stale: updated.stale ?? false,
                status: updated.status,
              }
            : row,
        ),
      }))
      setNotice(
        t('settings.personas.localeReviewed', {
          locale: localeName(updated.locale),
        }),
      )
      invalidate()
    } catch (error) {
      setReviewError(
        error instanceof Error ? error.message : t('settings.personas.reviewError'),
      )
    } finally {
      setReviewBusy(false)
    }
  }

  const handleCompareVersion = async (version: SharedPersonaVersion) => {
    if (activeDetail === null) return
    setSelectedVersionId(version.id)
    setVersionDiffError(null)
    setVersionsLoading(true)
    try {
      const diff = await getAdminPersonaDiff(activeDetail.id, Number(version.version))
      setVersionDiff(diff)
    } catch (error) {
      setVersionDiff(null)
      setVersionDiffError(
        error instanceof Error ? error.message : t('settings.personas.versionDiffError'),
      )
    } finally {
      setVersionsLoading(false)
    }
  }

  const availableLocales = SUPPORTED_LOCALES.filter(
    (locale) => !form.locales.some((row) => row.locale === locale),
  )
  const sourceLocaleCodes = useMemo(() => {
    const codes: string[] = [...SUPPORTED_LOCALES]
    if (isValidLocaleCode(form.defaultLocale) && !isSupportedLocale(form.defaultLocale)) {
      codes.push(form.defaultLocale.trim())
    }
    return codes
  }, [form.defaultLocale])
  const sourceLocaleOptions = useMemo(() => {
    const options = localeOptions(sourceLocaleCodes)
    if (
      isValidLocaleCode(form.defaultLocale) &&
      !isSupportedLocale(form.defaultLocale) &&
      !options.some((option) => option.value === form.defaultLocale.trim())
    ) {
      const code = form.defaultLocale.trim()
      options.push({
        value: code,
        label: code,
        description: code,
        ariaLabel: code,
      })
    }
    return options
  }, [form.defaultLocale, sourceLocaleCodes])
  const responseLanguageCodes = useMemo(() => {
    const codes: string[] = [...SUPPORTED_LOCALES]
    if (
      isValidLocaleCode(form.responseLanguage) &&
      form.responseLanguage !== 'auto' &&
      !isSupportedLocale(form.responseLanguage)
    ) {
      codes.push(form.responseLanguage.trim())
    }
    return codes
  }, [form.responseLanguage])
  const localeRows = useMemo<PersonaLocaleRow[]>(
    () =>
      form.locales.map((row) => ({
        locale: row.locale,
        name: row.name,
        description: row.description,
        languageNotes: row.language_notes,
        source:
          row.locale === form.defaultLocale
            ? 'source'
            : row.source === 'machine'
              ? 'machine'
              : 'authored',
        status:
          row.stale === true ||
          (row.source === 'machine' && !row.reviewed_at)
            ? 'needs-review'
            : row.status,
        localized: Boolean(
          row.name.trim() !== '' ||
            row.description.trim() !== '' ||
            row.language_notes.trim() !== '',
        ),
        removable: true,
      })),
    [form.defaultLocale, form.locales],
  )

  const iconOptions = useMemo(
    () =>
      PERSONA_ICON_KEYS.map((key) => ({
        key,
        icon: personaIcon(key),
        label: t(`settings.personas.iconName.${key}`),
      })),
    [t],
  )

  const accentLabels = useMemo(
    () => ({
      label: t('settings.personas.accent'),
      accents: {
        primary: t('settings.personas.accentName.primary'),
        ai: t('settings.personas.accentName.ai'),
        success: t('settings.personas.accentName.success'),
        warning: t('settings.personas.accentName.warning'),
        neutral: t('settings.personas.accentName.neutral'),
      },
    }),
    [t],
  )

  const toolItems = useMemo(
    () =>
      selectableTools(catalog).map((entry) => {
        const mode = toolRuleMode(activeDetail?.tools, entry.tool_key)
        const descriptionParts = [
          entry.reason !== null && entry.reason !== undefined ? entry.reason : null,
          t(`settings.personas.toolMode.${mode}`),
        ].filter((part): part is string => part !== null && part !== '')
        return {
          key: entry.tool_key,
          label: toolLabel(entry.tool_key, t),
          description: descriptionParts.length > 0 ? descriptionParts.join(' · ') : undefined,
          group: t(`settings.personas.toolGroup.${toolGroup(entry.category)}`),
          risk: 'read' as const,
          available: entry.available,
          reason: entry.available
            ? undefined
            : entry.reason ?? t('settings.personas.toolUnavailable'),
        }
      }),
    [activeDetail?.tools, catalog, t],
  )

  const sharedVersions = useMemo<SharedPersonaVersion[]>(
    () =>
      (activeDetail?.versions ?? []).map((version: PersonaVersionOut) => ({
        id: version.id,
        version: version.version,
        createdAt: version.created_at.slice(0, 10),
        published: Boolean(version.published_at),
        current: version.is_current,
        contentHash: version.content_hash,
      })),
    [activeDetail?.versions],
  )

  const publishParsed = useMemo(
    () => parseUnifiedDiff(publishDiff?.prompt ?? ''),
    [publishDiff?.prompt],
  )
  const versionParsed = useMemo(
    () => parseUnifiedDiff(versionDiff?.prompt ?? ''),
    [versionDiff?.prompt],
  )

  const diffSummary = (diff: PersonaDiff | null) => {
    const keys = diffSummaryKeys(diff)
    if (keys.length === 0) return null
    return (
      <ul className="text-muted-foreground mt-2 space-y-0.5 text-xs">
        {keys.map((key) => (
          <li key={key}>
            {t(`settings.personas.diffSection.${key}`)}
          </li>
        ))}
      </ul>
    )
  }

  const confirmPersonaName = activeDetail?.name ?? ''
  const typedEchoForConfirm =
    confirm !== null &&
    confirmPersonaName !== '' &&
    (confirm.kind === 'delete' || confirm.kind === 'archive')
      ? {
          label: t('settings.personas.typeEchoHint', { name: confirmPersonaName }),
          inputLabel: t('settings.personas.typeEchoLabel', { name: confirmPersonaName }),
          placeholder: confirmPersonaName,
          hint: t('settings.personas.typeEchoHint', { name: confirmPersonaName }),
          mismatchLabel: t('settings.personas.typeEchoMismatch'),
          expected: confirmPersonaName,
        }
      : undefined

  const confirmTitle =
    confirm?.kind === 'delete'
      ? t('settings.personas.deleteTitle')
      : confirm?.kind === 'archive'
        ? t('settings.personas.archiveTitle')
        : confirm?.kind === 'draft'
          ? t('settings.personas.moveToDraftTitle')
          : confirm?.kind === 'discard'
            ? t('settings.personas.discardDraftTitle')
            : confirm?.kind === 'restore'
              ? t('settings.personas.restoreTitle')
              : confirm?.kind === 'reset'
                ? t('settings.personas.resetTitle')
                : t('settings.personas.leaveTitle')
  const confirmDescription =
    confirm?.kind === 'delete'
      ? t('settings.personas.deleteHint')
      : confirm?.kind === 'archive'
        ? t('settings.personas.archiveHint')
        : confirm?.kind === 'draft'
          ? t('settings.personas.moveToDraftHint')
          : confirm?.kind === 'discard'
            ? t('settings.personas.discardDraftHint')
            : confirm?.kind === 'restore'
              ? t('settings.personas.restoreHint')
              : confirm?.kind === 'reset'
                ? t('settings.personas.resetHint')
                : t('settings.personas.leaveHint')
  const confirmLabel =
    confirm?.kind === 'delete'
      ? t('settings.personas.delete')
      : confirm?.kind === 'archive'
        ? t('settings.personas.archive')
        : confirm?.kind === 'draft'
          ? t('settings.personas.moveToDraft')
          : confirm?.kind === 'discard'
            ? t('settings.personas.discardDraft')
            : confirm?.kind === 'restore'
              ? t('settings.personas.restoreVersion')
              : confirm?.kind === 'reset'
                ? t('settings.personas.reset')
                : t('settings.personas.leaveConfirm')

  const activeLocaleReviewed = activeLocaleDraft?.reviewed_at
  const canReviewLocale =
    activeDetail !== null &&
    activeLocaleDraft !== null &&
    !readOnly &&
    (activeLocaleDraft.source === 'machine' || activeLocaleDraft.stale === true)
  const generateDisabledReason =
    readOnly || localizeAvailability.available
      ? undefined
      : t(
          `settings.personas.generateDisabled.${localizeAvailability.reason ?? 'disabled'}`,
        )
  const generateDisabled = readOnly || !localizeAvailability.available
  const generateBusy = generatingLocale !== null

  const baselineVersion = activeDetail?.current_version ?? activeDetail?.latest_version ?? null
  const baselinePrompt = baselineVersion?.prompt_template ?? ''
  const promptChanged = form.prompt !== baselinePrompt
  const generationConfig = baselineVersion?.generation_config ?? {}
  const effectiveRules = (
    toolsChanged
      ? toolRulesForSave(catalog, activeDetail?.tools, toolsSelected, initialToolsSelected)
      : (activeDetail?.tools ?? []).map((rule) => ({
          tool_key: rule.tool_key,
          mode: rule.mode,
        }))
  ) as { tool_key: string; mode: string }[]
  const explicitRules = effectiveRules.filter((rule) => rule.mode !== 'inherit')
  const localizedRows = form.locales.filter(
    (row) =>
      row.name.trim() !== '' ||
      row.description.trim() !== '' ||
      row.language_notes.trim() !== '',
  )
  const languagesSummary =
    localizedRows.length === 0
      ? t('settings.personas.summary.languagesNone')
      : localizedRows.length === 1
        ? t('settings.personas.summary.oneLocalized', {
            locale: localizedRows[0].locale,
          })
        : formatOverflow(
            localizedRows.map((row) => row.locale),
            2,
          )
  const toolsSummary =
    toolsSelected.length === 0
      ? t('settings.personas.summary.toolsNone')
      : formatOverflow(
          toolsSelected.map((key) => toolLabel(key, t)),
          2,
        )
  const rulesSummary =
    explicitRules.length === 0
      ? t('settings.personas.summary.rulesNone')
      : formatOverflow(
          explicitRules.map(
            (rule) => `${toolLabel(rule.tool_key, t)}: ${t(`settings.personas.toolMode.${rule.mode}`)}`,
          ),
          1,
        )
  const skillsSummary =
    form.skills.length === 0
      ? t('settings.personas.summary.skillsNone')
      : formatOverflow(
          form.skills.map((skill) => skill.skill_key),
          1,
        )
  const generationEntries = Object.entries(generationConfig)
  const generationSummary =
    generationEntries.length === 0
      ? t('settings.personas.summary.generationDefault')
      : formatOverflow(
          generationEntries.map(([key, value]) =>
            Array.isArray(value)
              ? `${key}: ${value.join(', ')}`
              : `${key}: ${String(value)}`,
          ),
          1,
        )
  const contractJson = JSON.stringify(
    buildPersonaContractPreview(form, effectiveRules, {
      detail: activeDetail,
      scope: admin ? 'system' : 'user',
      userRef: getCurrentUser()?.id ?? null,
      generationConfig: generationConfig as Record<string, unknown>,
    }),
    null,
    2,
  )
  const copyPreviewJson = async () => {
    try {
      if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
        throw new Error('clipboard unavailable')
      }
      await navigator.clipboard.writeText(contractJson)
      setCopyState('copied')
    } catch {
      setCopyState('failed')
    }
  }
  const sourceLocaleDescription =
    form.locales.find((row) => row.locale === form.defaultLocale)?.description.trim() ?? ''
  const descriptionMatchesSource =
    sourceLocaleDescription !== '' && form.description.trim() === sourceLocaleDescription
  const footerStatus = readOnly
    ? null
    : busy
      ? t('settings.personas.saving')
      : conflict
        ? t('settings.personas.staleError')
        : !formValid
          ? t('settings.personas.saveBlockedInvalid')
          : !dirty
            ? savedState
              ? t('settings.personas.saved')
              : t('settings.personas.noChanges')
            : t('settings.personas.unsavedChanges')
  const imageLabels = {
    cropTitle: t('settings.personas.imageCrop.title'),
    cropDescription: t('settings.personas.imageCrop.description'),
    cropArea: t('settings.personas.imageCrop.area'),
    cropZoom: t('settings.personas.imageCrop.zoom'),
    cropZoomIn: t('settings.personas.imageCrop.zoomIn'),
    cropZoomOut: t('settings.personas.imageCrop.zoomOut'),
    cropReset: t('settings.personas.imageCrop.reset'),
    cropApply: t('settings.personas.imageCrop.apply'),
    cropCancel: t('settings.personas.imageCrop.cancel'),
    cropClose: t('settings.personas.imageCrop.close'),
    uploading: t('settings.personas.imageUpload.uploading'),
    uploadProgress: (percent: number) =>
      t('settings.personas.imageUpload.progress', { percent }),
    errorUploadFailed: t('settings.personas.imageUpload.failed'),
    dropActive: t('settings.personas.imageUpload.dropActive'),
  }

  return (
    <div className="space-y-4" data-testid="persona-editor">
      <SettingsPageHeader
        icon={admin ? Lock : Sparkles}
        title={
          activeDetail === null
            ? t('settings.personas.new')
            : readOnly
              ? t('settings.personas.viewTitle')
              : t('settings.personas.editTitle')
        }
        description={
          admin ? t('settings.personas.adminDescription') : t('settings.personas.description')
        }
        scopeLabel={
          admin ? t('settings.personas.scope.system') : t('settings.personas.scope.user')
        }
        status={
          <div
            className="flex flex-wrap items-center gap-1.5"
            data-testid="persona-context-badges"
          >
            <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5 text-[11px]">
              {admin ? t('settings.personas.scope.system') : t('settings.personas.scope.user')}
            </span>
            {activeDetail !== null ? (
              <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5 text-[11px]">
                {t(`settings.personas.status.${activeDetail.status}`, {
                  defaultValue: activeDetail.status,
                })}
              </span>
            ) : null}
            {draftPending ? (
              <span className="border-warning/40 bg-warning/10 text-foreground rounded-full border px-2 py-0.5 text-[11px]">
                {t('settings.personas.draftPending')}
              </span>
            ) : null}
            {isDefault ? (
              <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5 text-[11px]">
                {t('settings.personas.badgeDefault')}
              </span>
            ) : null}
            {defaultInfo?.locked === true ? (
              <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5 text-[11px]">
                {t('settings.personas.badgeLocked')}
              </span>
            ) : null}
            <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5 text-[11px]">
              {activeDetail?.copyable === false
                ? t('settings.personas.badgeNotCopyable')
                : t('settings.personas.badgeCopyable')}
            </span>
            {readOnly ? (
              <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5 text-[11px]">
                {t('settings.personas.readOnly')}
              </span>
            ) : null}
          </div>
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {activeDetail !== null ? (
              admin ? (
                <>
                  {activeDetail.draft !== null && activeDetail.draft !== undefined ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="max-sm:min-h-11"
                      onClick={() => setConfirm({ kind: 'discard' })}
                      disabled={busy}
                    >
                      <FilePen aria-hidden />
                      {t('settings.personas.discardDraft')}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="max-sm:min-h-11"
                      onClick={() => setConfirm({ kind: 'draft' })}
                      disabled={activeDetail.status === 'draft' || busy}
                    >
                      <FilePen aria-hidden />
                      {t('settings.personas.moveToDraft')}
                    </Button>
                  )}
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="max-sm:min-h-11"
                    onClick={() => setConfirm({ kind: 'archive' })}
                    disabled={activeDetail.status === 'archived' || busy}
                  >
                    <Archive aria-hidden />
                    {t('settings.personas.archive')}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="max-sm:min-h-11"
                    onClick={() => void duplicate()}
                    disabled={!activeDetail.copyable || busy}
                  >
                    <Copy aria-hidden />
                    {t('settings.personas.duplicate')}
                  </Button>
                </>
              ) : (
                <>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="max-sm:min-h-11"
                    onClick={() => void duplicate()}
                    disabled={!activeDetail.copyable || busy}
                  >
                    <Copy aria-hidden />
                    {t('settings.personas.duplicate')}
                  </Button>
                  {!readOnly ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="destructive"
                      className="max-sm:min-h-11"
                      onClick={() => setConfirm({ kind: 'delete' })}
                      disabled={busy}
                    >
                      <Trash2 aria-hidden />
                      {t('settings.personas.delete')}
                    </Button>
                  ) : null}
                </>
              )
            ) : null}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="max-sm:min-h-11"
              onClick={handleBack}
            >
              <ArrowLeft aria-hidden />
              {t('settings.personas.back')}
            </Button>
          </div>
        }
      />

      {readOnly ? (
        <p role="status" className="bg-subtle text-muted-foreground rounded-md px-3 py-2 text-sm">
          {t('settings.personas.readOnlyHint')}
        </p>
      ) : null}
      {draftPending ? (
        <p role="status" className="border-warning/40 bg-warning/10 rounded-md border px-3 py-2 text-sm">
          {t('settings.personas.draftPendingHint')}
        </p>
      ) : null}
      {notice ? (
        <p role="status" className="text-success text-sm">
          <bdi>{notice}</bdi>
        </p>
      ) : null}
      {mediaNotice ? (
        <p role="status" className="border-warning/40 bg-warning/10 rounded-md border px-3 py-2 text-xs">
          <bdi>{mediaNotice}</bdi>
        </p>
      ) : null}

      <div
        className="border-border bg-surface text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border px-3 py-2 text-xs"
        data-testid="persona-context-row"
      >
        <p className="min-w-0">
          <bdi>{t('settings.personas.modelInfo')}</bdi>{' '}
          <a
            href="/settings?tab=ai&section=tasks"
            className="text-foreground underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2"
          >
            {t('settings.personas.openAiSettings')}
          </a>
        </p>
      </div>

      <h2 className="sr-only">
        {activeDetail === null ? t('settings.personas.new') : t('settings.personas.editTitle')}
      </h2>

      <div className="max-w-3xl">
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (!canSave) return
            void handleSave()
          }}
        >
          <Card>
            <CardContent className="space-y-4 p-4">
              <h2 className="text-sm font-semibold tracking-tight">
                {t('settings.personas.basics')}
              </h2>
              <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,16rem)] md:items-start">
                <div className="min-w-0 space-y-3">
                  <div className="space-y-1 text-sm">
                    <label htmlFor="persona-name" className="block font-medium">
                      {t('settings.personas.name')}
                    </label>
                    <input
                      id="persona-name"
                      dir="auto"
                      className="bg-surface border-border focus-visible:outline-ring w-full rounded-md border px-3 py-2 text-lg font-semibold focus-visible:outline-2 focus-visible:outline-offset-1 max-sm:min-h-11"
                      value={form.name}
                      maxLength={PERSONA_NAME_MAX}
                      aria-invalid={nameError !== null}
                      aria-describedby="persona-name-hint"
                      disabled={readOnly}
                      onChange={(event) => setField('name', event.target.value)}
                    />
                    {activeDetail !== null ? (
                      <p
                        className="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs"
                        data-testid="persona-immutable-id"
                      >
                        <span>
                          {t('settings.personas.immutableKey')}:{' '}
                          <code dir="ltr" className="break-all">
                            {activeDetail.key}
                          </code>
                        </span>
                        <span>
                          {t('settings.personas.immutableId')}:{' '}
                          <code dir="ltr" className="break-all">
                            {activeDetail.id}
                          </code>
                        </span>
                      </p>
                    ) : (
                      <p className="text-muted-foreground text-xs">
                        {t('settings.personas.keyGenerated')}
                      </p>
                    )}
                    <span className="text-muted-foreground block text-[11px]">
                      {form.name.length}/{PERSONA_NAME_MAX}
                    </span>
                    <p id="persona-name-hint" className="text-muted-foreground text-xs">
                      {t('settings.personas.nameHint')}
                    </p>
                    {nameError ? (
                      <p role="alert" className="text-danger text-xs">
                        {nameError}
                      </p>
                    ) : null}
                  </div>

                  <div className="space-y-1 text-sm">
                    <label htmlFor="persona-description" className="block font-medium">
                      {t('settings.personas.descriptionLabel')}
                    </label>
                    <input
                      id="persona-description"
                      dir="auto"
                      className="bg-surface border-border focus-visible:outline-ring w-full rounded-md border px-3 py-2 focus-visible:outline-2 focus-visible:outline-offset-1 max-sm:min-h-11"
                      value={form.description}
                      maxLength={PERSONA_DESCRIPTION_MAX}
                      aria-invalid={descriptionError !== null}
                      disabled={readOnly}
                      onChange={(event) => setField('description', event.target.value)}
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                      <span className="text-muted-foreground">
                        {form.description.length}/{PERSONA_DESCRIPTION_MAX}
                      </span>
                      {sourceLocaleDescription !== '' ? (
                        <span
                          className="flex items-center gap-1.5"
                          data-testid="persona-description-source"
                        >
                          <span className="border-border bg-subtle text-muted-foreground rounded-full border px-2 py-0.5">
                            {descriptionMatchesSource
                              ? t('settings.personas.descriptionSource')
                              : t('settings.personas.descriptionCustom')}
                          </span>
                          {!descriptionMatchesSource && !readOnly ? (
                            <button
                              type="button"
                              className="text-muted-foreground underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 max-sm:min-h-11"
                              onClick={() => setField('description', sourceLocaleDescription)}
                            >
                              {t('settings.personas.descriptionReset')}
                            </button>
                          ) : null}
                        </span>
                      ) : null}
                    </div>
                    {descriptionError ? (
                      <p role="alert" className="text-danger text-xs">
                        {descriptionError}
                      </p>
                    ) : null}
                  </div>
                </div>

                <div className="min-w-0">
                  <PersonaAvatarPicker
                    dir="auto"
                    value={form.avatar}
                    icon={personaIcon(form.icon)}
                    name={form.name}
                    accent={asPersonaAccent(form.accent)}
                    onChange={(value) => setField('avatar', value)}
                    onChangeAsset={(asset) => setField('avatar', asset)}
                    onUpload={uploadHandler}
                    fallbackToEncode
                    disabled={readOnly}
                    labels={{
                      ...imageLabels,
                      label: t('settings.personas.avatar'),
                      upload: t('settings.personas.avatarUpload'),
                      remove: t('settings.personas.avatarRemove'),
                      hint: t('settings.personas.avatarHint'),
                      errorUnsupportedType: t(
                        'settings.personas.avatarErrorUnsupported',
                      ),
                      errorTooLarge: t('settings.personas.avatarErrorTooLarge'),
                      errorReadFailed: t('settings.personas.avatarErrorRead'),
                    }}
                  />
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <PersonaIconPicker
                  options={iconOptions}
                  value={form.icon}
                  onChange={(key) => {
                    if (key !== null) setField('icon', key)
                  }}
                  clearable={false}
                  disabled={readOnly}
                  labels={{ label: t('settings.personas.icon') }}
                />
                <PersonaAccentPicker
                  value={asPersonaAccent(form.accent)}
                  onChange={(accent) => setField('accent', accent)}
                  disabled={readOnly}
                  labels={accentLabels}
                />
              </div>

              <PersonaTagEditor
                dir="auto"
                tags={form.tags}
                onChange={(tags) => setField('tags', tags)}
                maxTags={PERSONA_MAX_TAGS}
                disabled={readOnly}
                onUpload={uploadHandler}
                fallbackToEncode
                labels={{
                  ...imageLabels,
                  label: t('settings.personas.tagsLabel'),
                  hint: (maxTags) => t('settings.personas.tagsHint', { max: maxTags }),
                  addTag: t('settings.personas.addTag'),
                  empty: t('settings.personas.tagsEmpty'),
                  labelField: t('settings.personas.tagLabel'),
                  iconField: t('settings.personas.tagIcon'),
                  iconPlaceholder: t('settings.personas.tagIconPlaceholder'),
                  logoField: t('settings.personas.tagLogo'),
                  uploadLogo: t('settings.personas.tagUploadLogo'),
                  removeLogo: (label) =>
                    label
                      ? t('settings.personas.tagRemoveLogoNamed', { label })
                      : t('settings.personas.tagRemoveLogo'),
                  removeTag: (tag) =>
                    tag.label
                      ? t('settings.personas.tagRemoveNamed', { label: tag.label })
                      : t('settings.personas.tagRemove'),
                  count: (count, max) =>
                    t('settings.personas.tagCount', { count, max }),
                  errorEmptyLabel: t('settings.personas.tagErrorEmpty'),
                  errorDuplicateLabel: (label) =>
                    t('settings.personas.tagErrorDuplicate', { label }),
                  errorLabelTooLong: t('settings.personas.tagErrorLabelTooLong'),
                  errorIconTooLong: t('settings.personas.tagErrorIconTooLong'),
                  errorMaxTags: (max) =>
                    t('settings.personas.tagErrorMax', { max }),
                  errorLogoUnsupportedType: t(
                    'settings.personas.tagErrorLogoUnsupported',
                  ),
                  errorLogoTooLarge: t('settings.personas.tagErrorLogoTooLarge'),
                  errorLogoReadFailed: t('settings.personas.tagErrorLogoRead'),
                }}
              />
              {tagsError ? (
                <p role="alert" className="text-danger text-xs">
                  {tagsError}
                </p>
              ) : null}

              <SwitchRow
                label={t('settings.personas.copyable')}
                checked={form.copyable}
                onCheckedChange={(checked) => setField('copyable', checked)}
                disabled={readOnly}
                currentValue={t('settings.personas.copyableHint')}
              />
            </CardContent>
          </Card>

          <Card>
            <CardContent className="space-y-3 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  {promptChanged ? (
                    <p role="status" className="text-warning text-xs font-medium">
                      {t('settings.personas.promptChanged')}
                    </p>
                  ) : null}
                </div>
                {activeDetail !== null ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="max-sm:min-h-11"
                    aria-expanded={compareOpen}
                    onClick={() => setCompareOpen((value) => !value)}
                  >
                    <Eye aria-hidden />
                    {compareOpen
                      ? t('settings.personas.hideChanges')
                      : t('settings.personas.compareRevision')}
                  </Button>
                ) : null}
              </div>
              <TemplatePromptField
                value={form.prompt}
                onChange={(value) => setField('prompt', value)}
                variables={PERSONA_VARIABLES}
                maxLength={PERSONA_PROMPT_HARD_MAX}
                softMax={PERSONA_PROMPT_SOFT_MAX}
                disabled={readOnly}
                label={t('settings.personas.instructions')}
                hint={t('settings.personas.instructionsHint')}
                rows={10}
              />
              {compareOpen ? (
                <div
                  role="region"
                  aria-label={t('settings.personas.compareRevision')}
                  className="space-y-2"
                >
                  {promptChanged ? (
                    <TextDiffView
                      original={baselinePrompt}
                      suggested={form.prompt}
                      bodyClassName="max-h-72"
                      labels={{
                        original: t('settings.personas.diffOriginal'),
                        suggested: t('settings.personas.diffSuggested'),
                        unchangedLines: (count) =>
                          t('settings.personas.diffUnchanged', { count }),
                        showLess: t('settings.personas.diffShowLess'),
                        prevChange: t('settings.personas.diffPrev'),
                        nextChange: t('settings.personas.diffNext'),
                      }}
                    />
                  ) : (
                    <p className="text-muted-foreground text-xs">
                      {t('settings.personas.noPromptChanges')}
                    </p>
                  )}
                </div>
              ) : null}
            </CardContent>
          </Card>

          <DisclosureRow
            id={SUMMARY_IDS.languages}
            title={t('settings.personas.summary.languages')}
            summary={languagesSummary}
            open={openSections.languages}
            onToggle={() => toggleSection('languages')}
          >
            <PersonaResponseLanguageField
              value={form.responseLanguage}
              onChange={(value) => setField('responseLanguage', value)}
              codes={responseLanguageCodes}
              disabled={readOnly}
              labels={{
                label: t('settings.personas.replyLanguage'),
                autoLabel: t('settings.personas.auto'),
                placeholder: t('settings.personas.replyLanguagePlaceholder'),
                searchLabel: t('settings.personas.replyLanguageSearch'),
                searchPlaceholder: t('settings.personas.replyLanguageSearch'),
                clearLabel: t('settings.personas.replyLanguageClear'),
                emptyLabel: t('settings.personas.replyLanguageEmpty'),
              }}
            />
            <div className="space-y-1 text-sm">
              <label htmlFor="persona-language-notes" className="block font-medium">
                {t('settings.personas.languageNotes')}
              </label>
              <textarea
                id="persona-language-notes"
                dir="auto"
                className="bg-surface border-border focus-visible:outline-ring w-full rounded-md border px-3 py-2 focus-visible:outline-2 focus-visible:outline-offset-1 max-sm:min-h-11"
                rows={3}
                maxLength={PERSONA_LANGUAGE_NOTES_MAX}
                value={form.languageNotes}
                disabled={readOnly}
                aria-invalid={notesError !== null}
                onChange={(event) => setField('languageNotes', event.target.value)}
              />
              <span className="text-muted-foreground block text-[11px]">
                {form.languageNotes.length}/{PERSONA_LANGUAGE_NOTES_MAX}
              </span>
            </div>
            {notesError ? (
              <p role="alert" className="text-danger text-xs">
                {notesError}
              </p>
            ) : null}
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.localesHint')}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="max-sm:min-h-11"
                onClick={() => openGenerateDialog()}
                disabled={generateDisabled || generateBusy}
                aria-describedby="persona-generate-status"
              >
                <Sparkles aria-hidden />
                {t('settings.personas.generateFromSource', {
                  locale: localeName(form.defaultLocale),
                })}
              </Button>
              {!readOnly && !localizeAvailability.available ? (
                <span className="text-muted-foreground text-xs">
                  {generateDisabledReason}
                </span>
              ) : null}
            </div>
            <p
              id="persona-generate-status"
              role="status"
              aria-live="polite"
              className={
                generationStatus !== ''
                  ? 'text-muted-foreground text-xs'
                  : 'sr-only'
              }
            >
              {generationStatus}
            </p>
            <PersonaLocalesEditor
              dir="auto"
              locales={localeRows}
              activeLocale={activeLocale}
              onActiveLocaleChange={setActiveLocaleState}
              sourceLocale={form.defaultLocale}
              onSourceLocaleChange={(locale) => setField('defaultLocale', locale)}
              sourceLocaleOptions={sourceLocaleOptions}
              availableLocales={availableLocales}
              onAddLocale={addLocale}
              onRemoveLocale={removeLocale}
              onChange={updateLocale}
              generateAction={
                readOnly
                  ? undefined
                  : (locale) => openGenerateDialog([locale])
              }
              generatingLocale={generatingLocale}
              generationErrors={generationErrors}
              generateDisabledReason={
                readOnly ? undefined : generateDisabledReason
              }
              disabled={readOnly}
              error={localeError ?? defaultLocaleError}
              labels={{
                title: t('settings.personas.localesTitle'),
                localeSwitcherLabel: t('settings.personas.localeSwitcherLabel'),
                localeOptionLabel: (endonym, code, badge) =>
                  badge
                    ? `${endonym} (${code}) — ${badge}`
                    : `${endonym} (${code})`,
                sourceBadge: t('settings.personas.localeSourceBadge'),
                authoredBadge: t('settings.personas.localeAuthoredBadge'),
                machineBadge: t('settings.personas.localeMachineBadge'),
                needsReviewBadge: t('settings.personas.localeNeedsReviewBadge'),
                notLocalizedBadge: t('settings.personas.localeNotLocalizedBadge'),
                publishedBadge: t('settings.personas.localePublishedBadge'),
                sourceLanguageLabel: t('settings.personas.sourceLanguage'),
                sourceLanguagePlaceholder: t('settings.personas.sourceLanguagePlaceholder'),
                sourceLanguageDisabledHint: t('settings.personas.sourceLanguageDisabledHint'),
                nameLabel: t('settings.personas.localeName'),
                descriptionLabel: t('settings.personas.localeDescription'),
                languageNotesLabel: t('settings.personas.localeNotes'),
                sourceFallback: (value) =>
                  t('settings.personas.sourceFallback', { value }),
                nameTooLong: (max) =>
                  t('settings.personas.localeNameTooLong', { max }),
                descriptionTooLong: (max) =>
                  t('settings.personas.localeDescriptionTooLong', { max }),
                languageNotesTooLong: (max) =>
                  t('settings.personas.localeNotesTooLong', { max }),
                generate: t('settings.personas.generateLocale'),
                generating: t('settings.personas.generatingLocaleLabel'),
                generateNamed: (locale) =>
                  t('settings.personas.generateLocaleNamed', { locale }),
                addLocaleLabel: t('settings.personas.addLocale'),
                addLocalePlaceholder: t('settings.personas.chooseLocale'),
                addLocale: t('settings.personas.localeAdd'),
                removeLocale: t('settings.personas.removeLocale'),
                removeNamed: (locale) =>
                  t('settings.personas.localeRemoveNamed', { locale }),
                empty: t('settings.personas.localesEmpty'),
              }}
            />
            {activeLocaleDraft !== null && activeDetail !== null ? (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {canReviewLocale ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    loading={reviewBusy}
                    disabled={reviewBusy || readOnly}
                    onClick={() => void handleReviewLocale()}
                  >
                    {t('settings.personas.localeReview')}
                  </Button>
                ) : null}
                {activeLocaleReviewed ? (
                  <span className="text-muted-foreground">
                    {t('settings.personas.localeReviewedMeta', {
                      date: String(activeLocaleReviewed).slice(0, 10),
                    })}
                  </span>
                ) : null}
                {reviewError ? (
                  <span role="alert" className="text-danger">
                    {reviewError}
                  </span>
                ) : null}
              </div>
            ) : null}
          </DisclosureRow>

          <DisclosureRow
            id={SUMMARY_IDS.tools}
            title={t('settings.personas.summary.tools')}
            summary={toolsSummary}
            open={openSections.tools}
            onToggle={() => toggleSection('tools')}
          >
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.toolsHint')}
            </p>
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.toolsInheritHint')}
            </p>
            {toolsBlocked ? (
              <div role="alert" className="border-warning/40 bg-warning/10 rounded-md border p-3 text-xs">
                <p className="font-medium">{t('settings.personas.toolLost')}</p>
                <ul className="mt-1 space-y-1">
                  {unavailableSelected.map((entry) => (
                    <li key={entry.tool_key} className="flex items-center gap-2">
                      <span>{toolLabel(entry.tool_key, t)}</span>
                      {!readOnly ? (
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setToolsSelected((previous) =>
                              previous.filter((key) => key !== entry.tool_key),
                            )
                            setSavedState(false)
                            setConflict(false)
                          }}
                        >
                          {t('settings.personas.removeTool')}
                        </Button>
                      ) : null}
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
              <fieldset disabled={readOnly} className="min-w-0 border-0 p-0">
                <ToolAccessMatrix
                  items={toolItems}
                  selected={toolsSelected}
                  onChange={(next) => {
                    setToolsSelected(next)
                    setSavedState(false)
                    setConflict(false)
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
                    setSavedState(false)
                    setConflict(false)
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
              </fieldset>
            )}
          </DisclosureRow>

          <DisclosureRow
            id={SUMMARY_IDS['tool-rules']}
            title={t('settings.personas.summary.toolRules')}
            summary={rulesSummary}
            open={openSections['tool-rules']}
            onToggle={() => toggleSection('tool-rules')}
          >
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.summary.rulesHint')}
            </p>
            {explicitRules.length > 0 ? (
              <ul className="space-y-1 text-xs">
                {explicitRules.map((rule) => (
                  <li key={`${rule.tool_key}:${rule.mode}`}>
                    <bdi>
                      {toolLabel(rule.tool_key, t)}:{' '}
                      {t(`settings.personas.toolMode.${rule.mode}`)}
                    </bdi>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-muted-foreground text-xs">
                {t('settings.personas.summary.rulesNone')}
              </p>
            )}
          </DisclosureRow>

          <DisclosureRow
            id={SUMMARY_IDS.skills}
            title={t('settings.personas.summary.skills')}
            summary={skillsSummary}
            open={openSections.skills}
            onToggle={() => toggleSection('skills')}
          >
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.summary.skillsHidden')}
            </p>
            {form.skills.length > 0 ? (
              <ul className="space-y-1 text-xs">
                {form.skills.map((skill) => (
                  <li key={skill.skill_key}>
                    <bdi>{skill.skill_key}</bdi>
                  </li>
                ))}
              </ul>
            ) : null}
          </DisclosureRow>

          <DisclosureRow
            id={SUMMARY_IDS.generation}
            title={t('settings.personas.summary.generation')}
            summary={generationSummary}
            open={openSections.generation}
            onToggle={() => toggleSection('generation')}
          >
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.summary.generationHint')}
            </p>
            {generationEntries.length > 0 ? (
              <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
                {generationEntries.map(([key, value]) => (
                  <div key={key} className="contents">
                    <dt className="text-muted-foreground">{key}</dt>
                    <dd className="break-words">
                      {Array.isArray(value) ? value.join(', ') : String(value)}
                    </dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="text-muted-foreground text-xs">
                {t('settings.personas.summary.generationDefault')}
              </p>
            )}
          </DisclosureRow>

          <section
            id={SUMMARY_IDS['preview-json']}
            className="border-border bg-surface scroll-mt-4 rounded-lg border"
            data-testid="persona-summary-preview-json"
          >
            <div className="flex flex-wrap items-center gap-2 px-3 py-2">
              <button
                type="button"
                aria-expanded={openSections['preview-json']}
                aria-controls="persona-preview-json-content"
                onClick={() => toggleSection('preview-json')}
                className="hover:bg-secondary/50 focus-visible:outline-ring flex min-h-11 min-w-0 flex-1 items-center gap-2 rounded-lg text-start text-sm focus-visible:outline-2 focus-visible:outline-offset-2"
              >
                <span className="text-foreground font-medium">
                  {t('settings.personas.summary.previewJson')}
                </span>
                <span className="text-muted-foreground ms-auto text-xs">
                  {openSections['preview-json']
                    ? t('settings.personas.summary.hide')
                    : t('settings.personas.summary.show')}
                </span>
                <ChevronRight
                  aria-hidden
                  className={`size-4 shrink-0 motion-safe:transition-transform ${
                    openSections['preview-json'] ? 'rotate-90' : ''
                  }`}
                />
              </button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="max-sm:min-h-11"
                onClick={() => void copyPreviewJson()}
              >
                <Copy aria-hidden />
                {t('settings.personas.previewJson.copy')}
              </Button>
            </div>
            <p
              role="status"
              aria-live="polite"
              className={
                copyState === 'idle'
                  ? 'sr-only'
                  : 'text-muted-foreground px-3 pb-2 text-xs'
              }
            >
              {copyState === 'copied'
                ? t('settings.personas.previewJson.copied')
                : copyState === 'failed'
                  ? t('settings.personas.previewJson.copyFailed')
                  : ''}
            </p>
            {openSections['preview-json'] ? (
              <div
                id="persona-preview-json-content"
                className="border-border space-y-2 border-t px-3 py-3"
              >
                <p className="text-muted-foreground text-xs">
                  {t('settings.personas.previewJson.hint')}
                </p>
                <pre
                  role="region"
                  dir="ltr"
                  aria-label={t('settings.personas.previewJson.regionLabel')}
                  className="bg-subtle overflow-x-auto rounded-md p-3 text-xs break-words whitespace-pre-wrap"
                >
                  {contractJson}
                </pre>
              </div>
            ) : null}
          </section>

          <Card>
            <CardHeader>
              <CardTitle className="text-sm">{t('settings.personas.preview')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 p-4">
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
                  <pre className="mt-2 break-words whitespace-pre-wrap">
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
            <CardContent className="space-y-3 p-4">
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
                disabled={readOnly || isDefault || defaultLocked || defaultBusy || activeDetail === null}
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
                  disabled={readOnly || defaultBusy}
                  currentValue={t('settings.personas.lockHint')}
                />
              ) : null}
            </CardContent>
          </Card>

          {admin && activeDetail !== null ? (
            <Card>
              <CardContent className="space-y-3 p-4">
                <PersonaVersionHistory
                  versions={sharedVersions}
                  selectedVersionId={selectedVersionId}
                  onCompare={(version) => void handleCompareVersion(version)}
                  onRestore={(version) =>
                    setConfirm({
                      kind: 'restore',
                      version: Number(version.version),
                      versionId: version.id,
                    })
                  }
                  restoringVersion={restoringVersionId}
                  disabled={busy}
                  labels={{
                    title: t('settings.personas.versionsTitle'),
                    empty: t('settings.personas.versionsEmpty'),
                    versionLabel: (version) =>
                      t('settings.personas.versionLabel', { version }),
                    publishedBadge: t('settings.personas.publishedVersion'),
                    currentBadge: t('settings.personas.currentVersion'),
                    compare: t('settings.personas.versionCompare'),
                    compareNamed: (version) =>
                      t('settings.personas.versionCompareNamed', { version }),
                    restore: t('settings.personas.restoreVersion'),
                    restoreNamed: (version) =>
                      t('settings.personas.versionRestoreNamed', { version }),
                    restoring: t('settings.personas.versionRestoring'),
                    diffLabel: t('settings.personas.versionDiffLabel'),
                    diffEmpty: t('settings.personas.versionDiffEmpty'),
                  }}
                  diffSlot={
                    versionsLoading ? (
                      <div className="flex items-center gap-2 text-xs">
                        <Spinner label={t('settings.personas.loading')} />
                        {t('settings.personas.loading')}
                      </div>
                    ) : versionDiffError ? (
                      <p role="alert" className="text-danger text-xs">
                        {versionDiffError}
                      </p>
                    ) : versionDiff ? (
                      <div className="space-y-2">
                        <TextDiffView
                          original={versionParsed.original}
                          suggested={versionParsed.suggested}
                          bodyClassName="max-h-72"
                          labels={{
                            original: t('settings.personas.diffOriginal'),
                            suggested: t('settings.personas.diffSuggested'),
                            unchangedLines: (count) =>
                              t('settings.personas.diffUnchanged', { count }),
                            showLess: t('settings.personas.diffShowLess'),
                            prevChange: t('settings.personas.diffPrev'),
                            nextChange: t('settings.personas.diffNext'),
                          }}
                        />
                        {diffSummary(versionDiff)}
                      </div>
                    ) : undefined
                  }
                />
              </CardContent>
            </Card>
          ) : null}

          {!readOnly ? (
            <div
              className="border-border bg-surface/95 sticky bottom-0 z-20 space-y-2 rounded-lg border-t px-3 py-3 backdrop-blur"
              data-testid="persona-save-footer"
            >
              {saveError ? (
                <p role="alert" className="text-danger text-xs">
                  {saveError}
                </p>
              ) : null}
              <div className="flex flex-wrap items-center gap-2">
                <p
                  id="persona-save-reason"
                  role="status"
                  aria-live="polite"
                  className="text-muted-foreground min-w-0 flex-1 text-xs"
                >
                  {footerStatus}
                </p>
                <div className="ms-auto flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="max-sm:min-h-11"
                    disabled={!dirty || busy}
                    onClick={() => setConfirm({ kind: 'reset' })}
                  >
                    <RotateCcw aria-hidden />
                    {t('settings.personas.reset')}
                  </Button>
                  {activeDetail !== null && admin ? (
                    <Button
                      type="button"
                      size="sm"
                      className="max-sm:min-h-11"
                      onClick={() => void openPublish()}
                      disabled={activeDetail.status === 'archived' || busy}
                    >
                      <Upload aria-hidden />
                      {t('settings.personas.publish')}
                    </Button>
                  ) : null}
                  {saveError && !conflict ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="max-sm:min-h-11"
                      onClick={() => void handleSave()}
                      disabled={!canSave}
                    >
                      {t('settings.personas.retry')}
                    </Button>
                  ) : null}
                  {conflict ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="max-sm:min-h-11"
                      onClick={() => void reloadConflict()}
                      disabled={busy}
                    >
                      {t('settings.personas.reload')}
                    </Button>
                  ) : null}
                  <Button
                    type="submit"
                    size="sm"
                    className="max-sm:min-h-11"
                    loading={busy}
                    disabled={!canSave}
                    aria-describedby="persona-save-reason"
                  >
                    {activeDetail === null
                      ? t('settings.personas.saveCreate')
                      : t('settings.personas.save')}
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </form>
      </div>

      <Modal open={generateDialogOpen} onOpenChange={setGenerateDialogOpen}>
        <ModalContent closeLabel={t('settings.personas.cancel')} size="md">
          <ModalHeader>
            <ModalTitle>
              {t('settings.personas.generateTargetsTitle', {
                locale: localeName(form.defaultLocale),
              })}
            </ModalTitle>
            <ModalDescription>
              {t('settings.personas.generateTargetsHint')}
            </ModalDescription>
          </ModalHeader>
          <ModalBody className="space-y-3">
            <fieldset className="space-y-1.5">
              <legend className="text-sm font-medium">
                {t('settings.personas.generateTargetsLegend')}
              </legend>
              {generateCandidates.map((code) => {
                const selected = generateTargets.includes(code)
                const existing = form.locales.find((row) => row.locale === code)
                const nonEmpty =
                  existing !== undefined &&
                  (existing.name.trim() !== '' ||
                    existing.description.trim() !== '' ||
                    existing.language_notes.trim() !== '')
                return (
                  <label
                    key={code}
                    className="flex min-h-11 cursor-pointer items-center gap-2 text-sm"
                  >
                    <input
                      type="checkbox"
                      aria-label={`${localeName(code)} (${code})`}
                      checked={selected}
                      disabled={!selected && generateTargets.length >= 5}
                      onChange={() => {
                        setGenerateTargets((previous) =>
                          previous.includes(code)
                            ? previous.filter((entry) => entry !== code)
                            : previous.length >= 5
                              ? previous
                              : [...previous, code],
                        )
                        setGenerateOverwriteAck(false)
                      }}
                    />
                    <bdi>{localeName(code)}</bdi>
                    <span dir="ltr" className="text-muted-foreground text-xs">
                      {code}
                    </span>
                    {nonEmpty ? (
                      <span className="border-warning/40 bg-warning/10 text-foreground ms-auto rounded-full border px-2 py-0.5 text-[11px]">
                        {t('settings.personas.generateOverwriteBadge')}
                      </span>
                    ) : null}
                  </label>
                )
              })}
            </fieldset>
            <p className="text-muted-foreground text-xs">
              {t('settings.personas.generateTargetsLimit', {
                count: generateTargets.length,
                max: 5,
              })}
            </p>
            {generateOverwriteTargets.length > 0 ? (
              <label className="border-warning/40 bg-warning/10 flex items-start gap-2 rounded-md border p-3 text-xs">
                <input
                  type="checkbox"
                  checked={generateOverwriteAck}
                  onChange={(event) =>
                    setGenerateOverwriteAck(event.target.checked)
                  }
                />
                <span>
                  {t('settings.personas.generateOverwriteConfirm', {
                    locales: generateOverwriteTargets
                      .map((code) => localeName(code))
                      .join(', '),
                  })}
                </span>
              </label>
            ) : null}
          </ModalBody>
          <ModalFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="max-sm:min-h-11"
              onClick={() => setGenerateDialogOpen(false)}
            >
              {t('settings.personas.cancel')}
            </Button>
            <Button
              type="button"
              size="sm"
              className="max-sm:min-h-11"
              disabled={
                generateTargets.length === 0 ||
                (generateOverwriteTargets.length > 0 && !generateOverwriteAck) ||
                generateBusy
              }
              onClick={() => void runGenerate(generateTargets)}
            >
              <Sparkles aria-hidden />
              {t('settings.personas.generateConfirm')}
            </Button>
          </ModalFooter>
        </ModalContent>
      </Modal>

      <ConfirmationModal
        open={confirm !== null}
        onOpenChange={(open) => {
          if (!open) setConfirm(null)
        }}
        title={confirmTitle}
        description={confirmDescription}
        confirmLabel={confirmLabel}
        cancelLabel={t('settings.personas.cancel')}
        destructive={
          confirm?.kind === 'delete' ||
          confirm?.kind === 'archive' ||
          confirm?.kind === 'leave'
        }
        busy={busy}
        typedEcho={typedEchoForConfirm}
        onConfirm={() => void runConfirm()}
      />

      <PersonaPublishDialog
        open={publishOpen}
        onOpenChange={setPublishOpen}
        changeNote={changeNote}
        onChangeNote={setChangeNote}
        noteRequired
        dirty={dirty}
        dirtyReason={t('settings.personas.publishDirty')}
        submitting={publishing}
        submitDisabled={
          publishReviewLocales.length > 0 && !publishReviewAck
        }
        error={publishError}
        onSubmit={() => void confirmPublish()}
        labels={{
          title: t('settings.personas.publishTitle'),
          description: t('settings.personas.publishHint', {
            version: publishDiff?.to_version ?? 1,
          }),
          changeNoteLabel: t('settings.personas.changeNote'),
          changeNotePlaceholder: t('settings.personas.changeNotePlaceholder'),
          changeNoteRequired: t('settings.personas.changeNoteRequired'),
          dirtyNotice: (reason) =>
            t('settings.personas.publishDirtyNotice', {
              reason: reason ?? '',
            }),
          diffLabel: t('settings.personas.diffTitle'),
          diffEmpty: t('settings.personas.diffEmpty'),
          publish: t('settings.personas.publishConfirm'),
          cancel: t('settings.personas.cancel'),
          close: t('settings.personas.cancel'),
        }}
        diff={
          publishDiff !== null ? (
            <div className="space-y-3">
              {publishReviewLocales.length > 0 ? (
                <div
                  role="note"
                  className="border-warning/40 bg-warning/10 space-y-2 rounded-md border p-3 text-xs"
                >
                  <p className="font-medium">
                    {t('settings.personas.publishReviewWarning', {
                      locales: publishReviewLocales
                        .map((locale) => localeName(locale))
                        .join(', '),
                    })}
                  </p>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={publishReviewAck}
                      onChange={(event) =>
                        setPublishReviewAck(event.target.checked)
                      }
                    />
                    <span>{t('settings.personas.publishReviewAck')}</span>
                  </label>
                </div>
              ) : null}
              <TextDiffView
                original={publishParsed.original}
                suggested={publishParsed.suggested}
                bodyClassName="max-h-72"
                labels={{
                  original: t('settings.personas.diffOriginal'),
                  suggested: t('settings.personas.diffSuggested'),
                  unchangedLines: (count) =>
                    t('settings.personas.diffUnchanged', { count }),
                  showLess: t('settings.personas.diffShowLess'),
                  prevChange: t('settings.personas.diffPrev'),
                  nextChange: t('settings.personas.diffNext'),
                }}
              />
              {diffSummary(publishDiff)}
            </div>
          ) : undefined
        }
      />
    </div>
  )
}
