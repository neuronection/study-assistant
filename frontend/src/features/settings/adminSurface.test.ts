import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test } from 'vitest'

import { SETTINGS_TABS, allowedSettingsTabs } from './SettingsPage'

// Family admin-surface conformance wall (ADR-0082 / plan 88c): the vendored
// contract and the generated route manifest must agree, every manifest route
// must map to a declared study resource or a dated manual_review entry, and
// every declared UI route (query grammar included) must be present. The dev
// generator owns freshness (`generate-admin-routes.py --check`); this test
// keeps the product side honest about coverage and classification.
const repo = join(__dirname, '..', '..', '..', '..')
const STUDY = 'study-assistant'
const ADMIN_ROLE = 'is_admin'
const ROUTE_CLASSES = new Set(['public', 'auth', 'session', 'token'])
const METHODS = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'])
const SCOPES = new Set(['system', 'tenant', 'user'])
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

interface ProductConfig {
  ui_routes?: Record<string, string>
  scopes?: string[]
  adoption?: {
    status?: string
    allowlist?: string[]
  }
}

interface Resource {
  id: string
  baseline?: {
    audit?: {
      actions?: Record<string, string[]>
    }
    permission?: {
      role_flag?: Record<string, string>
    }
  }
  product_configs?: Record<string, ProductConfig>
}

interface ProductDeclaration {
  implemented_scopes?: string[]
  permission_source?: string
  admin_role?: string
  route_manifest?: string | null
}

interface AdminContract {
  schema: number
  contract: string
  resources: Resource[]
  products: Record<string, ProductDeclaration>
}

interface ManualReview {
  reason?: string
  owner?: string
  target_phase?: string
  expiry?: string
  baseline_count?: number
}

interface AdminRoute {
  method?: string
  path?: string
  name?: string
  class?: string
  permission?: string
  role?: string
  scope?: string
  resource?: string
  ui_route?: string
  source?: string
  manual_review?: ManualReview
}

interface RouteManifest {
  schema: number
  product: string
  generated_by: string
  routes: AdminRoute[]
}

function readJson<T>(relativePath: string): T {
  return JSON.parse(readFileSync(join(repo, relativePath), 'utf8')) as T
}

const contract = readJson<AdminContract>('contracts/admin-surface.json')
const manifest = readJson<RouteManifest>('contracts/admin-routes.json')
const source = readJson<RouteManifest>('contracts/admin-routes.source.json')

const studyProduct = contract.products[STUDY]

function routeKey(route: AdminRoute): string {
  return `${(route.method ?? '').toUpperCase()} ${route.path ?? ''} ${route.ui_route ?? ''}`
}

function routeIdentity(route: AdminRoute): string {
  return [
    (route.method ?? '').toUpperCase(),
    route.path ?? '',
    route.name ?? '',
    route.ui_route ?? '',
    route.resource ?? '',
  ].join('|')
}

function reviewErrors(route: AdminRoute): string[] {
  const errors: string[] = []
  const review = route.manual_review
  if (!review) {
    return [`${routeKey(route)}: route has no resource and no manual_review`]
  }
  if (!review.reason?.trim()) errors.push(`${routeKey(route)}: manual_review needs reason`)
  if (!review.owner?.trim()) errors.push(`${routeKey(route)}: manual_review needs owner`)
  if (!review.target_phase) errors.push(`${routeKey(route)}: manual_review needs target_phase`)
  if (!ISO_DATE.test(review.expiry ?? '')) {
    errors.push(`${routeKey(route)}: manual_review needs an ISO expiry`)
  }
  if (!Number.isInteger(review.baseline_count) || (review.baseline_count ?? 0) <= 0) {
    errors.push(`${routeKey(route)}: manual_review needs a positive baseline_count`)
  }
  return errors
}

function routeErrors(route: AdminRoute): string[] {
  const errors: string[] = []
  if (!route.method || !METHODS.has(route.method.toUpperCase())) {
    errors.push(`${routeKey(route)}: invalid method`)
  }
  if (!route.path?.startsWith('/')) {
    errors.push(`${routeKey(route)}: path must start with '/'`)
  }
  if (!route.name?.trim()) errors.push(`${routeKey(route)}: name is required`)
  if (!route.class || !ROUTE_CLASSES.has(route.class)) {
    errors.push(`${routeKey(route)}: invalid class`)
  }
  if (!route.resource) return [...errors, ...reviewErrors(route)]

  const resource = contract.resources.find((entry) => entry.id === route.resource)
  if (!resource) return [...errors, `${routeKey(route)}: unknown resource ${route.resource}`]
  const config = resource.product_configs?.[STUDY]
  if (!config) {
    return [...errors, `${routeKey(route)}: ${route.resource} has no ${STUDY} config`]
  }
  if (config.adoption?.status === 'n/a') {
    errors.push(`${routeKey(route)}: ${route.resource} is n/a for ${STUDY}`)
  }
  if (!route.scope || !SCOPES.has(route.scope)) {
    errors.push(`${routeKey(route)}: scope must be system|tenant|user`)
  }
  const uiScopes = Object.entries(config.ui_routes ?? {})
    .filter(([, ui]) => ui === route.ui_route)
    .map(([scope]) => scope)
  if (route.scope && uiScopes.length > 0 && !uiScopes.includes(route.scope)) {
    errors.push(
      `${routeKey(route)}: scope ${route.scope} does not match ui_route scope ${uiScopes.join(',')}`,
    )
  } else if (route.scope && uiScopes.length === 0 && !(config.scopes ?? []).includes(route.scope)) {
    errors.push(`${routeKey(route)}: scope ${route.scope} is not declared for ${route.resource}`)
  }
  if (route.role && route.role !== studyProduct?.admin_role) {
    errors.push(`${routeKey(route)}: role ${route.role} is not the study admin role`)
  }
  if (!route.permission && !route.role) {
    errors.push(`${routeKey(route)}: permission or role is required`)
  }
  if (route.permission) {
    const roleFlag = resource.baseline?.permission?.role_flag ?? {}
    if (route.scope === 'user') {
      // A user-scope row that claims a settings home is not an admin surface.
      // Plain user API rows (plan-89 canonical paths) need no settings home.
      if (route.ui_route && config.ui_routes?.user !== route.ui_route) {
        errors.push(`${routeKey(route)}: user route is not declared for ${route.resource}`)
      }
      // Owner-implicit personal surfaces (e.g. /me/ai/*) use the
      // authenticated principal, while user rows that go through a shared
      // resource keep the declared role_flag read permission.
      const userPermissions = new Set(['authenticated', roleFlag.read])
      if (!userPermissions.has(route.permission)) {
        errors.push(
          `${routeKey(route)}: permission ${route.permission} is not the study user read permission ${roleFlag.read ?? 'authenticated'}`,
        )
      }
    } else if (route.permission !== studyProduct?.admin_role) {
      errors.push(
        `${routeKey(route)}: permission ${route.permission} is not the study admin role ${ADMIN_ROLE}`,
      )
    }
  }
  if (route.ui_route) {
    const declared = Object.values(config.ui_routes ?? {})
    if (!declared.includes(route.ui_route)) {
      errors.push(`${routeKey(route)}: ui_route ${route.ui_route} is not declared for ${route.resource}`)
    }
  }
  return errors
}

function manifestErrors(value: RouteManifest): string[] {
  const errors: string[] = []
  if (value.schema !== 1) errors.push('manifest schema must be 1')
  if (value.product !== STUDY) errors.push(`manifest product must be ${STUDY}`)
  if (value.generated_by !== 'scripts/generate-admin-routes.py') {
    errors.push('manifest must be generated by scripts/generate-admin-routes.py')
  }
  const seen = new Set<string>()
  for (const route of value.routes) {
    const key = routeKey(route)
    if (seen.has(key)) errors.push(`${key}: duplicate route`)
    seen.add(key)
    errors.push(...routeErrors(route))
  }

  const contractUI = new Set<string>()
  const allowlist = new Set<string>()
  for (const resource of contract.resources) {
    const config = resource.product_configs?.[STUDY]
    if (!config || config.adoption?.status === 'n/a') continue
    for (const ui of Object.values(config.ui_routes ?? {})) contractUI.add(ui)
    for (const entry of config.adoption?.allowlist ?? []) allowlist.add(entry)
  }
  const manifestUI = new Set(
    value.routes
      .map((route) => route.ui_route)
      .filter((ui): ui is string => typeof ui === 'string' && ui.length > 0),
  )
  for (const ui of contractUI) {
    if (!manifestUI.has(ui)) errors.push(`missing contract ui_route ${ui}`)
  }
  for (const entry of allowlist) {
    if (!contractUI.has(entry) && !manifestUI.has(entry)) {
      errors.push(`allowlist entry ${entry} does not resolve to a route`)
    }
  }
  if (value.routes.length === 0) errors.push('manifest must declare the real admin routes')
  return errors
}

function sourceErrors(value: RouteManifest, sourceValue: RouteManifest): string[] {
  const errors: string[] = []
  const manifestIdentities = new Set(value.routes.map(routeIdentity))
  const sourceIdentities = new Set(sourceValue.routes.map(routeIdentity))
  for (const identity of sourceIdentities) {
    if (!manifestIdentities.has(identity)) errors.push(`source route missing from manifest: ${identity}`)
  }
  for (const identity of manifestIdentities) {
    if (!sourceIdentities.has(identity)) errors.push(`manifest route missing from source: ${identity}`)
  }
  return errors
}

function withRoutes(routes: AdminRoute[]): RouteManifest {
  return { ...manifest, routes }
}

describe('study admin surface (plan 88c)', () => {
  test('the vendored contract declares study-assistant with a route manifest', () => {
    expect(contract.schema).toBe(1)
    expect(contract.contract).toBe('admin-surface')
    expect(studyProduct).toBeDefined()
    expect(studyProduct.permission_source).toBe('role_flag')
    expect(studyProduct.admin_role).toBe(ADMIN_ROLE)
    expect(studyProduct.route_manifest).toBe('contracts/admin-routes.json')
  })

  test('the generated manifest is complete and every route maps or is reviewed', () => {
    expect(manifestErrors(manifest)).toEqual([])
  })

  test('the committed manifest is exactly the generated source', () => {
    expect(sourceErrors(manifest, source)).toEqual([])
  })

  test('query-grammar admin UI routes are recorded exactly', () => {
    const users = manifest.routes.find(
      (route) => route.resource === 'app.users' && route.ui_route,
    )
    const aiAdmin = manifest.routes.find(
      (route) => route.resource === 'ai.tasks' && route.ui_route === '/settings?tab=ai-admin',
    )
    const aiPersonal = manifest.routes.find(
      (route) => route.resource === 'ai.tasks' && route.ui_route === '/settings?tab=ai',
    )
    const personasAdmin = manifest.routes.find(
      (route) =>
        route.resource === 'tools.personas' &&
        route.ui_route === '/settings?tab=personas-admin',
    )
    const personasPersonal = manifest.routes.find(
      (route) =>
        route.resource === 'tools.personas' && route.ui_route === '/settings?tab=tools',
    )
    expect(users?.ui_route).toBe('/settings?tab=users')
    expect(aiAdmin).toMatchObject({
      ui_route: '/settings?tab=ai-admin',
      scope: 'system',
      permission: 'is_admin',
      source: 'nav_admin',
    })
    expect(aiPersonal).toMatchObject({
      ui_route: '/settings?tab=ai',
      scope: 'user',
      permission: 'authenticated',
      source: 'nav_user',
    })
    expect(personasAdmin?.ui_route).toBe('/settings?tab=personas-admin')
    expect(personasPersonal?.ui_route).toBe('/settings?tab=tools')
    // A bare /settings would lose the tab and silently widen the surface.
    expect(
      manifest.routes.some(
        (route) => route.resource === 'app.users' && route.ui_route === '/settings',
      ),
    ).toBe(false)
    expect(
      manifest.routes.some((route) => route.resource === 'ai.tasks' && route.ui_route === '/settings'),
    ).toBe(false)
    expect(
      manifest.routes.some(
        (route) => route.resource === 'tools.personas' && route.ui_route === '/settings',
      ),
    ).toBe(false)
  })

  test('tools.personas is declared with user+system homes and audited', () => {
    const resource = contract.resources.find((entry) => entry.id === 'tools.personas')
    expect(resource).toBeDefined()
    const config = resource?.product_configs?.[STUDY]
    expect(config?.scopes).toEqual(['system', 'user'])
    expect(Object.values(config?.ui_routes ?? {}).sort()).toEqual([
      '/settings?tab=personas-admin',
      '/settings?tab=tools',
    ])
    const adopted = resource?.baseline?.audit?.actions?.[STUDY] ?? []
    expect(adopted).toEqual(
      expect.arrayContaining([
        'persona.create',
        'persona.update',
        'persona.publish',
        'persona.archive',
        'persona.duplicate',
        'persona.default.set',
        'persona.default.lock',
        'persona.version.restore',
        'persona.draft',
      ]),
    )
    expect(manifest.routes.filter((route) => route.resource === 'tools.personas')).toHaveLength(
      50,
    )
    const personal = manifest.routes.find(
      (route) =>
        route.resource === 'tools.personas' && route.ui_route === '/settings?tab=tools',
    )
    expect(personal).toMatchObject({
      scope: 'user',
      permission: 'authenticated',
      source: 'nav_user',
    })
    const admin = manifest.routes.find(
      (route) =>
        route.resource === 'tools.personas' &&
        route.ui_route === '/settings?tab=personas-admin',
    )
    expect(admin).toMatchObject({
      scope: 'system',
      permission: 'is_admin',
      source: 'nav_admin',
    })
  })

  test('the real admin route groups are all present (no omitted surface)', () => {
    const hasReview = (route: AdminRoute) => Boolean(route.manual_review)
    const groups: Array<[string, (route: AdminRoute) => boolean, number]> = [
      ['app.users', (route) => route.resource === 'app.users', 4],
      ['ai.tasks', (route) => route.resource === 'ai.tasks', 14],
      ['app.storage', (route) => route.resource === 'app.storage', 1],
      ['tools.personas', (route) => route.resource === 'tools.personas', 50],
      ['backup', (route) => hasReview(route) && route.path?.startsWith('/api/v1/backup/') === true, 7],
      [
        'retrieval',
        (route) => hasReview(route) && route.path?.startsWith('/api/v1/admin/retrieval/') === true,
        17,
      ],
      [
        'ai.providers',
        (route) =>
          hasReview(route) &&
          (route.path?.startsWith('/api/v1/providers') === true ||
            route.path?.startsWith('/api/v1/ai/providers') === true),
        22,
      ],
      [
        'ai.models',
        (route) =>
          hasReview(route) &&
          (route.path?.startsWith('/api/v1/models') === true ||
            route.path?.startsWith('/api/v1/ai/models') === true),
        8,
      ],
      [
        'skills',
        (route) =>
          hasReview(route) &&
          (route.path?.startsWith('/api/v1/skills') === true ||
            route.path?.startsWith('/api/v1/tools/skills') === true),
        28,
      ],
      [
        'tools.connectors',
        (route) =>
          hasReview(route) &&
          (route.path?.startsWith('/api/v1/mcp/') === true ||
            route.path?.startsWith('/api/v1/tools/connectors') === true),
        12,
      ],
      [
        'tools.mcp-server',
        (route) =>
          hasReview(route) && route.path?.startsWith('/api/v1/mcp-server/descriptor') === true,
        1,
      ],
      [
        'tools.web-search',
        (route) =>
          hasReview(route) &&
          (route.path?.startsWith('/api/v1/search-providers') === true ||
            route.path?.startsWith('/api/v1/tools/web-search') === true),
        14,
      ],
      [
        'instance.auth_mode',
        (route) => hasReview(route) && route.path === '/api/v1/admin/instance',
        1,
      ],
    ]
    for (const [label, matches, expected] of groups) {
      expect(manifest.routes.filter(matches), `${label} admin routes`).toHaveLength(expected)
    }
    expect(manifest.routes).toHaveLength(194)
  })

  test('the Users auth-mode control is declared as reviewed debt, not dropped', () => {
    const authMode = manifest.routes.find(
      (route) => route.method?.toUpperCase() === 'PATCH' && route.path === '/api/v1/admin/instance',
    )
    expect(authMode?.manual_review?.owner).toBe('study')
    expect(authMode?.manual_review?.target_phase).toBe('4')
    expect(authMode?.manual_review?.expiry).toBe('2027-02-01')
    expect(authMode?.manual_review?.reason).toContain('auth-mode')
  })

  test('settings nav ships personal ai and admin Users/Instance AI/personas tabs, gating web-only admin tabs on desktop and non-admins', () => {
    expect([...SETTINGS_TABS]).toEqual(
      expect.arrayContaining(['users', 'ai', 'ai-admin', 'personas-admin']),
    )
    const sourceText = readFileSync(join(__dirname, 'SettingsPage.tsx'), 'utf8')
    expect(sourceText).toContain("activeTab === 'users'")
    expect(sourceText).toContain("activeTab === 'ai'")
    expect(sourceText).toContain("activeTab === 'ai-admin'")
    expect(sourceText).toContain("activeTab === 'personas-admin'")
    expect(sourceText).toContain('getCurrentUser()?.is_admin')
    // Web admin keeps every tab, including both AI scopes and the web-only
    // admin surfaces.
    expect(allowedSettingsTabs(true, false)).toEqual([...SETTINGS_TABS])
    // Desktop implicit owner/admin keeps both AI scopes and the local tabs,
    // hides web-only admin tabs (users, instance personas).
    expect(allowedSettingsTabs(true, true)).toEqual(
      expect.arrayContaining(['general', 'account', 'ai', 'ai-admin', 'tools', 'data', 'developer']),
    )
    expect(allowedSettingsTabs(true, true)).not.toContain('users')
    expect(allowedSettingsTabs(true, true)).not.toContain('personas-admin')
    // Non-admin never sees Instance AI or the web-only admin tabs, web or desktop.
    for (const isDesktop of [false, true]) {
      const tabs = allowedSettingsTabs(false, isDesktop)
      expect(tabs).toContain('ai')
      expect(tabs).not.toContain('ai-admin')
      expect(tabs).not.toContain('users')
      expect(tabs).not.toContain('personas-admin')
    }
  })

  test('the guard refuses an undeclared resource route', () => {
    const phantom: AdminRoute = {
      method: 'GET',
      path: '/api/v1/admin/phantom',
      name: 'phantom.list',
      class: 'session',
      permission: ADMIN_ROLE,
      scope: 'system',
      resource: 'app.phantom',
      source: 'require_admin',
    }
    expect(manifestErrors(withRoutes([...manifest.routes, phantom]))).toContain(
      'GET /api/v1/admin/phantom : unknown resource app.phantom',
    )
  })

  test('the guard refuses a missing query-grammar route', () => {
    const trimmed = manifest.routes.filter((route) => route.ui_route !== '/settings?tab=users')
    expect(manifestErrors(withRoutes(trimmed))).toContain(
      'missing contract ui_route /settings?tab=users',
    )
  })

  test('the guard refuses a bare query route and a wrong permission', () => {
    const bare: AdminRoute = {
      method: 'GET',
      path: '/settings',
      name: 'settings.bare',
      class: 'session',
      permission: ADMIN_ROLE,
      scope: 'system',
      resource: 'app.users',
      ui_route: '/settings',
      source: 'nav_admin',
    }
    expect(manifestErrors(withRoutes([...manifest.routes, bare])).join('\n')).toContain(
      'ui_route /settings is not declared for app.users',
    )
    const weak = manifest.routes.map((route) =>
      route.resource === 'app.users' ? { ...route, permission: 'user:read' } : route,
    )
    expect(manifestErrors(withRoutes(weak)).join('\n')).toContain(
      'permission user:read is not the study admin role is_admin',
    )
  })

  test('the guard refuses an incomplete manual_review entry', () => {
    const reviewed = manifest.routes.find((route) => route.manual_review)
    expect(reviewed).toBeDefined()
    const broken: AdminRoute = {
      ...reviewed!,
      manual_review: { ...reviewed!.manual_review!, owner: '' },
    }
    const replaced = manifest.routes.map((route) =>
      route === reviewed ? broken : route,
    )
    expect(manifestErrors(withRoutes(replaced))).toContain(
      `${routeKey(broken)}: manual_review needs owner`,
    )
  })

  test('the guard refuses a hand-edited manifest that drifts from source', () => {
    const drifted = withRoutes(manifest.routes.filter((route) => route.name !== 'update_instance'))
    expect(sourceErrors(drifted, source).join('\n')).toContain(
      'source route missing from manifest: PATCH|/api/v1/admin/instance|update_instance',
    )
  })
})
