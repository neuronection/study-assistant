import type { components } from '@/lib/api-schema'
import { apiFetch, json } from './client'

export type McpServerRow = components['schemas']['McpServerOut']
export type McpCharter = components['schemas']['McpCharterOut']

export type { McpServerToolInfo } from './hand-types'

export async function listMcpServers(): Promise<McpServerRow[]> {
  const response = await apiFetch('/api/v1/tools/connectors/servers')
  return json<McpServerRow[]>(response)
}

export async function createMcpServer(body: {
  name: string
  command?: string
  args?: string[]
  timeout_sec?: number
  transport?: string
  url?: string
  max_concurrent?: number
  token?: string | null
  env?: Record<string, string> | null
}): Promise<McpServerRow> {
  const response = await apiFetch('/api/v1/tools/connectors/servers', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<McpServerRow>(response)
}

export async function updateMcpServer(
  id: string,
  body: {
    enabled?: boolean
    timeout_sec?: number
    name?: string
    command?: string
    args?: string[]
    transport?: string
    url?: string
    max_concurrent?: number
    token?: string | null
    env?: Record<string, string> | null
    tools?: {
      name: string
      enabled?: boolean
      contract?: string
      url_pattern?: string | null
    }[]
  }
): Promise<McpServerRow> {
  const response = await apiFetch(`/api/v1/tools/connectors/servers/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<McpServerRow>(response)
}

export async function deleteMcpServer(id: string): Promise<void> {
  const response = await apiFetch(`/api/v1/tools/connectors/servers/${id}`, { method: 'DELETE' })
  if (!response.ok && response.status !== 204) {
    throw new Error(`delete failed: ${response.status}`)
  }
}

export async function refreshMcpServer(id: string | string): Promise<McpServerRow> {
  const response = await apiFetch(`/api/v1/tools/connectors/servers/${id}/refresh`, {
    method: 'POST',
  })
  return json<McpServerRow>(response)
}

export async function getMcpCharter(): Promise<McpCharter> {
  const response = await apiFetch('/api/v1/tools/connectors/charter')
  return json<McpCharter>(response)
}
