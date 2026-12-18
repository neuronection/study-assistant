import { render } from '@testing-library/react'
import { useRef } from 'react'
import { describe, expect, test, vi } from 'vitest'
import { axe } from 'vitest-axe'
import * as matchers from 'vitest-axe/matchers'

import { buildSourceMapping } from '@/lib/sourceOffsets'
import { CodeSourceView } from './CodeSourceView'
import { SourceKeyboardSelectionDialog } from './SourceKeyboardSelectionDialog'

expect.extend(matchers)

function CodeProbe() {
  const textRef = useRef<HTMLElement | null>(null)
  return (
    <div
      role="region"
      tabIndex={0}
      aria-label="Read-only source view"
      aria-describedby="summary"
    >
      <p id="summary" className="sr-only">
        Code · 2 lines · Read-only
      </p>
      <CodeSourceView text={'alpha\nbeta'} textRef={textRef} />
    </div>
  )
}

describe('source viewer accessibility', () => {
  const assertClean = async (container: HTMLElement) => {
    const results = await axe(container)
    const assertion = expect(results) as unknown as {
      toHaveNoViolations: () => void
    }
    assertion.toHaveNoViolations()
  }

  test('line-numbered code viewer has no axe violations', async () => {
    const { container } = render(<CodeProbe />)
    await assertClean(container)
  })

  test('keyboard selection dialog has no axe violations', async () => {
    const mapping = buildSourceMapping('alpha\nbeta\n')
    const { container } = render(
      <SourceKeyboardSelectionDialog
        open
        mapping={mapping}
        formatLabel="Code"
        onClose={vi.fn()}
        onUseRange={vi.fn()}
      />,
    )
    await assertClean(container)
  })
})
