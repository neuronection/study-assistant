import type { components } from '@/lib/api-schema'
import { apiFetch, json } from './client'

type Schemas = components['schemas']

export type McpBinding = Schemas['McpBindingOut']
export type McpAuditEntry = Schemas['McpAuditOut']
export type McpPairRequest = Schemas['McpPairIn']
export type McpPairResult = Schemas['McpPairOut']
export type McpBindingToken = Schemas['McpTokenOut']
export type McpServerDescriptor = Schemas['McpDescriptorOut']
export type McpClientKind = Schemas['McpPairIn']['client_kind']
export type McpScope = Schemas['McpPairIn']['scopes'][number]

/** Closed Study client-kind and scope vocabularies (plan 243 H1A/H1B).
 * Pairing always enables read and propose; stage selection (`study.stage`)
 * is offered only when the canonical descriptor reports `stage_enabled=true`
 * (boot-snapshot DB flag; flag changes require app restart). */
export const MCP_CLIENT_KINDS = [
  'harness',
  'desktop',
  'cli',
  'other',
] as const satisfies readonly McpClientKind[]

export const MCP_SCOPE_VALUES = [
  'study.read',
  'study.stage',
  'study.propose',
] as const satisfies readonly McpScope[]

/** Default enabled pairing scopes when stage selection is disabled. */
export const MCP_ENABLED_SCOPES = [
  'study.read',
  'study.propose',
] as const satisfies readonly McpScope[]

/** Browser-session management surface (`/api/v1/me/mcp-clients*`, except
 * the exact loopback bootstrap `exchange` route). The browser never calls
 * `/api/v1/me/mcp-clients/exchange`: pairing codes are shown once and
 * exchanged only by the local loopback harness. */
export async function listMcpClients(): Promise<McpBinding[]> {
  const response = await apiFetch('/api/v1/me/mcp-clients')
  return json<McpBinding[]>(response)
}

/** Canonical Study MCP descriptor (`GET /api/v1/mcp-server/descriptor`,
 * exact session route). Reports the local-only command and `remote_enabled`. */
export async function getMcpServerDescriptor(): Promise<McpServerDescriptor> {
  const response = await apiFetch('/api/v1/mcp-server/descriptor')
  return json<McpServerDescriptor>(response)
}

/** Issue a one-time, hashed, expiry-bounded (<= 5 min) pairing code bound
 * to the active profile. Returns the code once in JSON; never a token. */
export async function pairMcpClient(body: McpPairRequest): Promise<McpPairResult> {
  const response = await apiFetch('/api/v1/me/mcp-clients/pair', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<McpPairResult>(response)
}

/** Rotate a binding's opaque token; the response carries the new token
 * once with `Cache-Control: no-store`. */
export async function rotateMcpClient(bindingId: string): Promise<McpBindingToken> {
  const response = await apiFetch(
    `/api/v1/me/mcp-clients/${encodeURIComponent(bindingId)}/rotate`,
    { method: 'POST' },
  )
  return json<McpBindingToken>(response)
}

/** Revoke a binding and its grants immediately. */
export async function revokeMcpClient(bindingId: string): Promise<McpBinding> {
  const response = await apiFetch(
    `/api/v1/me/mcp-clients/${encodeURIComponent(bindingId)}/revoke`,
    { method: 'POST' },
  )
  return json<McpBinding>(response)
}

/** Redacted audit rows (tool/outcome/time/binding only; `details` carry
 * safe ids/digests and are never rendered by the UI). */
export async function listMcpClientAudit(
  bindingId?: string,
  limit?: number,
): Promise<McpAuditEntry[]> {
  const params = new URLSearchParams()
  if (bindingId) params.set('binding_id', bindingId)
  if (limit !== undefined) params.set('limit', String(limit))
  const query = params.toString()
  const response = await apiFetch(
    `/api/v1/me/mcp-clients/audit${query ? `?${query}` : ''}`,
  )
  return json<McpAuditEntry[]>(response)
}
