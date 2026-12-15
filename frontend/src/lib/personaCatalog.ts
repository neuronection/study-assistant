import {
  BookOpen,
  Brain,
  Briefcase,
  Compass,
  Flame,
  Focus,
  GraduationCap,
  HeartPulse,
  MessageCircle,
  PenLine,
  Search,
  Sparkles,
  Target,
  Wand2,
  type LucideIcon,
} from 'lucide-react'

import {
  personaAvatarFromContract,
  personaAvatarToContract,
  personaMediaPath,
  personaMediaSrc,
  personaTagImageFromContract,
  personaTagImageToContract,
  safePersonaDataUrl,
  safePersonaMediaUrl,
  type PersonaAccent,
  type PersonaAvatarContract,
  type PersonaMediaValue,
  type PersonaTag,
} from '@neuronection/assistant-ui/persona-fields'

/** Contract icon vocabulary (persona.schema.json `$defs.persona.properties.icon`). */
export const PERSONA_ICON_KEYS = [
  'sparkles',
  'compass',
  'briefcase',
  'graduation-cap',
  'heart-pulse',
  'search',
  'focus',
  'book-open',
  'message-circle',
  'wand',
] as const

export type PersonaIconKey = (typeof PERSONA_ICON_KEYS)[number]

const ICON_MAP: Record<string, LucideIcon> = {
  sparkles: Sparkles,
  compass: Compass,
  briefcase: Briefcase,
  'graduation-cap': GraduationCap,
  'heart-pulse': HeartPulse,
  search: Search,
  focus: Focus,
  'book-open': BookOpen,
  'message-circle': MessageCircle,
  wand: Wand2,
  // Pre-contract study labels kept renderable for stored old rows until they are
  // re-saved with a contract icon.
  target: Target,
  'pen-line': PenLine,
  pen: PenLine,
  book: BookOpen,
  brain: Brain,
  flame: Flame,
}

export function personaIcon(key: string | undefined | null): LucideIcon {
  if (key !== undefined && key !== null && ICON_MAP[key]) {
    return ICON_MAP[key]
  }
  return Sparkles
}

export const PERSONA_ACCENT_KEYS: readonly PersonaAccent[] = [
  'primary',
  'ai',
  'success',
  'warning',
  'neutral',
]

export function asPersonaAccent(value: string | undefined | null): PersonaAccent {
  return (PERSONA_ACCENT_KEYS as readonly string[]).includes(value ?? '')
    ? (value as PersonaAccent)
    : 'neutral'
}

export interface PersonaTagApi {
  label: string
  icon?: string | null
  image_url?: string | null
  asset_id?: string | null
  url?: string | null
}

/** API snake_case tag payload -> shared library camelCase value. */
export function personaTagsFromApi(
  tags: ReadonlyArray<PersonaTagApi> | null | undefined,
): PersonaTag[] {
  return (tags ?? []).map((tag) => {
    const value: PersonaTag = { label: tag.label }
    if (tag.icon !== undefined && tag.icon !== null && tag.icon !== '') {
      value.icon = tag.icon
    }
    const dataUrl = safePersonaDataUrl(tag.image_url)
    if (dataUrl) value.imageUrl = dataUrl
    const media = personaTagImageFromContract({
      image_url: tag.image_url ?? undefined,
      asset_id: tag.asset_id ?? undefined,
      url: tag.url ?? undefined,
    })
    if (media !== null && typeof media === 'object' && media.asset_id) {
      const assetId = media.asset_id
      value.assetId = assetId
      const resolved = safeMediaUrlForAsset(media.url, assetId)
      if (resolved?.endsWith('/thumb')) {
        value.thumbUrl = resolved
      } else if (resolved) {
        value.url = resolved
      }
    }
    return value
  })
}

function safeMediaUrlForAsset(
  url: string | undefined,
  assetId: string,
): string | undefined {
  const safe = safePersonaMediaUrl(url)
  if (!safe) return undefined
  const match = /\/api\/v1\/personas\/media\/([0-9a-f]{64})(\/thumb)?$/.exec(safe)
  if (!match) return undefined
  if (match[1] === assetId) return safe
  return personaMediaPath(assetId, Boolean(match[2]))
}

/** Shared library camelCase tags -> API contract payload (no library keys). */
export function personaTagsToApi(tags: ReadonlyArray<PersonaTag>): PersonaTagApi[] {
  return tags.map((tag) => {
    const value: PersonaTagApi = { label: tag.label.trim() }
    const icon = tag.icon?.trim()
    if (icon) value.icon = icon
    const media = personaTagImageToContract(tag)
    if (media?.image_url) value.image_url = media.image_url
    if (media?.asset_id) value.asset_id = media.asset_id
    if (media?.url) value.url = media.url
    return value
  })
}

export interface PersonaAvatarFields {
  avatarUrl?: string
  avatarAssetId?: string
  avatarThumbUrl?: string
}

/** Map the API avatar contract to the shared picker/list item fields. */
export function personaAvatarFields(
  avatar: PersonaAvatarContract | null | undefined,
): PersonaAvatarFields {
  const value = personaAvatarFromContract(avatar)
  if (value === null) return {}
  if (typeof value === 'string') return { avatarUrl: value }
  const assetId = value.asset_id
  const url = safePersonaMediaUrl(value.url)
  if (assetId) {
    if (url?.endsWith('/thumb')) {
      return {
        avatarAssetId: assetId,
        avatarThumbUrl: safeMediaUrlForAsset(url, assetId) ?? url,
      }
    }
    return {
      avatarAssetId: assetId,
      ...(url ? { avatarUrl: safeMediaUrlForAsset(url, assetId) ?? url } : {}),
    }
  }
  const dataUrl = safePersonaDataUrl(value.data_url)
  return dataUrl ? { avatarUrl: dataUrl } : {}
}

export function personaAvatarUrl(
  avatar: PersonaAvatarContract | null | undefined,
): string | undefined {
  return personaMediaSrc(personaAvatarFromContract(avatar))
}

export function personaAvatarValue(
  avatar: PersonaAvatarContract | null | undefined,
): PersonaMediaValue {
  return personaAvatarFromContract(avatar)
}

export function personaAvatarPayload(
  value: PersonaMediaValue | null | undefined,
): PersonaAvatarContract | null {
  return personaAvatarToContract(value)
}
