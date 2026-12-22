# Off-host backup timer

The compose `backup` sidecar is a **same-host** dump loop (non-DR). For a T1
deployment, schedule `scripts/backup.sh` on the host with an off-host target
so every backup leaves the machine. The backup policy, archive contents and
ledger fields are described in [deployment.md](deployment.md#backups) and
[backup-and-migration.md](../user/backup-and-migration.md).

## Unit files

Create the service and timer under `/etc/systemd/system/`. Adjust the install
path, `User=` (a deploy account that can run `docker compose`) and backup
directory for your host:

```ini
# /etc/systemd/system/study-backup.service
[Unit]
Description=Study Assistant off-host backup
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=study
WorkingDirectory=/srv/study-assistant
EnvironmentFile=/srv/study-assistant/.env
ExecStart=/srv/study-assistant/scripts/backup.sh
```

```ini
# /etc/systemd/system/study-backup.timer
[Unit]
Description=Daily Study Assistant backup

[Timer]
OnCalendar=*-*-* 03:15:00
Persistent=true

[Install]
WantedBy=timers.target
```

`Persistent=true` runs a missed backup after the host comes back up.
`backup.sh` itself sources the resolved `.env` (or reads the environment), so
the unit needs `SA_DB_OWNER_PASSWORD`, the compose project/file settings and
the `SA_BACKUP_*` target values available in that environment. The script
takes an optional output directory; without one it uses `BACKUP_DIR` when set,
else `<install>/backups` when that directory already exists, else
`${XDG_DATA_HOME:-$HOME/.local/share}/neuronection/study/backups`. Set
`BACKUP_DIR` explicitly in the unit if you want the ledger in a fixed place.

## Prerequisites

The script drives `docker compose exec db pg_dump` and `docker run` for the
data volume, so the unit needs Docker with Compose and the deploy user's
permission to use it. For the off-host target install the matching uploader —
`rclone`, `awscli` or `azcopy` — and set one or more of
`SA_BACKUP_RCLONE_REMOTE`, `SA_BACKUP_S3_URI` or `SA_BACKUP_AZURE_URL` in
`.env`.

An off-host target requires encryption: set `SA_BACKUP_AGE_RECIPIENT` (the
family alias `BACKUP_AGE_RECIPIENT` also works) and install `age`. Keep the age
private key off the server; `scripts/restore.sh` decrypts `.age` archives with
`age -d`, which uses the operator's default age identity (typically
`~/.config/age/keys.txt`); the script does not read `AGE_IDENTITY`. Without an
age recipient the script refuses an unencrypted upload because the archive
contains the resolved `.env`.

Preflight the unit's prerequisites before enabling the timer:

```bash
cd /srv/study-assistant
sudo -u study scripts/backup.sh --check
```

`--check` is read-only and reports missing Docker/Compose, missing DB
credentials, or an off-host destination without an age recipient.

## Install and verify

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now study-backup.timer
sudo systemctl start study-backup.service
sudo systemctl list-timers study-backup.timer
journalctl -u study-backup.service -n 50 --no-pager
```

The manual start must exit 0 and append one row to
`$OUT_DIR/backup_runs.jsonl` (for example `<install>/backups/backup_runs.jsonl`,
the XDG default directory, or `BACKUP_DIR`) with `status: "uploaded"` when an
off-host target is configured, the redacted target list, and
`status: "local-only"` when no target is configured. When `BACKUP_KEEP=N` is set, older
local archives in `$OUT_DIR` are pruned after the upload attempts and before
the script exits — a run that ends with `upload-failed` still prunes older
local archives (the current archive is never pruned). Remote copies are never
pruned, so retention off-host is your responsibility.

## Failure modes and alerting

- **`local-only` ledger row (exit 0)** — no off-host target is configured. The
  backup exists only on the host, which is a DR gap on T1; set one of the
  `SA_BACKUP_*` targets and re-run.
- **Refused unencrypted upload (exit 1)** — a target is set without
  `SA_BACKUP_AGE_RECIPIENT`. Set the age recipient (and install `age`) rather
  than removing encryption.
- **`upload-failed` ledger row (exit 1)** — one or more uploaders failed. The
  local archive is kept; the systemd unit is marked failed. Fix credentials,
  network or target permissions and re-run the service.
- **No new ledger row** — the script failed before the dump or the service did
  not run: check `journalctl -u study-backup.service`, the `WorkingDirectory`,
  Docker access for the unit user, `SA_DB_OWNER_PASSWORD`, and free disk space.
  A `Persistent=true` timer catches up after downtime, but only if the timer
  was enabled.
- **Staleness** — alert when the newest row in that `backup_runs.jsonl` ledger
  is older than 2× the scheduled interval, or when its status is not
  `uploaded`. A row older than that means the timer stopped, not that the data
  is backed up.
- **Restore** — rehearse the drill in
  [deployment.md](deployment.md#restore-drill) before relying on an archive;
  `scripts/restore.sh` restores the dump, data volume and grants (and decrypts
  `.age` archives locally). Cross-VM mechanics are in the canonical
  [migration runbook](https://github.com/neuronection/self-host/blob/main/docs/migration.md).
