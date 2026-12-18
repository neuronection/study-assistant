import { execSync } from 'node:child_process'
import { readFileSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const STATE_FILE = path.join(process.cwd(), 'e2e', '.state.json')
const AUTH_STATE_FILE = path.join(process.cwd(), 'e2e', '.auth-state.json')

interface E2eState {
  backendPid?: number
  disabledBackendPid?: number
  mockPid?: number
  dataDir?: string
  runDir?: string
}

function readState(): E2eState | null {
  try {
    return JSON.parse(readFileSync(STATE_FILE, 'utf-8')) as E2eState
  } catch {
    return null
  }
}

function pids(state: E2eState | null): number[] {
  if (!state) return []
  return [state.backendPid, state.disabledBackendPid, state.mockPid].filter(
    (pid): pid is number => typeof pid === 'number',
  )
}

function isUnderTmp(candidate: string): boolean {
  const tmpRoot = path.resolve(os.tmpdir())
  const relative = path.relative(tmpRoot, path.resolve(candidate))
  return relative !== '' && !relative.startsWith('..') && !path.isAbsolute(relative)
}

export default async function teardown() {
  const state = readState()
  for (const pid of pids(state)) {
    try {
      execSync(`kill -TERM -${pid}`, { stdio: 'ignore' })
    } catch {
      /* already gone */
    }
  }
  await new Promise((resolve) => setTimeout(resolve, 800))
  for (const pid of pids(state)) {
    try {
      execSync(`kill -KILL -${pid}`, { stdio: 'ignore' })
    } catch {
      /* already gone */
    }
  }

  // Remove the per-run temp root (data/config/empty env/SQLite DB). Fall back
  // to the data dir if the state was lost between spawn and write.
  const runDir = state?.runDir ?? process.env.E2E_RUN_DIR
  if (runDir && isUnderTmp(runDir)) {
    rmSync(runDir, { recursive: true, force: true })
  } else {
    const dataDir = state?.dataDir ?? process.env.SA_DATA_DIR
    if (dataDir && isUnderTmp(dataDir)) {
      rmSync(dataDir, { recursive: true, force: true })
    }
  }

  // Synthetic state/auth files hold session cookies/password and passwords are
  // not needed after the run; remove them. `frontend/test-results` is
  // intentionally left for CI failure log upload: it is gitignored, contains
  // only synthetic logs/state, and Playwright tracing is disabled so response
  // bodies/cookies are not captured.
  rmSync(STATE_FILE, { force: true })
  rmSync(AUTH_STATE_FILE, { force: true })
}
