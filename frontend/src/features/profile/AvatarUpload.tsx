import { UploadDropzone } from '@neuronection/assistant-ui'
import { Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { AVATAR_ACCEPT, MAX_AVATAR_MB } from '@/lib/api/profile'

type AvatarUploadProps = {
  avatarUrl: string | null
  name: string
  initials: string
  busy: boolean
  disabled?: boolean
  error: string | null
  status: string | null
  onFiles: (files: File[]) => void
  onRemove: () => void
}

/**
 * Local avatar wrapper (plan 86 H1b): the library `UploadDropzone` is
 * presentational and has no preview/remove/error, so this adds the 48 px
 * preview with an initials fallback, a remove action and live status. The
 * hidden file input and the remove button are both keyboard reachable.
 */
export function AvatarUpload({
  avatarUrl,
  name,
  initials,
  busy,
  disabled = false,
  error,
  status,
  onFiles,
  onRemove,
}: AvatarUploadProps) {
  const { t } = useTranslation()
  const [failedUrl, setFailedUrl] = useState<string | null>(null)
  const showImage = Boolean(avatarUrl) && failedUrl !== avatarUrl

  useEffect(() => {
    setFailedUrl(null)
  }, [avatarUrl])

  return (
    <div
      className="flex items-start gap-3"
      role="group"
      aria-label={t('profilePage.avatarLabel')}
    >
      <span className="border-border bg-subtle block size-12 shrink-0 overflow-hidden rounded-full border">
        {showImage ? (
          <img
            src={avatarUrl ?? undefined}
            alt={t('profilePage.avatarAlt', { name })}
            className="size-full object-cover"
            onError={() => setFailedUrl(avatarUrl)}
          />
        ) : (
          <span
            aria-hidden
            className="text-foreground flex size-full items-center justify-center text-sm font-semibold"
          >
            {initials || '?'}
          </span>
        )}
      </span>
      <div className="min-w-0 flex-1 space-y-1.5">
        <UploadDropzone
          variant="row"
          accept={AVATAR_ACCEPT}
          multiple={false}
          uploading={busy}
          disabled={disabled}
          label={
            avatarUrl
              ? t('profilePage.avatarReplace')
              : t('profilePage.avatarChoose')
          }
          browseLabel={t('profilePage.avatarUploading')}
          folderLabel={t('profilePage.avatarDrop')}
          hint={t('profilePage.avatarHint', { max: MAX_AVATAR_MB })}
          onFiles={onFiles}
        />
        {avatarUrl ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={busy || disabled}
            onClick={onRemove}
          >
            <Trash2 className="size-4" aria-hidden />
            {t('profilePage.avatarRemove')}
          </Button>
        ) : null}
        {error ? (
          <p role="alert" className="text-danger text-xs">
            {error}
          </p>
        ) : null}
        {status ? (
          <p role="status" className="text-muted-foreground text-xs">
            {status}
          </p>
        ) : null}
      </div>
    </div>
  )
}
