interface PywebviewApi {
  pick_folder?: () => Promise<string | null>
  pick_data_dir?: () => Promise<string | null>
  issue_shell_code?: () => Promise<string | null>
}

interface PywebviewBridge {
  api?: PywebviewApi
}

declare global {
  interface Window {
    pywebview?: PywebviewBridge
  }
}

let pickingFolder = false
let pickingDataDir = false

export function desktopBridge(): PywebviewBridge | undefined {
  const bridge = window.pywebview
  return bridge !== undefined && bridge !== null && typeof bridge === 'object' ? bridge : undefined
}

export function desktopFolderMode(): boolean {
  return desktopBridge()?.api !== undefined
}

export function hasDataDirPicker(): boolean {
  return typeof desktopBridge()?.api?.pick_data_dir === 'function'
}

export async function pickFolder(): Promise<string | null> {
  const bridge = desktopBridge()
  if (bridge?.api === undefined || pickingFolder) {
    return null
  }
  const pick = bridge.api.pick_folder
  if (typeof pick !== 'function') {
    return null
  }
  pickingFolder = true
  try {
    return await pick()
  } finally {
    pickingFolder = false
  }
}

export async function pickDataDir(): Promise<string | null> {
  const bridge = desktopBridge()
  if (bridge?.api === undefined || typeof bridge.api.pick_data_dir !== 'function' || pickingDataDir) {
    return null
  }
  pickingDataDir = true
  try {
    return await bridge.api.pick_data_dir()
  } finally {
    pickingDataDir = false
  }
}

/** Ask the desktop shell bridge for a fresh one-time exchange code. The
 * code stays in memory, is posted in a JSON body, and is never written to
 * the URL, storage or logs. */
export async function requestShellExchangeCode(): Promise<string | null> {
  try {
    const api = desktopBridge()?.api
    const issue = api?.issue_shell_code
    if (typeof issue !== 'function') {
      return null
    }
    const code = await issue()
    return typeof code === 'string' && code.length > 0 ? code : null
  } catch {
    return null
  }
}
