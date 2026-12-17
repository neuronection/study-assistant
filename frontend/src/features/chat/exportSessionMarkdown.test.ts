import { describe, expect, test } from 'vitest'

import { messagesToMarkdown } from './exportSessionMarkdown'
import type { ChatMessage } from '@/lib/api'

function message(overrides: Partial<ChatMessage>): ChatMessage {
  return {
    id: '1',
    role: 'user',
    markdown: '',
    blocks: [],
    citations: [],
    mentions: [],
    reads: [],
    tool_calls: [],
    proposals: [],
    grounded: null,
    variant_index: 1,
    variant_count: 1,
    ...overrides,
  }
}

describe('exportSessionMarkdown', () => {
  test('builds a markdown document with role headings and citations', () => {
    const markdown = messagesToMarkdown('Derivatives', [
      message({ markdown: 'What is the derivative of x^2?' }),
      message({
        id: '2',
        role: 'assistant',
        markdown: 'The derivative is 2x [1].',
        citations: [
          {
            index: 1,
            chunk_id: '3',
            material_id: '4',
            title: 'rules.md',
            quote: 'power rule',
          },
        ],
      }),
    ])
    expect(markdown).toContain('# Derivatives')
    expect(markdown).toContain('### 🙋 Question')
    expect(markdown).toContain('What is the derivative of x^2?')
    expect(markdown).toContain('### 🤖 Tutor')
    expect(markdown).toContain('The derivative is 2x [1].')
    expect(markdown).toContain('> [1] rules.md — “power rule”')
  })

  test('exports only public message/citation fields and never hidden approve/token/selection data', () => {
    const messageWithHidden = {
      ...message({
        id: '2',
        role: 'assistant',
        markdown: 'Visible answer [1].',
        citations: [
          {
            index: 1,
            chunk_id: '3',
            material_id: '4',
            title: 'rules.md',
            quote: 'power rule',
            handle: 'p1',
            evidence_id: 'ev-public',
          },
        ],
      }),
      approval_token: 'SECRET_TOKEN_777',
      hidden_approval: { token: 'SECRET_TOKEN_777' },
      evidence: [
        {
          handle: 'sel',
          ordinal: 0,
          evidence: {
            id: 'ev-secret',
            safe_label: 'secret label',
            quote: 'SECRET_SELECTION_555',
            approval_token: 'SECRET_TOKEN_777',
          },
        },
      ],
    } as unknown as ChatMessage
    const markdown = messagesToMarkdown('Derivatives', [messageWithHidden])
    expect(markdown).toContain('Visible answer [1].')
    expect(markdown).not.toContain('SECRET_TOKEN_777')
    expect(markdown).not.toContain('SECRET_SELECTION_555')
    expect(markdown).not.toContain('hidden_approval')
  })
})
