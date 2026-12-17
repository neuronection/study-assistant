import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { SelectionComposer } from './SelectionComposer'
import { EvidenceChips } from './EvidenceInspector'
import { ManualCardDialog } from './ManualCardDialog'
import { QuoteIntoNoteDialog } from './QuoteIntoNoteDialog'
import { KeyboardSelectionDialog } from '@/features/library/KeyboardSelectionDialog'
import { SelectionSurface } from '@/features/library/SelectionSurface'
import { useSelectionStore } from '@/features/library/selectionStore'
import { StudyChatProvider } from '@/features/chat/useStudyChat'
import type { EvidenceLinkOut } from '@/lib/api'

expect.extend(matchers)

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCourses: () => Promise.resolve([{ id: '3', title: 'Calculus' }]),
    listChatSessions: () => Promise.resolve([]),
    courseTree: () => Promise.resolve([]),
    createChatSession: () =>
      Promise.resolve({
        id: 's-1',
        public_id: 'uuid-1',
        course_id: '3',
        node_id: null,
        title: 'Selection chat',
      }),
    previewEvidence: () => new Promise(() => undefined),
  }
})

vi.mock('@/lib/ws-client', () => ({
  getWsClient: () => ({ subscribe: vi.fn(() => () => undefined) }),
}))

vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: '/' } }),
  useNavigate: () => vi.fn(),
  Link: ({
    children,
    to,
    className,
  }: {
    children: React.ReactNode
    to: string
    className?: string
  }) => (
    <a href={to} className={className}>
      {children}
    </a>
  ),
}))

async function expectNoViolations(container: HTMLElement) {
  const results = await axe(container)
  const assertion = expect(results) as unknown as {
    toHaveNoViolations: () => void
  }
  assertion.toHaveNoViolations()
}

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <StudyChatProvider sessionId={null}>{node}</StudyChatProvider>
    </QueryClientProvider>,
  )
}

const evidenceLink: EvidenceLinkOut = {
  handle: 'p1',
  ordinal: 0,
  evidence: {
    id: 'ev-1',
    evidence_kind: 'material',
    safe_label: 'Limits chapter',
    retention: 'excerpt',
    quote: 'A limit describes behavior near a point.',
    quote_truncated: false,
    quote_bytes: 41,
    locator_schema_version: 1,
    locator: { coordinate_space: 'chunk', chunk_id: 'chunk-1' },
    verification_state: 'exact',
    created_via: 'study_ui',
    material_id: 'm1',
    created_at: '2026-12-17T00:00:00Z',
  },
}

describe('new selection surfaces accessibility', () => {
  beforeEach(() => {
    useSelectionStore.getState().clearActive()
  })

  test('SelectionSurface toolbar and menu have no axe violations', async () => {
    const { container } = wrap(
      <SelectionSurface
        contentRef={{ current: null }}
        materialId="7"
        materialTitle="Notes"
        courseId="3"
        extractionVersion={2}
        markdown="alpha beta"
        canEdit={false}
        onStartEditing={vi.fn()}
      >
        <p data-testid="axe-line">alpha beta</p>
      </SelectionSurface>,
    )
    const line = screen.getByTestId('axe-line')
    const range = document.createRange()
    range.selectNodeContents(line)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    fireEvent.mouseUp(line.closest('[data-selection-surface]')!)
    await screen.findByRole('toolbar')
    await expectNoViolations(container)
    fireEvent.click(screen.getByRole('button', { name: 'More selection actions' }))
    await screen.findByRole('menu', { name: 'Selection actions' })
    await expectNoViolations(container)
  })

  test('EvidenceInspector dialog has no axe violations', async () => {
    const { container } = wrap(<EvidenceChips links={[evidenceLink]} />)
    fireEvent.click(
      await screen.findByRole('button', { name: /Evidence p1/ }),
    )
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    await expectNoViolations(container)
  })

  test('retention confirmation dialog has no axe violations', async () => {
    const { container } = wrap(<EvidenceChips links={[evidenceLink]} />)
    fireEvent.click(
      await screen.findByRole('button', { name: /Evidence p1/ }),
    )
    await screen.findByRole('dialog', { name: 'Evidence p1' })
    fireEvent.click(screen.getByRole('button', { name: 'Keep as reference only' }))
    await screen.findByRole('alertdialog', {
      name: 'Change retention to Reference only?',
    })
    await expectNoViolations(container)
  })

  test('SelectionComposer has no axe violations', async () => {
    const { container } = wrap(
      <SelectionComposer
        open
        selectionText="alpha beta"
        source={{
          materialId: '7',
          title: 'Notes',
          courseId: '3',
          nodeId: null,
          extractionVersion: 2,
        }}
        initialIntent="ask"
        onClose={vi.fn()}
      />,
    )
    await screen.findByRole('dialog', { name: 'Ask about this selection' })
    await expectNoViolations(container)
  })

  test('KeyboardSelectionDialog has no axe violations', async () => {
    const { container } = render(
      <KeyboardSelectionDialog
        open
        text="alpha beta"
        onClose={vi.fn()}
        onUseText={vi.fn()}
      />,
    )
    await screen.findByRole('dialog', { name: 'Select with keyboard' })
    await expectNoViolations(container)
  })

  test('ManualCardDialog has no axe violations', async () => {
    const { container } = wrap(
      <ManualCardDialog
        open
        onClose={vi.fn()}
        selectionText="alpha beta"
        source={{ title: 'Notes', courseId: '3', nodeId: null }}
      />,
    )
    await screen.findByRole('dialog', { name: 'Make card' })
    await expectNoViolations(container)
  })

  test('QuoteIntoNoteDialog has no axe violations', async () => {
    const { container } = wrap(
      <QuoteIntoNoteDialog
        open
        onClose={vi.fn()}
        selectionText="alpha beta"
        source={{
          materialId: '7',
          title: 'Notes',
          courseId: '3',
          nodeId: null,
          extractionVersion: 2,
        }}
        noteId={null}
      />,
    )
    await screen.findByRole('dialog', { name: 'Create note from quote' })
    await expectNoViolations(container)
  })
})
