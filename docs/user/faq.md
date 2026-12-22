# FAQ

Answers to common questions about Study Assistant. For task-by-task help, start
at the [features overview](features.md); for a term you do not recognise, see
the [glossary](glossary.md).

## Data, backups and privacy

### Where is my data stored?

In the app data folder — `~/.local/share/StudyAssistant/` on Linux (the
platform equivalent on Windows/macOS), or the working directory you chose in
Settings → Data. It contains `study.sqlite3` (SQLite), `blobs/` (original files),
`cache/`, `thumbnails/` and `backups/`. See
[Privacy and security](privacy-and-security.md) and
[In-app backups, trash & restore](backup.md).

### Do I need an account or an internet connection?

The desktop and local web app are local-first: one local process, one SQLite
database, no telemetry and no Neuronection server. The app only reaches the AI
providers you configure and any web search, source or connector you enable.
See [Privacy and security](privacy-and-security.md) and
[Local AI — fully offline setup](local-ai.md).

### Where are API keys stored?

In your operating system's keyring, never in the database, config files or
backups. The app shows only a masked form (`••••1234`), and backups never
restore secrets. See [Privacy and security](privacy-and-security.md).

### How do I back up and restore?

Automatic backups run on a schedule and write full `sa-backup/v1` archives to
`backups/`; **Settings → Data** lets you turn them on or off, choose a sync
folder, run **Back up now**, download a backup, or restore one. See
[In-app backups, trash & restore](backup.md).

### How do I move to another machine?

Use **Download backup** (or a stored backup) and restore it on the new machine
through **Settings → Data**. For a self-hosted server, follow the
[off-host targets and restore runbook](backup-and-migration.md), which also
covers the cross-VM migration guide.

### I deleted something by mistake. Can I get it back?

Notes, quizzes, exercises, chats, materials and topics go to the **Trash** for
7 days, with an Undo strip where offered and a Restore action in Settings →
Data → Trash. Deleting a course creates a full backup first and then purges the
course, so you can restore that backup. See
[In-app backups, trash & restore](backup.md).

### Is my data sent to the AI provider?

Only the content needed for the AI call you configured (for example a chat
prompt, OCR text or a generation context) goes to that provider. Nothing is
sent to a Neuronection server, and there is no analytics or crash reporting.
See [Privacy and security](privacy-and-security.md).

## AI setup and study tools

### AI features say no provider is configured. What do I do?

Open **Settings → AI → Providers** (or **Settings → Instance AI** if you are an
admin) and connect a provider preset, or use a local engine. See
[Getting started](getting-started.md) and
[Local AI — fully offline setup](local-ai.md).

### Can I run everything offline?

Yes — configure a local OpenAI-compatible engine (Ollama, LM Studio, llama.cpp)
and assign local models to every task. Web search, cloud calendars and
connected cloud sources remain optional. See
[Local AI — fully offline setup](local-ai.md).

### Why does a quiz or tutor answer cite my material?

Answers and quizzes are grounded in the materials, notes and concepts in scope
for the course or topic. Citations link back to the source so you can check
them; the tutor does not invent citations. See [Tutor chat](chat.md) and
[Quizzes](quiz.md).

### How do I customise the AI's behaviour?

Edit or create a **skill** in the prompt library — a versioned prompt template
with parameters and a contract. See [Skills & prompt library](skills.md).

### Where can I see usage and cost?

**Settings → Data → Data & Cost** shows local model-call usage, built-in list
prices and any custom overrides; all figures are estimates. See
[Usage and cost](usage-and-cost.md).

## Extensions and sources

### How do I add an external tool or source?

Use **Settings → Tools**: add a search provider for web search, add a web or
connected source for scheduled suggestions, or register an MCP connector for
code-based discovery and parsing. See
[Add a search provider](add-a-search-provider.md),
[Manage web & connected sources](manage-web-sources.md) and
[Add an MCP connector](add-an-mcp-connector.md).

### What is the difference between a search provider, a source and an MCP connector?

A **search provider** powers chat research and the Discover web channel; a
**web/connected source** scans feeds, channels or remote folders for
suggestions on a schedule; an **MCP connector** runs external code for custom
discovery or site parsing. See the
[Extension SDK overview](../dev/sdk/overview.md) for the extension model.

### Why did my extension or source stop working?

Each Tools tab row shows its state and last error. See
[Extension troubleshooting](extension-troubleshooting.md) for the common
causes and fixes, and [Troubleshooting](troubleshooting.md) for AI-provider
problems.

## Self-hosting and updates

### How do I install, update or roll back a self-hosted server?

Use the release-bundle installer or the standalone Docker stack and the
documented upgrade/rollback commands. See
[Install, update and restore](operations.md) and
[Self-host backup, restore & migration](backup-and-migration.md).

### How do I schedule off-host backups?

Run `scripts/backup.sh` from a host systemd timer with an off-host target and
age encryption; see [Off-host backup timer](../dev/backup-timer.md).

## Getting help

- Common fixes: [Troubleshooting](troubleshooting.md)
- Extension issues: [Extension troubleshooting](extension-troubleshooting.md)
- Bugs and feature requests:
  [GitHub Issues](https://github.com/neuronection/study-assistant/issues)
- Security reports: [SECURITY.md](https://github.com/neuronection/study-assistant/blob/main/SECURITY.md)
- Contributing: [Contributing](../dev/contributing.md)
