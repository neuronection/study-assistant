import type { Block } from './types'

function stripInlineMarkdown(value: string): string {
  let text = value
  // Fenced code blocks keep their content without fence markers or language info.
  text = text.replace(/```[^\n]*\n([\s\S]*?)```/g, '$1')
  text = text.replace(/~~([^~\n]+)~~/g, '$1')
  text = text.replace(/\*\*([^*\n]+)\*\*/g, '$1')
  text = text.replace(/__([^_\n]+)__/g, '$1')
  text = text.replace(/\*([^*\n]+)\*/g, '$1')
  text = text.replace(/(^|[^\w])_([^_\n]+)_(?=[^\w]|$)/g, '$1$2')
  // Images render as their alt text (or a placeholder), never as markdown URLs.
  text = text.replace(/!\[([^\]]*)\]\([^)]*\)/g, (_match, alt: string) =>
    alt.trim().length > 0 ? `[image: ${alt.trim()}]` : '',
  )
  // Inline links render as their label.
  text = text.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
  // Citations and mention tokens render as chips; drop raw markup tokens.
  text = text.replace(/\[\[cite:[^\]]+\]\]/g, '')
  text = text.replace(/`([^`\n]+)`/g, '$1')
  text = text.replace(/\$\$([^$]+)\$\$/g, '$1')
  text = text.replace(/\$([^$\n]+)\$/g, '$1')
  text = text.replace(/\\\((.+?)\\\)/g, '$1')
  text = text.replace(/\\\[(.+?)\\\]/g, '$1')
  return text
}

export function markdownToPlainText(markdown: string): string {
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n')
  let inFence = false
  const out: string[] = []
  for (const rawLine of lines) {
    if (/^\s*```/.test(rawLine)) {
      inFence = !inFence
      if (!inFence) {
        continue
      }
      continue
    }
    if (inFence) {
      out.push(rawLine)
      continue
    }
    let line = rawLine
    line = line.replace(/^\s{0,3}#{1,6}\s+/, '')
    line = line.replace(/^\s{0,3}>\s?/, '')
    line = line.replace(/^\s*[-*+]\s+/, '')
    line = line.replace(/^\s*\d+[.)]\s+/, '')
    line = stripInlineMarkdown(line)
    out.push(line.replace(/[ \t]+$/u, ''))
  }
  return out.join('\n').replace(/\n{3,}/g, '\n\n').trim()
}

function blockPlainText(block: Block): string {
  switch (block.type) {
    case 'text':
      return markdownToPlainText(typeof block.md === 'string' ? block.md : '')
    case 'mention':
      return typeof block.title === 'string'
        ? block.title
        : typeof block.ref === 'string'
          ? block.ref
          : ''
    case 'math':
      return typeof block.latex === 'string' ? block.latex : ''
    case 'diagram':
      return typeof block.mermaid === 'string' ? block.mermaid : ''
    case 'table': {
      const rows = Array.isArray(block.rows) ? block.rows : []
      const body = rows
        .map((row) => (Array.isArray(row) ? row.join('\t') : ''))
        .join('\n')
      const caption =
        typeof block.caption === 'string' && block.caption.trim().length > 0
          ? `${body.length > 0 ? '\n' : ''}${block.caption}`
          : ''
      return `${body}${caption}`
    }
    case 'code':
      return typeof block.code === 'string' ? block.code : ''
    case 'image':
      return typeof block.alt === 'string' && block.alt.trim().length > 0
        ? `[image: ${block.alt.trim()}]`
        : ''
    default:
      return ''
  }
}

export function blocksToPlainText(blocks: readonly Block[]): string {
  return blocks
    .map((block) => blockPlainText(block))
    .filter((entry) => entry.trim().length > 0)
    .join('\n\n')
}

export function extractionPlainText(
  blocks: readonly Block[] | null | undefined,
  markdown: string,
): string {
  const blockList = blocks ?? []
  if (blockList.length > 0) {
    const projected = blocksToPlainText(blockList)
    return projected.length > 0 ? projected : markdownToPlainText(markdown)
  }
  return markdownToPlainText(markdown)
}
