#!/usr/bin/env bash
# The daily publication follows host cron time; it never changes the timezone.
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
        echo 'Weekly LAN screen is ready. Install its 07:00 cron with --install-cron.'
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
    cron_command="0 7 * * * /bin/bash $PWD/docker/weekly-screen.sh --refresh >> $PWD/logs/weekly-screen-cron.log 2>&1"
    # Preserve the existing 06:00 collector and all unrelated cron entries.
    { sed '\|/docker/weekly-screen.sh --refresh|d' "$temporary"; printf '%s\n' "$cron_command"; } | crontab -
    crontab -l
    ;;
  --refresh)
    exec 9>state/.docker-update.lock
    if ! flock -n 9; then
      printf '%s weekly_screen=retained reason=dashboard_update_running\n' "$(date -Is)"
      exit 0
    fi
    # Pin a confirmed release while the update/archive lock is held. Do not
    # download anything and do not restart backend/web.
    publication_day="$(date +%F)"
    # A first installation before 07:00 must still fetch that morning's new
    # publication; it is not already the completed daily 07:00 refresh.
    if (( 10#$(date +%H) < 7 )); then publication_day="$(date -d yesterday +%F)"; fi
    timeout --kill-after=5s 600s docker compose run --rm --no-deps -T --interactive=false \
      updater python -u -m pipeline.weekly_lan --publication-day "$publication_day" </dev/null
    ;;
  *) echo 'Usage: bash docker/weekly-screen.sh [--setup|--install-cron|--refresh]' >&2; exit 1 ;;
esac
