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

import type { PersonaAccent, PersonaTag } from '@neuronection/assistant-ui/persona-fields'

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
    if (tag.image_url !== undefined && tag.image_url !== null && tag.image_url !== '') {
      value.imageUrl = tag.image_url
    }
    return value
  })
}

/** Shared library camelCase tags -> API snake_case payload (no library keys). */
export function personaTagsToApi(tags: ReadonlyArray<PersonaTag>): PersonaTagApi[] {
  return tags.map((tag) => {
    const value: PersonaTagApi = { label: tag.label.trim() }
    const icon = tag.icon?.trim()
    if (icon) value.icon = icon
    if (tag.imageUrl) value.image_url = tag.imageUrl
    return value
  })
}

export function personaAvatarUrl(
  avatar: { data_url?: string | null } | null | undefined,
): string | undefined {
  const dataUrl = avatar?.data_url
  return typeof dataUrl === 'string' && dataUrl.length > 0 ? dataUrl : undefined
}

export function personaAvatarPayload(
  dataUrl: string | null | undefined,
): { data_url: string } | null {
  return typeof dataUrl === 'string' && dataUrl.length > 0
    ? { data_url: dataUrl }
    : null
}
