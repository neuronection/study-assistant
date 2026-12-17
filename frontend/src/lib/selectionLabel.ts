export const SELECTION_MAX_TEXT_BYTES = 65536
export const KEYBOARD_SELECTION_TEXT_MAX_BYTES = 262144
export const EVIDENCE_LABEL_MAX_CHARS = 300
export const CARD_FIELD_MAX_CHARS = 2000
export const THEORY_MAX_EXCLUDED_CHUNKS = 32
export const SELECTION_SEND_TIMEOUT_MS = 30000
export const EVIDENCE_APPROVAL_TTL_MS = 300000
export const DEFAULT_EVIDENCE_LABEL = 'Pasted text'
export const EVIDENCE_EXCERPT_PREVIEW_BYTES = 4096

const BIDI_CONTROLS = new Set(
  Array.from(
    '\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u206a\u206b\u206c\u206d\u206e\u206f',
  ),
)

export function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).length
}

export function truncateUtf8Bytes(
  value: string,
  maxBytes: number,
): { text: string; omittedBytes: number; truncated: boolean } {
  const encoded = new TextEncoder().encode(value)
  if (encoded.length <= maxBytes) {
    return { text: value, omittedBytes: 0, truncated: false }
  }
  if (maxBytes <= 0) {
    return { text: '', omittedBytes: encoded.length, truncated: true }
  }
  const decoder = new TextDecoder('utf-8', { fatal: false })
  const sliced = encoded.slice(0, maxBytes)
  const text = decoder.decode(sliced).replace(/\uFFFD+$/u, '')
  const used = new TextEncoder().encode(text).length
  return {
    text,
    omittedBytes: Math.max(0, encoded.length - used),
    truncated: true,
  }
}

function isStrippedCategory(char: string): boolean {
  if (BIDI_CONTROLS.has(char)) {
    return true
  }
  const code = char.codePointAt(0) ?? 0
  return (
    (code >= 0x00 && code <= 0x1f) ||
    (code >= 0x7f && code <= 0x9f) ||
    code === 0xad ||
    (code >= 0x200b && code <= 0x200f) ||
    (code >= 0x2028 && code <= 0x202e) ||
    (code >= 0x2060 && code <= 0x206f) ||
    code === 0xfeff
  )
}

export function sanitizeSelectionLabel(
  title: string | null | undefined,
  fallback = DEFAULT_EVIDENCE_LABEL,
): string {
  const normalized =
    typeof title === 'string' ? title.normalize('NFKC') : ''
  let chars = ''
  for (const char of normalized) {
    if (isStrippedCategory(char)) {
      continue
    }
    if (/\s/u.test(char)) {
      chars += ' '
      continue
    }
    chars += char
  }
  let text = chars.split(/\s+/u).filter((part) => part.length > 0).join(' ')
  text = text.replace(/<{3,}|>{3,}/g, (match) => match.split('').join(' '))
  const capped = Array.from(text).slice(0, EVIDENCE_LABEL_MAX_CHARS).join('')
  return capped || fallback
}

export function formatCopyReference(source: {
  title?: string | null
  extractionVersion?: number | null
}): string {
  const title = sanitizeSelectionLabel(source.title, DEFAULT_EVIDENCE_LABEL)
  if (
    typeof source.extractionVersion === 'number' &&
    Number.isFinite(source.extractionVersion) &&
    source.extractionVersion > 0
  ) {
    return `${title} (extraction v${Math.trunc(source.extractionVersion)})`
  }
  return title
}

export function formatEvidenceCopyReference(evidence: {
  safe_label?: string | null
  retention?: string | null
}): string {
  return sanitizeSelectionLabel(evidence.safe_label, DEFAULT_EVIDENCE_LABEL)
}

function escapeMarkdownInline(value: string): string {
  return value.replace(/[\\`*_[\]()#|<>!~]/g, '\\$&')
}

export function formatSourceQuoteMarkdown(
  text: string,
  source: { title?: string | null; materialId?: string | null } | null,
): string {
  const lines = text
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
    .map((line) => `> ${escapeMarkdownInline(line)}`)
  if (source !== null && source.materialId) {
    const title = escapeMarkdownInline(
      sanitizeSelectionLabel(source.title, DEFAULT_EVIDENCE_LABEL),
    )
    const materialId = encodeURIComponent(source.materialId).replace(
      /[!'()*]/g,
      (char) => `%${char.charCodeAt(0).toString(16).toUpperCase()}`,
    )
    lines.push('')
    lines.push(`— [${title}](sa-material://${materialId})`)
  }
  return lines.join('\n')
}

function randomHex(bytes: number): string {
  const cryptoApi = globalThis.crypto
  if (!cryptoApi || typeof cryptoApi.getRandomValues !== 'function') {
    throw new Error('Secure randomness is unavailable')
  }
  const buffer = new Uint8Array(bytes)
  cryptoApi.getRandomValues(buffer)
  return Array.from(buffer)
    .map((value) => value.toString(16).padStart(2, '0'))
    .join('')
}

export function newClientOperationId(prefix = 'sel-'): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return `${prefix}${cryptoApi.randomUUID()}`.slice(0, 120)
  }
  return `${prefix}${randomHex(16)}`.slice(0, 120)
}

export function isSelectionOversized(text: string): boolean {
  return utf8ByteLength(text) > SELECTION_MAX_TEXT_BYTES
}
