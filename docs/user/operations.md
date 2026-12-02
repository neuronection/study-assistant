# Study Assistant operations

This page is the Study Assistant delta for a self-hosted install. The canonical
cross-VM procedure — moving an instance, restoring an archive on a new host
and disaster recovery — lives once in the
[self-host runbook](https://github.com/neuronection/self-host/blob/main/docs/migration.md). Follow that runbook for the full
sequence; use this page for the exact study values and commands.

## Install

```bash
curl -fsSL https://neuronection.com/install/study.sh | bash
```

The installer defaults to `~/study-assistant` and publishes on port `8091`.
It writes the environment file at `.env` (mode `0600`); review it,
never commit it, and keep it with the data it encrypts.

Probe the service:

- Liveness: `/api/v1/health`
- Readiness: `/ready`

## Update and roll back

Re-run the installer to repair an existing install without changing the
release. To move to a newer release, pass `--upgrade` — the explicit,
non-interactive consent. The bootstrap snapshots the current tree with its
`scripts/backup.sh` before extracting the new bundle:

```bash
curl -fsSL https://neuronection.com/install/study.sh | bash -s -- --upgrade
```

If the new release does not become healthy, swap the previous tree back and
probe again:

```bash
curl -fsSL https://neuronection.com/install/study.sh | bash -s -- --rollback
```

## Backup

From `~/study-assistant`, run:

```bash
bash scripts/backup.sh
```

The archive carries the database dump, `installer.json`, the live root `.env`
(`0600`) and uploads when stored locally (health's object storage stays
external). The backup run ledger is recorded in `jsonl`.
Encrypt every archive that leaves the host with `BACKUP_AGE_RECIPIENT` (age)
or `BACKUP_ENCRYPTION_KEY` (OpenSSL AES-256-CBC, PBKDF2); an off-host
destination without either key is refused, and the private key stays off the
VM.

## Restore

Restore mode: `in-place`.


This product restores **in place**. After verifying the archive, the command
replaces the live database and data volume:

```bash
cd ~/study-assistant
bash scripts/restore.sh /path/to/<archive>.tar.gz --with-env
```

Add `--yes` when the script asks for the non-interactive confirmation.


In both modes `--with-env` places the archived environment beside the live file
as `<env>.restored` (mode `0600`) and never overwrites an existing copy. Merge
the keys you need — especially the data key — into the live env by hand.

## More

- Product documentation: https://neuronection.com/docs/study
- Canonical cross-VM and restore runbook:
  [self-host migration](https://github.com/neuronection/self-host/blob/main/docs/migration.md)
