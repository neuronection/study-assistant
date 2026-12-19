import { expect, test } from '@playwright/test'

import { baseUrl } from './state'

test.use({ storageState: { cookies: [], origins: [] } })

test('auth gate loads with no shell secret in URL, storage or request headers', async ({
  page,
}) => {
  const requests: Array<{ url: string; headerNames: string[] }> = []
  page.on('request', (request) => {
    requests.push({
      url: request.url(),
      headerNames: Object.keys(request.headers()).map((name) => name.toLowerCase()),
    })
  })
  const retiredShellHeader = ['x', 'shell', 'token'].join('-')

  await page.goto(baseUrl())
  await expect(page.getByRole('heading', { name: 'Sign in' }).first()).toBeVisible({
    timeout: 30_000,
  })
  expect(new URL(page.url()).search).toBe('')
  const storageKeys = await page.evaluate(() => {
    const sessionKeys = Array.from({ length: window.sessionStorage.length }, (_, index) =>
      window.sessionStorage.key(index),
    )
    const localKeys = Array.from({ length: window.localStorage.length }, (_, index) =>
      window.localStorage.key(index),
    )
    return [...sessionKeys, ...localKeys].filter((key): key is string => key !== null)
  })
  expect(storageKeys.filter((key) => key.toLowerCase().includes('shell'))).toEqual([])
  const apiRequests = requests.filter((request) => request.url.includes('/api/v1/'))
  expect(apiRequests.length).toBeGreaterThan(0)
  for (const request of apiRequests) {
    expect(new URL(request.url).search).toBe('')
    expect(request.headerNames).not.toContain(retiredShellHeader)
  }
})
