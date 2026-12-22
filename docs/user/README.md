# Study Assistant — user guide

Study Assistant is a local-first, AI-powered study workbench. It ingests your
course material — PDFs, slides, images, notes, links — turns it into searchable,
structured content, and helps you learn it with quizzes, flashcards,
multi-step exercises and a tutor that answers from *your* material. It runs
entirely on your machine: one local process, one SQLite database, no account.
The only traffic that leaves is the AI calls you configure yourself.

New here? Read **[Getting started](getting-started.md)** first, then follow the
tour below. For a task-oriented map of what the app can do, see the
**[features overview](features.md)**. Developers and self-hosters should read the
[developer guide](../dev/README.md) instead.

## Guides

| Guide | What you will learn |
|---|---|
| [Getting started](getting-started.md) | Launch modes, the first-run wizard, connecting an AI provider, the study loop |
| [Operations](operations.md) | Self-host install, update, rollback, backup and restore commands |
| [Features overview](features.md) | A map of the features and the guide for each task |
| [Courses and outlines](courses.md) | Course trees, AI outlines, the node workspace |
| [Exploring topics — the Scratchpad](exploring.md) | A private playground for ideas before they become a course |
| [Library: materials, folders, search](library.md) | Uploads, folders, OCR editing, search |
| [Linked folders and study profiles](sources-and-profiles.md) | Watch a folder that keeps changing; multiple study profiles |
| [Notes and handwriting](notes.md) | Markdown notes, LaTeX math, drawings, AI help |
| [Flashcards](flashcards.md) | FSRS spaced repetition fed by your material |
| [Quizzes](quiz.md) | Generate, take and import/export quizzes |
| [Exercises and the tutor](exercises.md) | Multi-step problems with a hint ladder |
| [Exam papers](exams.md) | Timed mock papers with sections, marks and a marked report |
| [Problem Desk](solve.md) | Verified single-problem solving with similar practice |
| [Studio](studio.md) | Slide decks and handouts from your chapter materials |
| [Tutor chat](chat.md) | Grounded answers, citations, reviewable edit proposals |
| [Skills & prompt library](skills.md) | How the app's AI behaviors are defined and customized |
| [Local AI — fully offline setup](local-ai.md) | Run with local models, no cloud calls |
| [Today screen and progress](progress.md) | Streaks, goals, scores and diagnostics |
| [Task activity and retries](activity.md) | Background jobs, failures and retries |
| [Settings reference](settings.md) | Every settings page explained |
| [Add a search provider](add-a-search-provider.md) | The web search behind chat research and Discover |
| [Add an MCP connector](add-an-mcp-connector.md) | External MCP servers as discovery or parser tools |
| [Manage web sources](manage-web-sources.md) | Feeds, YouTube and site searches that suggest material |
| [Language](language.md) | English, Ελληνικά, Deutsch, Español |
| [Printing & PDF export](printing.md) | Print any view, math included |
| [In-app backups, trash & restore](backup.md) | In-app backups in the data folder, the 7-day trash, restoring |
| [Self-host backup, restore & migration](backup-and-migration.md) | Server backups, off-host targets, restore order and cross-VM migration |
| [Desktop app](desktop-app.md) | The native window and how it differs from the browser |
| [Privacy and security](privacy-and-security.md) | Where your data lives and how it is protected |
| [Extension troubleshooting](extension-troubleshooting.md) | Search providers, web sources, MCP connectors |
| [Troubleshooting](troubleshooting.md) | Common problems and fixes |
| [FAQ](faq.md) | Answers to common questions about data, backups, AI and extensions |
| [Glossary](glossary.md) | Key terms used across Study Assistant |
| [Visual tour](../SCREENSHOTS.md) | The screenshot gallery — every main screen, generated from the demo instance |

## The five-minute version

1. **Install** from the [Releases](https://github.com/neuronection/study-assistant/releases)
   page (Linux and Windows installers), or run from source (`pnpm webapp`).
2. **Connect an AI provider** in **Settings → AI → Providers** — pick a preset
   tile and paste the key (stored in your OS keyring); it sets up models for
   your account across profiles. Custom/local OpenAI-compatible endpoints and
   shared embeddings are configured by an admin in **Settings → Instance AI**
   (`/settings?tab=ai-admin`).
3. **Create a course** and drop in your material; extraction, OCR and indexing
   run in the background.
4. **Learn**: review due flashcards, take a generated quiz, work an exercise,
   or ask the tutor. **Study now** on Home chains whatever is due.
5. **Keep it safe**: backups are automatic, and deleted materials and topics
   sit in the trash before they are gone.

## Where to get help

- Bugs and feature requests:
  [GitHub Issues](https://github.com/neuronection/study-assistant/issues)
- Common questions: [FAQ](faq.md) and [Glossary](glossary.md)
- Project status and known limitations:
  [STATUS.md](../STATUS.md)
- Developers and self-hosters: [developer guide](../dev/README.md)
