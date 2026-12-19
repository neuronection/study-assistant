import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test } from 'vitest'

import {
  AI_TAB_SECTIONS,
  DEVELOPER_TAB_SECTIONS,
  SETTINGS_TABS,
  TOOLS_TAB_SECTIONS,
} from './SettingsPage'

// Settings-structure conformance wall (ADR-0033 / plan 27): the settings
// nav in this app must match the family contract vendored at
// contracts/settings-map.json. Structural placement changes go through the
// dev canonical copy first — never by editing the vendored file (which
// scripts/verify-wiring.sh keeps byte-identical) or the arrays alone.
// Plan 51 Q3c3a re-vendored the dev canonical with study's tools.retrieval
// aligned; career's aligned line is preserved.
const map = JSON.parse(
  readFileSync(join(__dirname, '..', '..', '..', '..', 'contracts', 'settings-map.json'), 'utf8'),
) as {
  domains: {
    id: string
    scope?: string
    secrets?: string
    home?: { tab: string; section?: string }
    adopters?: Record<string, string>
  }[]
  products: Record<
    string,
    {
      tabs: {
        id: string
        group: string
        admin?: boolean
        domains?: string[]
        sections?: { id: string; domains: string[]; status?: string }[]
      }[]
    }
  >
}

const declared = map.products['study-assistant'].tabs

const declaredSections = (tabId: string) =>
  (declared.find((tab) => tab.id === tabId)?.sections ?? []).map((section) => section.id)

describe('settings-map contract', () => {
  test("the vendored map declares study-assistant's tabs exactly as shipped", () => {
    expect(declared.map((tab) => tab.id)).toEqual([...SETTINGS_TABS])
    // Plan 85: Account sits immediately after General (app.account/app.security).
    expect(declared[0]?.id).toBe('general')
    expect(declared[1]?.id).toBe('account')
  })

  test("the declared ai tab sections match the app's AI sections", () => {
    expect(declaredSections('ai')).toEqual([...AI_TAB_SECTIONS])
  })

  test('the ai tab is declared as an instance-admin surface (plan 88a)', () => {
    const ai = declared.find((tab) => tab.id === 'ai')
    expect(ai?.admin).toBe(true)
  })

  test('the personas-admin tab is declared as an instance-admin surface (plan 87b)', () => {
    const personas = declared.find((tab) => tab.id === 'personas-admin')
    expect(personas?.admin).toBe(true)
    expect(personas?.group).toBe('tools')
    expect(personas?.sections).toEqual([{ id: 'personas', domains: ['tools.personas'] }])
  })

  test("the declared tools tab sections match the app's tools sections", () => {
    const declaredTools = declaredSections('tools')
    // tools.mcp-server is declared pending in the vendored map with home
    // section `mcp-server`; the product tools section list is synced in the
    // T3.5 contract train. The app hosts that pending section at its declared
    // canonical home meanwhile, and all aligned contract sections keep their
    // exact order.
    const pendingHomes = map.domains
      .filter(
        (domain) =>
          domain.home?.tab === 'tools' &&
          domain.adopters?.['study-assistant']?.startsWith('pending'),
      )
      .map((domain) => domain.home?.section)
      .filter(
        (section): section is string =>
          typeof section === 'string' && !declaredTools.includes(section),
      )
    expect(TOOLS_TAB_SECTIONS.filter((id) => !pendingHomes.includes(id))).toEqual(
      declaredTools,
    )
    expect(TOOLS_TAB_SECTIONS).toEqual(expect.arrayContaining(pendingHomes))
  })

  test('tools.mcp-server is pending with its canonical tools → mcp-server home', () => {
    const domain = map.domains.find((entry) => entry.id === 'tools.mcp-server')
    expect(domain).toBeDefined()
    expect(domain!.home).toEqual({ tab: 'tools', section: 'mcp-server' })
    expect(domain!.adopters?.['study-assistant']?.startsWith('pending')).toBe(true)
    expect(TOOLS_TAB_SECTIONS).toContain('mcp-server')
  })

  test("the declared developer tab sections match the app's developer sections", () => {
    expect(declaredSections('developer')).toEqual([...DEVELOPER_TAB_SECTIONS])
  })

  // INV-1/INV-2 (enforced part): every aligned section hosts only its own
  // group's domains. Pending sections are recorded debt with a target home
  // in the map — they must not gain new aligned settings on the way out.
  test('aligned ai sections host only ai.* domains (no tools drift back in)', () => {
    const ai = declared.find((tab) => tab.id === 'ai')
    expect(ai).toBeDefined()
    for (const section of ai!.sections ?? []) {
      if (section.status === 'pending') continue
      for (const domain of section.domains) {
        expect(domain.startsWith('ai.')).toBe(true)
      }
    }
  })

  test('tools sections host only tools.* domains', () => {
    const tools = declared.find((tab) => tab.id === 'tools')
    expect(tools).toBeDefined()
    for (const section of tools!.sections ?? []) {
      expect(section.status ?? 'aligned').toBe('aligned')
      for (const domain of section.domains) {
        expect(domain.startsWith('tools.')).toBe(true)
      }
    }
  })

  test('web search and discovery live in the tools tab declaration, not under ai', () => {
    const ai = declared.find((tab) => tab.id === 'ai')!
    const flatAiDomains = (ai.sections ?? []).flatMap((section) => section.domains)
    expect(flatAiDomains).not.toContain('tools.web-search')
    expect(flatAiDomains).not.toContain('tools.discovery')
    const tools = declared.find((tab) => tab.id === 'tools')!
    expect((tools.sections ?? []).flatMap((section) => section.domains)).toEqual(
      expect.arrayContaining(['tools.web-search', 'tools.discovery', 'tools.indexing']),
    )
  })

  test('tools.retrieval is aligned for study and hosted by the indexing section', () => {
    const retrieval = map.domains.find((domain) => domain.id === 'tools.retrieval')
    expect(retrieval).toBeDefined()
    expect(retrieval!.adopters?.['study-assistant']).toBe('aligned')
    expect(retrieval!.adopters?.['career-assistant']).toBe('aligned (plan 51 Q2)')
    expect(retrieval!.scope).toBe('instance (admin)')

    const indexing = declared
      .find((tab) => tab.id === 'tools')
      ?.sections?.find((section) => section.id === 'indexing')
    expect(indexing?.domains).toEqual(['tools.indexing', 'tools.retrieval'])
  })

  test('tools.personas is aligned for study and hosted by the personas section + admin tab', () => {
    const personas = map.domains.find((domain) => domain.id === 'tools.personas')
    expect(personas).toBeDefined()
    expect(personas!.adopters?.['study-assistant']?.startsWith('aligned')).toBe(true)

    const hosted = declared
      .find((tab) => tab.id === 'tools')
      ?.sections?.find((section) => section.id === 'personas')
    expect(hosted?.domains).toEqual(['tools.personas'])

    const admin = declared.find((tab) => tab.id === 'personas-admin')
    expect(admin?.admin).toBe(true)
    expect(admin?.sections).toEqual([{ id: 'personas', domains: ['tools.personas'] }])
  })

  test('app.storage is aligned for study and hosted by the developer storage section', () => {
    const storage = map.domains.find((domain) => domain.id === 'app.storage')
    expect(storage).toBeDefined()
    expect(storage!.adopters?.['study-assistant']).toBe('aligned')
    expect(storage!.scope).toBe('instance (admin)')
    expect(storage!.secrets).toBe('none')
    expect(storage!.home).toEqual({ tab: 'developer', section: 'storage' })

    const developer = declared.find((tab) => tab.id === storage!.home!.tab)
    expect(developer).toBeDefined()
    const hosted = developer!.sections?.find(
      (section) => section.id === storage!.home!.section
    )
    expect(hosted?.domains).toEqual(['app.storage'])
  })
})
