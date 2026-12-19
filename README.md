<!-- NEURONECTION:HEADER:START -->
<div align="center">

<img src="assets/icon-512.png" alt="Study Assistant logo" width="96">

# Study Assistant

Organize course materials and turn them into study notes and practice activities.

[![Release](https://img.shields.io/github/v/release/neuronection/study-assistant)](https://github.com/neuronection/study-assistant/releases) [![License](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE) [![Status: beta](https://img.shields.io/badge/status-beta-yellow.svg)](#scope--limitations) [![Platforms: Windows, Linux, Docker](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Docker-lightgrey.svg)](#quick-start)

**[Download](#desktop) · [Self-host](#self-host) · [Documentation](#documentation)**

Part of the <a href="https://neuronection.com/"><picture><source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/neuronection-dark.png?v=4"><img src="https://neuronection.com/logos/neuronection.png?v=4" height="22" align="middle" alt=""></picture>&nbsp;<picture><source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/neuronection-wordmark-dark.png?v=4"><img src="https://neuronection.com/logos/neuronection-wordmark.png?v=4" height="14" align="middle" alt="Neuronection"></picture></a> family

<a href="docs/SCREENSHOTS.md"><img src="docs/images/visual-tour.gif" width="720" alt="Study Assistant visual tour"></a>

</div>
<!-- NEURONECTION:HEADER:END -->

## What is Study Assistant?

Turn lecture slides, handwritten notes and recordings into a course you can search and practice. Use the desktop app for a local library or run a shared web server with separate accounts.

<!-- NEURONECTION:INSTALLATION:START -->
## Quick start

> **Upgrading from 0.12.x?** Keep a copy of your data folder. The 0.13 format cannot restore 0.12.x backups. Read the [recovery guide](docs/user/troubleshooting.md#upgrading-from-012x--your-old-data-is-kept-automatically) first.

### Desktop

| Platform | Stable download |
| --- | --- |
| Windows x64 | <a href="https://github.com/neuronection/study-assistant/releases/latest/download/StudyAssistant-windows-x64.exe" title="Download Windows x64"><img src="https://api.iconify.design/lucide/download.svg?color=%230969da" width="16" height="16" align="middle" alt=""> Download EXE</a> |
| Linux x86_64 | <a href="https://github.com/neuronection/study-assistant/releases/latest/download/StudyAssistant-x86_64.AppImage" title="Download Linux x86_64 AppImage"><img src="https://api.iconify.design/lucide/download.svg?color=%230969da" width="16" height="16" align="middle" alt=""> Download AppImage</a> |
| Linux amd64 | <a href="https://github.com/neuronection/study-assistant/releases/latest/download/studyassistant_amd64.deb" title="Download Linux amd64 .deb"><img src="https://api.iconify.design/lucide/download.svg?color=%230969da" width="16" height="16" align="middle" alt=""> Download .deb</a> |

[All releases](https://github.com/neuronection/study-assistant/releases)

<details>
<summary>How to install on your platform</summary>

Use the folder containing your download. If the filename includes a version, use the actual filename in each command.

- **Windows** — Open `StudyAssistant-windows-x64.exe`.
- **Linux AppImage** — Run `chmod +x StudyAssistant-x86_64.AppImage`, then `./StudyAssistant-x86_64.AppImage`.
- **Debian or Ubuntu** — Run `sudo apt install ./studyassistant_amd64.deb`, then open the app from the application menu.

</details>

1. [Open the downloaded app](docs/user/desktop-app.md#launching). No Docker or server account is required for desktop use.
2. Choose a working folder in the [setup wizard](docs/user/getting-started.md#first-run-wizard). The desktop app stores your library and database there.
3. Create a course and [add your first document](docs/user/library.md). Configure a provider for AI features.

### Self-host

Run Study Assistant on your own Linux server with Docker and Compose v2.

<details>
<summary><strong>Requirements</strong></summary>

- Bash 4+, curl, tar, Python 3 and `sha256sum` or `shasum`
- A non-root account that can run Docker without sudo
- 4 GB RAM, about 5 GB of free disk space and a free port (default `8091`)

</details>

#### 1. Prepare the installer folder

Run the steps in the same terminal on the server. Stop if a command fails.

```bash
mkdir -p ~/.local/share/neuronection/installers
cd ~/.local/share/neuronection/installers
```

#### 2. Download the installer

```bash
curl -fLO https://github.com/neuronection/study-assistant/releases/latest/download/study-bootstrap.sh
```

#### 3. Install and start

Review `study-bootstrap.sh` before running it. The installer verifies the release bundle, generates `~/study-assistant/.env` and starts the app on the server's loopback interface.

```bash
bash study-bootstrap.sh -- --bind 127.0.0.1
```

<details>
<summary>Optional · Customize <code>.env</code> before the first start</summary>

Instead of the command above, generate the configuration without starting the app.

```bash
bash study-bootstrap.sh -- --bind 127.0.0.1 --env-only
```

Open `~/study-assistant/.env` in your editor. Change `HTTP_PORT` if port 8091 is in use. Keep the generated credentials private and unchanged. Save the file, then start the app.

```bash
cd ~/study-assistant
bash scripts/install.sh
```

[Configuration reference](docs/dev/installation.md#configuration-reference-env)

</details>

#### 4. Access the application

Wait for the installer to report success, then [check readiness](docs/dev/installation.md#check-the-first-start). If you changed the port, use it in the URL and SSH tunnel.

| Where you connect from | How to connect |
| --- | --- |
| On the server | [Open Study Assistant](http://127.0.0.1:8091) |
| Another computer | [Open an SSH tunnel](docs/dev/installation.md#connect-to-the-server) |
| A public domain | [Configure HTTPS and a reverse proxy](docs/dev/installation.md#reverse-proxy-bring-your-own) |

> [!IMPORTANT]
> The first registered account becomes the administrator. Register before granting other people access.

#### 5. First steps

1. Register your administrator account and sign in.
2. Create a [course](docs/user/courses.md) and add a document to the library.
3. Set up [HTTPS](docs/dev/deployment.md#tls) and [backups](docs/dev/deployment.md#backups) before inviting users.

**Installation & maintenance**

[Alternative installation methods](docs/dev/installation.md) · [Updates](docs/dev/installation.md#updating-a-bundle-install) · [Backups](docs/dev/installation.md#backups) · [Troubleshooting](docs/dev/installation.md#troubleshooting)
<!-- NEURONECTION:INSTALLATION:END -->

## Features

| Task | What you can do |
| --- | --- |
| [Build a library](docs/user/library.md) | Import PDFs, scan pages and organize sources by course. |
| [Take notes](docs/user/notes.md) | Combine typed notes with handwriting and review recognized math expressions. |
| [Record lectures](docs/user/features.md#lecture-recording) | Capture audio and transcribe it with a speech model. |
| [Review proposed changes](docs/user/chat.md#action-proposals-you-approve-then-it-happens) | Preview a suggested note or quiz and approve or dismiss it before anything changes. |
| [Ask a tutor](docs/user/chat.md) | Ask about a passage and check the sources behind the answer. |
| [Practice](docs/user/exercises.md) | Work through exercises, review [flashcards](docs/user/flashcards.md) and prepare for [exams](docs/user/exams.md). |

### Math practice

Check supported math answers with a deterministic grader. The [hint ladder](docs/user/exercises.md#the-hint-ladder) offers progressively more help while withholding the final answer. Review AI-graded free responses separately.

[Explore all features](docs/user/features.md)

## Supported providers

Choose **Settings → AI → Providers → Add provider** for personal preset providers (all signed-in accounts at `/settings?tab=ai`). Instance admins also get **Settings → Instance AI** (`/settings?tab=ai-admin`) for instance-wide providers/models/tasks, including **Custom** OpenAI-compatible endpoints, **Local engines** and shared embeddings. Assign vision for scans and embeddings for semantic search (shared embeddings are managed in Instance AI). Without embeddings, search uses keywords.

<!-- NEURONECTION:PROVIDERS:START -->
<table>
  <tr>
    <td align="center" width="25%"><img src="docs/images/providers/openai.png" height="24" alt=""><br><strong>OpenAI</strong></td>
    <td align="center" width="25%"><img src="docs/images/providers/gemini.png" height="24" alt=""><br><strong>Gemini</strong></td>
    <td align="center" width="25%"><img src="docs/images/providers/openrouter.png" height="24" alt=""><br><strong>OpenRouter</strong></td>
    <td align="center" width="25%"><img src="docs/images/providers/groq.png" height="19" alt=""><br><strong>Groq</strong></td>
  </tr>
  <tr>
    <td align="center" width="25%"><img src="docs/images/providers/mistral.png" height="24" alt=""><br><strong>Mistral</strong></td>
    <td align="center" width="25%"><img src="docs/images/providers/deepseek.png" height="24" alt=""><br><strong>DeepSeek</strong></td>
    <td align="center" width="25%"><img src="docs/images/providers/ollama.png" height="24" alt=""><br><strong>Ollama</strong></td>
    <td align="center" width="25%"><img src="docs/images/providers/anthropic.svg" height="24" alt=""><br><strong>Anthropic</strong></td>
  </tr>
</table>
<!-- NEURONECTION:PROVIDERS:END -->

Use **Custom** in **Settings → Instance AI → Providers** for another OpenAI-compatible endpoint (and **Local engines** for Ollama, llama.cpp or LM Studio). Check which models support the tasks you enable.

<!-- NEURONECTION:LANGUAGES:START -->
## Languages

English · Ελληνικά · español · Deutsch · français · 简体中文
<!-- NEURONECTION:LANGUAGES:END -->

<!-- NEURONECTION:DOCUMENTATION:START -->
## Documentation

| Task | Guides |
| --- | --- |
| Start studying | [Getting started](docs/user/getting-started.md) · [Feature catalog](docs/user/features.md) · [All guides](docs/README.md) |
| Run a server | [Installation](docs/dev/installation.md) · [Deployment](docs/dev/deployment.md) · [Backups](docs/dev/deployment.md#backups) |
| Build and contribute | [Development](docs/dev/development.md) · [Desktop builds](docs/dev/desktop-packaging.md) · [Architecture](docs/dev/architecture.md) |

[![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=flat&logo=fastapi)](https://fastapi.tiangolo.com/) [![React](https://img.shields.io/badge/React-20232A?style=flat&logo=react&logoColor=61DAFB)](https://react.dev/) [![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat&logo=docker&logoColor=white)](https://www.docker.com/)
<!-- NEURONECTION:DOCUMENTATION:END -->

## Privacy & data

Desktop keeps the library in your working folder and API keys in the operating system keyring. A self-hosted library lives on your server. Hosted models receive the source material needed for the tasks you run. Review [privacy settings](docs/user/privacy-and-security.md) before processing recordings or course files.

<!-- NEURONECTION:SECURITY:START -->
## Security

Report vulnerabilities privately using the [security policy](SECURITY.md).
<!-- NEURONECTION:SECURITY:END -->

## Scope & limitations

The desktop window can render blank on some systems. See [troubleshooting](docs/user/troubleshooting.md#the-desktop-window-is-blank) for the browser fallback. Review AI-generated answers and grades against your sources.

<!-- NEURONECTION:COMMUNITY:START -->
## Community & support

[![Join our Discord](https://img.shields.io/badge/Join_our_Discord-5865F2?logo=discord&logoColor=white)](https://discord.gg/Wfx5J9RZRh)
[![Follow Neuronection on LinkedIn][linkedin-follow-badge]](https://www.linkedin.com/company/144838950/)

- [Troubleshoot common problems](docs/user/troubleshooting.md).
- [Report a bug or suggest a feature](https://github.com/neuronection/study-assistant/issues). Leave personal data and credentials out of public posts.
- [Contribute to the project](CONTRIBUTING.md) and read the [code of conduct](CODE_OF_CONDUCT.md).

[linkedin-follow-badge]: https://img.shields.io/badge/Follow_on_LinkedIn-0A66C2?logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0id2hpdGUiPjxwYXRoIGQ9Ik0yMC40NSAyMC40NWgtMy41NXYtNS41N2MwLTEuMzMtLjAzLTMuMDQtMS44NS0zLjA0LTEuODUgMC0yLjE0IDEuNDUtMi4xNCAyLjk0djUuNjdIOS4zNlY5aDMuNDF2MS41NmguMDVjLjQ4LS45IDEuNjQtMS44NSAzLjM3LTEuODUgMy42IDAgNC4yNyAyLjM3IDQuMjcgNS40NnY2LjI4ek01LjM0IDcuNDNhMi4wNiAyLjA2IDAgMSAxIDAtNC4xMiAyLjA2IDIuMDYgMCAwIDEgMCA0LjEyek03LjEyIDIwLjQ1SDMuNTZWOWgzLjU2djExLjQ1ek0yMi4yMiAwSDEuNzdDLjc5IDAgMCAuNzcgMCAxLjcydjIwLjU1QzAgMjMuMjMuNzkgMjQgMS43NyAyNGgyMC40NWMuOTggMCAxLjc4LS43NyAxLjc4LTEuNzNWMS43MkMyNCAuNzcgMjMuMiAwIDIyLjIyIDB6Ii8%2BPC9zdmc%2B
<!-- NEURONECTION:COMMUNITY:END -->

<!-- NEURONECTION:ECOSYSTEM:START -->
---

<div align="center">

<a href="https://neuronection.com/" title="Neuronection family"><picture><source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/neuronection-dark.png?v=4"><img src="https://neuronection.com/logos/neuronection.png?v=4" height="32" align="middle" alt=""></picture>&nbsp;<picture><source media="(prefers-color-scheme: dark)" srcset="https://neuronection.com/logos/neuronection-wordmark-dark.png?v=4"><img src="https://neuronection.com/logos/neuronection-wordmark.png?v=4" height="21" align="middle" alt="Neuronection"></picture></a>

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="https://neuronection.com/logos/health.png?v=4" height="28" alt="Health Assistant">
      <br>
      <a href="https://neuronection.com/en/health/"><strong>Health Assistant</strong></a>
      <br><sub>Keep health records on your own server and track changes in lab results over time.</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="https://neuronection.com/logos/career.png?v=4" height="28" alt="Career Assistant">
      <br>
      <a href="https://neuronection.com/en/career/"><strong>Career Assistant</strong></a>
      <br><sub>Compare career paths, find openings and tailor your CV to a role.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="bottom">
      <a href="https://github.com/health-assistant-io/health-assistant" title="Health Assistant on GitHub"><img src="https://api.iconify.design/mdi/github.svg?color=%230969da" width="18" height="18" align="middle" alt="Health Assistant on GitHub"></a>
      &nbsp;&nbsp;
      <a href="https://health-assistant.io/docs" title="Health Assistant Docs"><img src="https://api.iconify.design/lucide/book-open.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Docs</a>
      &nbsp;&nbsp;
      <a href="https://health-assistant.io" title="Health Assistant Website"><img src="https://api.iconify.design/lucide/globe.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Website</a>
    </td>
    <td width="50%" align="center" valign="bottom">
      <a href="https://github.com/neuronection/career-assistant" title="Career Assistant on GitHub"><img src="https://api.iconify.design/mdi/github.svg?color=%230969da" width="18" height="18" align="middle" alt="Career Assistant on GitHub"></a>
      &nbsp;&nbsp;
      <a href="https://github.com/neuronection/career-assistant/tree/main/docs" title="Career Assistant Docs"><img src="https://api.iconify.design/lucide/book-open.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Docs</a>
      &nbsp;&nbsp;
      <a href="https://neuronection.com/en/career/" title="Career Assistant Website"><img src="https://api.iconify.design/lucide/globe.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Website</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="https://neuronection.com/logos/study.png?v=4" height="28" alt="Study Assistant">
      <br>
      <a href="https://neuronection.com/en/study/"><strong>Study Assistant</strong></a> &nbsp;<img src="https://img.shields.io/badge/Current_project-0969da?style=flat" height="17" align="middle" alt="Current project">
      <br><sub>Turn course materials into study notes and practice questions.</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="https://neuronection.com/logos/desktop.png?v=4" height="28" alt="Desktop Assistant">
      <br>
      <a href="https://neuronection.com/en/desktop/"><strong>Desktop Assistant</strong></a>
      <br><sub>Use a global shortcut to ask questions by text or voice on Windows, Linux and macOS.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="bottom">
      <a href="https://github.com/neuronection/study-assistant" title="Study Assistant on GitHub"><img src="https://api.iconify.design/mdi/github.svg?color=%230969da" width="18" height="18" align="middle" alt="Study Assistant on GitHub"></a>
      &nbsp;&nbsp;
      <a href="https://github.com/neuronection/study-assistant/tree/main/docs" title="Study Assistant Docs"><img src="https://api.iconify.design/lucide/book-open.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Docs</a>
      &nbsp;&nbsp;
      <a href="https://neuronection.com/en/study/" title="Study Assistant Website"><img src="https://api.iconify.design/lucide/globe.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Website</a>
    </td>
    <td width="50%" align="center" valign="bottom">
      <a href="https://github.com/neuronection/desktop-assistant" title="Desktop Assistant on GitHub"><img src="https://api.iconify.design/mdi/github.svg?color=%230969da" width="18" height="18" align="middle" alt="Desktop Assistant on GitHub"></a>
      &nbsp;&nbsp;
      <a href="https://github.com/neuronection/desktop-assistant/tree/main/docs" title="Desktop Assistant Docs"><img src="https://api.iconify.design/lucide/book-open.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Docs</a>
      &nbsp;&nbsp;
      <a href="https://neuronection.com/en/desktop/" title="Desktop Assistant Website"><img src="https://api.iconify.design/lucide/globe.svg?color=%230969da" width="17" height="17" align="middle" alt=""> Website</a>
    </td>
  </tr>
</table>

<img src="https://api.iconify.design/lucide/mail.svg?color=%230969da" width="17" height="17" align="middle" alt=""> [info@neuronection.com](mailto:info@neuronection.com)

---

**Created and maintained by**<br>
<a href="https://github.com/constLiakos" title="Ilias Chatzopoulos on GitHub"><img src="https://api.iconify.design/mdi/github.svg?color=%230969da" width="18" height="18" align="middle" alt=""> Ilias Chatzopoulos</a>

<a href="https://buymeacoffee.com/neuronection" title="Support Neuronection on Buy Me a Coffee"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" height="36" alt="Buy me a coffee"></a>

</div>
<!-- NEURONECTION:ECOSYSTEM:END -->

<!-- NEURONECTION:LICENSE:START -->
## License

[Apache License 2.0](LICENSE)
<!-- NEURONECTION:LICENSE:END -->
