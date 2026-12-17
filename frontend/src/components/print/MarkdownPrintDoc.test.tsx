import { render, screen } from '@testing-library/react'
import { describe, expect, test } from 'vitest'

import { MarkdownPrintDoc } from './MarkdownPrintDoc'

describe('MarkdownPrintDoc', () => {
  test('renders external images inert while keeping safe same-origin images', () => {
    const { container } = render(
      <MarkdownPrintDoc
        title="Print test"
        markdown={[
          '![external](https://attacker.example/x.png)',
          '![local](/api/v1/blobs/abc)',
          '[js](javascript:alert(1))',
        ].join('\n\n')}
        autoPrint={false}
      />,
    )
    expect(container.querySelector('img[src^="https://attacker.example"]')).toBeNull()
    expect(container.textContent).toContain('[image: external]')
    const local = container.querySelector('img[src="/api/v1/blobs/abc"]')
    expect(local).not.toBeNull()
    for (const anchor of Array.from(container.querySelectorAll('a'))) {
      expect(anchor.getAttribute('href') ?? '').not.toMatch(/^javascript:/i)
    }
    expect(screen.getByRole('heading', { name: 'Print test' })).toBeInTheDocument()
  })
})
