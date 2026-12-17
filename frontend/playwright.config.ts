import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { defineConfig } from '@playwright/test'

// Isolate every StudyAssistant setting from the developer's real environment:
// data dir, config dir, sealed keys, DB credentials/URL, .env discovery and the
// OS keyring. Without this, `pnpm e2e` with inherited `SA_DATABASE_URL` /
// `SA_DB_*` / `SA_ENV_FILE` could migrate and seed the developer's real Study
// database. One fresh per-run root holds the temp data/config dirs, the empty
// env file (blocks `.env` walk-up discovery) and the fresh SQLite database.
// Always create a brand-new root: never trust an inherited `E2E_RUN_DIR` (it
// could be a stale directory/symlink pointing outside tmp). The config exports
// this exact root to global setup/teardown via `E2E_RUN_DIR`.
const e2eRunDir = mkdtempSync(path.join(os.tmpdir(), 'sa-e2e-run-'))
const e2eDataDir = path.join(e2eRunDir, 'data')
const e2eConfigDir = path.join(e2eRunDir, 'config')
const e2eEnvFile = path.join(e2eRunDir, 'empty.env')
const e2eDatabaseUrl = `sqlite:///${path.join(e2eDataDir, 'study-e2e.sqlite3')}`

mkdirSync(e2eDataDir, { recursive: true, mode: 0o700 })
mkdirSync(e2eConfigDir, { recursive: true, mode: 0o700 })
writeFileSync(e2eEnvFile, '', { encoding: 'utf8', mode: 0o600 })

// Playwright also imports this config in worker processes, which never run
// global setup/teardown. Remove each process's unused root on exit so fresh
// mkdtemp runs do not leak empty temp directories.
process.once('exit', () => {
  try {
    rmSync(e2eRunDir, { recursive: true, force: true })
  } catch {
    /* best effort cleanup */
  }
})

// Drop every inherited SA_* variable case-insensitively (pydantic-settings is
// case-insensitive, so lowercase `sa_data_key`/`sa_db_*` still count), plus the
// keyring backend and run-root override, before setting only our synthetic test
// values. `SA_ENV_FILE` points at an empty file so backend/app/core/config
// `_resolve_env_file()` cannot walk up to a checked-out `.env`.
for (const key of Object.keys(process.env)) {
  if (
    key.toLowerCase().startsWith('sa_') ||
    key === 'PYTHON_KEYRING_BACKEND' ||
    key === 'E2E_RUN_DIR'
  ) {
    delete process.env[key]
  }
}
process.env.E2E_RUN_DIR = e2eRunDir
process.env.SA_APP_ENV = 'test'
process.env.SA_ENV_FILE = e2eEnvFile
process.env.SA_DATA_DIR = e2eDataDir
process.env.SA_CONFIG_DIR = e2eConfigDir
process.env.SA_DATABASE_URL = e2eDatabaseUrl
// Force the sealed-file backend so E2E never reads/writes a developer's OS
// keyring (which may hold real StudyAssistant/stale encrypted slots).
process.env.PYTHON_KEYRING_BACKEND = 'keyring.backends.null.Keyring'

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  globalTeardown: './e2e/global-teardown.ts',
  timeout: 60_000,
  workers: 1,
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:8971',
    // Session cookies from the service account bootstrapped in
    // global-setup (S4b enforces sessions on /api/*). Cookies only —
    // localStorage stays per-context so the wizard's dismissal flag is
    // always fresh.
    storageState: './e2e/.auth-state.json',
    // Trace/response-body capture is intentionally OFF: `retain-on-failure`
    // traces record preview/send response bodies (synthetic approval token,
    // quote/locator) and session cookies, and CI uploads `frontend/test-results`
    // on failure. selection.ts fails the artifact scan if any trace/zip file
    // appears; logs are synthetic-only and gitignored.
    trace: 'off',
    screenshot: 'off',
    video: 'off',
  },
  reporter: [['list']],
})
