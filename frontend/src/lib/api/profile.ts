import type { components } from '@/lib/api-schema'

import { apiFetch, json } from './client'
import type { ProfileSummary } from './hand-types'

type Schemas = components['schemas']

/** The family user-profile envelope (camelCase, schema 1). */
export type UserProfile = Schemas['UserProfileOut']
/** Writable account-profile fields only; the server rejects the rest. The
 * generated schema predates the plan-86 `fullName` amendment, so the one new
 * field is added here by hand rather than regenerating the wire types. */
export type UserProfilePatch = Schemas['UserProfilePatch'] & {
  full_name?: string | null
}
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

/** Avatar upload contract (plan 86, Phase 1): the server sniffs the bytes, so
 * the client type only has to be plausible; the persisted type always comes
 * from the decoded image. */
export const AVATAR_MIME_TYPES = ['image/png', 'image/jpeg', 'image/webp'] as const
export const AVATAR_ACCEPT = AVATAR_MIME_TYPES.join(',')
export const MAX_AVATAR_BYTES = 2 * 1024 * 1024
export const MAX_AVATAR_MB = 2

export function isAvatarMimeType(value: string): boolean {
  return (AVATAR_MIME_TYPES as readonly string[]).includes(value)
}

/** A sniffable body type even when the browser leaves `File.type` empty. */
export function avatarContentType(file: Blob | File): string {
  if (isAvatarMimeType(file.type)) return file.type
  const name = typeof File !== 'undefined' && file instanceof File ? file.name.toLowerCase() : ''
  if (name.endsWith('.png')) return 'image/png'
  if (name.endsWith('.jpeg') || name.endsWith('.jpg')) return 'image/jpeg'
  if (name.endsWith('.webp')) return 'image/webp'
  return 'application/octet-stream'
}

/** The avatar URL is the server-authored envelope value (it carries `?v=`);
 * this helper only drops an empty string so `<img>` falls back to initials. */
export function avatarSrc(
  profile: Pick<UserProfile, 'avatarUrl'> | null | undefined,
): string | null {
  const url = profile?.avatarUrl?.trim()
  return url ? url : null
}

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

/** Raw-body upload (not multipart): `PUT /api/v1/me/profile/avatar` sniffs the
 * bytes and ignores the client type beyond transport. The endpoint answers
 * with the updated envelope; the caller seeds `['me-profile']` and invalidates
 * so the account menu reflects the change immediately. */
export async function putMyAvatar(file: Blob | File): Promise<UserProfile> {
  const response = await apiFetch('/api/v1/me/profile/avatar', {
    method: 'PUT',
    headers: { 'Content-Type': avatarContentType(file) },
    body: file,
  })
  return json<UserProfile>(response)
}

export async function deleteMyAvatar(): Promise<UserProfile> {
  const response = await apiFetch('/api/v1/me/profile/avatar', {
    method: 'DELETE',
  })
  return json<UserProfile>(response)
}
