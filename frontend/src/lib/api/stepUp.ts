/**
 * Step-up re-authentication API (auth-kit 0.8).
 *
 * `POST /auth/step-up` proves presence with the account's own password and
 * registers a proof bound to the sign-in family and one action. The caller
 * retries the gated request once it succeeds.
 */
import type { components } from '@/lib/api-schema'

import { apiFetch, expectOk } from './client'

type StepUpProofIn = components['schemas']['StepUpProofIn']

export async function requestStepUp(action: string, password: string): Promise<void> {
  const payload: StepUpProofIn = {
    action: action as StepUpProofIn['action'],
    password,
  }
  const response = await apiFetch('/api/v1/auth/step-up', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  await expectOk(response)
}
