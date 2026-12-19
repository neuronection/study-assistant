import type { components } from '@/lib/api-schema'
import { json, apiFetch, apiErrorFromResponse } from './client'
import type { ProviderSetupErrorDetail } from './hand-types'

type Schemas = components['schemas']

export type AiScope = Schemas['ProviderOut']['scope'] & ('user' | 'system')

export type LocalEngineHit = components['schemas']['LocalEngineHitOut']

export type Provider = Schemas['ProviderOut']
export type ProviderPreset = Schemas['PresetOut']
export type ProviderSetupOptions = Schemas['SetupOptionsIn']
export type PersonalSetupOptions = Omit<
  Schemas['PersonalSetupOptionsIn'],
  'bind_embeddings'
>
export type ProviderUpdateInput = Schemas['ProviderUpdate']
export type PersonalProviderUpdateInput = Schemas['PersonalProviderUpdate']
export type ProviderSetupResult = Schemas['SetupOut']
export type AiModel = Schemas['ModelOut']
export type RemoteModelInfo = Schemas['RemoteModelOut']
export type TaskInfo = Schemas['TaskOut']
export type PersonalTaskInfo = Schemas['PersonalTaskOut']
export type TaskView = Schemas['TaskOut'] | Schemas['PersonalTaskOut']
export type DefaultTaskInfo = Schemas['DefaultTaskOut']
export type PersonalDefaultTaskInfo = Schemas['PersonalDefaultTaskOut']
export type DefaultTaskView = Schemas['DefaultTaskOut'] | Schemas['PersonalDefaultTaskOut']
export type BackupSettingsInfo = Schemas['BackupSettingsInfoOut']
export type BackupEntryInfo = Schemas['BackupEntryOut']
export type BackupRecoveryInfo = Schemas['BackupRecoveryInfoOut']
export type BackupStatus = Schemas['BackupStatusOut']
export type SkillInfo = Schemas['SkillOut']
export type SkillVersionInfo = Schemas['VersionOut']

export function aiBasePath(scope: AiScope): string {
  return scope === 'user' ? '/api/v1/me/ai' : '/api/v1/ai'
}

export const aiKeys = {
  providers: (scope: AiScope) => ['providers', scope] as const,
  presets: (scope: AiScope) => ['presets', scope] as const,
  models: (scope: AiScope) => ['models', scope] as const,
  tasks: (scope: AiScope) => ['tasks', scope] as const,
  taskDefaults: (scope: AiScope) => ['task-defaults', scope] as const,
  remoteModels: (scope: AiScope, providerId: string) =>
    ['remote-models', scope, providerId] as const,
  costs: () => ['costs'] as const,
}

export async function listProviders(scope: AiScope = 'system'): Promise<Provider[]> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers`)
  return json<Provider[]>(response)
}

export async function listPresets(
  scope: AiScope = 'system'
): Promise<Record<string, ProviderPreset>> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/presets`)
  return json<Record<string, ProviderPreset>>(response)
}

export type { ProviderSetupErrorDetail } from './hand-types'

export async function setupProviderPreset(
  presetKey: string,
  body: {
    api_key?: string | null
    name?: string | null
    options?: ProviderSetupOptions | PersonalSetupOptions | null
  },
  scope: AiScope = 'system'
): Promise<ProviderSetupResult> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/${presetKey}/setup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<ProviderSetupResult>(response)
}

export async function setProviderDefault(
  providerId: string,
  body: { model_name: string; task?: string },
  scope: AiScope = 'system'
): Promise<void> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/${providerId}/set-default`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    throw await apiErrorFromResponse(response)
  }
}

export function setupErrorDetail(detail: unknown): ProviderSetupErrorDetail | null {
  if (
    detail !== null &&
    typeof detail === 'object' &&
    !Array.isArray(detail) &&
    typeof (detail as { code?: unknown }).code === 'string'
  ) {
    const record = detail as ProviderSetupErrorDetail
    return {
      code: record.code,
      suspected_vendor:
        typeof record.suspected_vendor === 'string' ? record.suspected_vendor : null,
      detail: typeof record.detail === 'string' ? record.detail : '',
    }
  }
  return null
}

export async function detectLocalEngines(): Promise<LocalEngineHit[]> {
  const response = await apiFetch('/api/v1/ai/providers/detect-local')
  return json<LocalEngineHit[]>(response)
}

export async function createProvider(
  body: {
    name: string
    type: string
    base_url?: string | null
    api_key?: string | null
    is_local?: boolean | null
    country?: string | null
  },
  scope: AiScope = 'system'
): Promise<Provider> {
  if (scope !== 'system') {
    throw new Error('personal providers are created from preset setup only')
  }
  const response = await apiFetch('/api/v1/ai/providers', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<Provider>(response)
}

export async function testProvider(
  id: string,
  scope: AiScope = 'system'
): Promise<Provider> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/${id}/test`, {
    method: 'POST',
  })
  return json<Provider>(response)
}

export async function updateProvider(
  id: string,
  body: ProviderUpdateInput | PersonalProviderUpdateInput,
  scope: AiScope = 'system'
): Promise<Provider> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<Provider>(response)
}

export async function deleteProvider(
  id: string,
  scope: AiScope = 'system'
): Promise<void> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/${id}`, {
    method: 'DELETE',
  })
  if (!response.ok && response.status !== 204) {
    throw await apiErrorFromResponse(response)
  }
}

export async function listModels(scope: AiScope = 'system'): Promise<AiModel[]> {
  const response = await apiFetch(`${aiBasePath(scope)}/models`)
  return json<AiModel[]>(response)
}

export async function discoverModels(
  providerId: string,
  scope: AiScope = 'system'
): Promise<AiModel[]> {
  const response = await apiFetch(`${aiBasePath(scope)}/providers/${providerId}/models`, {
    method: 'POST',
  })
  return json<AiModel[]>(response)
}

export async function listRemoteModels(
  providerId: string,
  scope: AiScope = 'system'
): Promise<RemoteModelInfo[]> {
  const response = await apiFetch(
    `${aiBasePath(scope)}/providers/${providerId}/remote-models`
  )
  return json<RemoteModelInfo[]>(response)
}

export async function createModel(
  body: {
    provider_id: string
    external_id: string
    label?: string | null
    caps?: string[] | null
    enabled?: boolean
    reasoning_effort?: string | null
    temperature?: number | null
    max_tokens?: number | null
    decision_transport?: string | null
  },
  scope: AiScope = 'system'
): Promise<AiModel> {
  const response = await apiFetch(`${aiBasePath(scope)}/models`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<AiModel>(response)
}

export async function updateModel(
  id: string,
  body: {
    enabled?: boolean
    label?: string
    caps?: string[]
    reasoning_effort?: string | null
    temperature?: number | null
    max_tokens?: number | null
    decision_transport?: string | null
  },
  scope: AiScope = 'system'
): Promise<AiModel> {
  const response = await apiFetch(`${aiBasePath(scope)}/models/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<AiModel>(response)
}

export async function deleteModel(
  id: string,
  scope: AiScope = 'system'
): Promise<void> {
  const response = await apiFetch(`${aiBasePath(scope)}/models/${id}`, { method: 'DELETE' })
  if (!response.ok && response.status !== 204) {
    throw await apiErrorFromResponse(response)
  }
}

export async function listTasks(scope: AiScope = 'system'): Promise<TaskView[]> {
  const response = await apiFetch(`${aiBasePath(scope)}/tasks`)
  return json<TaskView[]>(response)
}

export async function assignTask(
  task: string,
  modelId: string | null,
  fallbackModelId: string | null = null,
  scope: AiScope = 'system'
): Promise<TaskView> {
  const response = await apiFetch(`${aiBasePath(scope)}/tasks/${task}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: modelId, fallback_model_id: fallbackModelId }),
  })
  return json<TaskView>(response)
}

export async function listTaskDefaults(
  scope: AiScope = 'system'
): Promise<DefaultTaskView[]> {
  const response = await apiFetch(`${aiBasePath(scope)}/tasks/defaults`)
  return json<DefaultTaskView[]>(response)
}

export async function assignTaskDefault(
  requires: string,
  modelId: string | null,
  fallbackModelId: string | null = null,
  scope: AiScope = 'system'
): Promise<DefaultTaskView> {
  const response = await apiFetch(`${aiBasePath(scope)}/tasks/defaults/${requires}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: modelId, fallback_model_id: fallbackModelId }),
  })
  return json<DefaultTaskView>(response)
}

export function backupExportUrl(): string {
  return '/api/v1/backup/export'
}

export async function getBackupStatus(): Promise<BackupStatus> {
  const response = await apiFetch('/api/v1/backup/status')
  return json<BackupStatus>(response)
}

export async function updateBackupSettings(
  body: Partial<BackupSettingsInfo>
): Promise<{ settings: BackupSettingsInfo }> {
  const response = await apiFetch('/api/v1/backup/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<{ settings: BackupSettingsInfo }>(response)
}

export async function createBackupNow(): Promise<BackupStatus> {
  const response = await apiFetch('/api/v1/backup/create', { method: 'POST' })
  return json<BackupStatus>(response)
}

export async function deleteBackup(name: string): Promise<BackupStatus> {
  const response = await apiFetch(`/api/v1/backup/${encodeURIComponent(name)}`, {
    method: 'DELETE',
  })
  return json<BackupStatus>(response)
}

export async function restoreBackupByName(
  name: string
): Promise<{ status: string; materials: number }> {
  const response = await apiFetch(
    `/api/v1/backup/${encodeURIComponent(name)}/restore`,
    { method: 'POST' }
  )
  return json<{ status: string; materials: number }>(response)
}

export async function restoreBackup(file: File): Promise<{ status: string; materials: number }> {
  const form = new FormData()
  form.append('file', file)
  const response = await apiFetch('/api/v1/backup/restore', { method: 'POST', body: form })
  return json<{ status: string; materials: number }>(response)
}

export async function setTaskBudget(
  task: string,
  monthlyCapUsd: number | null
): Promise<TaskInfo> {
  const response = await apiFetch(`/api/v1/ai/tasks/${task}/budget`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ monthly_cap_usd: monthlyCapUsd }),
  })
  return json<TaskInfo>(response)
}

export async function listSkills(): Promise<SkillInfo[]> {
  const response = await apiFetch('/api/v1/tools/skills')
  return json<SkillInfo[]>(response)
}

export async function skillVersions(skillKey: string): Promise<SkillVersionInfo[]> {
  const response = await apiFetch(`/api/v1/tools/skills/${skillKey}/versions`)
  return json<SkillVersionInfo[]>(response)
}

export async function saveSkillVersion(
  skillKey: string,
  body: {
    scope_type: string
    scope_ref?: string | null
    system_template: string
    user_template?: string
    contract?: Record<string, unknown> | null
  }
): Promise<SkillVersionInfo> {
  const response = await apiFetch(`/api/v1/tools/skills/${skillKey}/versions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<SkillVersionInfo>(response)
}

export async function activateSkillVersion(
  skillKey: string,
  versionId: string
): Promise<SkillVersionInfo> {
  const response = await apiFetch(
    `/api/v1/tools/skills/${skillKey}/versions/${versionId}/activate`,
    { method: 'POST' }
  )
  return json<SkillVersionInfo>(response)
}

export async function restoreSkillDefault(skillKey: string): Promise<SkillVersionInfo> {
  const response = await apiFetch(`/api/v1/tools/skills/${skillKey}/restore`, { method: 'POST' })
  return json<SkillVersionInfo>(response)
}

export type SkillPack = components['schemas']['SkillPackOut']
export type SkillPackPreview = components['schemas']['SkillPackPreviewOut']
export type SkillPackCommit = components['schemas']['SkillPackCommitOut']

export async function exportSkillPack(keys: string[]): Promise<SkillPack> {
  const response = await apiFetch('/api/v1/tools/skills/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keys }),
  })
  return json<SkillPack>(response)
}

export async function importSkillPackPreview(pack: unknown): Promise<SkillPackPreview> {
  const response = await apiFetch('/api/v1/tools/skills/packs/import?dry_run=true', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(pack),
  })
  return json<SkillPackPreview>(response)
}

export async function importSkillPackCommit(
  pack: unknown,
  resolutions: Record<string, string>
): Promise<SkillPackCommit> {
  const query = new URLSearchParams({ dry_run: 'false', resolutions: JSON.stringify(resolutions) })
  const response = await apiFetch(`/api/v1/tools/skills/packs/import?${query.toString()}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(pack),
  })
  return json<SkillPackCommit>(response)
}

export async function skillResolution(
  skillKey: string,
  courseId?: string | null
): Promise<{ chain: Record<string, string>; active: SkillVersionInfo | null }> {
  const params = courseId ? `?course_id=${courseId}` : ''
  const response = await apiFetch(`/api/v1/tools/skills/${skillKey}/resolution${params}`)
  return json<{ chain: Record<string, string>; active: SkillVersionInfo | null }>(response)
}

export async function skillTestRun(
  skillKey: string,
  context: Record<string, unknown>
): Promise<{
  system: string
  user: string
  constraints: { kind: string; params: Record<string, unknown> }[]
  skill_version_id: string
}> {
  const response = await apiFetch('/api/v1/tools/skills/test-run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ skill_key: skillKey, context }),
  })
  return json<{
    system: string
    user: string
    constraints: { kind: string; params: Record<string, unknown> }[]
    skill_version_id: string
  }>(response)
}
