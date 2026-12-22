# Glossary

Short definitions for the terms Study Assistant uses across the app and these
guides. Each entry links to the guide that explains the feature in full.

## Courses and material

- **Course** — the top-level container for a subject. A course holds a tree of
  chapters and topics, its materials, notes and study tools. See
  [Courses and outlines](courses.md).
- **Topic (tree node)** — one entry in a course tree. Topics can nest up to
  four levels; the root is the course level. See
  [Courses and outlines](courses.md).
- **Material** — an uploaded file, linked source file, web import or
  AI-composed document (PDF, slides, image, Markdown, text, Office, EPUB,
  HTML, audio/video or source code/notebook). See
  [Library: materials, folders, search](library.md).
- **Extraction** — the text, Markdown, OCR and structure derived from a
  material and stored as a versioned, append-only record. See
  [Library: materials, folders, search](library.md).
- **Library** — the view of all materials, folders, search results and
  material details in the current study profile. See
  [Library: materials, folders, search](library.md).
- **Scratchpad** — a private workspace for capturing ideas and material before
  they become a course. See
  [Exploring topics — the Scratchpad](exploring.md).
- **Study profile** — a separate data partition for one account: courses,
  materials, study data and profile-scoped preferences/connectors are scoped to
  the active profile, while personal AI settings are account-wide and shared
  across profiles. See
  [Linked folders and study profiles](sources-and-profiles.md).
- **Linked folder** — a local folder the app watches and re-scans for new or
  changed files. See
  [Linked folders and study profiles](sources-and-profiles.md).

## Study tools

- **Note** — a Markdown document with optional LaTeX math, drawings and the
  inline AI helper. See [Notes and handwriting](notes.md).
- **Flashcard** — a front/back or cloze card scheduled by spaced repetition.
  See [Flashcards](flashcards.md).
- **FSRS** — the spaced-repetition scheduler that decides when each card is
  due again. See [Flashcards](flashcards.md).
- **Quiz** — a generated, imported or hand-built set of questions with
  deterministic grading. See [Quizzes](quiz.md).
- **Exercise** — a multi-step problem with a hint ladder that reveals hints
  without giving away the answer. See [Exercises and the tutor](exercises.md).
- **Exam paper** — a timed mock paper assembled from the question bank, with
  a marked report by section and topic. See [Exam papers](exams.md).
- **Problem Desk** — single-problem math solving with verified steps and
  similar practice. See [Problem Desk](solve.md).
- **Studio** — turns a chapter's material into a printable slide deck or
  handout kept in the library. See [Studio](studio.md).
- **Tutor chat** — grounded chat answers with citations, research tools and
  reviewable edit proposals. See [Tutor chat](chat.md).
- **Skill** — a versioned prompt template plus parameters and contract used by
  an AI task. See [Skills & prompt library](skills.md).

## AI and settings

- **AI provider** — a configured model vendor (or local engine) with a key in
  your operating system keyring. See [Getting started](getting-started.md).
- **Model** — a provider's model entry that can be assigned to a capability or
  task. See [Settings reference](settings.md).
- **Task** — a named AI job such as chat, quiz generation, flashcards or
  embeddings. Tasks resolve their model from course, account and instance
  settings in that order. See [Settings reference](settings.md).
- **Personal AI / Instance AI** — personal AI settings belong to your account
  and are shared across its profiles; instance AI settings are managed by an
  admin for the whole installation. See [Settings reference](settings.md).
- **Local AI** — a provider running on your own machine (Ollama, LM Studio,
  llama.cpp) so AI features work with no cloud calls. See
  [Local AI — fully offline setup](local-ai.md).
- **Keyring** — the operating system's secure credential store, where API keys,
  tokens and connector secrets live instead of the database. See
  [Privacy and security](privacy-and-security.md).
- **Usage and cost** — the local record of model-call usage, built-in list
  prices and optional overrides, shown as estimates. See
  [Usage and cost](usage-and-cost.md).

## Extensions and sources

- **Search provider** — a configured web-search backend (Tavily, SearXNG,
  Brave, Exa, Serper or Google Programmable Search) used by chat research and
  Discover. See [Add a search provider](add-a-search-provider.md).
- **Web / connected source** — a standing source (RSS/Atom feed, YouTube
  channel or playlist, site search, WebDAV/Nextcloud, Google Drive, Dropbox,
  OneDrive, local Zotero or AnkiConnect) scanned on a schedule for suggestions.
  See [Manage web & connected sources](manage-web-sources.md).
- **MCP connector** — an external MCP server registered as a discovery provider
  or site parser. See [Add an MCP connector](add-an-mcp-connector.md).
- **Extension** — the family extension surface: a validated connector manifest
  (bundled) or an external MCP process (T3) that feeds suggestions or parser
  output. See the [Extension SDK overview](../dev/sdk/overview.md).
- **Discovery suggestion** — a proposed item from a source or connector that
  waits in the Discover dialog until you save, import or dismiss it. See
  [Discovering material](discovering.md).
- **Parser contract** — a connector tool that imports pages from one site,
  matched by URL pattern. See [Add an MCP connector](add-an-mcp-connector.md).

## Data and safety

- **Trash** — the seven-day undo area for deleted notes, quizzes, exercises,
  chats, materials and topics. See [In-app backups, trash & restore](backup.md).
- **Backup (in-app)** — a full `sa-backup/v1` archive of the app data folder:
  consistent database snapshot, originals and manifest. See
  [In-app backups, trash & restore](backup.md).
- **Server backup (self-host)** — `scripts/backup.sh` output for a self-hosted
  deployment: PostgreSQL dump, data volume, installer config, resolved env and
  manifest. See [Self-host backup, restore & migration](backup-and-migration.md).
- **Sync folder** — an optional folder (for example a synced cloud drive) that
  receives a copy of every in-app backup. See
  [In-app backups, trash & restore](backup.md).
- **Restore** — replacing the current database and originals from a validated
  backup archive, either in the app or on a self-hosted server. See
  [In-app backups, trash & restore](backup.md) and
  [Self-host backup, restore & migration](backup-and-migration.md).

See also: [FAQ](faq.md) and the [features overview](features.md).
