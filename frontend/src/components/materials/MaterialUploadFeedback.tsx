import { useTranslation } from 'react-i18next'

import { NotebookUploadWarningDialog } from '@/components/materials/NotebookUploadWarningDialog'
import {
  NOTEBOOK_UPLOAD_WARNING_CODE,
  type MaterialUploadController,
} from '@/components/materials/materialUpload'
import { cn } from '@/lib/utils'

export function MaterialUploadFeedback({
  upload,
  className,
}: {
  upload: MaterialUploadController
  className?: string
}) {
  const { t } = useTranslation()
  const warnings =
    upload.warnings.length > 0 ? (
      <p
        className={cn('text-warning text-xs', className)}
        role="status"
        data-testid="upload-warning"
      >
        {upload.warnings
          .slice(0, 3)
          .map((warning) =>
            warning.code === 'transcribe_size_exceeded'
              ? t('library.transcribeSizeWarning', {
                  name: warning.name,
                  limit: warning.limitMb ?? 25,
                })
              : warning.code === NOTEBOOK_UPLOAD_WARNING_CODE
                ? t('library.notebookWholeFileUploadWarning', {
                    name: warning.name,
                  })
                : warning.code,
          )
          .join(' · ')}
      </p>
    ) : null

  const errors =
    upload.errors.length > 0 ? (
      <p
        className={cn('text-danger text-xs', className)}
        role="alert"
        data-testid="upload-error"
      >
        {upload.errors
          .slice(0, 3)
          .map((error) =>
            error.reason === 'unsupported_type'
              ? t('library.uploadUnsupportedType', {
                  name: error.name,
                  suffix: error.suffix,
                })
              : error.reason === 'feature_disabled'
                ? t('library.uploadFeatureDisabled', { name: error.name })
                : t('library.uploadFailedName', { name: error.name }),
          )
          .join(' · ')}
        {upload.errors.length > 3
          ? ` ${t('library.uploadFailedMore', {
              count: upload.errors.length - 3,
            })}`
          : ''}
      </p>
    ) : null

  const notebookNames =
    upload.notebookConfirmation?.notebookNames ??
    upload.notebookConfirmation?.items
      .filter((item) => item.file.name.toLowerCase().endsWith('.ipynb'))
      .map((item) => item.file.name) ??
    []

  return (
    <>
      {warnings}
      {errors}
      <NotebookUploadWarningDialog
        open={upload.notebookConfirmation != null}
        notebookNames={notebookNames}
        onCancel={() => upload.cancelNotebookUpload?.()}
        onContinue={() => {
          void upload.confirmNotebookUpload?.()
        }}
      />
    </>
  )
}
