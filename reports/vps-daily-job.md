# Daily DocSync discovery on the VPS

The daily job re-scrapes Zendesk and classifies Markdown against the existing sync state. It runs with cap zero and a read-only state mount. Raw logs remain private. Public reports contain UTC start time, run ID, exit status and counters, including `added`, `updated`, `skipped`, `failed` and `baseline_pending`. The first three are actual execution counts and are zero in dry-run. `NEW`, `UPDATED` and `UNCHANGED` describe the classification. A missing or invalid summary produces a failed public report with unavailable counters set to `null`.

## Verify deployment inputs

Run as the existing Docker-authorized job user. Use the deployed checkout, existing Compose project name and existing absolute host paths for state and container logs. Use a Compose plugin that supports `!reset` and an already installed image containing the approved pipeline source. The daily override removes the build configuration, disables pulls and mounts the original state directory read-only.

```sh
cd /srv/docsync
docker compose ls
export DOCSYNC_STATE_DIR='/absolute/path/to/existing-state'
export DOCSYNC_LOG_DIR='/absolute/path/to/existing-container-logs'
test -r "$DOCSYNC_STATE_DIR/state.json" && test -r "$DOCSYNC_STATE_DIR/sync-state.json"
test -d "$DOCSYNC_LOG_DIR"
docker compose --profile jobs -p '<existing-project>' -f docker-compose.yml -f docker-compose.daily.yml config --quiet
```

The runner rejects missing or relative source paths, missing state files and overlap with public output. Compose uses `create_host_path: false` for both mounts. Before running, confirm these are the deployed paths, and that the pipeline container user can read state and write the existing container log directory.

## Run once, then install cron

The following creates two host directories and runs one Zendesk discovery job. The job writes private logs and public summaries locally on the VPS. The public web server needs read access only to `/var/www/docsync-job-logs`.

```sh
sudo install -d -m 0700 -o "$(id -un)" /var/lib/docsync-daily
sudo install -d -m 0755 -o "$(id -un)" /var/www/docsync-job-logs
/usr/bin/flock -n /var/lib/docsync-daily/cron.lock /usr/bin/python3 /srv/docsync/pipeline/daily_job.py \
  --project-name '<existing-project>' --scrape-limit 46 \
  --private-dir /var/lib/docsync-daily --public-dir /var/www/docsync-job-logs
cat /var/www/docsync-job-logs/latest.json
```

Use the same account and verify the executable paths with `command -v docker python3 flock`. Check the VPS time zone with `timedatectl` before editing the existing crontab with `crontab -e`. The job runs at **02:15 UTC+7**. The example below assumes the cron daemon uses UTC+7. For a daemon using UTC, use `15 19 * * *` instead. Keep one scheduled entry. Launcher errors go to the private cron log.

```cron
PATH=/usr/local/bin:/usr/bin:/bin
DOCSYNC_STATE_DIR=/absolute/path/to/existing-state
DOCSYNC_LOG_DIR=/absolute/path/to/existing-container-logs
15 2 * * * /usr/bin/flock -n /var/lib/docsync-daily/cron.lock /usr/bin/python3 /srv/docsync/pipeline/daily_job.py --project-name <existing-project> --scrape-limit 46 --private-dir /var/lib/docsync-daily --public-dir /var/www/docsync-job-logs >> /var/lib/docsync-daily/cron.log 2>&1
```

Replace the example paths and project name before installing the entry. Check it with `crontab -l`.

## Serve the public job logs

If the VPS already uses Nginx, add this location to the existing HTTPS server block. It serves only the dedicated public directory. If a different proxy runs the site, serve the same directory at `/job-logs/` using that proxy.

```nginx
location ^~ /job-logs/ {
    alias /var/www/docsync-job-logs/;
    autoindex on;
    add_header Cache-Control "no-store";
}
```

After reviewing the proxy edit, validate, reload and check the public endpoint.

```sh
sudo nginx -t && sudo systemctl reload nginx
curl -fsS https://docsync.kien.cloud/job-logs/latest.json
```

Use the [public job history](https://docsync.kien.cloud/job-logs/) to find dated reports. Operational evidence is a public report from a scheduled run and its matching run ID in the private logs. The [demo screenshot](../screenshots/01-chatbot-citation.png) shows the assistant UI.

## Daily delta requirement

The take-home PDF also requires the scheduled job to upload only the delta. This cron entry deliberately runs discovery only. The existing explicit-ID pipeline supports a separately approved live delta. Enabling scheduled writes or authorizing additional articles requires a separate deployment decision.
