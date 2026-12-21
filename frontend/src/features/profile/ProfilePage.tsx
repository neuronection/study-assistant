import { Link } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowDown,
  ArrowUp,
  Link2,
  Plus,
  Save,
  Trash2,
  UserRound,
} from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { ErrorBanner } from '@/components/ErrorBanner'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Combobox } from '@/components/ui/combobox'
import { Spinner } from '@/components/ui/spinner'
import {
  ApiError,
  avatarSrc,
  deleteMyAvatar,
  getMyProfile,
  isAvatarMimeType,
  MAX_AVATAR_BYTES,
  MAX_AVATAR_MB,
  MAX_PROFILE_LINKS,
  patchMyProfile,
  putMyAvatar,
  PROFILE_LINK_KINDS,
  type ProfileLinkKind,
  type UserProfile,
  type UserProfilePatch,
} from '@/lib/api'

import { AvatarUpload } from './AvatarUpload'

const MAX_DISPLAY_NAME = 160
const MAX_FULL_NAME = 200
const MAX_BIO = 2000
const MAX_LINK_LABEL = 120
const MAX_LINK_URL = 500

const SELECTED_TIMEZONES: string[] = (() => {
  const intl = Intl as typeof Intl & {
    supportedValuesOf?: (key: string) => string[]
  }
  try {
    return typeof intl.supportedValuesOf === 'function'
      ? intl.supportedValuesOf('timeZone')
      : []
  } catch {
    return []
  }
})()

const TIMEZONE_VALUES = SELECTED_TIMEZONES.includes('UTC')
  ? SELECTED_TIMEZONES
  : ['UTC', ...SELECTED_TIMEZONES]
const TIMEZONE_OPTIONS = TIMEZONE_VALUES.map((value) => ({ value, label: value }))

type LinkDraft = {
  kind: ProfileLinkKind
  url: string
  label: string
}

type ProfileDraft = {
  displayName: string
  fullName: string
  bio: string
  timezone: string
  links: LinkDraft[]
}

type LinkErrors = {
  url?: string
  label?: string
}

type ProfileErrors = {
  displayName?: string
  fullName?: string
  bio?: string
  timezone?: string
  links: Record<number, LinkErrors>
}

function blankErrors(): ProfileErrors {
  return { links: {} }
}

function linkKind(value: string): ProfileLinkKind {
  return (PROFILE_LINK_KINDS as readonly string[]).includes(value)
    ? (value as ProfileLinkKind)
    : 'other'
}

function toDraft(profile: UserProfile): ProfileDraft {
  return {
    displayName: profile.displayName,
    fullName: profile.fullName,
    bio: profile.bio,
    timezone: profile.timezone ?? '',
    links: profile.links.map((link) => ({
      kind: linkKind(link.kind),
      url: link.url,
      label: link.label,
    })),
  }
}

function initials(name: string, email: string): string {
  const source = (name.trim() || email.trim()).replace(/\s+/g, ' ')
  const parts = source.split(' ').filter(Boolean)
  if (parts.length > 1) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase()
  }
  return source.slice(0, 2).toUpperCase()
}

function isHttpUrl(value: string): boolean {
  const candidate = value.trim()
  if (candidate.length === 0 || candidate.length > MAX_LINK_URL) return false
  try {
    const parsed = new URL(candidate)
    return (
      (parsed.protocol === 'http:' || parsed.protocol === 'https:') &&
      parsed.hostname.length > 0
    )
  } catch {
    return false
  }
}

function hasErrors(errors: ProfileErrors): boolean {
  return (
    Boolean(errors.displayName) ||
    Boolean(errors.fullName) ||
    Boolean(errors.bio) ||
    Boolean(errors.timezone) ||
    Object.keys(errors.links).length > 0
  )
}

/** Map avatar failures to friendly copy: raw backend `detail` never reaches
 * the UI, and the documented 413/415/422/429/503 statuses get their own text. */
function avatarErrorMessage(
  err: unknown,
  t: (key: string, values?: Record<string, unknown>) => string,
): string {
  if (err instanceof ApiError) {
    switch (err.status) {
      case 401:
        return t('profilePage.unauthorized')
      case 413:
        return t('profilePage.avatarErrorSize', { max: MAX_AVATAR_MB })
      case 415:
        return t('profilePage.avatarErrorType')
      case 422:
        return t('profilePage.avatarErrorInvalid')
      case 429:
        return t('profilePage.avatarErrorRateLimited')
      case 503:
        return t('profilePage.avatarErrorUnavailable')
    }
  }
  return t('profilePage.avatarErrorGeneric')
}

function timezoneError(
  value: string,
  t: (key: string) => string,
  accepted?: string | null,
): string | undefined {
  const candidate = value.trim()
  if (candidate.length > 64) return t('profilePage.timezoneInvalid')
  if (candidate.length === 0) return undefined
  if (SELECTED_TIMEZONES.length === 0 || candidate === 'UTC') return undefined
  // The server already accepted this stored value; never block an unchanged
  // zone just because it is an alias outside Intl's canonical list.
  if (accepted && candidate === accepted) return undefined
  return SELECTED_TIMEZONES.includes(candidate)
    ? undefined
    : t('profilePage.timezoneInvalid')
}

/**
 * Account profile (plan 85 / ADR-0081): identity, about, regional timezone and
 * ordered links for the signed-in person. Study profiles (AI data workspaces)
 * are a separate, unrelated surface. Settings → Account owns sessions,
 * password and deletion.
 */
export function ProfilePage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['me-profile'],
    queryFn: getMyProfile,
    staleTime: 60_000,
  })
  const [draft, setDraft] = useState<ProfileDraft | null>(null)
  const [errors, setErrors] = useState<ProfileErrors>(blankErrors)
  const [saved, setSaved] = useState(false)
  const [focusUrlIndex, setFocusUrlIndex] = useState<number | null>(null)
  const urlRefs = useRef<Array<HTMLInputElement | null>>([])
  const addButtonRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    if (query.data) {
      setDraft(toDraft(query.data))
    }
  }, [query.data])

  useEffect(() => {
    if (focusUrlIndex !== null) {
      urlRefs.current[focusUrlIndex]?.focus()
      setFocusUrlIndex(null)
    }
  }, [focusUrlIndex])

  const save = useMutation({
    mutationFn: (patch: UserProfilePatch) => patchMyProfile(patch),
    onSuccess: (profile) => {
      queryClient.setQueryData(['me-profile'], profile)
      setDraft(toDraft(profile))
      setErrors(blankErrors())
      setSaved(true)
      void queryClient.invalidateQueries({ queryKey: ['me-profile'] })
    },
  })

  const [avatarBusy, setAvatarBusy] = useState(false)
  const [avatarError, setAvatarError] = useState<string | null>(null)
  const [avatarStatus, setAvatarStatus] = useState<string | null>(null)

  const uploadAvatar = async (file: File) => {
    setAvatarStatus(null)
    if (!isAvatarMimeType(file.type)) {
      setAvatarError(t('profilePage.avatarErrorType'))
      return
    }
    if (file.size > MAX_AVATAR_BYTES) {
      setAvatarError(t('profilePage.avatarErrorSize', { max: MAX_AVATAR_MB }))
      return
    }
    setAvatarError(null)
    setAvatarBusy(true)
    try {
      const profile = await putMyAvatar(file)
      queryClient.setQueryData(['me-profile'], profile)
      await queryClient.invalidateQueries({ queryKey: ['me-profile'] })
      setAvatarStatus(t('profilePage.avatarUploaded'))
    } catch (err) {
      setAvatarError(avatarErrorMessage(err, t))
    } finally {
      setAvatarBusy(false)
    }
  }

  const handleAvatarFiles = (files: File[]) => {
    const file = files[0]
    if (file) void uploadAvatar(file)
  }

  const removeAvatar = async () => {
    setAvatarStatus(null)
    setAvatarError(null)
    setAvatarBusy(true)
    try {
      const profile = await deleteMyAvatar()
      queryClient.setQueryData(['me-profile'], profile)
      await queryClient.invalidateQueries({ queryKey: ['me-profile'] })
      setAvatarStatus(t('profilePage.avatarRemoved'))
    } catch (err) {
      setAvatarError(avatarErrorMessage(err, t))
    } finally {
      setAvatarBusy(false)
    }
  }

  const updateDraft = (update: (current: ProfileDraft) => ProfileDraft) => {
    setSaved(false)
    setDraft((current) => (current ? update(current) : current))
  }

  const addLink = () => {
    if (!draft || draft.links.length >= MAX_PROFILE_LINKS) return
    const index = draft.links.length
    updateDraft((current) => ({
      ...current,
      links: [...current.links, { kind: 'other', url: '', label: '' }],
    }))
    setFocusUrlIndex(index)
  }

  const removeLink = (index: number) => {
    updateDraft((current) => ({
      ...current,
      links: current.links.filter((_, at) => at !== index),
    }))
    setErrors(blankErrors())
    addButtonRef.current?.focus()
  }

  const moveLink = (index: number, direction: 'up' | 'down') => {
    if (!draft) return
    const target = direction === 'up' ? index - 1 : index + 1
    if (target < 0 || target >= draft.links.length) return
    updateDraft((current) => {
      const links = [...current.links]
      const [moved] = links.splice(index, 1)
      links.splice(target, 0, moved)
      return { ...current, links }
    })
    // Focus follows the moved row: target its URL input, which is never
    // disabled (a boundary move button would be).
    setFocusUrlIndex(target)
  }

  const updateLink = (index: number, patch: Partial<LinkDraft>) => {
    updateDraft((current) => ({
      ...current,
      links: current.links.map((link, at) =>
        at === index ? { ...link, ...patch } : link,
      ),
    }))
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!draft || save.isPending) return
    const nextErrors: ProfileErrors = { links: {} }
    const displayName = draft.displayName.trim()
    const fullName = draft.fullName.trim()
    if (displayName.length > MAX_DISPLAY_NAME) {
      nextErrors.displayName = t('profilePage.displayNameTooLong')
    }
    if (fullName.length > MAX_FULL_NAME) {
      nextErrors.fullName = t('profilePage.fullNameTooLong')
    }
    if (draft.bio.length > MAX_BIO) {
      nextErrors.bio = t('profilePage.bioTooLong')
    }
    const nextTimezoneError = timezoneError(
      draft.timezone,
      t,
      query.data?.timezone,
    )
    if (nextTimezoneError) nextErrors.timezone = nextTimezoneError
    draft.links.forEach((link, index) => {
      const linkErrors: LinkErrors = {}
      if (!isHttpUrl(link.url)) linkErrors.url = t('profilePage.linkUrlInvalid')
      if (link.label.length > MAX_LINK_LABEL) {
        linkErrors.label = t('profilePage.linkLabelInvalid')
      }
      if (Object.keys(linkErrors).length > 0) nextErrors.links[index] = linkErrors
    })
    setErrors(nextErrors)
    if (hasErrors(nextErrors)) return
    save.mutate({
      displayName: displayName.length > 0 ? displayName : null,
      full_name: fullName,
      bio: draft.bio,
      timezone: draft.timezone.trim().length > 0 ? draft.timezone.trim() : null,
      links: draft.links.map((link) => ({
        kind: link.kind,
        url: link.url.trim(),
        label: link.label.trim(),
      })),
    })
  }

  const header = (
    <div className="mb-4">
      <h1 className="text-xl font-semibold">{t('profilePage.title')}</h1>
      <p className="text-muted-foreground text-sm">{t('profilePage.subtitle')}</p>
    </div>
  )

  if (query.isPending) {
    return (
      <div
        className="mx-auto w-full max-w-3xl p-4 sm:p-6"
        aria-busy="true"
        aria-live="polite"
      >
        {header}
        <div className="space-y-4">
          <div className="bg-subtle h-44 w-full animate-pulse rounded-lg" />
          <div className="bg-subtle h-36 w-full animate-pulse rounded-lg" />
          <div className="bg-subtle h-28 w-full animate-pulse rounded-lg" />
        </div>
        <p className="sr-only">{t('profilePage.loading')}</p>
      </div>
    )
  }

  if (query.isError) {
    const unauthorized =
      query.error instanceof ApiError && query.error.status === 401
    return (
      <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
        {header}
        <Card>
          <CardContent className="space-y-3 pt-6">
            <ErrorBanner
              message={
                unauthorized
                  ? t('profilePage.unauthorized')
                  : t('profilePage.loadError')
              }
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void query.refetch()}
            >
              {t('profilePage.retry')}
            </Button>
          </CardContent>
        </Card>
      </div>
    )
  }

  if (!draft) {
    return (
      <div className="mx-auto w-full max-w-3xl p-4 sm:p-6" aria-busy="true">
        {header}
        <p className="text-muted-foreground text-sm">{t('profilePage.loading')}</p>
      </div>
    )
  }

  const profile = query.data
  const avatarUrl = avatarSrc(profile)
  const avatarName =
    draft.displayName.trim() || draft.fullName.trim() || profile?.email || ''
  const linkErrors = errors.links
  const saveUnauthorized =
    save.error instanceof ApiError && save.error.status === 401
  const saveMessage = save.isError
    ? saveUnauthorized
      ? t('profilePage.unauthorized')
      : t('profilePage.saveError')
    : null
  const atLinkLimit = draft.links.length >= MAX_PROFILE_LINKS

  return (
    <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
      {header}
      {/* Outside the profile form by design (plan 86): the upload control owns
          its own file input and must never submit the identity form. */}
      <div className="border-border mb-4 rounded-lg border p-3">
        <AvatarUpload
          avatarUrl={avatarUrl}
          name={avatarName}
          initials={initials(
            draft.displayName.trim() || draft.fullName,
            profile?.email ?? '',
          )}
          busy={avatarBusy}
          error={avatarError}
          status={avatarStatus}
          onFiles={handleAvatarFiles}
          onRemove={() => void removeAvatar()}
        />
      </div>
      <form
        aria-label={t('profilePage.formLabel')}
        noValidate
        onSubmit={submit}
        className="space-y-4"
      >
        <h2 className="sr-only">{t('profilePage.formLabel')}</h2>
        {hasErrors(errors) ? (
          <p role="alert" className="text-danger text-sm">
            {t('profilePage.validationSummary')}
          </p>
        ) : null}

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('profilePage.identityTitle')}</CardTitle>
            <CardDescription>{t('profilePage.identityDescription')}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label htmlFor="profile-display-name" className="text-sm font-medium">
                  {t('profilePage.displayName')}
                </label>
                <input
                  id="profile-display-name"
                  className="bg-app border-border w-full rounded-md border px-3 py-2 text-sm"
                  value={draft.displayName}
                  maxLength={MAX_DISPLAY_NAME}
                  disabled={save.isPending}
                  aria-invalid={Boolean(errors.displayName)}
                  aria-describedby={
                    errors.displayName
                      ? 'profile-display-name-hint profile-display-name-error'
                      : 'profile-display-name-hint'
                  }
                  onChange={(event) =>
                    updateDraft((current) => ({
                      ...current,
                      displayName: event.target.value,
                    }))
                  }
                />
                <p id="profile-display-name-hint" className="text-muted-foreground text-xs">
                  {t('profilePage.displayNameHint')}
                </p>
                {errors.displayName ? (
                  <p
                    id="profile-display-name-error"
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {errors.displayName}
                  </p>
                ) : null}
              </div>

              <div className="space-y-1.5">
                <label htmlFor="profile-full-name" className="text-sm font-medium">
                  {t('profilePage.fullName')}
                </label>
                <input
                  id="profile-full-name"
                  className="bg-app border-border w-full rounded-md border px-3 py-2 text-sm"
                  value={draft.fullName}
                  maxLength={MAX_FULL_NAME}
                  disabled={save.isPending}
                  aria-invalid={Boolean(errors.fullName)}
                  aria-describedby={
                    errors.fullName
                      ? 'profile-full-name-hint profile-full-name-error'
                      : 'profile-full-name-hint'
                  }
                  onChange={(event) =>
                    updateDraft((current) => ({
                      ...current,
                      fullName: event.target.value,
                    }))
                  }
                />
                <p id="profile-full-name-hint" className="text-muted-foreground text-xs">
                  {t('profilePage.fullNameHint')}
                </p>
                {draft.fullName.trim().length === 0 ? (
                  <p className="text-muted-foreground text-xs">
                    {t('profilePage.fullNameFallback')}
                  </p>
                ) : null}
                {errors.fullName ? (
                  <p
                    id="profile-full-name-error"
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {errors.fullName}
                  </p>
                ) : null}
              </div>
            </div>

            <dl className="grid gap-3 sm:grid-cols-2">
              <div>
                <dt className="text-muted-foreground text-xs font-medium">
                  {t('profilePage.email')}
                </dt>
                <dd className="truncate text-sm">
                  {profile?.email || t('profilePage.notSet')}
                </dd>
              </div>
            </dl>

            <p className="text-muted-foreground text-xs">{t('profilePage.accountHint')}</p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('profilePage.aboutTitle')}</CardTitle>
            <CardDescription>{t('profilePage.aboutDescription')}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1.5">
            <label htmlFor="profile-bio" className="text-sm font-medium">
              {t('profilePage.bio')}
            </label>
            <textarea
              id="profile-bio"
              className="bg-app border-border min-h-28 w-full rounded-md border px-3 py-2 text-sm"
              value={draft.bio}
              maxLength={MAX_BIO}
              disabled={save.isPending}
              placeholder={t('profilePage.bioPlaceholder')}
              aria-invalid={Boolean(errors.bio)}
              aria-describedby={
                errors.bio
                  ? 'profile-bio-hint profile-bio-error'
                  : 'profile-bio-hint'
              }
              onChange={(event) =>
                updateDraft((current) => ({ ...current, bio: event.target.value }))
              }
            />
            <p id="profile-bio-hint" className="text-muted-foreground text-xs">
              {t('profilePage.bioCounter', {
                count: draft.bio.length,
                max: MAX_BIO,
              })}
            </p>
            {errors.bio ? (
              <p id="profile-bio-error" role="alert" className="text-danger text-xs">
                {errors.bio}
              </p>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('profilePage.regionalTitle')}</CardTitle>
            <CardDescription>{t('profilePage.regionalDescription')}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1.5">
            {TIMEZONE_OPTIONS.length > 0 ? (
              <Combobox
                id="profile-timezone"
                label={t('profilePage.timezone')}
                options={TIMEZONE_OPTIONS}
                value={draft.timezone}
                onChange={(value) =>
                  updateDraft((current) => ({ ...current, timezone: value }))
                }
                placeholder={t('profilePage.timezonePlaceholder')}
                searchPlaceholder={t('profilePage.timezoneSearch')}
                searchLabel={t('profilePage.timezoneSearch')}
                emptyLabel={t('profilePage.timezoneEmpty')}
                clearable
                clearLabel={t('profilePage.timezoneClear')}
                disabled={save.isPending}
                error={errors.timezone}
              />
            ) : (
              <>
                <label htmlFor="profile-timezone" className="text-sm font-medium">
                  {t('profilePage.timezone')}
                </label>
                <input
                  id="profile-timezone"
                  className="bg-app border-border w-full rounded-md border px-3 py-2 text-sm"
                  value={draft.timezone}
                  maxLength={64}
                  disabled={save.isPending}
                  placeholder={t('profilePage.timezonePlaceholder')}
                  aria-invalid={Boolean(errors.timezone)}
                  aria-describedby={
                    errors.timezone
                      ? 'profile-timezone-hint profile-timezone-error'
                      : 'profile-timezone-hint'
                  }
                  onChange={(event) =>
                    updateDraft((current) => ({
                      ...current,
                      timezone: event.target.value,
                    }))
                  }
                />
                {errors.timezone ? (
                  <p
                    id="profile-timezone-error"
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {errors.timezone}
                  </p>
                ) : null}
              </>
            )}
            <p id="profile-timezone-hint" className="text-muted-foreground text-xs">
              {t('profilePage.timezoneHint')}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('profilePage.linksTitle')}</CardTitle>
            <CardDescription>{t('profilePage.linksDescription')}</CardDescription>
          </CardHeader>
          <CardContent>
            <fieldset className="space-y-3">
              <legend className="text-sm font-medium">{t('profilePage.linksTitle')}</legend>
              {draft.links.length === 0 ? (
                <p className="text-muted-foreground text-sm">
                  {t('profilePage.linksEmpty')}
                </p>
              ) : (
                <ol className="space-y-4">
                  {draft.links.map((link, index) => {
                    const rowErrors = linkErrors[index] ?? {}
                    return (
                      <li
                        key={index}
                        className="border-border rounded-lg border p-3"
                      >
                        <div className="grid gap-3 sm:grid-cols-[minmax(0,10rem)_minmax(0,1fr)]">
                          <Combobox
                            id={`profile-link-kind-${index}`}
                            label={`${t('profilePage.linkKind')} ${index + 1}`}
                            options={PROFILE_LINK_KINDS.map((kind) => ({
                              value: kind,
                              label: t(`profilePage.linkKinds.${kind}`),
                            }))}
                            value={link.kind}
                            onChange={(value) =>
                              updateLink(index, { kind: linkKind(value) })
                            }
                            disabled={save.isPending}
                          />
                          <div className="space-y-1.5">
                            <label
                              htmlFor={`profile-link-url-${index}`}
                              className="text-sm font-medium"
                            >
                              {t('profilePage.linkUrl')}
                              <span className="sr-only"> {index + 1}</span>
                            </label>
                            <input
                              id={`profile-link-url-${index}`}
                              ref={(element) => {
                                urlRefs.current[index] = element
                              }}
                              type="url"
                              inputMode="url"
                              className="bg-app border-border w-full rounded-md border px-3 py-2 text-sm"
                              value={link.url}
                              maxLength={MAX_LINK_URL}
                              disabled={save.isPending}
                              aria-invalid={Boolean(rowErrors.url)}
                              aria-describedby={
                                rowErrors.url
                                  ? `profile-link-url-error-${index}`
                                  : undefined
                              }
                              onChange={(event) =>
                                updateLink(index, { url: event.target.value })
                              }
                            />
                            {rowErrors.url ? (
                              <p
                                id={`profile-link-url-error-${index}`}
                                role="alert"
                                className="text-danger text-xs"
                              >
                                {rowErrors.url}
                              </p>
                            ) : null}
                          </div>
                        </div>
                        <div className="mt-3 flex flex-wrap items-end gap-2">
                          <div className="min-w-0 flex-1 space-y-1.5">
                            <label
                              htmlFor={`profile-link-label-${index}`}
                              className="text-sm font-medium"
                            >
                              {t('profilePage.linkLabel')}
                              <span className="sr-only"> {index + 1}</span>
                            </label>
                            <input
                              id={`profile-link-label-${index}`}
                              className="bg-app border-border w-full rounded-md border px-3 py-2 text-sm"
                              value={link.label}
                              maxLength={MAX_LINK_LABEL}
                              disabled={save.isPending}
                              aria-invalid={Boolean(rowErrors.label)}
                              aria-describedby={
                                rowErrors.label
                                  ? `profile-link-label-error-${index}`
                                  : undefined
                              }
                              onChange={(event) =>
                                updateLink(index, { label: event.target.value })
                              }
                            />
                            {rowErrors.label ? (
                              <p
                                id={`profile-link-label-error-${index}`}
                                role="alert"
                                className="text-danger text-xs"
                              >
                                {rowErrors.label}
                              </p>
                            ) : null}
                          </div>
                          <div className="flex items-center gap-1">
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              disabled={save.isPending || index === 0}
                              aria-label={t('profilePage.linkMoveUp', {
                                index: index + 1,
                              })}
                              onClick={() => moveLink(index, 'up')}
                            >
                              <ArrowUp className="size-4" aria-hidden />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              disabled={
                                save.isPending ||
                                index === draft.links.length - 1
                              }
                              aria-label={t('profilePage.linkMoveDown', {
                                index: index + 1,
                              })}
                              onClick={() => moveLink(index, 'down')}
                            >
                              <ArrowDown className="size-4" aria-hidden />
                            </Button>
                          </div>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={save.isPending}
                            aria-label={t('profilePage.linkRemove', {
                              index: index + 1,
                            })}
                            onClick={() => removeLink(index)}
                          >
                            <Trash2 className="size-4" aria-hidden />
                            {t('common.remove')}
                          </Button>
                        </div>
                      </li>
                    )
                  })}
                </ol>
              )}
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  ref={addButtonRef}
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={atLinkLimit || save.isPending}
                  onClick={addLink}
                >
                  <Plus className="size-4" aria-hidden />
                  {t('profilePage.linkAdd')}
                </Button>
                {atLinkLimit ? (
                  <p className="text-muted-foreground text-xs">
                    {t('profilePage.linkMax', { max: MAX_PROFILE_LINKS })}
                  </p>
                ) : null}
              </div>
            </fieldset>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">{t('profilePage.accountTitle')}</CardTitle>
            <CardDescription>{t('profilePage.accountDescription')}</CardDescription>
          </CardHeader>
          <CardContent>
            <Button asChild variant="outline" size="sm">
              <Link to="/settings" search={{ tab: 'account' }}>
                <UserRound className="size-4" aria-hidden />
                {t('profilePage.accountAction')}
              </Link>
            </Button>
          </CardContent>
        </Card>

        {saveMessage ? <ErrorBanner message={saveMessage} /> : null}

        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? (
              <>
                <Spinner className="size-4" aria-hidden />
                {t('profilePage.saving')}
              </>
            ) : (
              <>
                <Save className="size-4" aria-hidden />
                {t('profilePage.save')}
              </>
            )}
          </Button>
          {saved ? (
            <p role="status" className="text-muted-foreground text-sm">
              {t('profilePage.saved')}
            </p>
          ) : null}
          <span className="text-muted-foreground inline-flex items-center gap-1 text-xs">
            <Link2 className="size-3" aria-hidden />
            {t('profilePage.formHint')}
          </span>
        </div>
      </form>
    </div>
  )
}
