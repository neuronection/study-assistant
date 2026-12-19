<div align="center">

<img src="assets/icon-512.png" width="120" height="120" alt="Study Assistant logo">

# Study Assistant
### Local-first, AI-powered study workbench

[![Release](https://img.shields.io/github/v/release/neuronection/study-assistant?include_prereleases)](https://github.com/neuronection/study-assistant/releases)
[![Status](https://img.shields.io/badge/status-beta-yellow.svg)](docs/STATUS.md)
[![License](https://img.shields.io/badge/license-Apache%202.0-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows%20%7C%20Browser%20%7C%20Docker-lightgrey.svg)](#quick-start)
[![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=flat&logo=fastapi)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-20232A?style=flat&logo=react&logoColor=61DAFB)](https://react.dev/)
[![SQLite | PostgreSQL](https://img.shields.io/badge/SQLite%20%7C%20PostgreSQL-003B57?style=flat&logo=sqlite&logoColor=white)](https://sqlite.org/)

<br>

<a href="docs/SCREENSHOTS.md">
  <img src="docs/images/visual-tour.gif" width="800" alt="Study Assistant visual tour">
</a>

<br>

  <p>
    <small>Part of</small><br>
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/neuronection-dark.svg">
      <img src="https://neuronection.com/logos/neuronection.svg" height="30" alt="">
    </picture>&nbsp;&nbsp;&nbsp;<picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/neuronection-wordmark-dark.svg">
      <img src="https://neuronection.com/logos/neuronection-wordmark.svg" height="30" alt="Neuronection — one ecosystem, four guides">
    </picture>
  </p>

**Website**: [neuronection.com](https://neuronection.com) · **Repository**: [neuronection/study-assistant](https://github.com/neuronection/study-assistant)

</div>

> **Your material stays on your machine.** One local process, one SQLite database, no accounts
> and no cloud — the only traffic leaving your machine is the AI calls you configure yourself.
> That is the desktop default: web/server mode uses PostgreSQL and runs the same app on an
> on-prem or cloud VM.

---

## Table of contents

- [What is Study Assistant?](#what-is-study-assistant)
- [What's different](#whats-different)
- [Features](#features)
- [Languages](#languages)
- [Math you can trust](#math-you-can-trust)
- [Quick start](#quick-start)
  - [Install from the latest release](#install-from-the-latest-release)
  - [Run as a web service (Docker)](#run-as-a-web-service-docker)
  - [Run from source (developers)](#run-from-source-developers)
  - [Connect an AI provider](#connect-an-ai-provider)
- [Architecture at a glance](#architecture-at-a-glance)
- [Documentation](#documentation)
- [Tech stack](#tech-stack)
- [Scope & limitations](#scope--limitations)
- [Status & roadmap](#status--roadmap)
- [Community & support](#community--support)
- [Contributing](#contributing)
- [Security](#security)
- [License](#license)

---

## What is Study Assistant?

A local desktop/web app for turning the study material you already have — PDFs, scans,
photos, markdown notes — into structured courses and active practice. It ingests your
files, OCRs them into searchable markdown (with proper math), drafts a course outline,
and generates quizzes, exercises, flashcards, and cheat sheets from *your* material.

Under the hood it is a math-first workbench: typed math answers are graded by a
deterministic equivalence chain (`2x` counts as `x*2`), hints are guaranteed by code
never to leak the answer, and the tutor chat can call real CAS tools (SymPy) mid-answer.
It is math-first (built around calculus) but subject-agnostic by design — the same
pipeline works for any course material.

It is **beta** software, built for technical students first.

## What's different

- **Local-first, not cloud-first.** One local FastAPI process with SQLite (FTS5 +
  sqlite-vec) and a content-addressed blob store. No accounts, no sync, no telemetry.
  Delete the data folder and the app is gone. (Desktop default — web/server mode uses
  PostgreSQL and can run on an on-prem or cloud VM.)
- **The AI assists — your record stays yours.** Chat and generators are grounded in your
  material with citations; the AI proposes actions (create a note, cover a concept,
  generate a quiz) through review cards you approve — it cannot write into your course
  on its own.
- **Bring your own LLM.** Google Gemini, Anthropic, OpenAI, any OpenAI-compatible
  endpoint. Per-task model assignment: pin one model to OCR,
  another to chat, another to quiz generation.
- **Runs fully local.** Point it at llama.cpp, LM Studio or Ollama and every
  capability — chat, vision OCR, embeddings, dictation — runs on your machine,
  keyless and free. The first-run wizard detects running engines for you.
  See [docs/user/local-ai.md](docs/user/local-ai.md).
- **Math answers aren't string-matched.** A deterministic equivalence chain grades typed
  math semantically, and a code-enforced leak guard proves hints never reveal the answer.
- **Interface languages.** Switch in Settings → General or from the sidebar
  language menu — it applies instantly, and dates, times and numbers follow the
  chosen locale. See [Languages](#languages) and [docs/user/language.md](docs/user/language.md).

## Features

### Bring your material in

- **Upload anything** — PDFs (text layer or scanned), images, markdown. Scanned pages go
  through an OCR pipeline into searchable markdown with LaTeX math and diagrams.
- **Side-by-side QA editor** — fix OCR mistakes in a rich Tiptap editor (tables, links,
  math round-trip byte-identically); every fix re-syncs search and embeddings.
- **A Nemo-style library** — per-course folder trees, linked folders, cut/copy/paste,
  marquee selection, drag-to-folder, inline text/markdown creation.
- **Versioned extractions** — originals are kept forever in a content-addressed blob
  store; every extraction keeps its history, deduplicated by content hash.
- **Import from the web** — paste a URL and the page becomes a standard markdown
  material (provenance recorded), searchable and usable as AI context like any other.
- **Hybrid search** — keyword (FTS5) + semantic (sqlite-vec) fused with RRF, plus a
  typo-tolerant fuzzy tier. Interactive mindmaps and hand-drawings are first-class
  citizens: drawing OCR joins the search index.
- **Tags & favorites** — tag and ⭐-star materials; filter the library by star or
  tag; both survive course export/import.

### Structure a course

- **AI outline** — draft a chapter/section structure from your material's index cards,
  review and edit, commit. Manual assignment with confidence shown per suggestion.
- **Unified node tree** — one course tree (≤4 levels) instead of rigid chapters; every
  material, note, quiz, exercise, and chat session is placed on a node.
- **Node workspace** — overview, materials, notes, concepts, practice, and tutor tabs
  for the course root and every node, with a clickable structure sidebar and study
  telemetry (progress rings, due-card badges).
- **Concepts & knowledge graph** — per-course concept graphs with coverage per node and
  a weakness matrix linking concepts to skills.

### Practice until it sticks

- **Quizzes** — generated from your material with question-type control and shuffling;
  instant deterministic grading; export/import (`.qpkg`) and print; focus topics and
  skills for targeted sessions.
- **Exercises** — multi-step problems with a 1–5 hint ladder that never reveals the
  answer (enforced by code), similar-exercise variants, and error-pattern drills grown
  from your own mistake notebook.
- **Flashcards** — FSRS-scheduled review with due counts surfaced in the course tree;
  Anki (`.apkg`) export.
- **Free-form, too** — explain / spot-the-error / correct-the-solution exercises graded
  by an AI rubric with rationale feedback.

### Notes & handwriting

- **Markdown notes** with KaTeX math, mermaid diagrams, tables, and an infinite
  handwriting canvas (zoom-to-cursor, crop-on-save, re-runnable OCR).
- **Inline AI helper** — a ✨ button in every editor: transform presets, free-form
  prompts, streamed preview, and human-gated insertion.
- **Dictation** — record a clip in the editor or chat composer; your provider's
  speech-to-text transcribes it at the cursor.
- **Quick capture** — `Ctrl/Cmd+Shift+K` from anywhere: jot a markdown thought
  into your scratchpad with one keystroke, undo or open it from the toast; the
  `Ctrl/Cmd+K` command palette jumps anywhere, runs creates and full-text search.

### A tutor grounded in your material

- **Chat with citations** — answers are grounded in your courses with numbered sources
  and token streaming; ask about a node and the context is scoped to it.
- **Real tools mid-answer** — the tutor can call a sandboxed calculator and SymPy
  (solve, diff, integrate, …) and shows every tool call as an expandable card.
- **Mentions & attachments** — reference materials, notes, quizzes, and nodes by handle;
  branch a conversation into a tree and regenerate any turn.
- **Human-in-the-loop proposals** — the tutor works through cards you approve:
  **edit or append to your notes and materials (reviewed as a diff before anything
  applies)**, create notes/flashcards/materials/concepts, generate quizzes and
  exercises **from materials you name**, organize (move, tag, exam dates) and
  draft study plans; execution is revalidated at approve time.
- **It knows your library and your record** — `FIND` searches your own materials
  and notes mid-answer, and insight tools let the tutor see your mistakes,
  error patterns, plan and due cards ("what do I keep getting wrong?").

### Understand your progress

- **Today screen** — streak, daily goal ring, due reviews, 90-day heatmap, and
  next-best-action cards with evidence and one-tap actions.
- **Diagnostics** — weakness matrix (concepts × skills), speed–accuracy quadrants, item
  analysis that flags bad questions, and an error-pattern profile.
- **Scores history & mistake notebook** — every attempt with score coloring; mistakes
  tagged by error type and feeding the drill generator.

### Private by default

- **Loopback only** — the server binds `127.0.0.1`; nothing is externally exposed.
- **Keys in the OS keyring** — API keys never touch the database, files, or logs; masked
  in every response.
- **Automatic backups** — a validated full archive (snapshot DB + blobs + manifest) on a
  schedule with daily/weekly retention, boot-time integrity checks and auto-recovery;
  manual export/restore included.
- **Read-only MCP server** — expose your courses to external AI agents over stdio MCP;
  no write tools.

<!-- NEURONECTION:LANGUAGES:START -->
## Languages

The interface ships in 6 languages; choose one in Settings → General or from the sidebar language menu.

| Language | Native name | Locale |
| --- | --- | --- |
| English | English | `en` |
| Greek | Ελληνικά | `el` |
| Spanish | español | `es` |
| German | Deutsch | `de` |
| French | français | `fr` |
| Chinese (Simplified) | 简体中文 | `zh-Hans` |
<!-- NEURONECTION:LANGUAGES:END -->

## Math you can trust

Study Assistant is built math-first, so trust is engineered rather than promised:

- **Deterministic grading** — typed answers go through an equivalence chain (Sympy-backed
  semantic equivalence, normalization, multiple accepted forms). `2x` vs `x*2` is
  correct; distractor→misconception tags explain *how* you were wrong.
- **Hint leak guard** — a code-level guard proves every hint is not answer-equivalent
  before it is shown; the ladder never skips levels, and every hint is audited.
- **CAS in the loop** — the tutor's SymPy tool results are computed, not hallucinated,
  and are shown to you as tool cards.
- **Honest AI text** — AI-generated material is labeled (`ai-draft`, `AiBadge` in the
  library), and AI grading of free-form answers always carries a rationale.

## Quick start

### Install from the latest release

Download the installer for your platform — the links always fetch the
latest build:

| Platform | File | Link |
|---|---|---|
| Windows | `StudyAssistant-windows-x64.exe` | [download](https://github.com/neuronection/study-assistant/releases/latest/download/StudyAssistant-windows-x64.exe) |
| Linux (AppImage) | `StudyAssistant-x86_64.AppImage` | [download](https://github.com/neuronection/study-assistant/releases/latest/download/StudyAssistant-x86_64.AppImage) |
| Linux (deb) | `studyassistant_amd64.deb` | [download](https://github.com/neuronection/study-assistant/releases/latest/download/studyassistant_amd64.deb) |

All installers and older versions: [Releases](https://github.com/neuronection/study-assistant/releases/latest).

### Run as a web service (Docker)

Self-host the web app on a server. Two supported paths:

**Server operators (recommended):** the **source-free release bundle** — one
line, images pinned by digest, no source and no build toolchain on the host:

```bash
curl -fsSL https://neuronection.com/install/study.sh | bash
```

The cautious form — download it, read it, then run it:

```bash
curl -fsSL https://neuronection.com/install/study.sh -o study-bootstrap.sh
less study-bootstrap.sh
bash study-bootstrap.sh --dir ~/study-assistant
```

The bootstrap resolves the latest release, verifies the bundle SHA-256,
extracts and hands off to the audited in-bundle installer
(`scripts/install.sh`), which generates the secrets, pins the image,
pre-flights ports, starts the stack and waits for `/api/v1/health`. Updates
are one command (`scripts/update.sh` in the new bundle — the previous image
pin is kept for rollback). Details: [docker/README.md](docker/README.md) →
"Self-hosting from a release bundle" and
[docs/dev/deployment.md](docs/dev/deployment.md).

**Developers / source checkouts:** the family-standard standalone stack
(db + app + nginx + backup; PostgreSQL 16 — desktop installs
keep SQLite):

```bash
docker compose -f docker/docker-compose.standalone.yml up -d --build
# → http://localhost
```

TLS-terminating config, backups, and ops scripts (`scripts/run-docker.sh`,
`scripts/update-docker.sh`) are covered in [docker/README.md](docker/README.md).
Pre-built images are published on GHCR with every release
(`STUDY_IMAGE=ghcr.io/<owner>/<repo>:<tag>`). Tier note: web/Docker runs
PostgreSQL 16, desktop runs SQLite — both share one dialect-aware
schema verified in CI.

### Run from source (developers)

Prerequisites: **Python 3.12+** with [uv](https://docs.astral.sh/uv/), **Node 26+** with
pnpm (`corepack enable pnpm`). On Linux the desktop shell additionally needs GTK build
headers:

```bash
sudo apt install libgirepository-2.0-dev libcairo2-dev
```

```bash
git clone https://github.com/neuronection/study-assistant.git
cd study-assistant
uv sync                                   # backend venv (repo root)
corepack enable pnpm && pnpm install      # frontend
pnpm webapp                               # build + serve + open http://127.0.0.1:8200
```

`pnpm webapp` (recommended) serves the built app in your browser; `pnpm dev` runs
uvicorn + Vite with hot reload on `localhost:3200`; `pnpm app` opens the pywebview
desktop window. Browser/dev modes have no pywebview bridge: fresh profiles start in
authenticated login/register mode (first user becomes admin), and an existing open
desktop profile is refused with instructions (open `pnpm app` to enable login or reset
to a fresh loginable profile). All modes accept `--reset` to wipe local data. Override
the port with `SA_PORT`.

### Connect an AI provider

AI features need at least one provider: open **Settings → Providers → Add provider**
(Google Gemini, OpenAI, Anthropic, Ollama, or any OpenAI-compatible endpoint), paste your
API key — it goes into your OS keyring — then assign default models per capability
(text / vision / embeddings) in **Tasks**. OCR needs a vision-capable model; without
embeddings, search falls back to keyword-only. Details in the
[getting started guide](docs/user/getting-started.md).

## Architecture at a glance

```mermaid
flowchart LR
    subgraph Client["Your browser or the pywebview window"]
        FE[React SPA<br/>TanStack Router/Query · Tailwind]
    end
    subgraph Server["One local process (127.0.0.1)"]
        API[FastAPI<br/>REST /api/v1 · WebSocket /ws]
        J[Job runner pool<br/>ingest · OCR · postprocess · quizgen · chat]
        GW[AI gateway<br/>LangChain chat models + contracts]
        DB[(SQLite · FTS5 · sqlite-vec<br/>content-addressed blobs)]
    end
    LLM[Your AI providers<br/>Gemini / OpenAI-compatible / Anthropic / Ollama]

    FE --> API
    API <--> DB
    API <--> J
    J <--> GW
    GW --> LLM
```

The frontend talks only REST + WebSocket, which keeps the window shell replaceable
(pywebview today, browser mode daily, Tauri a future option) without touching app code.
Background work (OCR, embeddings, generation, chat turns) runs in a durable job pool
with progress streamed over WebSocket. Only AI calls leave the machine.
Deep dive: [docs/dev/architecture.md](docs/dev/architecture.md).

## Documentation

The full manual lives in [`docs/`](docs/README.md), split into a
**[user guide](docs/user/README.md)** and a
**[developer guide](docs/dev/README.md)**.

**User guide** — how to use the app
- [Getting started](docs/user/getting-started.md) — launch modes, provider setup, the study loop
- [Courses & structure](docs/user/courses.md) · [Library](docs/user/library.md) · [Sources & study profiles](docs/user/sources-and-profiles.md)
- [Notes](docs/user/notes.md) · [Flashcards](docs/user/flashcards.md) · [Quizzes](docs/user/quiz.md) · [Exercises](docs/user/exercises.md)
- [Tutor chat](docs/user/chat.md) · [Progress & analytics](docs/user/progress.md) · [Activity & jobs](docs/user/activity.md)
- [Backup & restore](docs/user/backup.md) · [Settings](docs/user/settings.md) · [Troubleshooting](docs/user/troubleshooting.md)
- [Feature catalog](docs/user/features.md) — everything, as built

**Developer guide** — how to build, extend and self-host it
- [Architecture](docs/dev/architecture.md) — layout, runtime behavior, security posture
- [Development](docs/dev/development.md) · [Testing](docs/dev/testing.md)
- [Data model](docs/dev/data-model.md) · [REST API](docs/dev/api.md) · [AI layer](docs/dev/ai.md)
- [Math verification](docs/dev/math-verification.md) · [Import/export](docs/dev/import-export.md)
- [Deployment](docs/dev/deployment.md) · [Packaging](docs/dev/desktop-packaging.md)

**Project**
- [Current status](docs/STATUS.md) — single source of truth for what exists
- [Changelog](CHANGELOG.md) — every user-visible change

## Tech stack

| Layer | Technology |
|---|---|
| Backend | FastAPI (Python 3.12+), SQLAlchemy 2, Pydantic v2, Alembic, structlog |
| Frontend | React 19 + Vite + TypeScript (strict) + Tailwind 4, TanStack Router/Query, Zustand |
| Editor | Tiptap, KaTeX, MathLive, mermaid |
| Visualization | Plotly.js charts, JSXGraph geometry (lazy-loaded) |
| AI | LangChain chat models behind one gateway — Google, OpenAI-compatible, Anthropic |
| Storage | SQLite (WAL, FTS5, sqlite-vec) desktop · PostgreSQL 16 + pgvector web, content-addressed blob store |
| Desktop shell | pywebview (WebKitGTK / WebView2 / WKWebView) |
| Packaging | PyInstaller, deb + AppImage, tag-driven release workflow |
| Tooling | uv + pnpm workspaces, ruff + mypy + pytest, eslint + vitest |

## Scope & limitations

Honest boundaries — not every limitation is a bug:

- **Prebuilt installers (deb, AppImage, Windows exe).** Tag-driven CI builds and
  attaches them to GitHub Releases (since v0.12.1); the Windows exe is built by
  the same tag gate. Building from source remains the documented path for
  development.
- **Browser-first.** The pywebview desktop shell has a rendering issue on some setups;
  `pnpm webapp` is the recommended mode for now.
- **Single user, single machine.** Loopback-only server, one local profile — no
  accounts, no sync, no mobile app.
- **AI features need a provider.** OCR and note transcription need vision/speech-capable
  models; semantic search needs an embeddings model, else it is keyword-only.
- **AI text needs review.** Graded math and hints are deterministic; AI-written material
  and AI-graded free-form answers are labeled as such and should be reviewed.
- **Localization falls back to English.** Missing strings fall back to English and
  technical protocol tokens (CALC, SYMPY, OCR, LaTeX) stay recognizable. See
  [Languages](#languages).

## Status & roadmap

`docs/STATUS.md` is the single source of truth for phase and module status. Headline
next steps: AI-compose quality & scale, golden OCR eval
fixtures, and the post-1.0 backlog (local OCR adapter, Tauri shell, audio/video
ingestion, plugins, graph-sketch grading).

## Community & support

Questions: [Discord](https://discord.com/invite/SZCXNTwv) ·
Bugs & feature requests: [Issues](https://github.com/neuronection/study-assistant/issues) ·
Support development: [Buy Me a Coffee](https://buymeacoffee.com/neuronection)

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), set up a dev environment via
[Quick start](#quick-start), then run the verification suite before every commit:

```bash
pnpm verify:backend                       # ruff + mypy + pytest
pnpm verify:frontend                      # eslint + tsc + vitest + build
```

Docs are part of the change: `docs/STATUS.md` is updated in the same commit as any
behavior change (see `AGENTS.md` for the workflow).

## Security

Found a vulnerability? Do not open a public issue — see
[SECURITY.md](SECURITY.md) for the private disclosure process.

<!-- NEURONECTION:ECOSYSTEM:START -->
---

<div align="center">

### Part of the Neuronection family

**Study Assistant** is one of four connected, open-source (Apache-2.0) AI assistants
for life's big decisions — structured data instead of text dumps, AI that explains
its reasoning, and you in control of your information.

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/health-light.svg?v=2">
        <img src="https://neuronection.com/logos/health.svg?v=2" height="34" alt="Health Assistant">
      </picture>
      <br>
      <a href="https://neuronection.com/en/health/"><strong>Health Assistant</strong></a>
      <br><sub>Self-hosted, privacy-first health records — lab results, biomarkers, documents and AI-powered insights into your own data.</sub>
      <br><sub><a href="https://github.com/health-assistant-io/health-assistant">GitHub</a> · <a href="https://health-assistant.io">health-assistant.io</a></sub>
    </td>
    <td width="50%" align="center" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/career-light.svg?v=2">
        <img src="https://neuronection.com/logos/career.svg?v=2" height="34" alt="Career Assistant">
      </picture>
      <br>
      <a href="https://neuronection.com/en/career/"><strong>Career Assistant</strong></a>
      <br><sub>A mapped universe of jobs — family tree + relation graph, AI match scoring and university pathways, built for students deciding their future.</sub>
      <br><sub><a href="https://github.com/neuronection/career-assistant">GitHub</a> · <a href="https://github.com/neuronection/career-assistant/tree/main/docs">Docs</a></sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="https://neuronection.com/logos/study.png?v=4" height="34" alt="Study Assistant">
      <br>
      <a href="https://neuronection.com/en/study/"><strong>Study Assistant</strong> <sub>· this repo</sub></a>
      <br><sub>A local-first study workbench, in browser or on desktop — AI-powered course library, handwriting, chat and practice; math-first, subject-agnostic.</sub>
      <br><sub><a href="https://github.com/neuronection/study-assistant">GitHub</a> · <a href="https://github.com/neuronection/study-assistant/tree/main/docs">Docs</a></sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="https://neuronection.com/logos/desktop.svg?v=2" height="34" alt="Desktop Assistant">
      <br>
      <a href="https://neuronection.com/en/desktop/"><strong>Desktop Assistant</strong></a>
      <br><sub>A system-tray AI launcher for Windows, Linux and macOS — global hotkey, streaming chat, voice input, attachments; local-only history.</sub>
      <br><sub><a href="https://github.com/neuronection/desktop-assistant">GitHub</a> · <a href="https://github.com/neuronection/desktop-assistant/tree/main/docs">Docs</a></sub>
    </td>
  </tr>
</table>

Created and maintained by [Ilias Chatzopoulos](https://github.com/constLiakos)
· [LinkedIn](https://www.linkedin.com/in/ilias-chatzopoulos-aabb22163/)
· [info@neuronection.com](mailto:info@neuronection.com)

[neuronection.com](https://neuronection.com) — one ecosystem, four guides
· [♥ Support development](https://buymeacoffee.com/neuronection) · star what you use

</div>
<!-- NEURONECTION:ECOSYSTEM:END -->

## License

Apache License 2.0 — see [LICENSE](LICENSE) for details.
