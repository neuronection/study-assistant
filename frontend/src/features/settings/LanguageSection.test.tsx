import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { LanguageSection } from './LanguageSection'

const getProfilePreferences = vi.fn()
const updateProfilePreferences = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    getProfilePreferences: () => getProfilePreferences(),
    updateProfilePreferences: (prefs: unknown) => updateProfilePreferences(prefs),
  }
})

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <LanguageSection />
    </QueryClientProvider>,
  )
}

describe('LanguageSection', () => {
  beforeEach(() => {
    getProfilePreferences.mockReset().mockResolvedValue({
      use_embeddings: true,
      ocr_image_max_edge: 1568,
      discovery: { enabled: [], sites: [] },
      daily_brief: { enabled: false, time: '07:00', length_minutes: 5, voice: null },
      ai_language: 'auto',
    })
    updateProfilePreferences.mockReset().mockResolvedValue({})
  })

  test('defaults to automatic and renders the picker', async () => {
    renderSection()
    expect(await screen.findByText('Automatic (match material and messages)')).toBeInTheDocument()
    expect(
      screen.getByRole('combobox', { name: 'Generated content language' })
    ).toBeInTheDocument()
  })
})
