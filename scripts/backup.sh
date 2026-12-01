#!/usr/bin/env bash
# scripts/backup.sh
# Ежедневные закрытые snapshots PostgreSQL и private media; удаляются только собственные backups старше 30 дней.
set -Eeuo pipefail
umask 077
mkdir -p /backups /app/.tmp/temp
chmod 700 /backups /app/.tmp/temp
retention="${BACKUP_RETENTION_DAYS:-30}"
[[ "$retention" =~ ^[0-9]+$ && "$retention" -ge 1 && "$retention" -le 30 ]] || { echo 'Недопустимый retention'; exit 1; }
backup_once() {
  # Публикует файлы backup только после успешного завершения pg_dump и tar.
  stamp="$(date -u +%Y%m%dT%H%M%S)"
  pg_dump --format=custom --no-owner --no-acl --file="/app/.tmp/temp/hr-ats-$stamp.dump"
  tar -C /media -czf "/app/.tmp/temp/hr-ats-$stamp-media.tar.gz" .
  mv "/app/.tmp/temp/hr-ats-$stamp.dump" "/backups/hr-ats-$stamp.dump"
  mv "/app/.tmp/temp/hr-ats-$stamp-media.tar.gz" "/backups/hr-ats-$stamp-media.tar.gz"
  printf '%s\n' "$stamp" > "/backups/hr-ats-$stamp.complete"
  find /backups -maxdepth 1 -type f -name 'hr-ats-*' -mtime "+$((retention - 1))" -delete
  printf 'Резервная копия HR ATS создана: %s\n' "$stamp"
}
if [[ "${1:-}" == --verify ]]; then
  dump="${2:?Укажите имя собственного dump в /backups}"
  dump="$(realpath -e -- "$dump")"
  [[ "$dump" =~ ^/backups/hr-ats-[0-9]{8}T[0-9]{6}\.dump$ && -f "${dump%.dump}.complete" ]] || { echo 'Backup path недопустим или snapshot не завершён'; exit 1; }
  restore_db="hr_ats_restore_$(date -u +%Y%m%d%H%M%S)"
  createdb "$restore_db"
  trap 'dropdb --if-exists "$restore_db"' EXIT
  pg_restore --no-owner --no-acl --exit-on-error -d "$restore_db" "$dump"
  psql -X -v ON_ERROR_STOP=1 -d "$restore_db" -c 'SELECT count(*) AS migrations FROM django_migrations; SELECT count(*) AS vacancies FROM persistence_app_vacancy; SELECT count(*) AS candidates FROM persistence_app_candidate;'
  echo 'Восстановление проверено в отдельной временной БД проекта'
  exit 0
fi
backup_once
[[ "${1:-}" == --once ]] && exit 0
while true; do sleep 86400; backup_once; done
