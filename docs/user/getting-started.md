# Getting started

Study Assistant runs fully on your machine. Materials, extractions and study data live
in `~/.local/share/StudyAssistant/`; only AI calls (OCR, chat, quiz generation) go to
the providers you configure.

## Launch

Webapp mode (recommended) — the app opens in your default browser:

```bash
pnpm webapp
```

The backend serves the built app at `http://127.0.0.1:8200` (override the port with
`SA_PORT`). Press Ctrl+C in the terminal to stop it. On a fresh profile browser mode
starts in authenticated desktop login/register mode — register the first admin
account on the sign-in screen, then sign in. Because browser mode has no pywebview
bridge, an existing **open** desktop profile is refused with instructions: open the
desktop app (`pnpm app`) and enable **Settings → Users → Require login**, or reset to a
fresh loginable profile (`pnpm webapp --reset`, or `python -m studyassistant reset --yes`
with `--all` to remove backups first). The refusal runs read-only before migrations,
startup seeds, boot maintenance or any database/file write, so existing data is
untouched. Alternatively `pnpm dev` runs the frontend with hot reload at
`http://localhost:3200` (same fresh-profile login/register default and open-profile
refusal), and `pnpm app` opens the desktop window (pywebview, zero-setup bridge
exchange) — currently not recommended, see the known-issues note in
`docs/STATUS.md`.

## First-run wizard

On a fresh install (no personal provider, no configured instance AI and no
course yet) a setup wizard opens automatically. It walks you through the same
steps described below, in order:

1. **Working directory (desktop only)** — where your database, files and backups
   live. The default is fine for most people; change it only if you want your data
   elsewhere (e.g. a synced folder). The path is read-only until you choose
   **Change folder…**, which opens the system folder picker (browser development
   falls back to typing the path). A change applies the next time you start the
   app. Web/server instances do not show this step.
2. **AI provider** — choose a provider preset tile, paste the API key (straight
   into your OS keyring) and let setup register the curated catalog for your
   account. The wizard's personal setup is preset-only; custom and local
   endpoints and shared embeddings belong to **Instance AI Configuration**
   (`/settings?tab=ai-admin`, admin only). When instance AI is already
   configured, the wizard explains that every step is optional.
3. **Models** — enable the personal models the provider discovered; *Enable all*
   takes one click.
4. **Default models** — one personal default per capability (text / vision /
   audio — speech-to-text and text-to-speech). Curated presets bind their
   defaults during setup; any still-empty capability is auto-filled from the
   enabled models. The picker is the same one used in Settings → AI → Tasks, so
   you can adjust or clear a slot here.
5. **First course** — create your own, or load the ready-made *Calculus I (sample)*
   course.
6. **First materials** — drop PDFs/slides/Markdown onto the course; extraction and
   indexing continue in the background.

Every step can be skipped, and the wizard is never forced on you again — but you
can re-run it any time via **Run setup wizard** on the Home onboarding card or in
the empty state of Settings → AI → Providers. Admins can also manage
instance-wide providers, models and task defaults (including local engines) in
**Settings → Instance AI**.

## The sample course

*Calculus I (sample)* is a one-click demo of the full loop, loaded with real
content: three short Markdown chapters (derivatives, limits, integration — all
rendered with KaTeX), a **3-question sample quiz** (single choice, numeric with
deterministic grading, true/false), **6 flashcards in the FSRS queue — 2 already
due** so the Home review tile and the Practice tab light up honestly, a
**Derivatives concept** linked to the questions and the course root for the
diagnostics, and an **exam date two weeks out** so the countdown on Home has
something to count. Everything is editable or deletable like any other course.

## Connect an AI provider (required for AI features)

**Quick way — one-click setup tiles.** Open **Settings → AI → Providers** and
press **Add provider**: a dialog opens with the provider preset grid (OpenAI,
Google Gemini, OpenRouter, Anthropic, Groq, Mistral, DeepSeek for personal
accounts; custom endpoints and **Local engines** are in **Settings → Instance
AI** for admins). Picking a tile shows that provider's own key steps (each with
a copy button) and, where one exists, the free-tier note and a "get an API key"
link. Paste the key and press **Set up automatically** — the key is validated
against the provider's real catalog first (a rejected key stores nothing), a
curated set of current models is saved, and default chat/vision models plus a
speech-to-text model (where the provider offers one, e.g. OpenAI's whisper) are
assigned automatically — without overwriting any model you already assigned to
a task. If none of the curated ids match the provider's current catalog, the
full catalog is saved instead and the result tells you so (then pick defaults
manually under **Tasks**). If the key is mis-typed or belongs to a different
vendor (e.g. an OpenRouter key pasted for OpenAI), the error says so with a
hint. Personal setup is preset-only and keeps the provider's fixed endpoint;
use **Instance AI** for any OpenAI-compatible custom endpoint, local engine or
shared embeddings setup.

**Manual / advanced way (Instance AI, admin).** Use **Settings → Instance AI →
Providers → Add provider → Custom** for anything else (e.g. LM Studio,
llama.cpp, or a self-hosted OpenAI-compatible endpoint): 1. Open **Settings →
Instance AI → Providers → Add provider** (settings tabs are URL-addressable —
e.g. `/settings?tab=ai-admin&section=providers` — so you can bookmark or share
deep links). Personal deep links use `/settings?tab=ai&section=models`.
2. Pick a provider from the dropdown (OpenAI, Google Gemini, OpenRouter,
Anthropic, Groq, Mistral, DeepSeek, local engines, or Custom for any
OpenAI-compatible endpoint — Custom needs a base URL). The choice sets the
connection type; the name prefills but stays editable.
3. Paste your API key — it is stored in your **operating system's keyring**, never in
   the database or any file.
4. Press **Test** to check connectivity (the row shows Connected/Failed and the
   model count), then go to **Models**:
   - The list shows **selected models** per provider. **Add model** opens the
     provider's *live* catalog inline: a searchable list (substring match, e.g.
     "vision" lists vision models), **capability filters** (text / image-vision /
     tools / embeddings / audio, plus *Unclassified*), **Add all N** for everything
     currently filtered, and **Add manually** for ids the catalog can't list. Every
     catalog row shows the *guessed* capabilities — click its chevron to open the
     draft panel and correct them (plus display name and reasoning effort) before
     adding.
   - Each model's **edit** (pencil) opens the same draft panel inline — rename it,
     correct its capabilities (OCR tasks only see vision-capable models), or set
     reasoning effort. The trash button removes it for good (with confirmation).
   - Existing providers can be renamed/re-keyed via their **edit** button.
   - Providers connected from a preset tile also show **Set up automatically**:
     re-run their setup anytime with the stored key — pick which curated models
     to save and which empty defaults (chat / vision / transcription) to fill.
     Whatever you already assigned is never touched.
5. Go to **Tasks** (personal or Instance AI). Set one **default model** per
   capability (text / vision / speech-to-text / text-to-speech; embeddings are
   system-only and managed in Instance AI) in the *Default models* section at the
   top — every task without a custom model uses its capability's default. To pin
   a specific model to a single task, pick it in that task's dropdown (it becomes
   an override; choose *— inherit default —* to go back). Notes:
   - **OCR** and **notes OCR** require a *vision-capable* model — the dropdown only
     offers those.
   - **Transcribe** (dictation) requires a speech-to-text model.
   - All other tasks (chat, quizgen, outline, description, tutor…) accept any model.
   - **Embeddings** enables semantic search and is managed only in Instance AI;
     without it, search falls back to keyword-only (still fully functional).

Nothing is hardcoded to a specific vendor — Gemini is just one example provider.

## The study loop

1. **Library** — upload PDFs (text or scanned), photos, notes. Scanned pages and
   images are OCR'd into searchable markdown with proper math and diagrams. Organize
   into folders; fix OCR mistakes in the side-by-side editor — the search index
   updates immediately.
2. **Courses** — create a course, upload/assign materials to it, then press **AI
   outline** to draft a chapter/section structure from your material. Review the
   draft, delete what you don't want, commit. Allocate materials to sections manually
   or accept the AI's suggestions (shown with confidence).
3. **Quiz** — generate quizzes from your material (choose count). Answers are graded
   instantly and deterministically — typed math like `2x` vs `x*2` counts as correct.
4. **Exercises** — multi-step problems with a hint ladder that never reveals the
   answer (guaranteed by code, not promises).
5. **Tutor chat** — the sidebar chat answers questions grounded in *your* material,
   with citations back to the source documents.

## Where data lives

Everything is stored locally under `~/.local/share/StudyAssistant/` (or your
platform's equivalent): `app.db` (SQLite), `blobs/` (original files, content-addressed),
`cache/`, `backups/` (automatic backups land here — see
[In-app backups, trash & restore](backup.md)).
Delete the folder to reset the app — or use the built-in flag:

### Changing the working directory

The working directory is visible and changeable in **Settings → Data → Working
directory** (desktop only) and in the desktop setup wizard. The current path is
shown read-only; choose **Change folder…** to open the system folder picker
(or type the path in browser development). Rules:

- The new folder must be **empty** or an **existing Study Assistant data folder**
  (contains `app.db`). To move existing data: download a backup first, switch,
  restart, then restore the backup into the new location.
- The change is stored in a small pointer file in your platform config dir
  (`~/.config/StudyAssistant/working-dir.txt` on Linux) and **applies on the next
  app start** — Settings shows a banner while a change is pending, with Undo.
- The `SA_DATA_DIR` environment variable (or `backend/.env`) always wins over the
  UI setting — it stays the power-user escape hatch.

### Update notices

The app checks the project's GitHub Releases page (latest release tag only) at
most every six hours and shows a dismissible banner when a newer version exists.
The banner links to the release page; it never downloads or installs anything —
installing remains a manual step from the release assets. Offline checks fail
silently (no banner), and dismissing a version keeps it hidden until a newer one
appears.

```bash
pnpm dev --reset                # prompt before wiping db + blobs + cache + thumbnails + inbox
pnpm dev --reset --yes          # skip the confirmation
pnpm dev --reset --all --yes    # also delete backups/
```

`--reset` works the same on `pnpm webapp` and `pnpm app`. It resolves the exact
location from the `SA_DATA_DIR` environment variable, else `XDG_DATA_HOME`, else
`~/.local/share/StudyAssistant`.
**API keys are not here** — they live in your
operating system's keyring, referenced by the provider rows in `app.db`.

> **Gotcha (VS Code snap / sandboxed terminals).** Some launchers rewrite
> `XDG_DATA_HOME` to a version-specific path — the VS Code snap, for example, uses
> `~/snap/code/<rev>/.local/share`. A snap update then points the app at a *new*
> folder, so your database (and with it every provider and its keyring link) appears
> to vanish; the API key itself is still safe in the keyring, but the provider no
> longer references it. If you run the app from such a terminal, pin a stable data
> dir by creating `backend/.env` with:
>
> ```ini
> SA_DATA_DIR=/home/<you>/.local/share/StudyAssistant
> ```
>
> The backend loads `backend/.env` automatically in both `pnpm dev` and `pnpm app`.
