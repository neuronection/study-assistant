import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import path from 'node:path'

import { expect, test, type Page } from '@playwright/test'

import {
  assertE2eArtifactsIgnoredAndUntracked,
  assertTextAbsentFromUrlAndStorage,
  collectBrowserPrivacySurfaces,
  createCourse,
  pollUntil,
  waitForBackgroundJobsIdle,
  waitForAssistantMessage,
} from './selection'
import { api, baseUrl, disabledBaseUrl, runDir, seedProvider } from './state'

const NOTEBOOK_OUTPUT_MARKER = 'SYNTHETIC_OUTPUT_MARKER_7f3a'
const NOTEBOOK_ATTACHMENT_MARKER = 'SYNTHETIC_ATTACHMENT_MARKER_7f3a'
const NOTEBOOK_METADATA_MARKER = 'SYNTHETIC_METADATA_MARKER_7f3a'
const NOTEBOOK_ID_MARKER = 'SYNTHETIC_PRESERVED_ID_7f3a'
const NOTEBOOK_PATH_MARKER = 'SYNTHETIC_PATH_MARKER_7f3a'
const NOTEBOOK_EXECUTION_MARKER = '987654321'
const NOTEBOOK_MARKERS = [
  NOTEBOOK_OUTPUT_MARKER,
  NOTEBOOK_ATTACHMENT_MARKER,
  NOTEBOOK_METADATA_MARKER,
  NOTEBOOK_ID_MARKER,
  NOTEBOOK_PATH_MARKER,
  NOTEBOOK_EXECUTION_MARKER,
]

interface MaterialOut {
  id: string
  title: string
  kind: string
  status: string
  filename: string
}

interface MaterialUploadOut {
  material: MaterialOut
  job_id: string | null
  deduped: boolean
  warnings: Array<{ code: string; limit_mb: number | null; file_mb: number | null }>
}

interface MessageOut {
  id: string
  role: string
  markdown: string
  evidence: Array<{
    handle: string
    evidence: {
      id: string
      safe_label: string
      quote: string | null
      locator: Record<string, unknown> | null
      revision_id: string | null
    }
  }>
}

function notebookBytes(): Buffer {
  const notebook = {
    nbformat: 4,
    nbformat_minor: 5,
    metadata: {
      title: NOTEBOOK_METADATA_MARKER,
      path: `/tmp/${NOTEBOOK_PATH_MARKER}/source.ipynb`,
    },
    cells: [
      {
        id: NOTEBOOK_ID_MARKER,
        cell_type: 'code',
        metadata: { tags: [NOTEBOOK_METADATA_MARKER] },
        execution_count: Number(NOTEBOOK_EXECUTION_MARKER),
        source: ["print('synthetic cell source')\n"],
        outputs: [
          {
            output_type: 'stream',
            name: 'stdout',
            text: [NOTEBOOK_OUTPUT_MARKER],
          },
          {
            output_type: 'display_data',
            data: {
              'text/html': `<script>${NOTEBOOK_OUTPUT_MARKER}</script><img src="https://attacker.example/${NOTEBOOK_PATH_MARKER}">`,
              'image/svg+xml': `<svg onload="${NOTEBOOK_OUTPUT_MARKER}"></svg>`,
              'text/markdown': `# ${NOTEBOOK_OUTPUT_MARKER}`,
            },
            metadata: {},
          },
        ],
        attachments: {
          'attachment.txt': NOTEBOOK_ATTACHMENT_MARKER,
        },
      },
      {
        id: 'cell-0001',
        cell_type: 'markdown',
        metadata: { attachments: { 'image.png': NOTEBOOK_ATTACHMENT_MARKER } },
        source: ['## Synthetic notebook markdown\n', 'Plain cell body'],
        outputs: [],
      },
      {
        id: 'dup',
        cell_type: 'raw',
        metadata: {},
        source: ['raw synthetic line'],
        outputs: [],
      },
      {
        id: 'dup',
        cell_type: 'code',
        metadata: {},
        source: [],
        execution_count: Number(NOTEBOOK_EXECUTION_MARKER),
        outputs: [{ output_type: 'stream', name: 'stdout', text: [NOTEBOOK_OUTPUT_MARKER] }],
      },
    ],
  }
  return Buffer.from(JSON.stringify(notebook), 'utf8')
}

async function openMaterialPicker(page: Page, courseId: string) {
  await page.goto(`${baseUrl()}/courses/${courseId}?tab=materials`)
  const assign = page.getByRole('button', { name: 'Assign material' })
  await expect(assign).toBeVisible({ timeout: 30_000 })
  await assign.click()
  await expect(page.getByLabel('Upload to course library')).toHaveCount(1)
}

async function waitForMaterialReady(materialId: string): Promise<MaterialOut> {
  const material = await pollUntil(async () => {
    const detail = await api<{ material: MaterialOut }>(
      'GET',
      `/materials/${materialId}`,
    )
    if (detail.material.status === 'failed') {
      throw new Error(`material ${materialId} failed`)
    }
    return detail.material.status === 'ready' ? detail.material : null
  }, `material ${materialId} ready`)
  await waitForBackgroundJobsIdle()
  return material
}

async function pollMessagesForEvidence(
  sessionId: string,
  unitKey: string,
  phrase: string,
): Promise<MessageOut[]> {
  return pollUntil(async () => {
    const messages = await api<MessageOut[]>(
      'GET',
      `/chat/sessions/${sessionId}/messages`,
    )
    const user = messages.find(
      (message) =>
        message.role === 'user' &&
        message.evidence.some(
          (link) =>
            link.evidence.quote?.includes(phrase) === true &&
            link.evidence.locator?.unit_key === unitKey,
        ),
    )
    return user ? messages : null
  }, `evidence locator ${unitKey} in session ${sessionId}`)
}

async function assertMarkersAbsentFromPage(page: Page, markers: string[]) {
  const surfaces = await collectBrowserPrivacySurfaces(page)
  for (const marker of markers) {
    for (const [name, value] of Object.entries(surfaces)) {
      expect(value, `marker ${marker} leaked into ${name}`).not.toContain(marker)
    }
  }
}

async function assertMarkersAbsentFromArtifacts(markers: string[]) {
  const root = path.resolve(process.cwd(), 'test-results')
  if (!existsSync(root)) return
  const walk = (directory: string): string[] => {
    const results: string[] = []
    for (const entry of readdirSync(directory)) {
      const full = path.join(directory, entry)
      if (statSync(full).isDirectory()) results.push(...walk(full))
      else results.push(full)
    }
    return results
  }
  for (const file of walk(root)) {
    if (file.endsWith('.zip') || file.includes('.playwright-artifacts-')) {
      throw new Error(`unexpected trace artifact ${file}`)
    }
    const content = readFileSync(file, 'utf8')
    for (const marker of markers) {
      expect(content, `marker ${marker} leaked into ${file}`).not.toContain(marker)
    }
  }
}

function setCookiePairs(response: Response): string[] {
  const headers = response.headers as Headers & { getSetCookie?: () => string[] }
  if (typeof headers.getSetCookie === 'function') {
    const values = headers.getSetCookie()
    if (values.length > 0) return values
  }
  const single = response.headers.get('set-cookie')
  return single ? [single] : []
}

test.describe('Source viewer and notebook upload warning', () => {
  test('code upload, read-only viewer, keyboard selection, preview and send with no blob fetch', async ({
    page,
  }) => {
    test.setTimeout(120_000)
    await seedProvider()
    const course = await createCourse('Synthetic Source Code Course')
    const codeText = 'alpha = "synthetic code line"\r\nbeta = 2\r\n'
    await openMaterialPicker(page, course.id)
    const uploadWait = page.waitForResponse(
      (response) =>
        response.url().includes('/api/v1/materials?') &&
        response.request().method() === 'POST',
    )
    await page.getByLabel('Upload to course library').setInputFiles({
      name: 'source-synthetic.py',
      mimeType: 'text/x-python',
      buffer: Buffer.from(codeText, 'utf8'),
    })
    const uploadResponse = await uploadWait
    expect(uploadResponse.status()).toBe(200)
    const upload = (await uploadResponse.json()) as MaterialUploadOut
    expect(upload.material.kind).toBe('code')
    await waitForMaterialReady(upload.material.id)

    const requests: string[] = []
    page.on('request', (request) => requests.push(request.url()))
    await page.goto(`${baseUrl()}/library/${upload.material.id}`)
    await expect(
      page.getByRole('region', { name: 'Read-only source view' }),
    ).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText('Read-only · Study view')).toBeVisible()
    const editor = page.getByRole('button', { name: 'Open in VS Code' })
    await expect(editor).toBeDisabled()
    await expect(editor).toHaveAttribute('aria-describedby', 'source-editor-unavailable')
    await expect(page.locator('#source-editor-unavailable')).toContainText(
      'Local-only action',
    )
    await expect(page.getByTestId('code-source-gutter')).toHaveText('1 2 3')
    expect(
      await page.locator('[data-source-text]').first().evaluate((element) => element.textContent),
    ).toBe(codeText)
    expect(requests.some((url) => url.includes('/api/v1/blobs/'))).toBe(false)

    await page.getByRole('button', { name: 'Select with keyboard' }).click()
    const keyboardDialog = page.getByRole('dialog', {
      name: 'Select source with keyboard',
    })
    await expect(keyboardDialog).toBeVisible()
    await keyboardDialog.getByRole('button', { name: 'Use selection' }).click()
    const actionMenu = page.getByRole('menu', { name: 'Selection actions' })
    await expect(actionMenu).toBeVisible()
    await actionMenu.getByRole('menuitem', { name: /Ask about this/ }).click()
    const composer = page.getByRole('dialog', { name: 'Ask about this selection' })
    await expect(composer).toBeVisible()
    const previewWait = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/v1/evidence/preview') &&
        response.request().method() === 'POST',
    )
    await composer.getByRole('button', { name: 'Preview' }).click()
    const previewResponse = await previewWait
    expect(previewResponse.status()).toBe(200)
    const previewBody = (await previewResponse.json()) as {
      approval_token: string
      chat_session_id: string
      evidence: {
        source: string
        quote: string
        locator: Record<string, unknown>
      }
    }
    expect(previewBody.evidence.source).toBe('source_selection')
    expect(previewBody.evidence.quote).toContain('alpha = "synthetic code line"')
    expect(previewBody.evidence.locator.coordinate_space).toBe('source')
    expect(previewBody.evidence.locator.format_id).toBe('code')
    expect(previewBody.evidence.locator.unit_key).toBe('code')
    const requestBody = previewResponse.request().postDataJSON() as {
      input: Record<string, unknown>
    }
    expect(requestBody.input).toMatchObject({
      kind: 'source_selection',
      material_id: upload.material.id,
      unit_key: 'code',
      start_byte: 0,
    })
    expect(requestBody.input).not.toHaveProperty('text')
    expect(requestBody.input).not.toHaveProperty('label')

    const sendWait = page.waitForResponse(
      (response) =>
        response
          .url()
          .endsWith(`/api/v1/chat/sessions/${previewBody.chat_session_id}/messages`) &&
        response.request().method() === 'POST',
    )
    await composer.getByRole('button', { name: 'Approve & send' }).click()
    const sendResponse = await sendWait
    expect(sendResponse.status()).toBe(200)
    const messages = await pollMessagesForEvidence(
      previewBody.chat_session_id,
      'code',
      'alpha = "synthetic code line"',
    )
    const linked = messages
      .flatMap((message) => message.evidence)
      .find((link) => link.evidence.locator?.unit_key === 'code')
    expect(linked?.evidence.locator?.format_id).toBe('code')
    expect(linked?.evidence.locator?.line_start).toBe(1)
    expect(linked?.evidence.locator?.coordinate_space).toBe('source')
    await waitForAssistantMessage(
      previewBody.chat_session_id,
      'Synthetic selection answer',
    )
    await assertTextAbsentFromUrlAndStorage(page, codeText)
    await assertE2eArtifactsIgnoredAndUntracked()
  })

  test('notebook whole-file warning cancel/continue, backend warning, outputs-hidden viewer, cell selection preview/send and manual provenance', async ({
    page,
  }) => {
    test.setTimeout(180_000)
    await seedProvider()
    const course = await createCourse('Synthetic Notebook Course')
    await openMaterialPicker(page, course.id)
    const picker = page.getByRole('dialog').filter({
      has: page.getByLabel('Upload to course library'),
    })
    await expect(picker).toBeVisible({ timeout: 30_000 })
    const input = page.getByLabel('Upload to course library')

    await input.setInputFiles({
      name: 'source-synthetic.ipynb',
      mimeType: 'application/json',
      buffer: notebookBytes(),
    })
    const warningDialog = page.getByRole('dialog', {
      name: 'Upload whole notebook file?',
    })
    await expect(warningDialog).toBeVisible()
    await expect(warningDialog).toContainText(
      'The whole notebook file, including cell outputs and attachments, will be stored on the server.',
    )
    await expect(warningDialog).toContainText(
      'Only cell source is shown in the read-only Study view; outputs are hidden and cannot be selected.',
    )
    await expect(warningDialog).toContainText('No local stripping is performed')
    await expect(warningDialog).toContainText(
      'Notebook files: source-synthetic.ipynb',
    )
    await warningDialog.getByRole('button', { name: 'Cancel upload' }).click()
    await expect(warningDialog).toHaveCount(0)
    const beforeUpload = await api<MaterialOut[]>(
      'GET',
      `/materials?course_id=${course.id}`,
    )
    expect(beforeUpload.filter((material) => material.kind === 'notebook')).toEqual([])

    await input.setInputFiles({
      name: 'source-synthetic.ipynb',
      mimeType: 'application/json',
      buffer: notebookBytes(),
    })
    const confirmDialog = page.getByRole('dialog', {
      name: 'Upload whole notebook file?',
    })
    await expect(confirmDialog).toBeVisible()
    const uploadWait = page.waitForResponse(
      (response) =>
        response.url().includes('/api/v1/materials?') &&
        response.request().method() === 'POST',
    )
    await confirmDialog
      .getByRole('button', { name: 'Upload whole notebook' })
      .click()
    const uploadResponse = await uploadWait
    expect(uploadResponse.status()).toBe(200)
    const upload = (await uploadResponse.json()) as MaterialUploadOut
    expect(upload.material.kind).toBe('notebook')
    expect(
      upload.warnings.some((warning) => warning.code === 'notebook_whole_file_upload'),
    ).toBe(true)
    const warning = page.getByTestId('upload-warning')
    await expect(warning).toBeVisible()
    await expect(warning).toContainText(
      'source-synthetic.ipynb: whole notebook file uploaded',
    )
    await expect(warning).toContainText(
      'outputs and attachments are stored with the file and hidden',
    )
    await waitForMaterialReady(upload.material.id)

    const requests: string[] = []
    page.on('request', (request) => requests.push(request.url()))
    await page.goto(`${baseUrl()}/library/${upload.material.id}`)
    await expect(
      page.getByTestId('notebook-source-view'),
    ).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText('Read-only · Study view')).toBeVisible()
    const editor = page.getByRole('button', { name: 'Open in Jupyter' })
    await expect(editor).toBeDisabled()
    await expect(editor).toHaveAttribute('aria-describedby', 'source-editor-unavailable')
    await expect(page.locator('#source-editor-unavailable')).toContainText(
      'Local-only action',
    )
    await expect(page.getByTestId('outputs-hidden-disclosure')).toHaveText(
      'Outputs are hidden for privacy. Output selection is not available in this preview.',
    )
    await expect(page.getByRole('heading', { name: 'cell-0000 · Code' })).toBeVisible()
    await expect(
      page.getByRole('heading', { name: 'cell-0001 · Markdown' }),
    ).toBeVisible()
    await expect(page.getByRole('heading', { name: 'cell-0002 · Raw' })).toBeVisible()
    await expect(page.getByTestId('notebook-cell-empty-cell-0003')).toContainText(
      'This cell is empty and cannot be selected.',
    )
    await expect(page.getByTestId('notebook-cell-cell-0000')).toContainText(
      "print('synthetic cell source')",
    )
    await expect(page.getByTestId('notebook-cell-cell-0001')).toContainText(
      '## Synthetic notebook markdown',
    )
    expect(requests.some((url) => url.includes('/api/v1/blobs/'))).toBe(false)
    await assertMarkersAbsentFromPage(page, NOTEBOOK_MARKERS)
    await assertMarkersAbsentFromArtifacts(NOTEBOOK_MARKERS)

    const cell0 = page.getByTestId('notebook-cell-cell-0000')
    await cell0
      .getByRole('button', { name: 'Select cell cell-0000 with keyboard' })
      .click()
    const cellKeyboard = page.getByRole('dialog', {
      name: 'Select source with keyboard',
    })
    await expect(cellKeyboard).toBeVisible()
    await cellKeyboard.getByRole('button', { name: 'Unique substring' }).click()
    await cellKeyboard.getByLabel('Text to select').fill('synthetic cell source')
    await cellKeyboard.getByRole('button', { name: 'Use selection' }).click()
    await expect(page.getByTestId('notebook-live-region')).toContainText(
      'Selected cell cell-0000',
    )
    const menu = page.getByRole('menu', { name: 'Selection actions' })
    await expect(menu).toBeVisible()
    await menu.getByRole('menuitem', { name: /Ask about this/ }).click()
    const composer = page.getByRole('dialog', { name: 'Ask about this selection' })
    await expect(composer).toBeVisible()
    const previewWait = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/v1/evidence/preview') &&
        response.request().method() === 'POST',
    )
    await composer.getByRole('button', { name: 'Preview' }).click()
    const previewResponse = await previewWait
    expect(previewResponse.status()).toBe(200)
    const previewBody = (await previewResponse.json()) as {
      approval_token: string
      chat_session_id: string
      evidence: {
        source: string
        safe_label: string
        quote: string
        locator: Record<string, unknown>
      }
    }
    expect(previewBody.evidence.source).toBe('source_selection')
    expect(previewBody.evidence.quote).toBe('synthetic cell source')
    expect(previewBody.evidence.safe_label).toContain('#cell-0000')
    expect(previewBody.evidence.locator.coordinate_space).toBe('source')
    expect(previewBody.evidence.locator.format_id).toBe('notebook')
    expect(previewBody.evidence.locator.unit_key).toBe('cell-0000')
    const previewRequest = previewResponse.request().postDataJSON() as {
      input: Record<string, unknown>
    }
    expect(previewRequest.input).toMatchObject({
      kind: 'source_selection',
      material_id: upload.material.id,
      unit_key: 'cell-0000',
    })
    expect(previewRequest.input).not.toHaveProperty('text')
    expect(JSON.stringify(previewBody)).not.toContain(NOTEBOOK_OUTPUT_MARKER)
    await expect(page.getByTestId('source-preview-evidence')).toContainText(
      '#cell-0000',
    )
    const sendWait = page.waitForResponse(
      (response) =>
        response
          .url()
          .endsWith(`/api/v1/chat/sessions/${previewBody.chat_session_id}/messages`) &&
        response.request().method() === 'POST',
    )
    await composer.getByRole('button', { name: 'Approve & send' }).click()
    const sendResponse = await sendWait
    expect(sendResponse.status()).toBe(200)
    const messages = await pollMessagesForEvidence(
      previewBody.chat_session_id,
      'cell-0000',
      'synthetic cell source',
    )
    const sel = messages
      .flatMap((message) => message.evidence)
      .find((link) => link.evidence.locator?.unit_key === 'cell-0000')
    expect(sel?.evidence.safe_label).toContain('#cell-0000')
    expect(JSON.stringify(messages)).not.toContain(NOTEBOOK_OUTPUT_MARKER)
    await waitForAssistantMessage(
      previewBody.chat_session_id,
      'Synthetic selection answer',
    )

    await page.goto(`${baseUrl()}/library/${upload.material.id}`)
    await expect(page.getByTestId('notebook-cell-cell-0001')).toBeVisible({
      timeout: 30_000,
    })
    const cell1 = page.getByTestId('notebook-cell-cell-0001')
    await cell1
      .getByRole('button', { name: 'Select cell cell-0001 with keyboard' })
      .click()
    const cell1Dialog = page.getByRole('dialog', {
      name: 'Select source with keyboard',
    })
    await cell1Dialog.getByRole('button', { name: 'Use selection' }).click()
    const cell1Menu = page.getByRole('menu', { name: 'Selection actions' })
    await cell1Menu.getByRole('menuitem', { name: /Make card/ }).click()
    const cardDialog = page.getByRole('dialog')
    await expect(cardDialog).toBeVisible()
    await cardDialog.getByLabel('Back').fill('Synthetic notebook card answer')
    const evidenceWait = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/v1/evidence') &&
        response.request().method() === 'POST',
    )
    await cardDialog.getByRole('button', { name: 'Create card' }).click()
    const evidenceResponse = await evidenceWait
    expect(evidenceResponse.status()).toBe(201)
    const evidenceBody = evidenceResponse.request().postDataJSON() as {
      text?: unknown
      label?: unknown
      source_selection?: Record<string, unknown>
    }
    expect(evidenceBody.source_selection).toMatchObject({
      kind: 'source_selection',
      material_id: upload.material.id,
      unit_key: 'cell-0001',
    })
    expect(evidenceBody).not.toHaveProperty('text')
    expect(evidenceBody).not.toHaveProperty('label')
    const createdEvidence = (await evidenceResponse.json()) as {
      quote: string | null
      locator: Record<string, unknown> | null
      safe_label: string
    }
    expect(createdEvidence.quote).toContain('## Synthetic notebook markdown')
    expect(createdEvidence.locator?.unit_key).toBe('cell-0001')
    expect(createdEvidence.locator?.format_id).toBe('notebook')
    expect(createdEvidence.safe_label).toContain('#cell-0001')
    expect(JSON.stringify(createdEvidence)).not.toContain(NOTEBOOK_OUTPUT_MARKER)
    await expect(cardDialog).toContainText('Card created')
    await assertMarkersAbsentFromPage(page, NOTEBOOK_MARKERS)
    await assertMarkersAbsentFromArtifacts(NOTEBOOK_MARKERS)
    await assertE2eArtifactsIgnoredAndUntracked()
  })

  test('stale state appears after a source version replacement and reload restores the current source', async ({
    page,
  }) => {
    test.setTimeout(180_000)
    await seedProvider()
    const course = await createCourse('Synthetic Stale Source Course')
    const sourcePath = path.join(runDir(), `source-stale-${Date.now()}`)
    mkdirSync(sourcePath, { recursive: true })
    const filePath = path.join(sourcePath, 'stale-synthetic.py')
    writeFileSync(filePath, 'value = "old synthetic source"\n', 'utf8')
    const source = await api<{ id: string }>('POST', '/sources', {
      label: 'Synthetic stale source',
      path: sourcePath,
      recursive: true,
      course_id: course.id,
    })
    const scan = await api<{ new_relpaths: string[] }>(
      'POST',
      `/sources/${source.id}/scan`,
    )
    expect(scan.new_relpaths).toContain('stale-synthetic.py')
    const material = await pollUntil(async () => {
      const list = await api<MaterialOut[]>(
        'GET',
        `/materials?course_id=${course.id}`,
      )
      const found = list.find((entry) => entry.filename === 'stale-synthetic.py')
      if (!found) return null
      const detail = await api<{ material: MaterialOut }>(
        'GET',
        `/materials/${found.id}`,
      )
      return detail.material.status === 'ready' ? detail.material : null
    }, 'stale source material ready')
    await waitForBackgroundJobsIdle()
    const initialSummary = await pollUntil(async () => {
      const response = await api<{
        revision_id: string
        revision_key: string
        projection_status: string
      }>('GET', `/materials/${material.id}/source`)
      return response.projection_status === 'ready' ? response : null
    }, 'initial source projection ready')

    await page.goto(`${baseUrl()}/library/${material.id}`)
    await expect(
      page.getByRole('region', { name: 'Read-only source view' }),
    ).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-source-text]').first()).toHaveText(
      'value = "old synthetic source"\n',
    )
    await page.getByRole('button', { name: 'Select with keyboard' }).click()
    const keyboardDialog = page.getByRole('dialog', {
      name: 'Select source with keyboard',
    })
    await keyboardDialog.getByRole('button', { name: 'Use selection' }).click()
    await page
      .getByRole('menu', { name: 'Selection actions' })
      .getByRole('menuitem', { name: /Ask about this/ })
      .click()
    const composer = page.getByRole('dialog', { name: 'Ask about this selection' })
    const firstPreviewWait = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/v1/evidence/preview') &&
        response.request().method() === 'POST',
    )
    await composer.getByRole('button', { name: 'Preview' }).click()
    expect((await firstPreviewWait).status()).toBe(200)

    writeFileSync(
      filePath,
      'value = "new synthetic replacement source with a longer line"\n',
      'utf8',
    )
    await api('POST', `/sources/${source.id}/scan`)
    const newSummary = await pollUntil(async () => {
      const response = await api<{
        revision_id: string
        revision_key: string
        projection_status: string
      }>('GET', `/materials/${material.id}/source`)
      return response.revision_key !== initialSummary.revision_key &&
        response.projection_status === 'ready'
        ? response
        : null
    }, 'replacement source revision ready')
    expect(newSummary.revision_id).not.toBe(initialSummary.revision_id)
    await waitForBackgroundJobsIdle()

    const staleWait = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/v1/evidence/preview') &&
        response.request().method() === 'POST',
    )
    await composer.getByRole('button', { name: 'Preview again' }).click()
    const staleResponse = await staleWait
    expect(staleResponse.status()).toBe(409)
    await expect(composer).toContainText('Source changed')
    await expect(composer).toContainText(
      'The source changed since this selection. Reload the current source and select again.',
    )
    await composer
      .getByRole('button', { name: 'Reload current source' })
      .click()
    await expect(page.locator('[data-source-text]').first()).toHaveText(
      'value = "new synthetic replacement source with a longer line"\n',
    )
    await expect(page.getByText('old synthetic source')).toHaveCount(0)
  })

  test('disabled source flags omit source suffixes from accepted types and refuse uploads 503 before confirmation', async () => {
    const base = disabledBaseUrl()
    expect(base.length).toBeGreaterThan(0)
    const password = 'E2E-disabled-not-a-real-secret'
    const register = await fetch(`${base}/api/v1/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email: 'e2e-disabled@example.test',
        password,
      }),
    })
    expect(register.status).toBeLessThan(300)
    const cookies = setCookiePairs(register).map((raw) => {
      const [pair] = raw.split(';')
      const eq = pair.indexOf('=')
      return {
        name: pair.slice(0, eq).trim(),
        value: pair.slice(eq + 1).trim(),
      }
    })
    const cookieHeader = cookies.map((c) => `${c.name}=${c.value}`).join('; ')
    const csrf = cookies.find((c) => c.name === 'sa_csrf')?.value ?? ''
    const profilesRes = await fetch(`${base}/api/v1/profiles`, {
      headers: { Cookie: cookieHeader },
    })
    expect(profilesRes.status).toBe(200)
    const profiles = (await profilesRes.json()) as Array<{
      id: string
      is_default?: boolean
    }>
    const profileId =
      (profiles.find((profile) => profile.is_default) ?? profiles[0])?.id ?? ''
    expect(profileId.length).toBeGreaterThan(0)
    const authHeaders = {
      Cookie: cookieHeader,
      'X-Profile-Id': profileId,
      'X-CSRF-Token': csrf,
    }
    const acceptedRes = await fetch(`${base}/api/v1/materials/accepted`, {
      headers: authHeaders,
    })
    expect(acceptedRes.status).toBe(200)
    const accepted = (await acceptedRes.json()) as {
      suffixes: string[]
      accept: string
    }
    expect(accepted.suffixes).not.toContain('.ipynb')
    expect(accepted.suffixes).not.toContain('.py')
    expect(accepted.accept.split(',')).not.toContain('.ipynb')

    const courseRes = await fetch(`${base}/api/v1/courses`, {
      method: 'POST',
      headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'Synthetic Disabled Source Course' }),
    })
    expect(courseRes.status).toBe(201)
    const course = (await courseRes.json()) as { id: string }

    for (const file of [
      {
        name: 'disabled-synthetic.ipynb',
        type: 'application/json',
        body: notebookBytes().toString('utf8'),
      },
      {
        name: 'disabled-synthetic.py',
        type: 'text/x-python',
        body: 'print("disabled source")\n',
      },
    ]) {
      const form = new FormData()
      form.append('file', new Blob([file.body], { type: file.type }), file.name)
      const uploadRes = await fetch(
        `${base}/api/v1/materials?course_id=${course.id}`,
        {
          method: 'POST',
          headers: authHeaders,
          body: form,
        },
      )
      expect(uploadRes.status).toBe(503)
      const errorBody = (await uploadRes.json()) as {
        detail?: { code?: string }
      }
      expect(errorBody.detail?.code).toBe('feature_disabled')
      expect(JSON.stringify(errorBody)).not.toContain(file.name)
    }
    const listRes = await fetch(
      `${base}/api/v1/materials?course_id=${course.id}`,
      { headers: authHeaders },
    )
    expect(listRes.status).toBe(200)
    expect(await listRes.json()).toEqual([])
  })
})
