# Frontend

The frontend is a single-page React 19 + TypeScript (strict) app built with
Vite and Tailwind 4. It talks to the backend over REST and WebSocket only, so
the same build runs inside the pywebview desktop window, in the browser during
development, and behind nginx in the Docker stack. This page covers routing,
state, the typed API client, the shared component library and i18n. Visual and
component conventions live in [ui-conventions.md](ui-conventions.md).

## Stack

| Concern | Choice |
|---|---|
| Framework | React 19 |
| Build | Vite 8, `vite build` |
| Language | TypeScript strict (`tsc --noEmit` in the gate) |
| Styling | Tailwind 4 + `@neuronection/assistant-ui` design tokens |
| Routing | TanStack Router |
| Server state | TanStack Query |
| Client state | Zustand |
| Editor / math / diagrams | Tiptap, KaTeX, MathLive, mermaid |
| Visualization | Plotly.js (charts), JSXGraph (geometry), lazy-loaded |
| Tests | vitest (jsdom) + Playwright e2e |

Dependencies are pinned in `frontend/package.json`; the app's own version
mirrors the root release version.

## Brand assets

Public brand exposure uses the approved Neuronection matte 3D PNG renders and
raster derivatives only: no SVG logo or favicon files ship in `assets/` or
`frontend/public/` (SVG sources stay in the private dev kit). Canonical
`assets/` files are vendored byte-identically from the approved brand kit:
`icon-512.png` (`study-512.png`), `study-1280.png`, `icon-32.png`,
`icon-16.png`, `favicon.ico` and `apple-touch-icon.png`, plus deterministic
`icon-192.png` (LANCZOS resize from the approved 512). Never hand-edit derived
files: `bash scripts/sync-brand.sh` copies `icon-512.png`, `icon-192.png`,
`icon-32.png`, `icon-16.png`, `favicon.ico` and `apple-touch-icon.png` to
`frontend/public/`, and derives `assets/icon-192.png` plus
`frontend/public/icon-maskable-512.png` (approved mark scaled to 0.64 on the
approved study navy `#172f44`, opaque RGB) via `scripts/gen-brand-pwa.py`. The
script requires Python 3 with Pillow (the repo `.venv` or the system
interpreter). `bash scripts/sync-brand.sh --check` verifies copied bytes and
regenerated output without rewriting. The PWA and browser palette uses the
approved study teal `#2f8d84` for `theme-color` and manifest `theme_color`, and
`#172f44` for manifest `background_color`; `frontend/index.html` links the 32
and 16 px PNG favicons, `/favicon.ico` and `/apple-touch-icon.png`.
`frontend/src/brand-assets.test.ts` pins the canonical/derived hashes,
dimensions, modes, byte-equality, manifest/HTML links and the absence of SVG
logo files.

## Routing

All routes live in `frontend/src/app/router.tsx` (TanStack Router), wrapped by
an `AppShell` root. The main areas:

| Route | Page |
|---|---|
| `/` | Home (Today cockpit: Study now, recents, plan, stats) |
| `/review` | Cross-course review queue |
| `/study/session` | The guided Study-now flow |
| `/chat` | Tutor chat (sessions and proposals) |
| `/proposals` | Native review of client-proposed notes/cards (pending/all filters, `next_cursor` **Load more**, `?proposal=<id>` deep link, full-content scroll review, evidence-cache scrubbing) |
| `/courses`, `/courses/$courseId` | Courses grid and course workspace |
| `/courses/$courseId/n/$nodeId` | Node workspace (Materials/Notes/Practice tabs) |
| `/library`, `/library/$materialId` | Library navigator and material detail |
| `/quiz/$activityId` | Quiz runner |
| `/exercises/$exerciseId` | Exercise player |
| `/note/$noteId` | Note editor focus page |
| `/scores` | Scores and analytics |
| `/jobs` | Background activity |
| `/settings` | Settings: personal AI (providers/models/tasks), admin Instance AI, Tools, Data, Users, Developer, Instance personas; URL-addressable tabs/sections |
| `/about` | About |

Legacy deep links (`/quiz`, `/exercises`, `/notes`, `/flashcards`,
`/courses/$courseId/chapters/$chapterId`) redirect to the current routes.

## Providers and state

`frontend/src/main.tsx` composes the app providers: TanStack Query (server
cache), the router, and `MotionConfig` with `reducedMotion="user"`. Query keys
are stable and shared — for example course trees use `['tree', String(id)]` so
the sidebar, palette and recents resolve titles from one cache.

Client-only state uses small Zustand stores in `frontend/src/lib/` (chat store,
dock geometry, interface preferences, recents, capture, review nudges, focus
timer). Prefer a store over prop-drilling for cross-cutting UI state; keep
server data in Query.

## The typed API client

`frontend/src/lib/api/` is the only place the app talks to the backend. It is
split by domain (`materials.ts`, `courses.ts`, `chat.ts`, `quiz.ts`,
`exercises.ts`, `notes.ts`, `flashcards.ts`, `analytics.ts`, `jobs.ts`,
`settings.ts`, `system.ts`, `ai.ts`, `sources.ts`, `folders.ts`) over a shared
client core that handles base URL, errors and the profile header. `ai.ts`
exports `AiScope` (`user`|`system`) helpers and `aiKeys(scope, …)` query keys
so personal `/api/v1/me/ai/*` and system `/api/v1/ai/*` caches never collide;
the same call sites select the scope passed by the active Settings tab.

**AI settings scopes in the UI.** `/settings?tab=ai` is the personal account
AI tab (Providers · Models · Tasks) for every authenticated user;
`/settings?tab=ai-admin` is the admin-only **Instance AI** tab (direct URL
refused for non-admins). In desktop mode the class-D implicit local
owner/admin (ADR-0069) keeps both `ai` and `ai-admin` visible and reachable,
including direct `?tab=` URLs, while the web-only admin tabs `users` and
`personas-admin` are filtered out of the nav and URL resolution (falling back
to General) along with the Developer `storage` section; non-admins never see
`ai-admin`, `users` or `personas-admin`. Personal setup offers preset providers only (local
presets and Custom/Local tiles hidden, fixed base URL), personal Models/Tasks
omit embeddings and show **Shared embeddings are managed in Instance AI
Configuration**, inherited labels distinguish your personal settings from
Instance AI Configuration, and personal Tasks hides costs/budgets. Course
settings consume the backend's `is_owner`/`has_override` and
`model_scope`/`fallback_scope`/`global_model_scope`/`global_fallback_model_scope`
fields authoritatively — never an `is_admin` or label-matching heuristic — so a
course owner (including an admin who owns the course) fetches personal models
alongside system models, can select personal course overrides/defaults and sees
personal inherited labels; the owner check is read from the returned rows.
Foreign admins receive only system models and nulled owner-personal model
IDs/labels/scopes; hidden primary, mixed and fallback-only overrides render the
disabled neutral **Owner's personal model (hidden)** option plus the
hidden-model hint from null metadata + `has_override`. Course settings hide
embeddings and explain shared embeddings. Onboarding is available to every
account and writes only the personal scope; system AI configured for the
instance makes network/keys optional. All new copy ships in en/de/el/es/fr/
zh-Hans.

Request and response types come from the generated schema:

- `frontend/openapi.json` — exported from the FastAPI app by
  `scripts/export-openapi.py`.
- `frontend/src/lib/api-schema.d.ts` — produced from it by `openapi-typescript`.

Regenerate with `pnpm api:types` after any endpoint change and commit both
files; CI drift-guards them. Hand-write types only for client-side-only shapes.
Entity ids are opaque strings end to end — the generated schema is the wire
truth (`PlanItem.id`, `course_id`, `job_id`, … are `string`); never coerce them
with `Number(...)` or parse them. Client-local numeric ids (exercise-ordering
position ids, pending-drawing placeholder refs) are the only exceptions,
registered in `frontend/src/lib/api/hand-types.ts`; DOM pointer ids are not API
shapes.
The WebSocket client lives in `lib/` and subscribes to the same topics the
backend publishes (see [api.md](api.md) and [jobs.md](jobs.md)).

## Shared UI library

`@neuronection/assistant-ui` is the family's first-party React component
library. `frontend/src/components/ui/*` are re-export **shims** — import paths
with an exit hatch — not local copies. Check the library first; if its API does
not fit, propose the change upstream and adopt the new release rather than
re-implementing locally. Styling uses `--as-*` tokens and `data-as-*`
attributes; app identity (brand colors, fonts) lives in
`frontend/src/theme.css`. `index.css` imports the library's prebuilt
`styles.css` into a dedicated `assistant-ui` cascade layer **before** Tailwind's
utilities, then loads `theme.css` last. Keep that layer: the library stylesheet
is compiled Tailwind and, if imported unlayered, its `.flex`/`.hidden` rules win
over every app `md:*`/`lg:*` utility (the symptom was a hidden desktop sidebar
and a visible mobile bottom bar at desktop widths).

**No app file may shadow a library export**: the library's
`audit-usage.mjs` scans `frontend/src` for filenames matching a library
component and fails on a local copy that does not import from
`@neuronection/assistant-ui`. Mermaid diagrams render through the library
`MermaidDiagram` (`components/ui/chat-markdown.ts`); `normalizeMathFences`
stays app-side in `components/editor/markdownFidelity.ts`, and the editor node
view (`CaMermaid`) owns its own diagnostic via `validateMermaidSource` (the
library renderer is presentational). App **hosts** that compose library chat
surfaces carry a `Study` prefix (`features/chat/StudyChatPanel.tsx`,
`StudyChatSessionList.tsx`) precisely so the detector keeps firing only on real
copies.

`vite.config.ts` sets `test.server.deps.inline: ['@neuronection/assistant-ui']`
so vitest transforms the library graph: without it, `vi.mock('mermaid')` and
friends cannot intercept dynamic imports made inside a published library chunk
(the renderer ran for real in jsdom and every mermaid test timed out).

Command discovery is library composition too:
`components/layout/ShortcutsDialog.tsx` is one library `Modal` containing the
library `ShortcutList` and a `CommandList` feature map (`tabBehavior="focus"`;
`?` open, Escape/backdrop close and focus return stay app-wired), and
`components/layout/CommandPalette.tsx` wraps the library `CommandPalette`
while the app keeps the catalog, async `?`-prefixed content search
(`filter: 'none'`), recents/course-tree ordering and action execution. The
chat composer renders the library `DictationUnavailable` as a full-width,
dismissible notice above the input row when no speech-to-text assignment
exists, with the task-resolution predicate, per-profile dismissal and
settings action app-side. Never place it in `toolbarEnd`. Shims: `command-list`, `command-palette`,
`shortcut-list`; the `dictation` shim also exports `DictationUnavailable`.

## Feature layout

```
frontend/src/
├── app/          router + providers
├── features/     home, library, courses, chat, quiz, practice, exercises,
│                 review, scores, planner, settings, onboarding, jobs,
│                 discovery, study-session, ai, about
│   └── courses/workspace/   NodeWorkspace tab components (MaterialsTab,
│                            OverviewTab, NotesTab, CoverageTab, TutorTab,
│                            tabs.ts, navigation.ts, shared.tsx)
├── components/   block renderers, widgets, editor, canvas, materials,
│                 layout (AppShell, FileDock), ui shims
└── lib/          api client, stores, i18n, constants, formatting
```

Feature folders own their components and hooks; `components/` holds renderers
and primitives shared across features. The block renderers (text+KaTeX, math,
mermaid, table, code, drawing, chart, geo) render the one structured content
format described in [architecture.md](architecture.md).

## Lazy loading

Heavy renderers never sit in the initial route chunk. The rule is **the component wrapper may be static; the heavy library must be
dynamically imported at the point of use**:

- **Plotly** (`plotly.js-dist-min`), **JSXGraph**, **mermaid** (via the library
  `MermaidDiagram`), **markmap** and **MathLive** already load through
  `import(...)` inside their renderer components.
- **Pyodide** (the 9.6 MB Python runtime behind code questions) is imported
  only when a code answer runs (`CodeAnswer` → `import('@/lib/pyodideRunner')`).
  Note: a type-only import written as `import { type X } from '…'` is still a
  static import to the bundler and defeats the split — use `import type { X }`
  (`vite build` warns `INEFFECTIVE_DYNAMIC_IMPORT` when this regresses).
- Add `manualChunks`/`codeSplitting.groups` only when a lazy seam leaves a
  bloated vendor chunk; the current groups are `react-vendor`,
  `framer-motion` and `katex`.

**Test suite split:** `NodeWorkspace`'s colocated block is split 1:1 into
`features/courses/workspace/__tests__/*` over one shared `harness.tsx`; each
file runs in its own vitest worker (`pnpm vitest workspace/__tests__/MaterialsTab`).

## i18n

The app uses `react-i18next` with catalogs in `frontend/src/locales/` (English,
Greek, German, Spanish, French, Chinese Simplified). English is the source
catalog; every user-facing string is a key. Both the English source catalog and
the other locale catalogs are loaded as lazy chunks (`initI18n` awaits the
English chunk before the app's first render) so route-specific copy such as the
lazy `/selections` and `/proposals` pages stays out of the entry bundle. An
ESLint rule errors on hardcoded strings and
`scripts/translations/check_translations.py` (run via `pnpm i18n`) gates
completeness. Server-origin user copy (notification titles, job status/type,
task descriptions, solve step kinds, calendar status) is rendered from stable
codes through frontend keys, with the server text as the unknown-value
fallback; retrieval alert bodies, job stage/error text and API error details
stay English. Locale formatting uses the platform `Intl` APIs rather than
translated formats. Generation dialogs share one transient content-language
control (`GenerationLanguageField`): profile default, forced Auto, or a fixed
tag, forwarded as `output_language`; the choice is never persisted.
