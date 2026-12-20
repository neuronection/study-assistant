import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import {
  Bot,
  Database,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Terminal,
  UserRound,
  Users as UsersIcon,
  Wrench,
} from 'lucide-react'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { SegmentedTabs } from '@/components/ui/segmented-tabs'
import { SettingsShell } from '@/components/ui/settings-shell'
import { getCurrentUser } from '@/lib/auth-session'
import { desktopBridge } from '@/lib/desktop-bridge'
import { splitHref } from './settingsLinks'
import { useSettingsReturn } from './settingsReturn'
import { AccountCard } from './AccountCard'
import { ConnectedClientsSection } from './ConnectedClientsSection'
import { ConnectorsSection } from './ConnectorsSection'
import { DataTab } from './DataTab'
import { DeveloperTab } from './DeveloperTab'
import { DiscoveryCard } from './DiscoveryCard'
import { GeneralTab } from './GeneralTab'
import { IndexingSection } from './IndexingSection'
import { LanguageSection } from './LanguageSection'
import { ModelsTab } from './ModelsTab'
import { PersonasAdminTab } from './PersonasAdminTab'
import { PersonasTab } from './PersonasTab'
import { ProvidersTab } from './ProvidersTab'
import { WebSearchSection } from './WebSearchSection'
import { SkillsTab } from './SkillsTab'
import { StorageStatusCard } from './StorageStatusCard'
import { TasksTab } from './TasksTab'
import { UsersTab } from './UsersTab'
import { WebSourcesCard } from './WebSourcesCard'

// Settings structure follows the family contract (contracts/settings-map.json,
// ADR-0033): the AI tab hosts exactly ai.* domains; web search, discovery,
// web sources, connectors, indexing and skills are tools.* and live in the
// tools tab. The arrays are exported for the settings-map conformance test.
export const SETTINGS_TABS = [
  'general',
  'account',
  'ai',
  'ai-admin',
  'tools',
  'personas-admin',
  'data',
  'users',
  'developer',
] as const
type Tab = (typeof SETTINGS_TABS)[number]

export const AI_TAB_SECTIONS = ['providers', 'models', 'tasks'] as const
type AiSection = (typeof AI_TAB_SECTIONS)[number]

export const TOOLS_TAB_SECTIONS = [
  'web-search',
  'discovery',
  'web-sources',
  'connectors',
  'mcp-server',
  'indexing',
  'language',
  'skills',
  'personas',
] as const
type ToolsSection = (typeof TOOLS_TAB_SECTIONS)[number]

export const DEVELOPER_TAB_SECTIONS = ['diagnostics', 'storage'] as const
type DeveloperSection = (typeof DEVELOPER_TAB_SECTIONS)[number]

type Section = AiSection | ToolsSection | DeveloperSection

// Storage is an instance/admin surface (plan 55 P4b2): it stays unreachable
// for non-admins even through a hand-written `?tab=developer&section=storage`
// URL, the same rule that hides the users tab.
const ADMIN_ONLY_SECTIONS: Partial<Record<Tab, readonly string[]>> = {
  developer: ['storage'],
}

// The desktop app is always local storage, so the operator card is not a
// desktop surface at all: filter the section out of the nav and the URL
// resolution, not only the card's render.
const DESKTOP_HIDDEN_SECTIONS: Partial<Record<Tab, readonly string[]>> = {
  developer: ['storage'],
}

// Web-only admin surfaces: multi-user account management and instance
// personas are hosted for the browser deployment. A class-D desktop app runs
// with an implicit local owner/admin (ADR-0069), so desktop keeps both the
// personal `ai` and system `ai-admin` tabs reachable for the owner while
// these web-only admin tabs — like the developer storage section — stay
// hidden and unreachable through direct URLs.
const WEB_ONLY_ADMIN_TABS: readonly Tab[] = ['users', 'personas-admin']

export function allowedSettingsTabs(isAdmin: boolean, isDesktop: boolean): Tab[] {
  return SETTINGS_TABS.filter((key) => {
    if (key === 'ai-admin') return isAdmin
    if (WEB_ONLY_ADMIN_TABS.includes(key)) return isAdmin && !isDesktop
    return true
  })
}

// Legacy deep links keep working (INV-6): the former top-level `search` tab
// (embeddings + OCR) folded into tools → indexing, and the AI tab's former
// skills / mcp sections moved to tools (plan 27 Phase 2).
const LEGACY_TAB_REDIRECTS: Record<string, { tab: Tab; section?: Section }> = {
  search: { tab: 'tools', section: 'indexing' },
}

const LEGACY_SECTION_REDIRECTS: Record<string, { tab: Tab; section: Section }> = {
  'ai:skills': { tab: 'tools', section: 'skills' },
  'ai:mcp': { tab: 'tools', section: 'connectors' },
}

const TAB_ICONS = {
  general: SlidersHorizontal,
  account: UserRound,
  ai: Sparkles,
  'ai-admin': Bot,
  tools: Wrench,
  'personas-admin': ShieldCheck,
  data: Database,
  users: UsersIcon,
  developer: Terminal,
} as const satisfies Record<Tab, typeof SlidersHorizontal>

const SECTIONS_PER_TAB: Record<Tab, readonly string[]> = {
  general: [],
  account: [],
  ai: AI_TAB_SECTIONS,
  'ai-admin': AI_TAB_SECTIONS,
  tools: TOOLS_TAB_SECTIONS,
  'personas-admin': [],
  data: [],
  users: [],
  developer: DEVELOPER_TAB_SECTIONS,
}

export function SettingsPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const returnInfo = useSettingsReturn()
  const shellRef = useRef<HTMLDivElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)
  const search = useSearch({ strict: false }) as {
    tab?: string
    section?: string
    persona?: string
  }

  // Users, Instance personas and Instance AI configuration are admin
  // surfaces: hidden — and unreachable via direct URLs such as
  // `?tab=users` / `?tab=ai-admin` — for everyone else. In desktop the
  // class-D implicit owner keeps both personal `ai` and system `ai-admin`
  // while the web-only admin tabs stay hidden. The personal `ai` tab is
  // available to every authenticated account.
  const isAdmin = getCurrentUser()?.is_admin ?? false
  const isDesktop = desktopBridge() !== undefined
  const allowedTabs: Tab[] = allowedSettingsTabs(isAdmin, isDesktop)

  const redirect = LEGACY_TAB_REDIRECTS[search.tab ?? '']
  const sectionRedirect =
    !redirect && search.section ? LEGACY_SECTION_REDIRECTS[`${search.tab}:${search.section}`] : undefined
  const requestedTab: Tab = redirect || sectionRedirect
    ? (redirect ?? sectionRedirect!).tab
    : (SETTINGS_TABS as readonly string[]).includes(search.tab ?? '')
      ? (search.tab as Tab)
      : 'general'
  const activeTab: Tab = allowedTabs.includes(requestedTab) ? requestedTab : 'general'

  const adminOnly = ADMIN_ONLY_SECTIONS[activeTab] ?? []
  const desktopHidden = isDesktop ? (DESKTOP_HIDDEN_SECTIONS[activeTab] ?? []) : []
  const sections = SECTIONS_PER_TAB[activeTab].filter(
    (section) =>
      (isAdmin || !adminOnly.includes(section)) && !desktopHidden.includes(section)
  )
  const requestedSection = redirect?.section ?? sectionRedirect?.section ?? search.section ?? ''
  const activeSection: string = sections.includes(requestedSection)
    ? requestedSection
    : sections[0]

  useEffect(() => {
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    const target =
      shellRef.current?.querySelector<HTMLElement>(
        '[data-as="settings-shell-back"]',
      ) ??
      shellRef.current?.querySelector<HTMLElement>(
        '[data-as="settings-shell-navitem"][aria-current="page"]',
      )
    target?.focus()
    return () => {
      const previous = previousFocusRef.current
      if (previous !== null && previous.isConnected) {
        previous.focus()
      }
    }
  }, [])

  const open = (next: Tab, nextSection?: Section, persona?: string) =>
    void navigate({
      to: '/settings',
      search: {
        tab: next,
        ...(nextSection ? { section: nextSection } : {}),
        ...(persona !== undefined ? { persona } : {}),
      },
    })

  const setPersonaView = (tab: Tab, section: Section | undefined, view: string | null | undefined) => {
    const nextPersona = view ?? undefined
    void navigate({
      to: '/settings',
      search: {
        tab,
        ...(section ? { section } : {}),
        ...(nextPersona !== undefined ? { persona: nextPersona } : {}),
      },
    })
  }

  const backToApp = () => {
    const previous = returnInfo.previousHref
    if (previous !== null && previous !== '') {
      const target = splitHref(previous)
      void navigate({
        to: target.pathname,
        search: target.search,
      } as never)
      return
    }
    void navigate({ to: '/' } as never)
  }

  const nav = allowedTabs.map((key) => ({
    id: key,
    icon: TAB_ICONS[key],
    label: t(`settings.tabs.${key}`),
    description: t(`settings.nav.${key}Desc`),
  }))

  const sectionTabs = sections.map((key) => ({
    value: key,
    label: t(`settings.tabs.${key}`),
  }))

  const sectionsAriaLabel =
    activeTab === 'ai-admin'
      ? t('settings.aiAdminSectionsAria')
      : t(`settings.${activeTab}SectionsAria`)

  const personaParam = search.persona
  const personaView =
    personaParam === undefined
      ? undefined
      : personaParam === 'new'
        ? null
        : personaParam

  const personaHref = (tab: Tab, section?: Section) => (persona: { id: string }) => {
    const params = new URLSearchParams({ tab })
    if (section !== undefined) params.set('section', section)
    params.set('persona', persona.id)
    return `/settings?${params.toString()}`
  }

  return (
    <div
      ref={shellRef}
      className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-8"
      data-testid="settings-focused-shell"
    >
      <SettingsShell
        nav={nav}
        active={activeTab}
        onNavigate={(id) => open(id as Tab)}
        header={{ icon: Settings, title: t('settings.title') }}
        back={{ label: t('settings.backToApp'), onBack: backToApp }}
        navAriaLabel={t('settings.navAria')}
        navClassName="lg:top-0 lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto"
      >
        <div className="space-y-4">
          <div>
            <h2 className="text-lg font-semibold">{t(`settings.tabs.${activeTab}`)}</h2>
            <p className="text-muted-foreground text-sm">
              {t(`settings.nav.${activeTab}Desc`)}
            </p>
          </div>
          <p role="status" aria-live="polite" className="sr-only">
            {t('settings.routeAnnouncement', {
              section: t(`settings.tabs.${activeTab}`),
            })}
          </p>
          {sections.length > 1 ? (
            <SegmentedTabs
              ariaLabel={sectionsAriaLabel}
              items={sectionTabs}
              value={activeSection}
              onValueChange={(next) => open(activeTab, next as Section)}
            />
          ) : null}
          {activeTab === 'ai' ? (
            <div
              className="border-border bg-subtle space-y-1 rounded-md border px-3 py-2 text-xs"
              data-testid="ai-personal-scope-note"
            >
              <p>{t('settings.aiPersonalScopeNote')}</p>
              {isAdmin ? (
                <Link
                  to="/settings"
                  search={{ tab: 'ai-admin' }}
                  className="text-primary inline-block underline underline-offset-2"
                >
                  {t('settings.openInstanceAi')}
                </Link>
              ) : null}
            </div>
          ) : null}
          {activeTab === 'ai-admin' ? (
            <div
              className="border-border bg-subtle space-y-1 rounded-md border px-3 py-2 text-xs"
              data-testid="ai-admin-scope-note"
            >
              <p>{t('settings.aiAdminScopeNote')}</p>
              <Link
                to="/settings"
                search={{ tab: 'ai' }}
                className="text-primary inline-block underline underline-offset-2"
              >
                {t('settings.openPersonalAi')}
              </Link>
            </div>
          ) : null}
          {activeTab === 'general' ? <GeneralTab /> : null}
          {activeTab === 'account' ? <AccountCard /> : null}
          {activeTab === 'ai' && activeSection === 'providers' ? (
            <ProvidersTab scope="user" onNavigate={(section) => open('ai', section)} />
          ) : null}
          {activeTab === 'ai' && activeSection === 'models' ? (
            <ModelsTab scope="user" />
          ) : null}
          {activeTab === 'ai' && activeSection === 'tasks' ? (
            <TasksTab scope="user" />
          ) : null}
          {activeTab === 'ai-admin' && activeSection === 'providers' ? (
            <ProvidersTab scope="system" onNavigate={(section) => open('ai-admin', section)} />
          ) : null}
          {activeTab === 'ai-admin' && activeSection === 'models' ? (
            <ModelsTab scope="system" />
          ) : null}
          {activeTab === 'ai-admin' && activeSection === 'tasks' ? (
            <TasksTab scope="system" />
          ) : null}
          {activeTab === 'tools' && activeSection === 'web-search' ? (
            <WebSearchSection />
          ) : null}
          {activeTab === 'tools' && activeSection === 'discovery' ? <DiscoveryCard /> : null}
          {activeTab === 'tools' && activeSection === 'web-sources' ? <WebSourcesCard /> : null}
          {activeTab === 'tools' && activeSection === 'connectors' ? (
            <ConnectorsSection />
          ) : null}
          {activeTab === 'tools' && activeSection === 'mcp-server' ? (
            <ConnectedClientsSection />
          ) : null}
          {activeTab === 'tools' && activeSection === 'indexing' ? <IndexingSection /> : null}
          {activeTab === 'tools' && activeSection === 'language' ? <LanguageSection /> : null}
          {activeTab === 'tools' && activeSection === 'skills' ? <SkillsTab /> : null}
          {activeTab === 'tools' && activeSection === 'personas' ? (
            <PersonasTab
              personaView={personaView}
              onPersonaViewChange={(view) =>
                setPersonaView(
                  'tools',
                  'personas',
                  view === undefined
                    ? undefined
                    : view === null
                      ? 'new'
                      : view,
                )
              }
              editorHref={personaHref('tools', 'personas')}
            />
          ) : null}
          {activeTab === 'personas-admin' ? (
            <PersonasAdminTab
              personaView={personaView}
              onPersonaViewChange={(view) =>
                setPersonaView(
                  'personas-admin',
                  undefined,
                  view === undefined
                    ? undefined
                    : view === null
                      ? 'new'
                      : view,
                )
              }
              editorHref={personaHref('personas-admin')}
            />
          ) : null}
          {activeTab === 'data' ? <DataTab /> : null}
          {activeTab === 'users' ? <UsersTab /> : null}
          {activeTab === 'developer' && activeSection === 'diagnostics' ? (
            <DeveloperTab />
          ) : null}
          {activeTab === 'developer' && activeSection === 'storage' ? (
            <StorageStatusCard />
          ) : null}
        </div>
      </SettingsShell>
    </div>
  )
}
