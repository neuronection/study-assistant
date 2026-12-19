# Install Study Assistant on a server

Use Linux with a non-root account, Bash 4+, curl, tar, sha256sum or shasum, 4 GB RAM, about 5 GB of free disk space and Python 3. Run `docker info` and `docker compose version` without sudo before starting. Use Compose v2. Allow network access for release files and container images.

| Choose one method | What it does |
| --- | --- |
| [GitHub download](#release-installer) | Installs the stable release with pinned images |
| [Website download](#website-download) | Downloads the same script through Neuronection |
| [Git checkout](#git-checkout) | Lets you review the bootstrap before installing the release |
| [Manual release bundle](deployment.md#manual-release-bundle) | Installs a verified archive with its release manifest |
| [Manual Compose](#manual-compose) | Lets you manage credentials and containers yourself |

Start in a fresh directory. Stop if a command fails. For an existing installation, see [updates](#updating-a-bundle-install).

## Release installer

```bash
mkdir -p ~/.local/share/neuronection/installers
cd ~/.local/share/neuronection/installers
curl -fLO https://github.com/neuronection/study-assistant/releases/latest/download/study-bootstrap.sh
```

Review the downloaded script. To customize your configuration before startup, use [the optional setup](#configuration-reference-env) instead of the next command.

```bash
bash study-bootstrap.sh -- --bind 127.0.0.1
```

The installer verifies the release bundle, generates credentials and starts the app in `~/study-assistant`. Continue to [check the first start](#check-the-first-start).

## Website download

Replace the download in the release instructions with this command from the installers folder. Then review and run the saved script as above.

```bash
curl -fL https://neuronection.com/install/study.sh -o study-bootstrap.sh
```

## Git checkout

Run these commands where you want to keep the installer source. The shallow clone contains the latest snapshot. Review `scripts/bootstrap.sh` before running it.

```bash
git clone --depth 1 https://github.com/neuronection/study-assistant.git study-setup
cd study-setup
```

```bash
chmod +x scripts/bootstrap.sh
./scripts/bootstrap.sh -- --bind 127.0.0.1
```

This installs the latest stable release separately in `~/study-assistant`. Continue to [check the first start](#check-the-first-start).

## Configuration reference (.env)

From the installers folder, prepare the release without starting containers.

```bash
bash study-bootstrap.sh -- --bind 127.0.0.1 --env-only
```

Edit `~/study-assistant/.env`. If you change `HTTP_PORT`, update `SA_PUBLIC_URL` to match the URL you will open. Preserve the generated secrets and image pins. Then start the app.

```bash
cd ~/study-assistant
bash scripts/install.sh
```

## Manual Compose

Use a release tag for a reproducible checkout. Compose builds the app from source. Do not overwrite an existing `.env` or reuse an existing installation directory.

```bash
git clone https://github.com/neuronection/study-assistant.git study-source
cd study-source
```

Copy the production template from the checkout root. The root `.env.example` is for development.

```bash
umask 077
cp docker/.env.production.example .env
```

Set `HTTP_BIND=127.0.0.1`, `HTTP_PORT=8091` and `SA_PUBLIC_URL=http://127.0.0.1:8091`. Replace the placeholders for `SA_SESSION_KEY`, `SA_REFRESH_KEY`, `SA_DB_OWNER_PASSWORD` and `SA_DB_PASSWORD` with independent values. Leave `STUDY_IMAGE` unset for a local build.

Run this once for each password, token and signing key. Keep the results private.

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Generate a separate Fernet key for `SA_DATA_KEY`.

```bash
python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Save `.env`, validate the stack and start it. The migration service must finish before the app can serve requests.

```bash
docker compose --env-file .env -f docker/docker-compose.standalone.yml config --quiet
docker compose --env-file .env -f docker/docker-compose.standalone.yml up -d --build
```

## Check the first start

On the server, expect HTTP 200 after migrations complete. Replace 8091 throughout if you chose a different port.

```bash
curl -fsS -i http://127.0.0.1:8091/ready
```

## Connect to the server

On the host, open <http://127.0.0.1:8091>. For remote access, run this on your computer with your SSH login and keep it open. Visit the same address locally.

```bash
ssh -N -L 8091:127.0.0.1:8091 user@server
```

Register the first account before sharing access. This account becomes the administrator.

## Reverse proxy (bring your own)

For public access, terminate HTTPS at the proxy and set `SA_PUBLIC_URL` to your public HTTPS address. On the same host, forward to `http://127.0.0.1:8091`. Recreate the containers after changing settings. Follow the [TLS guide](deployment.md#tls) before inviting users.

## Updating a bundle install

Back up first. Follow the [release updates and rollback](deployment.md#updating-a-bundle-install) instructions for a release installation. For manual Compose, keep the same working directory, credentials and data volumes when updating the checkout and images.

## Backups

Store `.env` privately with the database and file backups. Follow the [backup guide](deployment.md#backups) and test a restore before relying on it.

## Troubleshooting

If startup stalls, run these from the installation directory. Check migration status, credentials and port conflicts. Redact personal data and secrets before sharing logs.

```bash
docker compose --env-file .env -f docker/docker-compose.standalone.yml ps -a
docker compose --env-file .env -f docker/docker-compose.standalone.yml logs --tail=80 migrate
```

See [troubleshooting](../user/troubleshooting.md) for additional help.
