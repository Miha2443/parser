#!/usr/bin/env bash
# Hourly downloads are isolated from the main dashboard and follow host cron.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mode="${1:---refresh}"
mkdir -p state/weekly-screen logs
chmod 755 state/weekly-screen
case "$mode" in
  --setup)
    test -f .env
    docker compose build updater
    /bin/bash docker/weekly-screen.sh --refresh
    test -s state/weekly-screen/index.html
    docker compose --profile weekly-screen up -d --no-deps --force-recreate weekly-screen
    for attempt in {1..20}; do
      if timeout --kill-after=2s 5s docker compose exec -T --interactive=false weekly-screen \
          wget -q -O /dev/null http://127.0.0.1:8080/index.html; then
        echo 'Weekly LAN screen is ready. Install its hourly cron with --install-cron.'
        exit 0
      fi
      sleep 1
    done
    docker compose logs --tail 50 weekly-screen
    exit 1
    ;;
  --install-cron)
    temporary="$(mktemp)"
    trap 'rm -f -- "$temporary" "$temporary.err"' EXIT
    if ! LC_ALL=C crontab -l >"$temporary" 2>"$temporary.err"; then
      if ! grep -q 'no crontab for' "$temporary.err"; then cat "$temporary.err" >&2; exit 1; fi
      : >"$temporary"
    fi
    cron_command="0 * * * * /bin/bash $PWD/docker/weekly-screen.sh --refresh >> $PWD/logs/weekly-screen-cron.log 2>&1"
    # Preserve the existing 06:00 collector and all unrelated cron entries.
    { sed '\|/docker/weekly-screen.sh --refresh|d' "$temporary"; printf '%s\n' "$cron_command"; } | crontab -
    crontab -l
    ;;
  --refresh)
    exec 9>state/.weekly-screen.lock
    if ! flock -n 9; then
      printf '%s weekly_screen=retained reason=weekly_refresh_running\n' "$(date -Is)"
      exit 0
    fi
    # Uses a private snapshot directory. No writes to dashboard inputs or
    # runtime/live, and no restart/stop of backend or web.
    timeout --kill-after=5s 900s docker compose run --rm --no-deps -T --interactive=false \
      --name parser-dashboard-weekly-updater \
      updater timeout --kill-after=5s 840s python -u -m pipeline.weekly_hourly \
      --server-time "$(date -Is)" </dev/null
    ;;
  *) echo 'Usage: bash docker/weekly-screen.sh [--setup|--install-cron|--refresh]' >&2; exit 1 ;;
esac
