interface PywebviewBridge {
  api: {
    pick_folder: () => Promise<string | null>
    pick_data_dir?: () => Promise<string | null>
    issue_shell_code?: () => Promise<string | null>
  }
}

declare global {
  interface Window {
    pywebview?: PywebviewBridge
  }
}

let pickingFolder = false
let pickingDataDir = false

export function desktopBridge(): PywebviewBridge | undefined {
  return window.pywebview
}

export function desktopFolderMode(): boolean {
  return desktopBridge() !== undefined
}

export function hasDataDirPicker(): boolean {
  return typeof desktopBridge()?.api.pick_data_dir === 'function'
}

export async function pickFolder(): Promise<string | null> {
  const bridge = desktopBridge()
  if (bridge === undefined || pickingFolder) {
    return null
  }
  pickingFolder = true
  try {
    return await bridge.api.pick_folder()
  } finally {
    pickingFolder = false
  }
}

export async function pickDataDir(): Promise<string | null> {
  const bridge = desktopBridge()
  if (bridge === undefined || typeof bridge.api.pick_data_dir !== 'function' || pickingDataDir) {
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
  const bridge = desktopBridge()
  if (bridge === undefined || typeof bridge.api.issue_shell_code !== 'function') {
    return null
  }
  try {
    const code = await bridge.api.issue_shell_code()
    return typeof code === 'string' && code.length > 0 ? code : null
  } catch {
    return null
  }
}
