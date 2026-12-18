export type DetailTab =
  | 'source'
  | 'extraction'
  | 'original'
  | 'side-by-side'
  | 'formatted'
  | 'raw'
  | 'description'

export const DETAIL_TABS: DetailTab[] = [
  'source',
  'extraction',
  'original',
  'side-by-side',
  'formatted',
  'raw',
  'description',
]

export function isSourceMaterial(material: {
  kind: string
  mime: string | null
}): boolean {
  return material.kind === 'code' || material.kind === 'notebook'
}

export function isTextMaterial(material: {
  kind: string
  mime: string | null
}): boolean {
  if (isSourceMaterial(material)) {
    return false
  }
  return (
    material.kind === 'txt' ||
    material.kind === 'md' ||
    (material.mime?.startsWith('text/') ?? false)
  )
}

export function defaultMaterialTab(
  material: { kind: string; mime: string | null } | null | undefined,
): DetailTab {
  if (material !== null && material !== undefined && isSourceMaterial(material)) {
    return 'source'
  }
  return 'extraction'
}
