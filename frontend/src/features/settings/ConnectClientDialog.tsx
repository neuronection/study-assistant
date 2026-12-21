import { Loader2 } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import {
  Modal,
  ModalContent,
  ModalDescription,
  ModalHeader,
  ModalTitle,
} from '@/components/ui/modal'
import {
  MCP_CLIENT_KINDS,
  type McpClientKind,
  type McpPairRequest,
  type McpScope,
  type McpServerDescriptor,
} from '@/lib/api'
import { ConnectedClientsErrorPanel } from './ConnectedClientsErrorPanel'
import {
  clientKindLabel,
  CONNECTED_CLIENTS_DIALOG_CLASS,
  parseAllowlistInput,
  validateClientId,
  validateClientLabel,
  type ConnectedClientsErrorInfo,
} from './connectedClients'

interface Props {
  pending: boolean
  error: ConnectedClientsErrorInfo | null
  descriptor: McpServerDescriptor | null
  descriptorStatus: 'loading' | 'error' | 'ready'
  onClose: () => void
  onSubmit: (request: McpPairRequest) => void
}

type FieldErrors = {
  clientId?: 'required' | 'invalid'
  label?: 'invalid'
  courses?: 'invalid' | 'duplicate'
  nodes?: 'invalid' | 'duplicate'
  scopes?: 'required'
}

const inputClass =
  'bg-surface border-border focus-visible:outline-ring min-h-11 w-full rounded-md border px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-60'
const checkboxLabelClass =
  'flex min-h-11 items-center gap-2 text-sm'

export function ConnectClientDialog({
  pending,
  error,
  descriptor,
  descriptorStatus,
  onClose,
  onSubmit,
}: Props) {
  const { t } = useTranslation()
  const baseId = useId()
  const clientIdInputId = `${baseId}-client-id`
  const clientLabelInputId = `${baseId}-client-label`
  const clientKindInputId = `${baseId}-client-kind`
  const coursesInputId = `${baseId}-courses`
  const nodesInputId = `${baseId}-nodes`
  const limitHintId = `${baseId}-limit-hint`
  const remoteHintId = `${baseId}-remote-hint`
  const scopesHintId = `${baseId}-scopes-hint`
  const scopesErrorId = `${baseId}-scopes-error`
  const stageDisclosureId = `${baseId}-stage-disclosure`
  const localTabId = `${baseId}-local-tab`
  const remoteTabId = `${baseId}-remote-tab`
  const localPanelId = `${baseId}-local-panel`

  const [clientId, setClientId] = useState('')
  const [clientLabel, setClientLabel] = useState('')
  const [clientKind, setClientKind] = useState<McpClientKind>('harness')
  const [readScope, setReadScope] = useState(true)
  const [stageScope, setStageScope] = useState(false)
  const [proposeScope, setProposeScope] = useState(false)
  const [coursesText, setCoursesText] = useState('')
  const [nodesText, setNodesText] = useState('')
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})

  const remoteCopy =
    descriptorStatus === 'ready' && descriptor !== null
      ? descriptor.remote_enabled
        ? t('settings.connectedClients.remoteUnavailable')
        : t('settings.connectedClients.remoteOff')
      : descriptorStatus === 'error'
        ? t('settings.connectedClients.remoteUnknown')
        : t('settings.connectedClients.remoteChecking')

  const stageEnabled =
    descriptorStatus === 'ready' && descriptor?.stage_enabled === true
  const stageAvailable =
    stageEnabled && descriptor?.stage_platform_supported === true
  const stagePlatformUnsupported =
    stageEnabled && descriptor?.stage_platform_supported !== true

  const clientIdError =
    fieldErrors.clientId === 'required'
      ? t('settings.connectedClients.pairIdRequired')
      : fieldErrors.clientId === 'invalid'
        ? t('settings.connectedClients.pairIdInvalid')
        : null
  const clientLabelError =
    fieldErrors.label === 'invalid'
      ? t('settings.connectedClients.pairLabelInvalid')
      : null
  const coursesError =
    fieldErrors.courses === 'duplicate'
      ? t('settings.connectedClients.pairAllowlistDuplicate')
      : fieldErrors.courses === 'invalid'
        ? t('settings.connectedClients.pairAllowlistInvalid')
        : null
  const nodesError =
    fieldErrors.nodes === 'duplicate'
      ? t('settings.connectedClients.pairAllowlistDuplicate')
      : fieldErrors.nodes === 'invalid'
        ? t('settings.connectedClients.pairAllowlistInvalid')
        : null
  const scopesError =
    fieldErrors.scopes === 'required'
      ? t('settings.connectedClients.pairScopesRequired')
      : null

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (pending) return
    const clientIdIssue = validateClientId(clientId)
    const labelIssue = validateClientLabel(clientLabel)
    const courses = parseAllowlistInput(coursesText)
    const nodes = parseAllowlistInput(nodesText)
    const selectedScopes: McpScope[] = []
    if (readScope) selectedScopes.push('study.read')
    if (stageAvailable && stageScope) selectedScopes.push('study.stage')
    if (proposeScope) selectedScopes.push('study.propose')
    if (
      clientIdIssue ||
      labelIssue ||
      courses.error ||
      nodes.error ||
      selectedScopes.length === 0
    ) {
      setFieldErrors({
        clientId: clientIdIssue ?? undefined,
        label: labelIssue ?? undefined,
        courses: courses.error ?? undefined,
        nodes: nodes.error ?? undefined,
        scopes: selectedScopes.length === 0 ? 'required' : undefined,
      })
      return
    }
    setFieldErrors({})
    const request: McpPairRequest = {
      client_id: clientId.trim(),
      client_kind: clientKind,
      client_label: clientLabel.trim() || null,
      scopes: selectedScopes,
      allowed_course_ids: courses.ids,
      allowed_node_ids: nodes.ids,
      ttl_seconds: 300,
    }
    onSubmit(request)
  }

  return (
    <Modal
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose()
      }}
    >
      <ModalContent
        size="md"
        closeLabel={t('common.close')}
        className={CONNECTED_CLIENTS_DIALOG_CLASS}
        data-testid="connect-client-dialog"
      >
        <ModalHeader>
          <ModalTitle className="text-base">
            {t('settings.connectedClients.pairTitle')}
          </ModalTitle>
          <ModalDescription>
            {t('settings.connectedClients.pairDescription')}
          </ModalDescription>
        </ModalHeader>
        <div className="space-y-4 px-6 pb-6">
          <div
            role="tablist"
            aria-label={t('settings.connectedClients.modeTabsLabel')}
            className="flex flex-wrap gap-2"
          >
            <button
              type="button"
              role="tab"
              id={localTabId}
              aria-selected="true"
              aria-controls={localPanelId}
              className="border-primary bg-subtle focus-visible:outline-ring min-h-11 rounded-md border px-3 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-2"
            >
              {t('settings.connectedClients.localTab')}
            </button>
            <button
              type="button"
              role="tab"
              id={remoteTabId}
              aria-selected="false"
              aria-disabled="true"
              aria-describedby={remoteHintId}
              disabled
              className="border-border text-muted-foreground focus-visible:outline-ring min-h-11 cursor-not-allowed rounded-md border px-3 text-xs font-medium opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2"
            >
              {t('settings.connectedClients.remoteTab')}
            </button>
          </div>
          <p
            id={remoteHintId}
            data-testid="connected-clients-remote-hint"
            className="text-muted-foreground text-xs"
          >
            {remoteCopy}
          </p>

          <section
            role="tabpanel"
            id={localPanelId}
            aria-labelledby={localTabId}
            className="space-y-4"
          >
            <p className="text-muted-foreground text-xs">
              {t('settings.connectedClients.disclosure')}
            </p>
            {descriptor?.command ? (
              <div className="bg-subtle border-border space-y-1 rounded-md border p-3">
                <p className="text-muted-foreground text-xs font-medium">
                  {t('settings.connectedClients.localCommandLabel')}
                </p>
                <code
                  dir="ltr"
                  className="block font-mono text-xs break-all select-all"
                >
                  {descriptor.command}
                </code>
              </div>
            ) : null}

            {error ? <ConnectedClientsErrorPanel info={error} context="pair" /> : null}

            <form className="space-y-4" onSubmit={submit} noValidate>
              <div className="space-y-1">
                <label
                  htmlFor={clientIdInputId}
                  className="text-xs font-medium"
                >
                  {t('settings.connectedClients.pairClientId')}
                </label>
                <input
                  id={clientIdInputId}
                  className={inputClass}
                  value={clientId}
                  onChange={(event) => {
                    setClientId(event.target.value)
                    if (fieldErrors.clientId) {
                      setFieldErrors((prev) => ({ ...prev, clientId: undefined }))
                    }
                  }}
                  placeholder={t('settings.connectedClients.pairClientIdPlaceholder')}
                  maxLength={200}
                  aria-required="true"
                  aria-invalid={clientIdError ? true : undefined}
                  aria-describedby={clientIdError ? `${baseId}-client-id-error` : undefined}
                  disabled={pending}
                  autoComplete="off"
                  spellCheck={false}
                />
                {clientIdError ? (
                  <p
                    id={`${baseId}-client-id-error`}
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {clientIdError}
                  </p>
                ) : null}
              </div>

              <div className="space-y-1">
                <label
                  htmlFor={clientLabelInputId}
                  className="text-xs font-medium"
                >
                  {t('settings.connectedClients.pairLabel')}
                </label>
                <input
                  id={clientLabelInputId}
                  className={inputClass}
                  value={clientLabel}
                  onChange={(event) => {
                    setClientLabel(event.target.value)
                    if (fieldErrors.label) {
                      setFieldErrors((prev) => ({ ...prev, label: undefined }))
                    }
                  }}
                  placeholder={t('settings.connectedClients.pairLabelPlaceholder')}
                  maxLength={200}
                  aria-invalid={clientLabelError ? true : undefined}
                  aria-describedby={clientLabelError ? `${baseId}-label-error` : undefined}
                  disabled={pending}
                  autoComplete="off"
                />
                {clientLabelError ? (
                  <p
                    id={`${baseId}-label-error`}
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {clientLabelError}
                  </p>
                ) : null}
              </div>

              <div className="space-y-1">
                <label
                  htmlFor={clientKindInputId}
                  className="text-xs font-medium"
                >
                  {t('settings.connectedClients.pairKind')}
                </label>
                <select
                  id={clientKindInputId}
                  className={inputClass}
                  value={clientKind}
                  onChange={(event) =>
                    setClientKind(event.target.value as McpClientKind)
                  }
                  disabled={pending}
                >
                  {MCP_CLIENT_KINDS.map((kind) => (
                    <option key={kind} value={kind}>
                      {clientKindLabel(kind, t)}
                    </option>
                  ))}
                </select>
              </div>

              <fieldset
                className="space-y-1"
                aria-describedby={
                  scopesError
                    ? `${scopesErrorId} ${scopesHintId}`
                    : stageAvailable
                      ? `${scopesHintId} ${stageDisclosureId}`
                      : scopesHintId
                }
              >
                <legend className="text-xs font-medium">
                  {t('settings.connectedClients.pairScopes')}
                </legend>
                <label className={checkboxLabelClass}>
                  <input
                    type="checkbox"
                    className="size-4"
                    checked={readScope}
                    onChange={(event) => {
                      setReadScope(event.target.checked)
                      if (fieldErrors.scopes) {
                        setFieldErrors((prev) => ({ ...prev, scopes: undefined }))
                      }
                    }}
                    disabled={pending}
                    aria-invalid={scopesError ? true : undefined}
                  />
                  <span>{t('settings.connectedClients.scopeRead')}</span>
                </label>
                {stageAvailable ? (
                  <label className={checkboxLabelClass}>
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={stageScope}
                      onChange={(event) => {
                        setStageScope(event.target.checked)
                        if (fieldErrors.scopes) {
                          setFieldErrors((prev) => ({ ...prev, scopes: undefined }))
                        }
                      }}
                      disabled={pending}
                      aria-invalid={scopesError ? true : undefined}
                      aria-describedby={stageDisclosureId}
                    />
                    <span>{t('settings.connectedClients.scopeStage')}</span>
                  </label>
                ) : stagePlatformUnsupported ? (
                  <p
                    data-testid="connected-clients-stage-unsupported"
                    className="text-muted-foreground text-xs"
                    role="status"
                  >
                    {t('selections.errors.platformUnsupported.title')}
                  </p>
                ) : null}
                <label className={checkboxLabelClass}>
                  <input
                    type="checkbox"
                    className="size-4"
                    checked={proposeScope}
                    onChange={(event) => {
                      setProposeScope(event.target.checked)
                      if (fieldErrors.scopes) {
                        setFieldErrors((prev) => ({ ...prev, scopes: undefined }))
                      }
                    }}
                    disabled={pending}
                    aria-invalid={scopesError ? true : undefined}
                  />
                  <span>{t('settings.connectedClients.scopePropose')}</span>
                </label>
                {scopesError ? (
                  <p
                    id={scopesErrorId}
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {scopesError}
                  </p>
                ) : null}
                {stageAvailable ? (
                  <p id={stageDisclosureId} className="text-muted-foreground text-xs">
                    {t('settings.connectedClients.scopeStageDisclosure')}
                  </p>
                ) : null}
                <p id={scopesHintId} className="text-muted-foreground text-xs">
                  {t('settings.connectedClients.pairScopesHint')}
                </p>
              </fieldset>

              <div className="space-y-1">
                <label htmlFor={coursesInputId} className="text-xs font-medium">
                  {t('settings.connectedClients.pairAllowedCourses')}
                </label>
                <input
                  id={coursesInputId}
                  className={inputClass}
                  value={coursesText}
                  onChange={(event) => {
                    setCoursesText(event.target.value)
                    if (fieldErrors.courses) {
                      setFieldErrors((prev) => ({ ...prev, courses: undefined }))
                    }
                  }}
                  placeholder={t(
                    'settings.connectedClients.pairAllowedCoursesPlaceholder',
                  )}
                  aria-invalid={coursesError ? true : undefined}
                  aria-describedby={
                    coursesError
                      ? `${baseId}-courses-error ${limitHintId}`
                      : limitHintId
                  }
                  disabled={pending}
                  autoComplete="off"
                  spellCheck={false}
                />
                {coursesError ? (
                  <p
                    id={`${baseId}-courses-error`}
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {coursesError}
                  </p>
                ) : null}
              </div>

              <div className="space-y-1">
                <label htmlFor={nodesInputId} className="text-xs font-medium">
                  {t('settings.connectedClients.pairAllowedNodes')}
                </label>
                <input
                  id={nodesInputId}
                  className={inputClass}
                  value={nodesText}
                  onChange={(event) => {
                    setNodesText(event.target.value)
                    if (fieldErrors.nodes) {
                      setFieldErrors((prev) => ({ ...prev, nodes: undefined }))
                    }
                  }}
                  placeholder={t(
                    'settings.connectedClients.pairAllowedNodesPlaceholder',
                  )}
                  aria-invalid={nodesError ? true : undefined}
                  aria-describedby={
                    nodesError ? `${baseId}-nodes-error ${limitHintId}` : limitHintId
                  }
                  disabled={pending}
                  autoComplete="off"
                  spellCheck={false}
                />
                {nodesError ? (
                  <p
                    id={`${baseId}-nodes-error`}
                    role="alert"
                    className="text-danger text-xs"
                  >
                    {nodesError}
                  </p>
                ) : null}
              </div>
              <p id={limitHintId} className="text-muted-foreground text-xs">
                {t('settings.connectedClients.pairAllowlistHint')}
              </p>

              <div className="flex flex-wrap justify-end gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="min-h-11"
                  onClick={onClose}
                  disabled={pending}
                >
                  {t('common.cancel')}
                </Button>
                <Button
                  type="submit"
                  size="sm"
                  className="min-h-11"
                  disabled={pending}
                >
                  {pending ? (
                    <Loader2 className="size-3.5 animate-spin" aria-hidden />
                  ) : null}
                  {pending
                    ? t('settings.connectedClients.pairSubmitting')
                    : t('settings.connectedClients.pairSubmit')}
                </Button>
              </div>
            </form>
          </section>
        </div>
      </ModalContent>
    </Modal>
  )
}
