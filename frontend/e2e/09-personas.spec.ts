import { expect, test } from '@playwright/test'

import { baseUrl } from './state'

// Deterministic 1x1 transparent PNG fixture (synthetic bytes only).
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
  'base64',
)

async function uploadAvatar(page: import('@playwright/test').Page) {
  const input = page.locator('[data-as="persona-avatar-picker"] input[type="file"]')
  await input.setInputFiles({ name: 'avatar.png', mimeType: 'image/png', buffer: PNG })
  const crop = page.getByRole('dialog', { name: 'Crop image' })
  await expect(crop).toBeVisible()
  await crop.getByRole('button', { name: 'Use image' }).click()
}

async function dismissOnboardingWizard(page: import('@playwright/test').Page) {
  const skip = page.getByRole('button', { name: 'Skip for now' })
  for (let attempt = 0; attempt < 6; attempt += 1) {
    if (await skip.isVisible().catch(() => false)) {
      await skip.click()
      await expect(page.locator('[data-as="wizard"]')).toHaveCount(0)
      return
    }
    await page.waitForTimeout(500)
  }
}

test('persona editor uploads/crops/removes media, previews persona-pack JSON and falls back when disabled', async ({
  page,
}) => {
  await page.goto(`${baseUrl()}/settings?tab=tools&section=personas&persona=new`)
  await expect(page.getByTestId('persona-editor')).toBeVisible({ timeout: 20_000 })
  await dismissOnboardingWizard(page)
  await page.getByLabel('Name', { exact: true }).fill(`E2E media ${Date.now()}`)

  const preview = page.locator('[data-as="persona-avatar-preview"] img')
  await uploadAvatar(page)
  await expect(preview).toHaveAttribute('src', /\/api\/v1\/personas\/media\//)
  await expect(preview).toHaveJSProperty('complete', true)

  await page.getByRole('button', { name: /Preview JSON/ }).click()
  const region = page.getByRole('region', { name: 'Persona pack contract preview' })
  const pack = JSON.parse((await region.textContent()) ?? '{}') as {
    schema_version: number
    kind: string
    persona: { avatar?: { asset_id?: string } }
    version: { template_engine?: string; content_hash?: string }
  }
  expect(pack.schema_version).toBe(1)
  expect(pack.kind).toBe('persona-pack')
  expect(pack.persona.avatar?.asset_id).toMatch(/^[0-9a-f]{64}$/)
  expect(pack.version.template_engine).toBe('restricted')
  expect(pack.version.content_hash).toMatch(/^[0-9a-f]{64}$/)

  await page.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(preview).toHaveCount(0)

  await page.route('**/api/v1/personas/media*', async (route) => {
    if (route.request().method() === 'POST') {
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: {
            code: 'media_upload_disabled',
            message: 'persona media uploads are disabled',
          },
        }),
      })
    } else {
      await route.continue()
    }
  })
  try {
    await uploadAvatar(page)
    await expect(preview).toHaveAttribute('src', /^data:image\//)
  } finally {
    await page.unroute('**/api/v1/personas/media*')
  }

  await page.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(preview).toHaveCount(0)
  const rateLimited = async (route: import('@playwright/test').Route) => {
    if (route.request().method() === 'POST') {
      await route.fulfill({
        status: 429,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: {
            code: 'media_upload_rate_limited',
            message: 'too many uploads',
          },
        }),
      })
    } else {
      await route.continue()
    }
  }
  await page.route('**/api/v1/personas/media*', rateLimited)
  try {
    await uploadAvatar(page)
    await expect(page.getByText('Too many uploads. Try again shortly.')).toBeVisible()
    await expect(preview).toHaveCount(0)
  } finally {
    await page.unroute('**/api/v1/personas/media*', rateLimited)
  }
})

test('persona editor renders at 320px in light and dark themes', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 900 })
  for (const dark of [false, true]) {
    await page.goto(`${baseUrl()}/settings?tab=tools&section=personas&persona=new`)
    await expect(page.getByTestId('persona-editor')).toBeVisible({ timeout: 20_000 })
    await dismissOnboardingWizard(page)
    await page.evaluate((isDark) => {
      document.documentElement.classList.toggle('dark', isDark)
    }, dark)
    await expect(page.getByLabel('Name', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: /Preview JSON/ })).toBeVisible()
  }
})
