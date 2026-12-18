import { expect, test } from '@playwright/test'

import {
  assertApprovalTokenNotExposed,
  assertE2eArtifactsIgnoredAndUntracked,
  assertTextAbsentFromUrlAndStorage,
  capturePreviewResponse,
  chatSessionPublicId,
  collectBrowserPrivacySurfaces,
  courseRootId,
  createCourse,
  createGroundedNoteEvidence,
  createReadyMaterial,
  ensureDeterministicFtsProfile,
  focusSelectionMenuItemByKeyboard,
  openMaterialDetail,
  selectAllMaterialTextViaKeyboard,
  waitForAssistantMessage,
  type EvidenceOut,
  type SessionOut,
} from './selection'
import { api, baseUrl, mockProviderStats, seedProvider } from './state'

function failedStatus(status: number, body: string): string {
  return `unexpected status ${status}: ${body}`
}

test('S1 — library selection preview/approve/send grounds transcript chip and hides the approval token', async ({
  page,
}) => {
  await seedProvider()
  const providers = await api<Array<{ masked_key: string | null }>>(
    'GET',
    '/providers',
  )
  expect(providers.length).toBeGreaterThan(0)
  expect(
    providers.every((provider) => provider.masked_key === null),
    'E2E providers must be credential-free synthetic fixtures',
  ).toBe(true)
  await ensureDeterministicFtsProfile()
  const course = await createCourse('Synthetic Selection Course')
  const rootId = await courseRootId(course.id)
  const phrase =
    'The synthetic selection lemma says every bounded sample has a finite boundary marker.'
  const material = await createReadyMaterial(
    course.id,
    'synthetic-selection.md',
    `# Synthetic selection notes\n\n${phrase}\n`,
    phrase,
  )
  await openMaterialDetail(page, material.id)

  const menu = page.getByRole('menu', { name: 'Selection actions' })
  await selectAllMaterialTextViaKeyboard(page)
  await focusSelectionMenuItemByKeyboard(page, 'Ask about this')
  const askItem = menu.getByRole('menuitem', { name: 'Ask about this' })
  await expect(askItem).toBeFocused()
  await page.keyboard.press('Enter')

  const composer = page.getByRole('dialog', { name: 'Ask about this selection' })
  await expect(composer).toBeVisible()
  const question = composer.getByLabel('Question (optional)')
  await expect(question).toBeFocused()
  await question.fill('What does the selected synthetic passage say?')
  await expect(composer).toContainText(phrase)
  const previewButton = composer.getByRole('button', { name: 'Preview', exact: true })
  await expect(previewButton).toBeEnabled()
  const sessionsBefore = await api<SessionOut[]>('GET', '/chat/sessions')
  const firstPreview = await capturePreviewResponse(page, async () => {
    await previewButton.click()
  })
  expect(firstPreview.preview.course_id).toBe(course.id)
  expect(firstPreview.preview.mode).toBe('fresh')
  expect(firstPreview.preview.node_id).toBe(rootId)
  await expect(composer.getByRole('alert')).toHaveCount(0)
  await expect(
    composer.getByText('Approval covers excerpt retention only', { exact: false }),
  ).toBeVisible()
  await expect(
    composer.getByRole('button', { name: 'Approve & send' }),
  ).toBeEnabled()
  await assertApprovalTokenNotExposed(page, firstPreview.token)
  await assertTextAbsentFromUrlAndStorage(page, phrase)
  const sessionsAfterPreview = await api<SessionOut[]>('GET', '/chat/sessions')
  expect(sessionsAfterPreview.length).toBe(sessionsBefore.length + 1)
  expect(
    sessionsAfterPreview.find(
      (session) => session.id === firstPreview.preview.chat_session_id,
    ),
  ).toMatchObject({ course_id: course.id, node_id: rootId })

  const rePreview = await capturePreviewResponse(page, async () => {
    await composer.getByRole('button', { name: 'Preview again' }).click()
  })
  expect(rePreview.preview.chat_session_id).toBe(
    firstPreview.preview.chat_session_id,
  )
  expect(rePreview.preview.node_id).toBe(rootId)
  const sessionsAfterRePreview = await api<SessionOut[]>(
    'GET',
    '/chat/sessions',
  )
  expect(sessionsAfterRePreview.length).toBe(sessionsBefore.length + 1)
  const { token, preview } = rePreview
  await assertApprovalTokenNotExposed(page, token)

  const sendPromise = page.waitForResponse(
    (response) =>
      response
        .url()
        .endsWith(`/api/v1/chat/sessions/${preview.chat_session_id}/messages`) &&
      response.request().method() === 'POST',
  )
  await composer.getByRole('button', { name: 'Approve & send' }).click()
  const sendResponse = await sendPromise
  if (sendResponse.status() !== 200) {
    throw new Error(
      failedStatus(sendResponse.status(), await sendResponse.text()),
    )
  }
  await expect(composer).toHaveCount(0)
  await assertApprovalTokenNotExposed(page, token)

  const messages = await waitForAssistantMessage(
    preview.chat_session_id,
    'Synthetic selection answer',
  )
  const assistant = messages.find((message) => message.role === 'assistant')
  expect(assistant?.markdown).toContain('Synthetic selection answer')
  expect(assistant?.markdown ?? '').not.toContain('[1]')
  const publicId = await chatSessionPublicId(preview.chat_session_id)
  await page.goto(`${baseUrl()}/chat/${publicId}`)
  await expect(
    page.getByText('Synthetic selection answer', { exact: false }).first(),
  ).toBeVisible({ timeout: 30_000 })
  await expect(
    page.getByText(/were not among the supplied passages/),
  ).toHaveCount(0)

  const chip = page.getByRole('button', {
    name: `Evidence sel: ${material.title}`,
  })
  await expect(chip).toBeVisible()
  await chip.click()
  const inspector = page.getByRole('dialog', { name: 'Evidence sel' })
  await expect(inspector).toBeVisible()
  await expect(inspector.getByText('Excerpt', { exact: true })).toBeVisible()
  await expect(inspector).toContainText(phrase)
  await inspector.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(inspector).toHaveCount(0)
  await assertApprovalTokenNotExposed(page, token)
  await assertE2eArtifactsIgnoredAndUntracked()
})

test('S2 — Find theory previews a deterministic FTS passage and sends a grounded turn', async ({
  page,
}) => {
  await seedProvider()
  await ensureDeterministicFtsProfile()
  const course = await createCourse('Synthetic Theory Course')
  const rootId = await courseRootId(course.id)
  const phrase =
    'The synthetic Kepler second law sweeps equal areas in equal times.'
  const material = await createReadyMaterial(
    course.id,
    'synthetic-theory.md',
    `# Synthetic theory notes\n\n${phrase} The synthetic theory foundation passage explains the area law.\n`,
    phrase,
  )
  await openMaterialDetail(page, material.id)

  const menu = page.getByRole('menu', { name: 'Selection actions' })
  await selectAllMaterialTextViaKeyboard(page)
  await focusSelectionMenuItemByKeyboard(page, 'Find theory')
  const theoryItem = menu.getByRole('menuitem', { name: 'Find theory' })
  await expect(theoryItem).toBeFocused()
  await page.keyboard.press('Enter')

  const composer = page.getByRole('dialog', { name: 'Ask about this selection' })
  await expect(composer).toBeVisible()
  await expect(
    composer.getByRole('button', { name: 'Find theory' }),
  ).toHaveAttribute('aria-pressed', 'true')
  await composer
    .getByLabel('Question (optional)')
    .fill('Which synthetic course passage explains the law?')
  const { token, preview } = await capturePreviewResponse(page, async () => {
    await composer.getByRole('button', { name: 'Preview', exact: true }).click()
  })
  expect(preview.course_id).toBe(course.id)
  expect(preview.mode).toBe('fresh')
  expect(preview.node_id).toBe(rootId)
  await expect(composer.getByRole('alert')).toHaveCount(0)
  expect(preview.intent).toBe('theory')
  expect(preview.theory?.retrieval_status).toBe('ok')
  expect(preview.theory?.passages.length ?? 0).toBeGreaterThanOrEqual(1)
  expect(preview.theory?.passages[0]?.handle).toBe('p1')
  await expect(
    composer.getByRole('button', { name: 'Remove passage p1' }),
  ).toBeVisible()
  await expect(composer).toContainText(material.title)
  await assertApprovalTokenNotExposed(page, token)
  await assertTextAbsentFromUrlAndStorage(page, phrase)

  const sendPromise = page.waitForResponse(
    (response) =>
      response
        .url()
        .endsWith(`/api/v1/chat/sessions/${preview.chat_session_id}/messages`) &&
      response.request().method() === 'POST',
  )
  await composer.getByRole('button', { name: 'Approve & send' }).click()
  const sendResponse = await sendPromise
  if (sendResponse.status() !== 200) {
    throw new Error(
      failedStatus(sendResponse.status(), await sendResponse.text()),
    )
  }
  await expect(composer).toHaveCount(0)
  await assertApprovalTokenNotExposed(page, token)

  const messages = await waitForAssistantMessage(
    preview.chat_session_id,
    'Synthetic theory answer',
  )
  const assistant = messages.find((message) => message.role === 'assistant')
  expect(assistant?.markdown).toContain('Synthetic theory answer')
  expect(assistant?.markdown).toContain('[1]')
  expect(assistant?.citations.some((citation) => citation.handle === 'p1')).toBe(
    true,
  )
  expect(
    (assistant?.warnings ?? []).some((warning) =>
      warning.includes('Unsupported citation'),
    ),
  ).toBe(false)
  const publicId = await chatSessionPublicId(preview.chat_session_id)
  await page.goto(`${baseUrl()}/chat/${publicId}`)
  await expect(
    page.getByText('Synthetic theory answer', { exact: false }).first(),
  ).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('body')).toContainText('[1]')
  await expect(
    page.getByText(/were not among the supplied passages/),
  ).toHaveCount(0)

  const selectionChip = page.getByRole('button', {
    name: `Evidence sel: ${material.title}`,
  })
  const passageChip = page.getByRole('button', {
    name: `Evidence p1: ${material.title}`,
  })
  await expect(selectionChip).toBeVisible()
  await expect(passageChip).toBeVisible()
  await passageChip.click()
  const inspector = page.getByRole('dialog', { name: 'Evidence p1' })
  await expect(inspector).toBeVisible()
  await expect(inspector).toContainText('chunk')
  await expect(inspector).toContainText(phrase)
  await inspector.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(inspector).toHaveCount(0)
  await assertApprovalTokenNotExposed(page, token)
})

test('S3 — manual card and quote-into-note save provenance without a provider turn', async ({
  page,
}) => {
  await seedProvider()
  await ensureDeterministicFtsProfile()
  const course = await createCourse('Synthetic Manual Course')
  const phrase =
    'The synthetic manual card claim stays grounded without any model call.'
  const material = await createReadyMaterial(
    course.id,
    'synthetic-manual.md',
    `# Synthetic manual notes\n\n${phrase}\n`,
    phrase,
  )
  const sessionsBefore = await api<unknown[]>('GET', '/chat/sessions')
  const providerCallsBefore = await mockProviderStats()
  const providerRequests: string[] = []
  page.on('request', (request) => {
    const url = request.url()
    const method = request.method()
    if (
      (method === 'POST' && url.endsWith('/api/v1/evidence/preview')) ||
      (method === 'POST' && /\/api\/v1\/chat\/sessions(\/[^/]+\/messages)?$/.test(url))
    ) {
      providerRequests.push(`${method} ${url}`)
    }
  })

  await openMaterialDetail(page, material.id)
  const menu = page.getByRole('menu', { name: 'Selection actions' })
  await selectAllMaterialTextViaKeyboard(page)
  await menu.getByRole('menuitem', { name: 'Make card' }).click()

  const cardDialog = page.getByRole('dialog', { name: 'Make card' })
  await expect(cardDialog).toBeVisible()
  // The selection's material course must be the default target even when other
  // courses are already cached/present earlier in the full suite: proves the
  // source-course initialization wins over the first-course fallback race.
  const courseSelect = cardDialog.getByRole('combobox', {
    name: 'Course',
    exact: true,
  })
  await expect(courseSelect).toHaveValue(course.id)
  await expect(courseSelect.locator('option:checked')).toHaveText(course.title)
  await expect(cardDialog.getByLabel('Front')).toHaveValue(
    /synthetic manual card claim/i,
  )
  await cardDialog.getByLabel('Back').fill('Synthetic manual card answer.')
  await cardDialog.getByRole('button', { name: 'Create card' }).click()
  await expect(cardDialog.getByRole('status')).toContainText('Card created.')
  await cardDialog.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(cardDialog).toHaveCount(0)

  const cards = await api<
    Array<{
      id: string
      front: Array<{ type?: string; md?: string }>
      back: Array<{ type?: string; md?: string }>
    }>
  >('GET', `/flashcards?course_id=${course.id}`)
  const card = cards.find((entry) =>
    JSON.stringify(entry.front).includes('synthetic manual card claim'),
  )
  if (!card) throw new Error('created manual card not found')
  expect(JSON.stringify(card.back)).toContain('Synthetic manual card answer.')

  await page.goto(`${baseUrl()}/review`)
  await expect(
    page.getByText('synthetic manual card claim', { exact: false }).first(),
  ).toBeVisible({ timeout: 30_000 })
  const cardChip = page.getByRole('button', {
    name: `Evidence e0: ${material.title}`,
  })
  await expect(cardChip).toBeVisible()
  await cardChip.click()
  const cardInspector = page.getByRole('dialog', { name: 'Evidence e0' })
  await expect(cardInspector).toBeVisible()
  await expect(cardInspector.getByText('Excerpt', { exact: true })).toBeVisible()
  await expect(cardInspector).toContainText('No source locator')
  await expect(cardInspector).toContainText(phrase)
  await cardInspector.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(cardInspector).toHaveCount(0)

  await openMaterialDetail(page, material.id)
  const quoteMenu = page.getByRole('menu', { name: 'Selection actions' })
  await selectAllMaterialTextViaKeyboard(page)
  await quoteMenu.getByRole('menuitem', { name: 'Quote into note' }).click()
  const quoteDialog = page.getByRole('dialog', {
    name: 'Create note from quote',
  })
  await expect(quoteDialog).toBeVisible()
  await quoteDialog
    .getByLabel('Note title (optional)')
    .fill('Synthetic Quote Note')
  await quoteDialog.getByRole('button', { name: 'Create note' }).click()
  await expect(quoteDialog.getByRole('status')).toContainText('Note created.')
  const openNote = quoteDialog.getByRole('link', { name: 'Open note' })
  await expect(openNote).toBeVisible()
  await openNote.click()
  await expect(page).toHaveURL(/\/note\/[^/]+$/)
  const noteId = page.url().split('/').pop()
  if (!noteId) throw new Error('note id missing from URL')

  const noteDetail = await api<{ id: string; course_id: string | null }>(
    'GET',
    `/notes/${noteId}`,
  )
  expect(noteDetail.id).toBe(noteId)
  expect(
    noteDetail.course_id,
    'standalone quote note must target the material source course',
  ).toBe(course.id)

  await expect(
    page.getByText('synthetic manual card claim', { exact: false }).first(),
  ).toBeVisible({ timeout: 30_000 })
  const noteChip = page.getByTestId('note-evidence').getByRole('button', {
    name: `Evidence e0: ${material.title}`,
  })
  await expect(noteChip).toBeVisible()
  await noteChip.click()
  const noteInspector = page.getByRole('dialog', { name: 'Evidence e0' })
  await expect(noteInspector).toBeVisible()
  await expect(noteInspector.getByText('Excerpt', { exact: true })).toBeVisible()
  await expect(noteInspector).toContainText('No source locator')
  await expect(noteInspector).toContainText(phrase)
  await noteInspector.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(noteInspector).toHaveCount(0)

  const noteEvidence = await api<{
    links: Array<{ handle: string; evidence: EvidenceOut }>
  }>('GET', `/notes/${noteId}/evidence`)
  expect(noteEvidence.links[0]?.handle).toBe('e0')
  expect(noteEvidence.links[0]?.evidence.quote ?? '').toContain(phrase)

  const sessionsAfter = await api<unknown[]>('GET', '/chat/sessions')
  expect(sessionsAfter.length).toBe(sessionsBefore.length)
  expect(providerRequests).toEqual([])
  const providerCallsAfter = await mockProviderStats()
  expect(
    providerCallsAfter.chat_completions,
    'manual card/quote flows must not issue a provider turn (server-side included)',
  ).toBe(providerCallsBefore.chat_completions)
  expect(
    providerCallsAfter.embeddings,
    'manual card/quote flows must not issue an embedding call',
  ).toBe(providerCallsBefore.embeddings)
})

test('S4 — retention reference-only/redacted persists across reload and masks quote/locator', async ({
  page,
}) => {
  await seedProvider()
  const fixture = await createGroundedNoteEvidence('retention')
  await page.goto(`${baseUrl()}/note/${fixture.noteId}`)
  const chip = page.getByTestId('note-evidence').getByRole('button', {
    name: `Evidence e0: ${fixture.materialTitle}`,
  })
  await expect(chip).toBeVisible()
  await chip.click()

  let dialog = page.getByRole('dialog', { name: 'Evidence e0' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toHaveAttribute('aria-modal', 'true')
  await expect(dialog.getByText('Excerpt', { exact: true })).toBeVisible()
  await expect(dialog).toContainText(fixture.quotePhrase)
  await expect(dialog).toContainText(fixture.locatorChunkId)

  await dialog.getByRole('button', { name: 'Keep as reference only' }).click()
  let confirm = page.getByRole('alertdialog', {
    name: 'Change retention to Reference only?',
  })
  await expect(confirm).toBeVisible()
  await expect(confirm).toContainText('Keep as reference only cannot be undone')
  await expect
    .poll(() =>
      confirm.evaluate((element) => element.contains(document.activeElement)),
    )
    .toBe(true)
  await confirm
    .getByRole('button', { name: 'Keep as reference only' })
    .click()
  await expect(page.getByRole('alertdialog')).toHaveCount(0)
  await expect(
    dialog.getByText('Retention updated to Reference only.', { exact: true }),
  ).toBeVisible()
  await expect(
    dialog.getByText('No quote is stored for this retention.', { exact: true }),
  ).toBeVisible()
  await expect(dialog.getByText('Reference only', { exact: true })).toBeVisible()
  await expect(dialog).toContainText(fixture.locatorChunkId)
  await expect(dialog).not.toContainText(fixture.quotePhrase)

  let truth = await api<EvidenceOut>('GET', `/evidence/${fixture.evidence.id}`)
  expect(truth.retention).toBe('reference_only')
  expect(truth.quote).toBeNull()
  expect(truth.locator?.chunk_id).toBe(fixture.locatorChunkId)

  await dialog.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await page.reload()
  await expect(chip).toBeVisible()
  await chip.click()
  dialog = page.getByRole('dialog', { name: 'Evidence e0' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('Reference only', { exact: true })).toBeVisible()
  await expect(
    dialog.getByText('No quote is stored for this retention.', { exact: true }),
  ).toBeVisible()
  await expect(dialog).toContainText(fixture.locatorChunkId)
  await expect(dialog).not.toContainText(fixture.quotePhrase)
  await expect(page.locator('body')).not.toContainText(fixture.quotePhrase)
  await assertTextAbsentFromUrlAndStorage(page, fixture.quotePhrase)

  await dialog.getByRole('button', { name: 'Redact source' }).click()
  confirm = page.getByRole('alertdialog', {
    name: 'Change retention to Redacted?',
  })
  await expect(confirm).toBeVisible()
  await expect(confirm).toContainText('Redaction cannot be undone')
  await expect
    .poll(() =>
      confirm.evaluate((element) => element.contains(document.activeElement)),
    )
    .toBe(true)
  await confirm.getByRole('button', { name: 'Redact source' }).click()
  await expect(page.getByRole('alertdialog')).toHaveCount(0)
  await expect(
    dialog.getByText('Retention updated to Redacted.', { exact: true }),
  ).toBeVisible()
  await expect(dialog.getByText('Redacted', { exact: true })).toBeVisible()
  await expect(
    dialog.getByText('No source locator', { exact: true }),
  ).toBeVisible()
  await expect(
    dialog.getByText('No quote is stored for this retention.', { exact: true }),
  ).toBeVisible()
  await expect(dialog).not.toContainText(fixture.quotePhrase)
  await expect(dialog).not.toContainText(fixture.locatorChunkId)

  truth = await api<EvidenceOut>('GET', `/evidence/${fixture.evidence.id}`)
  expect(truth.retention).toBe('redacted')
  expect(truth.quote).toBeNull()
  expect(truth.locator).toBeNull()
  expect(truth.verification_state).toBeNull()
  expect(truth.quote_bytes).toBe(0)

  await dialog.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await page.reload()
  await expect(chip).toBeVisible()
  await chip.click()
  dialog = page.getByRole('dialog', { name: 'Evidence e0' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('Redacted', { exact: true })).toBeVisible()
  await expect(
    dialog.getByText('No source locator', { exact: true }),
  ).toBeVisible()
  await expect(
    dialog.getByText('No quote is stored for this retention.', { exact: true }),
  ).toBeVisible()
  const html = await page.locator('body').innerHTML()
  const text = await page.locator('body').innerText()
  for (const surface of [html, text]) {
    expect(surface).not.toContain(fixture.quotePhrase)
    expect(surface).not.toContain(fixture.locatorChunkId)
  }
  await assertTextAbsentFromUrlAndStorage(page, fixture.quotePhrase)
  await assertTextAbsentFromUrlAndStorage(page, fixture.locatorChunkId)
})

test('S5 — failed truth GET fails closed with Retry and no quote/locator/raw detail/operation-id leak', async ({
  page,
}) => {
  await seedProvider()
  // Single linked evidence row (no decoy): after fail-closed purge removes the
  // target link from the provenance response, the chip host must stay mounted
  // and keep the retained sanitized dialog, inline alert and focused Retry
  // reachable (product fix 15d38d84).
  const fixture = await createGroundedNoteEvidence('failclosed')
  const rawDetailSentinel = `RAW-SERVER-DETAIL-${fixture.noteId.slice(0, 8)}`
  const requestIdSentinel = `req-synthetic-${fixture.noteId.slice(0, 8)}`
  await page.goto(`${baseUrl()}/note/${fixture.noteId}`)
  const chip = page.getByTestId('note-evidence').getByRole('button', {
    name: `Evidence e0: ${fixture.materialTitle}`,
  })
  await expect(chip).toBeVisible()
  await expect(
    page.getByTestId('note-evidence').getByRole('button'),
  ).toHaveCount(1)
  await chip.click()
  const dialog = page.getByRole('dialog', { name: 'Evidence e0' })
  await expect(dialog).toBeVisible()

  const patchPattern = `**/api/v1/evidence/${fixture.evidence.id}/retention`
  const getPattern = `**/api/v1/evidence/${fixture.evidence.id}`
  let operationId = ''
  let truthGetAttempts = 0
  await page.route(patchPattern, async (route) => {
    if (route.request().method() !== 'PATCH') {
      await route.continue()
      return
    }
    const body = route.request().postDataJSON() as {
      client_operation_id?: string
    }
    operationId = body.client_operation_id ?? ''
    await route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({
        detail: {
          code: 'evidence_unavailable',
          message: rawDetailSentinel,
          request_id: requestIdSentinel,
        },
      }),
    })
  })
  await page.route(getPattern, async (route) => {
    if (route.request().method() !== 'GET') {
      await route.continue()
      return
    }
    truthGetAttempts += 1
    await route.abort('failed')
  })

  await dialog.getByRole('button', { name: 'Redact source' }).click()
  const confirm = page.getByRole('alertdialog', {
    name: 'Change retention to Redacted?',
  })
  await expect(confirm).toBeVisible()
  await confirm.getByRole('button', { name: 'Redact source' }).click()

  const alert = dialog.getByRole('alert')
  await expect(alert).toContainText(
    'Evidence storage is temporarily unavailable. Try again.',
  )
  await expect.poll(() => truthGetAttempts).toBeGreaterThanOrEqual(1)
  await expect.poll(() => operationId).toMatch(/^ret-/)
  await expect(dialog).toBeVisible()
  await expect(
    dialog.getByText('No source locator', { exact: true }),
  ).toBeVisible()
  await expect(
    dialog.getByText('No quote is stored for this retention.', { exact: true }),
  ).toBeVisible()
  const retry = alert.getByRole('button', { name: 'Retry' })
  await expect(retry).toBeVisible()
  await expect(retry).toBeFocused()

  const browserSurfaces = Object.values(await collectBrowserPrivacySurfaces(page))
  const ariaDialog = await dialog.ariaSnapshot()
  const dialogText = await dialog.innerText()
  const dialogHtml = await dialog.innerHTML()
  const sentinels = [
    fixture.quotePhrase,
    fixture.locatorChunkId,
    rawDetailSentinel,
    operationId,
  ]
  const assertNoSentinels = (surfaces: string[]): void => {
    for (const surface of surfaces) {
      for (const sentinel of sentinels) {
        expect(surface, `leaked sentinel ${sentinel}`).not.toContain(sentinel)
      }
    }
  }
  assertNoSentinels([
    ...browserSurfaces,
    ariaDialog,
    dialogText,
    dialogHtml,
  ])

  await page.unroute(patchPattern)
  await page.unroute(getPattern)
  await retry.click()
  await expect(dialog.getByRole('alert')).toHaveCount(0)
  await expect(
    dialog.getByText('Retention updated to Redacted.', { exact: true }),
  ).toBeVisible()
  await expect(dialog.getByText('Redacted', { exact: true })).toBeVisible()
  await expect(
    dialog.getByText('No source locator', { exact: true }),
  ).toBeVisible()
  await expect(
    dialog.getByText('No quote is stored for this retention.', { exact: true }),
  ).toBeVisible()
  const truth = await api<EvidenceOut>('GET', `/evidence/${fixture.evidence.id}`)
  expect(truth.retention).toBe('redacted')
  expect(truth.quote).toBeNull()
  expect(truth.locator).toBeNull()
  assertNoSentinels([
    ...Object.values(await collectBrowserPrivacySurfaces(page)),
    await dialog.innerText(),
    await dialog.innerHTML(),
  ])
})
