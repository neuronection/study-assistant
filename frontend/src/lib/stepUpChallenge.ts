/**
 * Step-up denial contract (auth-kit 0.8). Kept dependency-free so the fetch
 * interceptor can parse a denial without importing the API client (which
 * would be a cycle). The wire shape is
 * `403 {detail: {code: "step_up_required" | "step_up_unavailable", action}}`.
 */

export type StepUpCode = 'step_up_required' | 'step_up_unavailable'

export interface StepUpChallenge {
  code: StepUpCode
  action: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object'
}

/** The typed step-up denial in a `detail` body, or null for anything else. */
export function stepUpChallengeFromDetail(detail: unknown): StepUpChallenge | null {
  if (!isRecord(detail)) return null
  const code = detail.code
  if (code !== 'step_up_required' && code !== 'step_up_unavailable') return null
  return {
    code,
    action: typeof detail.action === 'string' ? detail.action : '',
  }
}

/** The typed step-up denial carried by a 403 response, or null. The body is
 * cloned so the caller can still read the original response. */
export async function stepUpChallengeOf(
  response: Response,
): Promise<StepUpChallenge | null> {
  if (response.status !== 403) return null
  const body = (await response
    .clone()
    .json()
    .catch(() => null)) as { detail?: unknown } | null
  return stepUpChallengeFromDetail(body?.detail)
}
