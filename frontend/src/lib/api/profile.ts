import type { components } from '@/lib/api-schema'

import { apiFetch, json } from './client'
import type { ProfileSummary } from './hand-types'

type Schemas = components['schemas']

/** The family user-profile envelope (camelCase, schema 1). */
export type UserProfile = Schemas['UserProfileOut']
/** Writable account-profile fields only; the server rejects the rest. */
export type UserProfilePatch = Schemas['UserProfilePatch']
export type ProfileLink = Schemas['ProfileLinkOut']
export type ProfileLinkKind = Schemas['ProfileLinkKind']

export const PROFILE_LINK_KINDS: readonly ProfileLinkKind[] = [
  'linkedin',
  'github',
  'portfolio',
  'website',
  'other',
]

export const MAX_PROFILE_LINKS = 8

/** The chrome projection (plan 85 D3): exactly the four summary fields, never
 * email, full name, bio, timezone, links, details or `updatedAt`. */
export function toProfileSummary(envelope: UserProfile): ProfileSummary {
  return {
    schemaVersion: envelope.schemaVersion,
    userId: envelope.userId,
    displayName: envelope.displayName,
    avatarUrl: envelope.avatarUrl ?? null,
  }
}

export async function getMyProfile(): Promise<UserProfile> {
  const response = await apiFetch('/api/v1/me/profile')
  return json<UserProfile>(response)
}

export async function patchMyProfile(patch: UserProfilePatch): Promise<UserProfile> {
  const response = await apiFetch('/api/v1/me/profile', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  return json<UserProfile>(response)
}
