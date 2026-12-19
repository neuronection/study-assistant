import { afterEach, describe, expect, test, vi } from 'vitest'

import { desktopFolderMode, requestShellExchangeCode } from './desktop-bridge'

afterEach(() => {
  delete window.pywebview
})

describe('requestShellExchangeCode', () => {
  test('returns the one-time code from the pywebview bridge', async () => {
    const issueShellCode = vi.fn().mockResolvedValue('bridge-code-1')
    window.pywebview = {
      api: {
        pick_folder: vi.fn().mockResolvedValue(null),
        issue_shell_code: issueShellCode,
      },
    }
    expect(await requestShellExchangeCode()).toBe('bridge-code-1')
    expect(issueShellCode).toHaveBeenCalledTimes(1)
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
  })

  test('returns null without a bridge, api, method, code, or on failure', async () => {
    expect(await requestShellExchangeCode()).toBeNull()
    window.pywebview = {}
    expect(desktopFolderMode()).toBe(false)
    expect(await requestShellExchangeCode()).toBeNull()
    window.pywebview = {
      api: {},
    }
    expect(await requestShellExchangeCode()).toBeNull()
    window.pywebview = {
      api: { pick_folder: vi.fn().mockResolvedValue(null) },
    }
    expect(await requestShellExchangeCode()).toBeNull()
    window.pywebview = {
      api: {
        pick_folder: vi.fn().mockResolvedValue(null),
        issue_shell_code: vi.fn().mockResolvedValue(''),
      },
    }
    expect(await requestShellExchangeCode()).toBeNull()
    window.pywebview = {
      api: {
        pick_folder: vi.fn().mockResolvedValue(null),
        issue_shell_code: vi.fn().mockRejectedValue(new Error('boom')),
      },
    }
    expect(await requestShellExchangeCode()).toBeNull()
  })
})
