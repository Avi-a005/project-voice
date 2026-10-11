#!/usr/bin/env bash
# Project Voice backups: PostgreSQL dump (custom format) plus an archive of local
# call recordings, kept for BACKUP_KEEP_DAYS days in the "backups" volume.
#
# Runs inside the "backup" service of compose.yaml:
#   docker compose exec backup backup now                 # take a backup now
#   docker compose exec backup backup list                # list backups
#   docker compose exec backup backup verify <name>       # check a backup can be read
#   docker compose stop api web                           # then restore:
#   docker compose exec backup backup restore <name>      # database (+ recordings)
#   docker compose start api web
#
# <name> is the timestamp shown by "list", e.g. 20261011-030000.
# The service itself runs "backup schedule": one backup per day at BACKUP_TIME (UTC).
set -euo pipefail

DIR=/backups
STATUS="$DIR/.status"
RECORDINGS=/recordings
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
AT="${BACKUP_TIME:-03:00}"
WITH_RECORDINGS="${BACKUP_RECORDINGS:-true}"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }
fail() { log "error: $*" >&2; exit 1; }

dump_path() { echo "$DIR/pv-$1.dump"; }
recordings_path() { echo "$DIR/pv-$1-recordings.tar.gz"; }

wait_for_db() {
  for _ in $(seq 1 60); do
    pg_isready -q && return 0
    sleep 2
  done
  fail "database $PGHOST is not reachable"
}

backup_now() {
  local stamp dump recs
  stamp="$(date -u +%Y%m%d-%H%M%S)"
  dump="$(dump_path "$stamp")"
  recs="$(recordings_path "$stamp")"
  wait_for_db
  log "dumping database to $(basename "$dump")"
  if ! pg_dump --format=custom --compress=6 --no-owner --file="$dump.partial"; then
    rm -f "$dump.partial"
    echo "failed $(date -u +%FT%TZ) pg_dump" > "$STATUS"
    fail "pg_dump failed"
  fi
  # A dump that pg_restore cannot list is useless: check it before keeping it.
  if ! pg_restore --list "$dump.partial" > /dev/null; then
    rm -f "$dump.partial"
    echo "failed $(date -u +%FT%TZ) unreadable dump" > "$STATUS"
    fail "the new dump could not be read back"
  fi
  mv "$dump.partial" "$dump"
  if [ "$WITH_RECORDINGS" = "true" ] && [ -d "$RECORDINGS" ] && [ -n "$(ls -A "$RECORDINGS" 2>/dev/null)" ]; then
    log "archiving recordings to $(basename "$recs")"
    tar -czf "$recs.partial" -C "$RECORDINGS" .
    mv "$recs.partial" "$recs"
  fi
  echo "ok $(date -u +%FT%TZ) $stamp" > "$STATUS"
  log "backup $stamp done ($(du -h "$dump" | cut -f1) database)"
  prune
}

prune() {
  # Only after a successful backup, so failing backups never delete the last good one.
  local removed
  removed="$(find "$DIR" -maxdepth 1 -name 'pv-*' -type f -mtime +"$KEEP_DAYS" -print -delete | wc -l)"
  [ "$removed" -gt 0 ] && log "removed $removed file(s) older than $KEEP_DAYS days"
  return 0
}

list() {
  local found=0
  for dump in $(ls -1 "$DIR"/pv-*.dump 2>/dev/null | sort -r); do
    found=1
    local stamp size recs
    stamp="$(basename "$dump" .dump)"
    stamp="${stamp#pv-}"
    size="$(du -h "$dump" | cut -f1)"
    recs="$(recordings_path "$stamp")"
    if [ -f "$recs" ]; then
      echo "$stamp   database $size   recordings $(du -h "$recs" | cut -f1)"
    else
      echo "$stamp   database $size"
    fi
  done
  [ "$found" = 1 ] || echo "No backups yet."
  [ -f "$STATUS" ] && echo "Last run: $(cat "$STATUS")"
  return 0
}

verify() {
  local stamp="${1:?usage: backup verify <name>}" dump recs
  dump="$(dump_path "$stamp")"
  [ -f "$dump" ] || fail "no backup named $stamp (see: backup list)"
  pg_restore --list "$dump" > /dev/null || fail "database dump $stamp is damaged"
  echo "database dump: $(pg_restore --list "$dump" | grep -c ' TABLE DATA ') tables with data"
  recs="$(recordings_path "$stamp")"
  if [ -f "$recs" ]; then
    tar -tzf "$recs" > /dev/null || fail "recordings archive $stamp is damaged"
    echo "recordings: $(tar -tzf "$recs" | grep -c '\.wav$') files"
  fi
  log "backup $stamp is readable"
}

restore() {
  local stamp="${1:?usage: backup restore <name>}" dump recs others
  dump="$(dump_path "$stamp")"
  [ -f "$dump" ] || fail "no backup named $stamp (see: backup list)"
  wait_for_db
  others="$(psql -Atq -c "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_type = 'client backend'")"
  if [ "$others" != "0" ] && [ "${2:-}" != "--force" ]; then
    fail "$others other connection(s) to the database. Stop the app first: docker compose stop api web (or add --force)"
  fi
  log "restoring database from $(basename "$dump")"
  pg_restore --clean --if-exists --no-owner --single-transaction --dbname="$PGDATABASE" "$dump"
  recs="$(recordings_path "$stamp")"
  if [ -f "$recs" ]; then
    log "restoring recordings"
    find "$RECORDINGS" -mindepth 1 -delete
    tar -xzf "$recs" -C "$RECORDINGS"
  fi
  log "restore of $stamp done. Start the app again: docker compose start api web"
}

seconds_until_next_run() {
  local now target
  now="$(date -u +%s)"
  target="$(date -u -d "today $AT" +%s)"
  [ "$target" -le "$now" ] && target="$(date -u -d "tomorrow $AT" +%s)"
  echo $((target - now))
}

schedule() {
  date -u -d "today $AT" > /dev/null 2>&1 || fail "BACKUP_TIME must look like 03:00 (UTC), got '$AT'"
  mkdir -p "$DIR"
  [ -f "$STATUS" ] || echo "pending $(date -u +%FT%TZ)" > "$STATUS"
  log "daily backups at $AT UTC, kept for $KEEP_DAYS days"
  # First start: take a backup straight away so there is always one.
  if ! ls "$DIR"/pv-*.dump > /dev/null 2>&1; then
    ( backup_now ) || true
  fi
  while true; do
    local wait
    wait="$(seconds_until_next_run)"
    log "next backup in $((wait / 3600))h $(((wait % 3600) / 60))m"
    sleep "$wait"
    ( backup_now ) || log "backup failed; will try again at the next scheduled time"
  done
}

case "${1:-}" in
  schedule) schedule ;;
  now) backup_now ;;
  list) list ;;
  verify) verify "${2:-}" ;;
  restore) restore "${2:-}" "${3:-}" ;;
  healthcheck) grep -qE '^(ok|pending) ' "$STATUS" ;;
  *)
    echo "usage: backup now | list | verify <name> | restore <name> [--force]" >&2
    exit 2
    ;;
esac
