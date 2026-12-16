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
  abort work; same profile/CSRF/auth headers, `ApiError` detail extraction and
  401 refresh-rotate-retry-once parity with `apiFetch` as the rest of the
  client).
- Client pre-checks the 5 MiB raw cap before any request (typed 413
  `payload_too_large`), and the shared library already validates type, source
  dimensions/pixels and animation before calling the handler.
- Success returns `PersonaMediaAssetRead` (`asset_id`, `url`, `thumb_url`, …).
  The editor maps it into form asset refs; the backend serves the contract
  `{asset_id, url}` avatar and tag `asset_id`/`url` references on detail (full
  URL) and list/bootstrap (`/thumb` URL).
- Only deliberate degradation falls back to the client `data_url` encode path:
  network/offline status 0, endpoint 404/405/501, or a 503 carrying the typed
  detail code `media_upload_disabled` / `media_disabled` (the operator flags
  `ai.personas_media_upload_enabled` / `ai.personas_media_enabled`). A generic
  503 (including storage unavailability, which has no typed detail code), a
  non-`ApiError` failure, validation (403/413/415/422), rate-limit (429) and
  other server failures are surfaced with a typed notice from
  `personaMediaUploadErrorKey` (`uploadUnavailable` for generic/non-API
  failures) and a non-upload `PersonaImageError`, so the shared
  `PersonaAvatarPicker` / `PersonaTagEditor` show the error without replacing
  the draft with a local data URL or bypassing server limits. Existing
  `data_url` / `image_url` rows continue to save as before; uploads are a
  preference, not a requirement.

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
restore confirmation, dirty guards/`Ctrl/Cmd+S`, a preserved-skills disclosure
(non-editable in this release, stored values kept), tool-rule
inherit/allow/deny handling) and adds:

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
  Stable section DOM ids (`#persona-section-…`) open and scroll to the matching
  row on mount/hashchange/popstate, and toggles push the route hash without
  dropping path or search. The Skills row is a disclosure showing preserved
  saved skill keys and that skills are not configurable in this release.
- **Preview JSON** — collapsed schema version 1 `persona-pack` preview
  (`{schema_version, kind: "persona-pack", persona, version}`) derived from the
  current draft/detail state through `buildPersonaContractPreview` /
  `personaPack.ts`. Server-owned placeholders are documented in the builder:
  deterministic draft key for unsaved personas, null
  `scope_ref`/`forked_from`/`created_by`, current user/tenant refs for those
  scopes, draft default status, server-assigned `restricted` template engine,
  template-derived allowlist `variables_schema`, contract generation defaults
  for omitted bounds, canonical locale `source_hash`, sorted tool/skill/locale
  arrays and a `content_hash` computed with the backend's canonical JSON /
  SHA-256 algorithm and field shape over the exact displayed contract-projected
  payload. Study runtime tool keys are uppercase (`CALC`, `SEARCH`, …) while
  the vendored family schema requires lowercase `toolKey`s; the preview
  deterministically projects them to lowercase (`CALC` -> `calc`, first ASCII
  sort wins on a case-fold collision) instead of dropping real rules, so the
  schema validation covers real tool rules. Because of that projection, the
  preview `content_hash` is over the contract-projected payload and may differ
  from the stored runtime version hash when tool rules exist; reconciling
  study's uppercase runtime tool keys with the family tool-key contract is
  future contract work. `variables_schema` is derived from allowlisted
  variables in the prompt template for the preview, whereas the backend
  persists only the submitted schema (the current save payload omits
  `variables_schema` and backend validation does not derive it from the
  template), so templated prompts can also differ until save/schema alignment.
  Shown/copied JSON is validated against the vendored
  `contracts/personas/persona.schema.json` in tests; Show/Hide, Copy and live
  copy announcement; no ids/versions/secrets or internal fields. Create/update
  requests still send the separate `PersonaCreate`/`PersonaPatch` payloads.
- **Sticky footer** — mode-aware primary action (`Save & Create` on create,
  `Save` on edit, `Publish` for admin), reset-with-confirmation, retry/reload
  conflict feedback, saved/error/unsaved states and an accessible disabled
  reason. `Ctrl/Cmd+S` still saves.

The layout uses calm `--as-*`/Tailwind tokens, 44 px targets on narrow
viewports and `motion-reduce` transitions. User-authored editor inputs use
`dir="auto"`, editable locale/tag/picker/card containers inherit automatic
direction, and summaries, notices, rules and chips are wrapped in `<bdi>`
isolation where mixed-direction text is interpolated; keys/JSON preview stay
LTR. Copy ships in six locales
(`frontend/src/locales/{en,el,de,es,fr,zh-Hans}.json`).

## Media retention and flags

- Uploaded assets are content-addressed and owner-scoped; media GETs are
  profile-binding exempt for GET/HEAD only (browser `<img>` loads), while the
  upload POST stays profile-bound and shell-token gated. Admin callers may read
  assets referenced only by a staged system draft (two-admin draft editing);
  non-admin callers keep hidden 404s. Failed upload transactions reclaim blobs
  created by that attempt, and boot sweeps unreferenced abandoned uploads older
  than 7 days (`PERSONA_MEDIA_ASSET_TTL_DAYS`).
- `ai.personas_media_upload_enabled` (default true) disables uploads with typed
  503 `media_upload_disabled`; the UI falls back to local `data_url` encoding.
- `ai.personas_media_enabled` remains the media kill switch (hides media and
  refuses writes); existing rows keep loading.
- `ai.personas_enabled` gates the picker/turn as before.

The editor is inside the lazy settings route chunk; the docked chat panel is
also lazy-loaded so the 0.99.3 library additions keep the initial graph at
651.6 kB gzip (entry 215.2 kB) against the 900 kB budget. Keep new heavy panels
lazy if that budget gets tight (`pnpm --filter frontend check:bundle`).
