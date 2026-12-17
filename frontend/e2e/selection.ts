import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import { expect, type Page } from '@playwright/test'

import { api, baseUrl } from './state'

/**
 * Helpers for the synthetic selection/manual/retention browser flows.
 *
 * Every fixture here is synthetic: generated titles, markdown and identifiers
 * contain no real personal data, provider credentials or service passwords.
 * The mock provider is seeded with `api_key: null` by `seedProvider()`.
 */

export interface CourseOut {
  id: string
  title: string
}

export interface MaterialDetailOut {
  material: {
    id: string
    title: string
    status: string
    course_id: string | null
  }
  extraction: { markdown: string } | null
}

export interface SessionOut {
  id: string
  public_id: string
  course_id: string | null
}

export interface EvidenceOut {
  id: string
  safe_label: string
  retention: string
  quote: string | null
  quote_truncated: boolean
  quote_bytes: number
  locator: Record<string, unknown> | null
  verification_state: string | null
}

export interface EvidenceLinkOut {
  handle: string
  ordinal: number
  evidence: EvidenceOut
}

export interface ChatMessageOut {
  id: string
  role: string
  markdown: string
  evidence: EvidenceLinkOut[]
  citations: Array<{ index: number; handle?: string | null }>
  warnings: string[]
}

export interface TheoryPreviewOut {
  approval_token: string | null
  chat_session_id: string
  course_id: string | null
  intent: string
  mode: string
  provider: { available: boolean }
  theory: {
    retrieval_status: string
    degraded_reason?: string | null
    passages: Array<{
      handle: string
      chunk_id: string
      title: string
      excerpt: string
      locator: Record<string, unknown> | null
    }>
  } | null
}

export interface GroundedEvidenceFixture {
  courseId: string
  materialId: string
  materialTitle: string
  sessionId: string
  noteId: string
  evidence: EvidenceOut
  quote: string
  quotePhrase: string
  locatorChunkId: string
}

export async function pollUntil<T>(
  probe: () => Promise<T | null | undefined | false>,
  label: string,
  timeoutMs = 60_000,
): Promise<T> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    // A thrown probe error (e.g. a terminal `status === 'failed'` material
    // ingestion state) fails fast instead of being retried for 60s.
    const value = await probe()
    if (value !== null && value !== undefined && value !== false) {
      return value
    }
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  throw new Error(`timed out polling for ${label}`)
}

/**
 * Wait until the backend job queue has no queued/running jobs. Uploading a
 * material enqueues an ingest job which immediately enqueues postprocess
 * (embeddings/description, provider calls). Draining it keeps SQLite fixtures
 * free of concurrent background writes and ensures S3's provider-call snapshot
 * is taken after fixture work is complete.
 */
export async function waitForBackgroundJobsIdle(timeoutMs = 60_000): Promise<void> {
  await pollUntil(async () => {
    const summary = await api<{ queued: number; running: number }>(
      'GET',
      '/jobs/summary',
    )
    return summary.queued === 0 && summary.running === 0 ? true : null
  }, 'background jobs idle', timeoutMs)
}

export async function ensureDeterministicFtsProfile(): Promise<void> {
  const preferences = await api<{ use_embeddings: boolean }>(
    'PUT',
    '/profiles/preferences',
    { use_embeddings: false },
  )
  expect(preferences.use_embeddings).toBe(false)
}

export async function createCourse(title: string): Promise<CourseOut> {
  return api<CourseOut>('POST', '/courses', { title })
}

/**
 * Fixture workaround for a deferred product follow-up (H2-B m1): materials
 * uploaded to a course with `node_id: null` stay at the course root/unassigned,
 * and a fresh chat session created with `node_id: null` does not echo a
 * matching root node in its session context.
 *
 * Reproducible mismatch (synthetic, local backend):
 *   1. `POST /api/v1/materials/text {course_id, filename, content}` (no
 *      `node_id`) and wait until material `status === "ready"`.
 *   2. `POST /api/v1/chat/sessions {course_id, node_id: null, title}`.
 *   3. Open `/library/<materialId>`, select text, Ask about this, Preview.
 * Expected: the fresh session/preview echoes the course root node context for
 * the root/unassigned material (tree root node id; see
 * `assignMaterialToTopic` lookup below) and selection-only preview succeeds.
 * Actual: the session/preview `node_id` echo is null/mismatched against the
 * course root node, so the root/unassigned selection path cannot be grounded
 * reliably in a fresh session.
 * Workaround here: create a child topic node
 * (`POST /courses/{id}/nodes {parent_id: root}` + `POST /nodes/{id}/materials`)
 * and assert the material shows `Assigned: <topic>`; the root/unassigned path
 * remains uncovered until product resolves the echo mismatch.
 */
export async function assignMaterialToTopic(
  courseId: string,
  materialId: string,
  title: string,
): Promise<{ nodeId: string; title: string }> {
  const tree = await api<Array<{ id: string; is_root?: boolean }>>(
    'GET',
    `/courses/${courseId}/tree`,
  )
  const root = tree.find((node) => node.is_root === true) ?? tree[0]
  if (!root) {
    throw new Error(`course ${courseId} has no root node`)
  }
  const node = await api<{ id: string; title: string }>(
    'POST',
    `/courses/${courseId}/nodes`,
    { course_id: courseId, parent_id: root.id, title },
  )
  await api('POST', `/nodes/${node.id}/materials`, {
    material_id: materialId,
    rationale: 'synthetic e2e topic assignment',
  })
  return { nodeId: node.id, title: node.title }
}

export async function createReadyMaterial(
  courseId: string,
  filename: string,
  content: string,
  expectedPhrase: string,
): Promise<{ id: string; title: string }> {
  const upload = await api<{ material: { id: string; title: string } }>(
    'POST',
    '/materials/text',
    { course_id: courseId, filename, content },
  )
  const id = upload.material.id
  const detail = await pollUntil(async () => {
    const current = await api<MaterialDetailOut>('GET', `/materials/${id}`)
    if (current.material.status === 'failed') {
      throw new Error(`material ${filename} failed to ingest`)
    }
    if (
      current.material.status === 'ready' &&
      current.extraction !== null &&
      current.extraction.markdown.includes(expectedPhrase)
    ) {
      return current
    }
    return null
  }, `material ${filename} ready`)
  await waitForBackgroundJobsIdle()
  return { id, title: detail.material.title }
}

export async function chatSessionPublicId(sessionId: string): Promise<string> {
  const sessions = await api<SessionOut[]>('GET', '/chat/sessions')
  const found = sessions.find((session) => session.id === sessionId)
  if (!found) {
    throw new Error(`chat session ${sessionId} not found`)
  }
  return found.public_id
}

export async function waitForAssistantMessage(
  sessionId: string,
  expectedText: string,
  timeoutMs = 60_000,
): Promise<ChatMessageOut[]> {
  return pollUntil(async () => {
    const messages = await api<ChatMessageOut[]>(
      'GET',
      `/chat/sessions/${sessionId}/messages`,
    )
    const assistant = messages.find(
      (message) =>
        message.role === 'assistant' && message.markdown.includes(expectedText),
    )
    return assistant ? messages : null
  }, `assistant message for session ${sessionId}`, timeoutMs)
}

/**
 * Create an excerpt material-passage evidence row through the public
 * preview+send theory path, then link it to a note via the public notes API.
 * The note body deliberately omits the quoted passage so UI masking/reload
 * assertions can prove the quote/locator disappear from the DOM.
 */
export async function createGroundedNoteEvidence(
  label: string,
): Promise<GroundedEvidenceFixture> {
  await ensureDeterministicFtsProfile()
  const course = await createCourse(`Synthetic evidence ${label}`)
  const quotePhrase = `The synthetic ${label} lemma states that every bounded sample has a finite boundary marker.`
  const content = `# Synthetic ${label} notes\n\n${quotePhrase}\n`
  const material = await createReadyMaterial(
    course.id,
    `synthetic-${label}.md`,
    content,
    quotePhrase,
  )
  const session = await api<SessionOut>('POST', '/chat/sessions', {
    course_id: course.id,
    node_id: null,
    title: `Synthetic evidence ${label}`,
  })
  const question = 'Explain the synthetic lemma.'
  const preview = await api<TheoryPreviewOut>('POST', '/evidence/preview', {
    chat_session_id: session.id,
    mode: 'fresh',
    intent: 'theory',
    input: { kind: 'text', text: quotePhrase, label: material.title },
    retention: 'excerpt',
    question,
  })
  if (
    preview.approval_token === null ||
    preview.provider.available !== true ||
    preview.theory?.retrieval_status !== 'ok' ||
    preview.theory.passages.length === 0
  ) {
    throw new Error(
      `deterministic theory preview failed: ${preview.theory?.retrieval_status ?? 'no theory'}`,
    )
  }
  const queued = await api<{ user_message: ChatMessageOut }>(
    'POST',
    `/chat/sessions/${session.id}/messages`,
    {
      content: question,
      mode: 'fresh',
      intent: 'theory',
      input: { kind: 'text', text: quotePhrase, label: material.title },
      retention: 'excerpt',
      approval_token: preview.approval_token,
      client_operation_id: `sel-${randomUUID()}`,
    },
  )
  let passageEvidence = queued.user_message.evidence.find(
    (link) => link.handle === 'p1',
  )?.evidence
  if (passageEvidence === undefined) {
    const messages = await pollUntil(async () => {
      const list = await api<ChatMessageOut[]>(
        'GET',
        `/chat/sessions/${session.id}/messages`,
      )
      const user = list.find(
        (message) =>
          message.role === 'user' &&
          message.evidence.some((link) => link.handle === 'p1'),
      )
      return user ? list : null
    }, `theory passage evidence for session ${session.id}`)
    passageEvidence = messages
      .find((message) => message.role === 'user')
      ?.evidence.find((link) => link.handle === 'p1')?.evidence
  }
  if (passageEvidence === undefined) {
    throw new Error('theory passage evidence missing')
  }
  const quote = passageEvidence.quote
  const chunkId =
    passageEvidence.locator !== null &&
    typeof passageEvidence.locator.chunk_id === 'string'
      ? passageEvidence.locator.chunk_id
      : ''
  if (quote === null || quote.trim().length === 0 || !quote.includes(quotePhrase)) {
    throw new Error('theory passage quote missing or unexpected')
  }
  if (!chunkId) {
    throw new Error('theory passage locator chunk missing')
  }
  // Let the just-queued chat turn finish writing before creating the note so
  // the fixture has no concurrent background writer on SQLite.
  await waitForBackgroundJobsIdle()
  const note = await api<{ id: string }>('POST', '/notes', {
    title: `Synthetic provenance note ${label}`,
    body_md: 'Synthetic note body without the quoted passage.',
    course_id: course.id,
    node_id: null,
    evidence_ids: [passageEvidence.id],
  })
  return {
    courseId: course.id,
    materialId: material.id,
    materialTitle: material.title,
    sessionId: session.id,
    noteId: note.id,
    evidence: passageEvidence,
    quote,
    quotePhrase,
    locatorChunkId: chunkId,
  }
}

export async function openMaterialDetail(
  page: Page,
  materialId: string,
  assignedNodeTitle?: string,
): Promise<void> {
  await page.goto(`${baseUrl()}/library/${materialId}`)
  await expect(
    page.getByRole('region', { name: 'Extracted material text' }),
  ).toBeVisible({ timeout: 30_000 })
  await expect(
    page.getByRole('button', { name: 'Select with keyboard' }),
  ).toBeVisible()
  if (assignedNodeTitle !== undefined) {
    await expect(
      page
        .getByText(new RegExp(`Assigned:.*${assignedNodeTitle}`))
        .first(),
    ).toBeVisible({ timeout: 30_000 })
  }
}

/**
 * Keyboard-only selection path: open the keyboard selection dialog, select the
 * extraction text with Ctrl+A, apply it, and wait for the focus-managed
 * selection action menu.
 */
export async function selectAllMaterialTextViaKeyboard(
  page: Page,
): Promise<string> {
  await page.getByRole('button', { name: 'Select with keyboard' }).click()
  const dialog = page.getByRole('dialog', { name: 'Select with keyboard' })
  await expect(dialog).toBeVisible()
  const textarea = dialog.getByRole('textbox', {
    name: 'Extraction text (read-only)',
  })
  await textarea.focus()
  await page.keyboard.press('Control+A')
  await expect(dialog.getByText(/selected \(/)).toBeVisible()
  const selectedText = await textarea.evaluate((element) => {
    const field = element as HTMLTextAreaElement
    return field.value.slice(field.selectionStart ?? 0, field.selectionEnd ?? 0)
  })
  expect(selectedText.trim().length).toBeGreaterThan(0)
  await dialog.getByRole('button', { name: 'Use selected text' }).click()
  await expect(dialog).toHaveCount(0)
  const menu = page.getByRole('menu', { name: 'Selection actions' })
  await expect(menu).toBeVisible()
  await expect(menu.getByRole('menuitem').first()).toBeFocused()
  return selectedText
}

/**
 * Reach a selection-action menu item through real ArrowDown keyboard
 * navigation without assuming its current menu order: cycle at most the menu
 * item count and stop once the target is the focused item.
 */
export async function focusSelectionMenuItemByKeyboard(
  page: Page,
  name: string,
): Promise<void> {
  const menu = page.getByRole('menu', { name: 'Selection actions' })
  const target = menu.getByRole('menuitem', { name })
  await expect(target).toHaveCount(1)
  const count = await menu.getByRole('menuitem').count()
  expect(count).toBeGreaterThan(0)
  const isFocused = (): Promise<boolean> =>
    target.evaluate((element) => element === document.activeElement)
  for (let step = 0; step < count; step += 1) {
    if (await isFocused()) return
    await page.keyboard.press('ArrowDown')
  }
  if (await isFocused()) return
  throw new Error(`selection action menu item "${name}" is not reachable by keyboard`)
}

export async function capturePreviewResponse(
  page: Page,
  action: () => Promise<void>,
): Promise<{ token: string; preview: TheoryPreviewOut }> {
  const responsePromise = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/evidence/preview') &&
      response.request().method() === 'POST',
  )
  await action()
  const response = await responsePromise
  if (response.status() !== 200) {
    throw new Error(
      `preview failed: ${response.status()} ${await response.text()}`,
    )
  }
  const preview = (await response.json()) as TheoryPreviewOut
  if (preview.approval_token === null || preview.approval_token.length < 16) {
    throw new Error('preview did not issue a synthetic approval token')
  }
  return { token: preview.approval_token, preview }
}

function repoRoot(): string {
  return path.resolve(process.cwd(), '..')
}

function listFiles(directory: string): string[] {
  if (!existsSync(directory)) {
    return []
  }
  const files: string[] = []
  for (const entry of readdirSync(directory)) {
    const full = path.join(directory, entry)
    if (statSync(full).isDirectory()) {
      files.push(...listFiles(full))
    } else {
      files.push(full)
    }
  }
  return files
}

export async function assertE2eArtifactsIgnoredAndUntracked(): Promise<void> {
  const root = repoRoot()
  const artifacts = [
    'frontend/test-results',
    'frontend/e2e/.state.json',
    'frontend/e2e/.auth-state.json',
  ]
  for (const relative of artifacts) {
    execFileSync('git', ['-C', root, 'check-ignore', '-q', '--no-index', relative], {
      stdio: 'ignore',
    })
  }
  const tracked = execFileSync(
    'git',
    ['-C', root, 'ls-files', '--', ...artifacts],
    { encoding: 'utf8' },
  ).trim()
  expect(tracked, 'e2e state/test-results must never be tracked').toBe('')
  const frontendDir = process.cwd()
  expect(
    existsSync(path.join(frontendDir, 'e2e', '.state.json')),
    'global-setup state file should exist during the run',
  ).toBe(true)
  expect(
    existsSync(path.join(frontendDir, 'e2e', '.auth-state.json')),
    'global-setup auth state should exist during the run',
  ).toBe(true)
  expect(
    existsSync(path.join(frontendDir, 'test-results')),
    'global-setup test-results dir should exist during the run',
  ).toBe(true)
}

export async function assertTokenAbsentFromArtifacts(token: string): Promise<void> {
  const frontendDir = process.cwd()
  const candidates = [
    path.join(frontendDir, 'e2e', '.state.json'),
    path.join(frontendDir, 'e2e', '.auth-state.json'),
    ...listFiles(path.join(frontendDir, 'test-results')),
  ]
  for (const file of candidates) {
    if (!existsSync(file)) {
      continue
    }
    const relative = path.relative(frontendDir, file)
    // Policy: Playwright tracing/network-body capture is disabled in
    // playwright.config.ts (`trace: 'off'`). If any trace/zip artifact appears,
    // fail closed rather than skip it — a compressed trace could hide response
    // bodies/cookies from this scan and would be uploaded by CI on failure.
    if (file.endsWith('.zip') || relative.includes('.playwright-artifacts-')) {
      throw new Error(
        `unexpected Playwright trace artifact ${relative}: tracing must stay off for E2E`,
      )
    }
    const content = readFileSync(file, 'utf8')
    expect(
      content,
      `approval token must not be written to ${relative}`,
    ).not.toContain(token)
  }
}

/**
 * Collect every browser surface the E2E suite can write/read: URL, cookies,
 * localStorage/sessionStorage, IndexedDB, Cache Storage, window.name,
 * history.state, head/body HTML+text, input/textarea values, all element
 * attributes and the body ARIA snapshot.
 */
export async function collectBrowserPrivacySurfaces(
  page: Page,
): Promise<Record<string, string>> {
  const scan = await page.evaluate(async () => {
    const inputValues = Array.from(
      document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea'),
    ).map((element) => element.value)

    const attributes: string[] = []
    for (const element of Array.from(document.querySelectorAll('*'))) {
      for (const name of Array.from(element.getAttributeNames())) {
        attributes.push(`${name}=${element.getAttribute(name) ?? ''}`)
      }
    }

    const indexedDbParts: string[] = []
    if (typeof indexedDB !== 'undefined') {
      let databases: Array<{ name?: string }> = []
      try {
        if (typeof indexedDB.databases === 'function') {
          databases = await indexedDB.databases()
        }
      } catch {
        databases = []
      }
      for (const info of databases) {
        if (!info.name) continue
        const db = await new Promise<IDBDatabase | null>((resolve) => {
          try {
            const request = indexedDB.open(info.name as string)
            request.onerror = () => resolve(null)
            request.onblocked = () => resolve(null)
            request.onsuccess = () => resolve(request.result)
          } catch {
            resolve(null)
          }
        })
        if (!db) continue
        try {
          for (const storeName of Array.from(db.objectStoreNames)) {
            const records = await new Promise<unknown[]>((resolve) => {
              try {
                const transaction = db.transaction(storeName, 'readonly')
                const request = transaction.objectStore(storeName).getAll()
                request.onerror = () => resolve([])
                request.onsuccess = () => resolve(request.result as unknown[])
              } catch {
                resolve([])
              }
            })
            let serialized = ''
            try {
              serialized = JSON.stringify(records)
            } catch {
              serialized = String(records)
            }
            indexedDbParts.push(`${info.name}/${storeName}:${serialized}`)
          }
        } finally {
          db.close()
        }
      }
    }

    const cacheParts: string[] = []
    if (typeof caches !== 'undefined') {
      try {
        for (const name of await caches.keys()) {
          const cache = await caches.open(name)
          for (const request of await cache.keys()) {
            cacheParts.push(request.url)
            const response = await cache.match(request)
            if (response) {
              try {
                cacheParts.push(await response.clone().text())
              } catch {
                /* opaque/binary response */
              }
            }
          }
        }
      } catch {
        /* Cache Storage unavailable on this page */
      }
    }

    return {
      url: window.location.href,
      localStorage: JSON.stringify(window.localStorage),
      sessionStorage: JSON.stringify(window.sessionStorage),
      cookie: document.cookie,
      windowName: window.name,
      historyState: JSON.stringify(window.history.state),
      headHtml: document.head.innerHTML,
      bodyText: document.body.innerText,
      bodyHtml: document.body.innerHTML,
      inputValues: inputValues.join('\n'),
      attributes: attributes.join('\n'),
      indexedDb: indexedDbParts.join('\n'),
      cacheStorage: cacheParts.join('\n'),
    }
  })
  const ariaSnapshot = await page.locator('body').ariaSnapshot()
  return { ...scan, ariaSnapshot }
}

export async function assertTextAbsentFromUrlAndStorage(
  page: Page,
  text: string,
): Promise<void> {
  expect(text.trim().length).toBeGreaterThan(0)
  const surfaces = await collectBrowserPrivacySurfaces(page)
  // The selected excerpt is intentionally visible in the composer/DOM, so
  // this helper checks URL, storage, history, head and cache surfaces only;
  // tests scanning the visible body after retention/redaction assert that
  // explicitly themselves.
  const storageSurfaceNames = [
    'url',
    'localStorage',
    'sessionStorage',
    'cookie',
    'windowName',
    'historyState',
    'headHtml',
    'indexedDb',
    'cacheStorage',
  ] as const
  for (const name of storageSurfaceNames) {
    expect(surfaces[name], `selection content leaked into ${name}`).not.toContain(
      text,
    )
  }
}

export async function assertApprovalTokenNotExposed(
  page: Page,
  token: string,
): Promise<void> {
  expect(token.length).toBeGreaterThanOrEqual(16)
  const surfaces = await collectBrowserPrivacySurfaces(page)
  for (const [name, value] of Object.entries(surfaces)) {
    expect(value, `approval token leaked into ${name}`).not.toContain(token)
  }
  await assertE2eArtifactsIgnoredAndUntracked()
  await assertTokenAbsentFromArtifacts(token)
}
