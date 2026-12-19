import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

import { ConnectorsSection } from './ConnectorsSection'

const listCalendarProviders = vi.fn()
const listCalendarLinks = vi.fn()
const listCourses = vi.fn()
const listMcpServers = vi.fn()
const getMcpCharter = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    listCalendarProviders: () => listCalendarProviders(),
    listCalendarLinks: () => listCalendarLinks(),
    listCourses: () => listCourses(),
    listMcpServers: () => listMcpServers(),
    getMcpCharter: () => getMcpCharter(),
  }
})

function renderTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ConnectorsSection />
    </QueryClientProvider>,
  )
}

describe('ConnectorsSection', () => {
  beforeEach(() => {
    listCalendarProviders.mockResolvedValue({ providers: [] })
    listCalendarLinks.mockResolvedValue([])
    listCourses.mockResolvedValue([])
    listMcpServers.mockResolvedValue([])
    getMcpCharter.mockResolvedValue({
      capabilities: ['secrets'],
      t3_perimeter_disclosure: 'External process.',
    })
  })

  test('renders the cloud calendars card', async () => {
    renderTab()
    expect(await screen.findByRole('heading', { name: 'Cloud calendars' })).toBeInTheDocument()
  })

  test('points to Connected clients instead of rendering a second MCP server card', async () => {
    renderTab()
    const pointer = await screen.findByTestId('mcp-connected-clients-pointer')
    expect(pointer).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Connected clients' })).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Open Connected clients' })
    expect(link).toHaveAttribute('href', '/settings?tab=tools&section=mcp-server')
    expect(link.className).toContain('min-h-11')
    expect(screen.queryByText('python -m studyassistant mcp')).not.toBeInTheDocument()
    expect(screen.queryByText(/read-only by design/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy command' })).not.toBeInTheDocument()
  })
})
