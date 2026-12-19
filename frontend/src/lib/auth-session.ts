import type { PublicUser } from './api/admin'
import { UNAUTHENTICATED_EVENT, apiFetch, tryRefreshSession } from './api/client'
import { requestShellExchangeCode } from './desktop-bridge'
import { clearPreScopeFirstEventKeys } from './activation-events'
import { purgeLastSessionScope } from './audio-offline'
import { clearSessionQueryCache } from './query-client'

let currentUser: PublicUser | null = null

function applyCurrentUser(user: PublicUser | null): void {
  const previousId = currentUser?.id ?? null
  const nextId = user?.id ?? null
  if (previousId !== nextId) {
    clearSessionQueryCache()
  }
  currentUser = user
}

if (typeof window !== 'undefined') {
  window.addEventListener(UNAUTHENTICATED_EVENT, () => {
    clearSessionQueryCache()
  })
}

/** The signed-in user (identity-auth §12 `PublicUser`) established by the
 * boot/login flow — `null` while anonymous. Module state on purpose: the
 * value is fixed once `bootSession` resolves and is not reactive; read it
 * after boot (e.g. settings tabs) or via `setCurrentUser` after an
 * account mutation. */
export function getCurrentUser(): PublicUser | null {
  return currentUser
}

export function setCurrentUser(user: PublicUser | null): void {
  applyCurrentUser(user)
}

async function loadUser(): Promise<boolean> {
  const response = await apiFetch('/api/v1/auth/me')
  if (!response.ok) {
    applyCurrentUser(null)
    return false
  }
  applyCurrentUser((await response.json()) as PublicUser)
  return true
}

/** Ask the pywebview bridge for a fresh one-time code and exchange it in a
 * same-origin JSON request body. On open-desktop restart with a still-valid
 * access cookie the exchange answers 403 (already authenticated before
 * consuming the code), so a fresh code is sent to `/api/v1/shell/exchange`
 * (with the client's CSRF echo/cookies) to re-arm the shell without minting
 * a session; `loadUser()` then verifies the existing session. Missing
 * bridges, wrong/expired codes and refused re-arms fall back to login. */
async function exchangeDesktopBoot(): Promise<boolean> {
  const code = await requestShellExchangeCode()
  if (code === null) {
    return false
  }
  try {
    const response = await apiFetch('/api/v1/auth/desktop/exchange', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    })
    if (response.ok) {
      return true
    }
    if (response.status !== 403) {
      return false
    }
    const rearmCode = await requestShellExchangeCode()
    if (rearmCode === null) {
      return false
    }
    const rearm = await apiFetch('/api/v1/shell/exchange', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: rearmCode }),
    })
    return rearm.ok
  } catch {
    return false
  }
}

/** Establish a session before the app renders (identity-auth §4/§11).

1. live session → done (the `PublicUser` incl. `is_admin` is stored);
2. expired access + valid refresh cookie → rotate, re-check;
3. pywebview desktop shell → one-time bridge js_api code exchanged same-origin
   at `/api/v1/auth/desktop/exchange` (zero setup — implicit owner on `open`
   instances; 404 on authenticated/server ones); when an existing open-desktop
   access cookie already authenticates, a fresh code re-arms the shell via
   `/api/v1/shell/exchange` and the session is re-verified with `/auth/me`;
4. otherwise anonymous → the login gate.
*/
export async function bootSession(): Promise<boolean> {
  if (await loadUser()) return true
  if (await tryRefreshSession()) {
    if (await loadUser()) return true
  }
  if (await exchangeDesktopBoot()) return loadUser()
  applyCurrentUser(null)
  return false
}

/** End the session (identity-auth §4): revoke server-side, drop the
 * cached `PublicUser` and announce the loss so the SessionGate re-runs
 * the boot flow into the login overlay. Network errors never block the
 * local sign-out — the refresh cookie family dies with the revoke, and a
 * stale cookie still 401s through the normal refresh path. */
export async function logoutSession(): Promise<void> {
  clearSessionQueryCache()
  try {
    await apiFetch('/api/v1/auth/logout', { method: 'POST' })
  } catch {
    // unreachable server — the local session is dead regardless
  }
  await purgeLastSessionScope()
  clearPreScopeFirstEventKeys()
  applyCurrentUser(null)
  window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT))
}
