import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test, vi } from 'vitest'

describe('service worker cache policy', () => {
  const source = readFileSync(join(__dirname, '../../public/sw.js'), 'utf8')

  function runWorker(fetchImpl: (request: unknown) => Promise<unknown>) {
    const listeners = new Map<string, (event: unknown) => void>()
    const cached = new Map<string, unknown>()
    const putUrls: string[] = []
    const cache = {
      put: async (request: { url: string }, response: unknown) => {
        putUrls.push(request.url)
        cached.set(request.url, response)
      },
      match: async (request: { url: string }) => cached.get(request.url),
    }
    const self = {
      location: { origin: 'https://app.example' },
      addEventListener: (name: string, fn: (event: unknown) => void) => {
        listeners.set(name, fn)
      },
      clients: { claim: vi.fn(() => Promise.resolve()) },
      skipWaiting: vi.fn(() => Promise.resolve()),
    }
    const caches = {
      open: async () => cache,
      match: async (request: { url: string } | string) =>
        typeof request === 'string'
          ? cached.get(request)
          : cached.get(request.url),
      keys: async () => [],
      delete: async () => true,
    }
    const ResponseMock = {
      error: () => ({ ok: false, type: 'error' }),
    }
    const run = new Function(
      'self',
      'caches',
      'fetch',
      'Response',
      'URL',
      source,
    ) as (
      selfArg: unknown,
      cachesArg: unknown,
      fetchArg: unknown,
      responseArg: unknown,
      urlArg: unknown,
    ) => void
    run(self, caches, fetchImpl, ResponseMock, URL)

    async function dispatch(path: string) {
      const request = {
        method: 'GET',
        url: `https://app.example${path}`,
      }
      let responsePromise: Promise<unknown> | null = null
      let response: unknown = undefined
      listeners.get('fetch')?.({
        request,
        respondWith: (promise: Promise<unknown>) => {
          responsePromise = promise
        },
      })
      if (responsePromise !== null) {
        response = await responsePromise
        await Promise.resolve()
        await Promise.resolve()
      }
      return { intercepted: responsePromise !== null, response, putUrls }
    }
    return { dispatch, putUrls }
  }

  test('never intercepts API, evidence or websocket traffic and leaves no secrets', async () => {
    expect(source).not.toMatch(/evidence/)
    expect(source).not.toMatch(/Authorization|X-Profile-Id/)
    const fetchMock = vi.fn(async () => ({ ok: true, type: 'basic', clone() {
      return this
    } }))
    const worker = runWorker(fetchMock)
    expect((await worker.dispatch('/api/v1/evidence/1')).intercepted).toBe(false)
    expect((await worker.dispatch('/ws')).intercepted).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  test('only caches the static shell and bundled assets, never arbitrary same-origin routes', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      type: 'basic',
      clone() {
        return this
      },
    }))
    const worker = runWorker(fetchMock)
    await worker.dispatch('/note/123')
    expect(worker.putUrls).toEqual([])
    await worker.dispatch('/api/whatever')
    expect(worker.putUrls).toEqual([])
    await worker.dispatch('/assets/index-abc.js')
    expect(worker.putUrls).toEqual(['https://app.example/assets/index-abc.js'])
    await worker.dispatch('/index.html')
    expect(worker.putUrls).toEqual([
      'https://app.example/assets/index-abc.js',
      'https://app.example/index.html',
    ])
  })

  test('precaches only the static shell assets', () => {
    expect(source).toContain("const SHELL = ['/', '/index.html', '/icon-512.png', '/manifest.webmanifest']")
    expect(source).toContain("const CACHE = 'sa-shell-v1'")
  })
})
