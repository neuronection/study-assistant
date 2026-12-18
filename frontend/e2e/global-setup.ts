import { spawn } from 'node:child_process'
import {
  chmodSync,
  existsSync,
  lstatSync,
  mkdirSync,
  openSync,
  readFileSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { createServer } from 'node:net'
import os from 'node:os'
import path from 'node:path'

const FRONTEND = process.cwd()
const ROOT = path.resolve(FRONTEND, '..')
const BACKEND = path.join(ROOT, 'backend')
const STATE_FILE = path.join(FRONTEND, 'e2e', '.state.json')
const AUTH_STATE_FILE = path.join(FRONTEND, 'e2e', '.auth-state.json')
const TEST_RESULTS = path.join(FRONTEND, 'test-results')

function requireEnv(name: string): string {
  const value = process.env[name]
  if (!value) {
    throw new Error(`e2e setup requires ${name} (set by playwright.config.ts)`)
  }
  return value
}

function requireWithinRealDir(parentReal: string, candidate: string, label: string): void {
  const candidateReal = realpathSync(candidate)
  const relative = path.relative(parentReal, candidateReal)
  if (relative === '' || relative.startsWith('..') || path.isAbsolute(relative)) {
    throw new Error(
      `${label} must live under ${parentReal} (resolved ${candidateReal}): ${candidate}`,
    )
  }
}

function pathExists(candidate: string): boolean {
  try {
    lstatSync(candidate)
    return true
  } catch {
    return false
  }
}

function sanitizedBaseEnv(): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {}
  for (const [key, value] of Object.entries(process.env)) {
    if (value === undefined) continue
    if (
      key.toLowerCase().startsWith('sa_') ||
      key === 'PYTHON_KEYRING_BACKEND' ||
      key === 'E2E_RUN_DIR'
    ) {
      continue
    }
    env[key] = value
  }
  return env
}

function writePrivateJson(file: string, value: unknown): void {
  writeFileSync(file, JSON.stringify(value), { encoding: 'utf8', mode: 0o600 })
  chmodSync(file, 0o600)
}

async function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer()
    server.unref()
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      if (address && typeof address === 'object') {
        const port = address.port
        server.close(() => resolve(port))
      } else {
        server.close(() => reject(new Error('no port')))
      }
    })
  })
}

async function waitHealthy(url: string, timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url)
      if (response.ok) return
    } catch {
      /* not up yet */
    }
    await new Promise((resolve) => setTimeout(resolve, 300))
  }
  throw new Error(`server never became healthy at ${url}`)
}

async function run(command: string, args: string[], cwd: string): Promise<void> {
  const child = spawn(command, args, { cwd, stdio: 'inherit' })
  await new Promise<void>((resolve, reject) => {
    child.on('exit', (code) =>
      code === 0 ? resolve() : reject(new Error(`${command} exited ${code}`))
    )
  })
}

export default async function setup() {
  // The config owns the fresh per-run directory and environment. Validate all
  // paths are inside it and that the backend DB URL is a SQLite file under the
  // temp data dir so a stray inherited SA_DATABASE_URL/SA_DB_* can never make
  // this run touch a developer's real Study database.
  const runDir = path.resolve(requireEnv('E2E_RUN_DIR'))
  const dataDir = path.resolve(requireEnv('SA_DATA_DIR'))
  const configDir = path.resolve(requireEnv('SA_CONFIG_DIR'))
  const envFile = path.resolve(requireEnv('SA_ENV_FILE'))
  const databaseUrl = requireEnv('SA_DATABASE_URL')
  if (process.env.SA_APP_ENV !== 'test') {
    throw new Error(`e2e setup requires SA_APP_ENV=test, got ${process.env.SA_APP_ENV ?? ''}`)
  }
  // Realpath containment: a symlink inside tmp (or inside the run root) must
  // not redirect synthetic config/data/env/DB writes outside the temp tree.
  const tmpRootReal = realpathSync(os.tmpdir())
  const runDirReal = realpathSync(runDir)
  requireWithinRealDir(tmpRootReal, runDirReal, 'E2E_RUN_DIR')
  requireWithinRealDir(runDirReal, dataDir, 'SA_DATA_DIR')
  requireWithinRealDir(runDirReal, configDir, 'SA_CONFIG_DIR')
  requireWithinRealDir(runDirReal, envFile, 'SA_ENV_FILE')
  const dataDirReal = realpathSync(dataDir)
  if (!existsSync(envFile) || readFileSync(envFile, 'utf8') !== '') {
    throw new Error('e2e setup requires an empty SA_ENV_FILE to block .env discovery')
  }
  if (!databaseUrl.startsWith('sqlite:///')) {
    throw new Error('e2e setup requires a SQLite SA_DATABASE_URL')
  }
  const databaseFile = path.resolve(databaseUrl.slice('sqlite:///'.length))
  if (realpathSync(path.dirname(databaseFile)) !== dataDirReal) {
    throw new Error(`e2e database ${databaseFile} must live in e2e data dir ${dataDir}`)
  }
  if (pathExists(databaseFile)) {
    throw new Error(
      `e2e setup requires a fresh SQLite database, but ${databaseFile} already exists`,
    )
  }

  // Clean stale synthetic state/logs before every run (plan 116 §4.6).
  rmSync(STATE_FILE, { force: true })
  rmSync(AUTH_STATE_FILE, { force: true })
  rmSync(TEST_RESULTS, { recursive: true, force: true })
  mkdirSync(TEST_RESULTS, { recursive: true, mode: 0o700 })
  const baseChildEnv = sanitizedBaseEnv()
  const backendEnv: NodeJS.ProcessEnv = {
    ...baseChildEnv,
    E2E_RUN_DIR: runDir,
    SA_APP_ENV: 'test',
    SA_ENV_FILE: envFile,
    SA_DATA_DIR: dataDir,
    SA_CONFIG_DIR: configDir,
    SA_DATABASE_URL: databaseUrl,
    // Plan 21: the e2e suite drives chat/material flows far harder
    // than the per-minute ceilings allow (career's run-e2e.sh has the
    // same contract — limits are unit-pinned, not e2e-pinned).
    SA_RATELIMIT_ENABLED: 'false',
    SA_RATELIMIT_AI: '0',
    PYTHON_KEYRING_BACKEND: 'keyring.backends.null.Keyring',
    SA_SOURCE_CODE_ENABLED: 'true',
    SA_SOURCE_NOTEBOOK_ENABLED: 'true',
  }

  const disabledDataDir = path.join(runDir, 'disabled-data')
  const disabledConfigDir = path.join(runDir, 'disabled-config')
  mkdirSync(disabledDataDir, { recursive: true, mode: 0o700 })
  mkdirSync(disabledConfigDir, { recursive: true, mode: 0o700 })
  const disabledDatabaseUrl = `sqlite:///${path.join(disabledDataDir, 'study-e2e-disabled.sqlite3')}`
  const disabledBackendEnv: NodeJS.ProcessEnv = {
    ...baseChildEnv,
    E2E_RUN_DIR: runDir,
    SA_APP_ENV: 'test',
    SA_ENV_FILE: envFile,
    SA_DATA_DIR: disabledDataDir,
    SA_CONFIG_DIR: disabledConfigDir,
    SA_DATABASE_URL: disabledDatabaseUrl,
    SA_RATELIMIT_ENABLED: 'false',
    SA_RATELIMIT_AI: '0',
    PYTHON_KEYRING_BACKEND: 'keyring.backends.null.Keyring',
    SA_SOURCE_CODE_ENABLED: 'false',
    SA_SOURCE_NOTEBOOK_ENABLED: 'false',
  }

  const saveState = (extra: Record<string, unknown>): void => {
    writePrivateJson(STATE_FILE, {
      runDir,
      dataDir,
      configDir,
      databaseUrl,
      ...extra,
    })
  }
  // Record the per-run temp paths before spawning so teardown can clean up even
  // if a later bootstrap step fails.
  saveState({})

  const backendPort = await freePort()
  const mockPort = await freePort()

  await run('pnpm', ['build'], FRONTEND)

  const mockLog = openSync(path.join(TEST_RESULTS, 'mock-provider.log'), 'a', 0o600)
  const mock = spawn(
    'uv',
    ['run', 'python', '-m', 'uvicorn', 'mock_provider:app', '--host', '127.0.0.1', '--port', String(mockPort)],
    {
      cwd: BACKEND,
      stdio: ['ignore', mockLog, mockLog],
      detached: true,
      env: { ...baseChildEnv, PYTHONPATH: path.join(FRONTEND, 'e2e') },
    }
  )
  saveState({ mockPid: mock.pid })
  await waitHealthy(`http://127.0.0.1:${mockPort}/v1/models`, 30_000)

  const backendLog = openSync(path.join(TEST_RESULTS, 'backend.log'), 'a', 0o600)
  const backend = spawn(
    'uv',
    [
      'run',
      'python',
      path.join(FRONTEND, 'e2e', 'run_backend.py'),
      '--port',
      String(backendPort),
      '--data-dir',
      dataDir,
      '--config-dir',
      configDir,
      '--database-url',
      databaseUrl,
    ],
    {
      cwd: BACKEND,
      stdio: ['ignore', backendLog, backendLog],
      detached: true,
      env: backendEnv,
    }
  )
  saveState({ mockPid: mock.pid, backendPid: backend.pid })
  const baseUrl = `http://127.0.0.1:${backendPort}`
  await waitHealthy(`${baseUrl}/api/v1/health`, 60_000)

  const disabledBackendPort = await freePort()
  const disabledBackendLog = openSync(
    path.join(TEST_RESULTS, 'backend-disabled.log'),
    'a',
    0o600,
  )
  const disabledBackend = spawn(
    'uv',
    [
      'run',
      'python',
      path.join(FRONTEND, 'e2e', 'run_backend.py'),
      '--port',
      String(disabledBackendPort),
      '--data-dir',
      disabledDataDir,
      '--config-dir',
      disabledConfigDir,
      '--database-url',
      disabledDatabaseUrl,
    ],
    {
      cwd: BACKEND,
      stdio: ['ignore', disabledBackendLog, disabledBackendLog],
      detached: true,
      env: disabledBackendEnv,
    },
  )
  const disabledBaseUrl = `http://127.0.0.1:${disabledBackendPort}`
  saveState({
    mockPid: mock.pid,
    backendPid: backend.pid,
    disabledBackendPid: disabledBackend.pid,
    disabledBaseUrl,
  })
  await waitHealthy(`${disabledBaseUrl}/api/v1/health`, 60_000)

  // Bootstrap the e2e service session. Since S4b enforces a session on
  // every /api/* request, the suite's node helpers and the SPA's own
  // queries need a real login: register on the fresh instance (user #1,
  // admin — the instance is re-created per run so this is always new).
  // The onboarding wizard's "fresh" state is provider/course-based, not
  // user-count-based, so test 01's fresh-boot expectation is unaffected.
  const SERVICE_PASSWORD = 'E2E-service-not-a-real-secret'
  const register = await fetch(`${baseUrl}/api/v1/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      email: 'e2e-runner@example.test',
      password: SERVICE_PASSWORD,
    }),
  })
  if (!register.ok) {
    throw new Error(`e2e service registration failed: ${register.status} ${await register.text()}`)
  }
  const setCookies: string[] =
    typeof register.headers.getSetCookie === 'function'
      ? register.headers.getSetCookie()
      : [register.headers.get('set-cookie') ?? ''].filter(Boolean)
  const cookies = setCookies.map((raw) => {
    const [pair, ...attrs] = raw.split(';')
    const eq = pair.indexOf('=')
    const parsed: {
      name: string
      value: string
      domain: string
      path: string
      expires: number
      httpOnly: boolean
      secure: boolean
      sameSite: 'Lax' | 'Strict' | 'None'
    } = {
      name: pair.slice(0, eq).trim(),
      value: pair.slice(eq + 1).trim(),
      domain: '127.0.0.1',
      path: '/',
      expires: -1,
      httpOnly: false,
      secure: false,
      sameSite: 'Lax',
    }
    for (const attr of attrs) {
      const [k, v] = attr.split('=')
      const key = k.trim().toLowerCase()
      if (key === 'path') parsed.path = (v ?? '/').trim()
      else if (key === 'httponly') parsed.httpOnly = true
      else if (key === 'secure') parsed.secure = true
      else if (key === 'samesite') {
        const rawKind = (v ?? 'Lax').trim().toLowerCase()
        parsed.sameSite = rawKind === 'strict' ? 'Strict' : rawKind === 'none' ? 'None' : 'Lax'
      }
    }
    return parsed
  })
  const csrfToken = cookies.find((c) => c.name === 'sa_csrf')?.value ?? ''
  const serviceCookie = cookies.map((c) => `${c.name}=${c.value}`).join('; ')
  // Profile binding (S5): API calls must name the profile — resolve the
  // auto-provisioned Default profile of the service account.
  const profilesRes = await fetch(`${baseUrl}/api/v1/profiles`, {
    headers: { Cookie: serviceCookie },
  })
  if (!profilesRes.ok) {
    throw new Error(`e2e profile lookup failed: ${profilesRes.status} ${await profilesRes.text()}`)
  }
  const profiles = (await profilesRes.json()) as Array<{ id: string; is_default?: boolean }>
  const profileId = (profiles.find((p) => p.is_default) ?? profiles[0])?.id ?? ''
  if (!profileId) throw new Error('e2e service account has no profile')
  // Browser contexts get the same session via storageState (cookies
  // only — origins stays empty so per-context localStorage is fresh and
  // the onboarding wizard's dismissal flag never leaks between tests).
  // Synthetic session material is written 0600 and removed in teardown.
  writePrivateJson(AUTH_STATE_FILE, { cookies, origins: [] })

  saveState({
    baseUrl,
    mockBaseUrl: `http://127.0.0.1:${mockPort}/v1`,
    disabledBaseUrl,
    backendPid: backend.pid,
    disabledBackendPid: disabledBackend.pid,
    mockPid: mock.pid,
    serviceCookie,
    csrfToken,
    profileId,
    servicePassword: SERVICE_PASSWORD,
  })
}
