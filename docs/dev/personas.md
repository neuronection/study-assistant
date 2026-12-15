# Personas (frontend)

Study's persona UI is a single focused settings page (`PersonaEditor`) over the
profile-scoped `/api/v1/personas` surface and the admin `/api/v1/admin/personas`
surface. The terminology stays **Persona**; model selection belongs to AI task
assignments (ADR-0069/0083), so the editor shows read-only model/runtime info
with a link to AI settings and never lets a persona choose an LLM.

## Media upload and fallback

`frontend/src/lib/api/personas.ts` exposes `uploadPersonaMedia(file, kind, {
onProgress, signal })`:

- `POST /api/v1/personas/media?kind=avatar|tag` as multipart `file`, with upload
  progress through `apiUploadJson` in `lib/api/client.ts` (XHR so progress and
  abort work; same profile/CSRF/auth headers and `ApiError` detail extraction as
  the rest of the client).
- Client pre-checks the 5 MiB raw cap before any request (typed 413
  `payload_too_large`), and the shared library already validates type, source
  dimensions/pixels and animation before calling the handler.
- Success returns `PersonaMediaAssetRead` (`asset_id`, `url`, `thumb_url`, …).
  The editor maps it into form asset refs; the backend serves the contract
  `{asset_id, url}` avatar and tag `asset_id`/`url` references on detail (full
  URL) and list/bootstrap (`/thumb` URL).
- Upload failures (operator flags `ai.personas_media_upload_enabled` /
  `ai.personas_media_enabled`, endpoint unavailable, network, validation) are
  surfaced with a typed notice from `personaMediaUploadErrorKey` and the library
  `PersonaAvatarPicker` / `PersonaTagEditor` fall back seamlessly to the client
  `data_url` encode path (`fallbackToEncode`). Existing `data_url` / `image_url`
  rows continue to save as before; uploads are a preference, not a requirement.

`frontend/src/lib/personaCatalog.ts` owns the contract adapters:

- `personaAvatarFields` maps `{data_url}` or `{asset_id, url}` to list/picker
  item fields (`avatarUrl`, `avatarAssetId`, `avatarThumbUrl`), routing `/thumb`
  paths to the thumbnail slot and full paths to the full slot.
- `personaAvatarValue` / `personaAvatarPayload` map editor form values from/to
  the contract `{data_url}` or `{asset_id, url}` (never library camelCase).
- `personaTagsFromApi` / `personaTagsToApi` carry `icon`, `image_url` and
  `asset_id`/`url` without emitting library keys; list `/thumb` paths stay on
  `thumbUrl` and detail full paths on `url`.
- Remote URLs, `javascript:`, SVG and malformed media paths are rejected by the
  shared safe-URL helpers; only same-origin `/api/v1/personas/media/<sha256>`
  (or `/thumb`) and validated image/data URLs render. Lists, cards, picker rows
  and avatar/tag chips lazy-load images with deterministic icon/initial
  fallbacks on error.

## Editor layout

`frontend/src/features/settings/personas/PersonaEditor.tsx` keeps all prior
study behaviour (locale provenance/review, source-language sync, CAS
`expected_revision`, publish diff/change-note/stale hash, draft discard,
restore confirmation, dirty guards/`Ctrl/Cmd+S`, hidden v1 skills with stored
values preserved, tool-rule inherit/allow/deny handling) and adds:

- **Identity block** — avatar upload tile with initials/icon/accent fallback,
  large editable name, immutable read-only key/ID subtitle on edit, description
  with character counter and source/custom/reset indicator where the source
  locale has a description, inline tag editor with logo upload/remove.
- **Context** — read-only “Uses your configured chat model and task assignment”
  with a link to `/settings?tab=ai&section=tasks`, page-header scope/status/
  default/locked/copyable/read-only badges and permitted quick actions
  (duplicate/delete/archive/move-to-draft/discard).
- **Instructions** — prominent template field; when it differs from the saved
  version it shows an unsaved state and **Compare revision** opens a
  `TextDiffView` between saved and draft prompt.
- **Summary rows** — inline `DisclosureRow` buttons (`aria-expanded`/
  `aria-controls`, keyboard-operable) for Languages & locales, Tools, Tool
  rules, Skills and Generation with current-value summaries and `+N` overflow.
  Supported hashes (`#persona-section-…`) open the matching row on load.
- **Preview JSON** — collapsed contract-only payload derived from the current
  editor draft through `buildPersonaContractPreview` (shared mapping helpers),
  with Show/Hide, Copy and a live copy announcement; no ids, versions, secrets
  or internal fields.
- **Sticky footer** — mode-aware primary action (`Save & Create` on create,
  `Save` on edit, `Publish` for admin), reset-with-confirmation, retry/reload
  conflict feedback, saved/error/unsaved states and an accessible disabled
  reason. `Ctrl/Cmd+S` still saves.

The layout uses calm `--as-*`/Tailwind tokens, 44 px targets on narrow
viewports, `motion-reduce` transitions, `bdi` isolation and six-locale copy
(`frontend/src/locales/{en,el,de,es,fr,zh-Hans}.json`).

## Flags and rollback

- `ai.personas_media_upload_enabled` (default true) disables uploads with typed
  503 `media_upload_disabled`; the UI falls back to local `data_url` encoding.
- `ai.personas_media_enabled` remains the media kill switch (hides media and
  refuses writes); existing rows keep loading.
- `ai.personas_enabled` gates the picker/turn as before.

The editor is inside the lazy settings route chunk; the docked chat panel is
also lazy-loaded so the 0.99.3 library additions keep the initial graph at
651.6 kB gzip (entry 215.2 kB) against the 900 kB budget. Keep new heavy panels
lazy if that budget gets tight (`pnpm --filter frontend check:bundle`).
