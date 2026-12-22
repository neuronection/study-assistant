# Contributing

This page summarises how to contribute to Study Assistant. The authoritative
contributor guide is the public
[`CONTRIBUTING.md`](https://github.com/neuronection/study-assistant/blob/main/CONTRIBUTING.md)
at the repository root; read it alongside this page.

## Set up a development environment

Prerequisites: **Python 3.12+** with [uv](https://docs.astral.sh/uv/), and
**Node 26+** with pnpm (`corepack enable pnpm`). On Linux, the desktop shell
needs GTK build headers:

```bash
sudo apt install libgirepository-2.0-dev libcairo2-dev
```

Clone and bootstrap:

```bash
git clone https://github.com/neuronection/study-assistant.git
cd study-assistant
uv sync                                   # backend venv (repo root)
corepack enable pnpm && pnpm install      # frontend
pnpm webapp                               # build + serve + open http://127.0.0.1:8200
```

See the [README quick start](https://github.com/neuronection/study-assistant/blob/main/README.md#quick-start)
for the other run modes (desktop, browser, Docker) and
[Development workflow](development.md) for local setup details.

## Run the verification suite

Every commit must pass the full gate; CI mirrors it:

```bash
pnpm verify:backend                       # ruff + mypy + pytest   (backend/)
pnpm verify:frontend                      # eslint + tsc + vitest + build (frontend/)
```

If a suite is red, fix it before committing. New behavior needs tests in the
same commit — see [Testing](testing.md).

## House rules

- **Docs are part of the change.** Behavior, architecture, schema or API
  changes update the relevant page under
  [`docs/user/`](../user/README.md) or [`docs/dev/`](README.md) and
  `docs/STATUS.md` in the same commit. User-visible changes add a
  `## [Unreleased]` entry to
  [`CHANGELOG.md`](https://github.com/neuronection/study-assistant/blob/main/CHANGELOG.md);
  CI enforces the changelog check.
- **Typed vocabularies.** Closed sets come from the StrEnums in
  `backend/app/core/vocab.py`; frontend wire types are generated from the
  OpenAPI schema (`pnpm api:types`). Never introduce a bare-string vocabulary.
- **Placement conventions.** API-client functions live in
  `frontend/src/lib/api/<domain>.ts`, backend services in
  `backend/app/services/<group>/`, and models in
  `backend/app/domain/models/<domain>.py`.
- **No comments in code** unless the change truly needs one; mimic the
  existing style.
- **Never commit secrets.** API keys live in the OS keyring (configured in
  Settings), never in files, environment blocks or the database.
- **Schema changes** are model-first with a tested downgrade and a single
  linear revision chain — see [Migrations](migrations.md) and the Migration
  notes in [Data model](data-model.md).

## UI components

`@neuronection/assistant-ui` is the first-party React component library
(published on npm). `frontend/src/components/ui/*` are re-export shims — do not
re-implement library components locally; propose the change upstream and adopt
the new release.

## Pull requests

1. Fork or branch from `main`.
2. Make the change with tests and docs (above).
3. Run the full verification suite.
4. Add a `## [Unreleased]` CHANGELOG entry for user-visible changes.
5. Open the pull request — CI runs the gate plus the changelog check.

## Reporting issues

Bug reports and feature requests use the repository issue templates. Security
issues: follow
[`SECURITY.md`](https://github.com/neuronection/study-assistant/blob/main/SECURITY.md)
and report privately.

See also: [Development workflow](development.md), [Testing](testing.md), and
the [developer guide overview](README.md).
