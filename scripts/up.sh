#!/usr/bin/env bash
# scripts/up.sh
# Единственная команда запуска; собственные ресурсы, сохраняемые секреты и проверка реальной готовности.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p .tmp/temp .tmp/logs .tmp/reports .tmp/browser
command -v docker >/dev/null || { echo 'Установите Docker'; exit 1; }
docker info >/dev/null
docker compose version
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
ss -lnt || true
docker build --target ops --tag hr-ats-ops:local .

ops() {
  # Операторский helper читает layered Pydantic config, приватный файл не попадает в образ.
  docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/workspace" hr-ats-ops:local "$@"
}
ops public > .tmp/temp/bootstrap-public.env
# shellcheck disable=SC1091
source .tmp/temp/bootstrap-public.env
docker network inspect "$APP_SHARED_NETWORK" >/dev/null
if [[ -z "$APP_BROKER_CONTAINER" ]]; then
  APP_BROKER_CONTAINER="$(docker ps --filter label=com.docker.compose.project=shared --filter label=com.docker.compose.service=rabbitmq --format '{{.Names}}')"
fi
[[ -n "$APP_BROKER_CONTAINER" && "$APP_BROKER_CONTAINER" != *$'\n'* ]] || { echo 'Не удалось однозначно определить shared RabbitMQ'; exit 1; }
docker exec "$APP_BROKER_CONTAINER" rabbitmqctl ping
known_users="$(docker exec "$APP_BROKER_CONTAINER" rabbitmqctl list_users -q)"
known_vhosts="$(docker exec "$APP_BROKER_CONTAINER" rabbitmqctl list_vhosts -q)"
user_exists=false
vhost_exists=false
if printf '%s\n' "$known_users" | awk 'NR>1 {print $1}' | grep -Fxq -- "$APP_RABBIT_USER"; then user_exists=true; fi
if printf '%s\n' "$known_vhosts" | grep -Fxq -- "$APP_VHOST"; then vhost_exists=true; fi
if $user_exists; then
  user_line="$(printf '%s\n' "$known_users" | awk -v user="$APP_RABBIT_USER" '$1==user {print}')"
  [[ "$user_line" == *'[]'* ]] || { echo 'Project RabbitMQ user имеет неожиданные теги; provisioning остановлен'; exit 1; }
  user_permissions="$(docker exec "$APP_BROKER_CONTAINER" rabbitmqctl list_user_permissions "$APP_RABBIT_USER" -q)"
  foreign_user_permissions="$(printf '%s\n' "$user_permissions" | awk -v vhost="$APP_VHOST" 'NR>1 && $1!=vhost {print $1}')"
  [[ -z "$foreign_user_permissions" ]] || { echo 'Project user имеет разрешения в чужом vhost; provisioning остановлен'; exit 1; }
fi
if $vhost_exists; then
  metadata="$(docker exec "$APP_BROKER_CONTAINER" rabbitmqctl list_vhosts name description -q)"
  owner="$(printf '%s\n' "$metadata" | awk -v vhost="$APP_VHOST" '$1==vhost {print $2}')"
  if [[ "$owner" == 'owner=hr-ats' ]]; then APP_OWNERSHIP_CONFIRMED=true; fi
  permissions="$(docker exec "$APP_BROKER_CONTAINER" rabbitmqctl list_permissions -p "$APP_VHOST" -q)"
  project_permissions="$(printf '%s\n' "$permissions" | awk -v user="$APP_RABBIT_USER" 'NR>1 && $1==user {print $0}')"
  foreign="$(printf '%s\n' "$permissions" | awk -v user="$APP_RABBIT_USER" 'NR>1 && $1!=user {print $1}')"
  [[ -z "$foreign" ]] || { echo 'Vhost имеет чужие разрешения; ownership не подтверждён'; exit 1; }
  if [[ "$APP_OWNERSHIP_CONFIRMED" != true ]]; then
    echo 'Ownership существующего vhost не подтверждён; provisioning остановлен'; exit 1
  fi
fi
init_args=(init)
if docker volume inspect hr-ats_postgres-data >/dev/null 2>&1; then init_args+=(--database-exists); fi
if $user_exists; then init_args+=(--rabbit-exists); fi
ops "${init_args[@]}"
chmod 600 .env
if ! $vhost_exists; then
  docker exec "$APP_BROKER_CONTAINER" rabbitmqctl add_vhost "$APP_VHOST"
  docker exec "$APP_BROKER_CONTAINER" rabbitmqctl update_vhost_metadata "$APP_VHOST" --description='owner=hr-ats'
fi
if ! $user_exists; then
  # Пароль проходит только по stdin; не в argv, истории shell или логах.
  ops password | docker exec -i "$APP_BROKER_CONTAINER" rabbitmqctl add_user "$APP_RABBIT_USER"
fi
if ! $vhost_exists || ! $user_exists || [[ -z "${project_permissions:-}" ]]; then
  # Metadata owner=hr-ats позволяет восстановить только собственный частичный bootstrap.
  docker exec "$APP_BROKER_CONTAINER" rabbitmqctl set_permissions -p "$APP_VHOST" "$APP_RABBIT_USER" '.*' '.*' '.*'
fi
docker exec "$APP_BROKER_CONTAINER" rabbitmqctl list_permissions -p "$APP_VHOST"
docker run --rm --user "$(id -u):$(id -g)" --network "$APP_SHARED_NETWORK" -v "$PWD:/workspace:ro" hr-ats-ops:local broker-check

compose() {
  # Одинаковый порядок baseline -> private -> process применяется ко всем Compose-операциям.
  docker compose --env-file .env.example --env-file .env "$@"
}
compose config --quiet
if ! docker volume inspect hr-ats_media >/dev/null 2>&1; then
  docker volume create --label com.docker.compose.project=hr-ats --label com.docker.compose.volume=media hr-ats_media >/dev/null
fi
media_owner="$(docker volume inspect --format '{{index .Labels "com.docker.compose.project"}}' hr-ats_media)"
[[ "$media_owner" == hr-ats ]] || { echo 'Media volume не принадлежит проекту; запуск остановлен'; exit 1; }
docker run --rm --user 0 --cap-drop ALL --cap-add CHOWN --cap-add FOWNER --mount type=volume,source=hr-ats_media,target=/app/private-media,volume-nocopy hr-ats-ops:local media-init
old_web="$(docker ps -q --filter label=com.docker.compose.project=hr-ats --filter label=com.docker.compose.service=web)"
rollback_tag=""
old_asr="$(docker ps -q --filter label=com.docker.compose.project=hr-ats --filter label=com.docker.compose.service=asr)"
deployment_changed=false
if [[ -n "$old_web" ]]; then
  rollback_tag="rollback-$(date -u +%Y%m%dT%H%M%S)"
  docker tag "$(docker inspect --format '{{.Image}}' "$old_web")" "hr-ats:$rollback_tag"
  if [[ -n "$old_asr" ]]; then docker tag "$(docker inspect --format '{{.Image}}' "$old_asr")" "hr-ats-asr:$rollback_tag"; fi
  compose run --rm --no-deps backup --once
else
  docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/workspace:ro" hr-ats-ops:local port-check
fi
restore_previous() {
  # Возвращает только сохранённые образы ATS; не трогает volumes, очереди или shared services.
  result=$?
  trap - ERR
  echo 'Обновление ATS остановлено с ошибкой'
  compose logs --tail=100 web worker scheduler || true
  if [[ -n "$rollback_tag" ]] && $deployment_changed; then
    restore_services=(web worker scheduler)
    if [[ -n "$old_asr" ]]; then restore_services+=(asr); else compose --profile asr stop asr || true; fi
    echo 'Восстанавливаем предыдущую версию приложения'
    HR_ATS_IMAGE_TAG="$rollback_tag" compose --profile asr up -d --no-build --no-deps --wait --wait-timeout 180 "${restore_services[@]}" || echo 'Автоматическое восстановление не прошло readiness; проверьте logs'
  elif [[ -n "$rollback_tag" ]]; then
    echo 'Предыдущие контейнеры приложения продолжают работу'
  else
    echo 'Предыдущего развёртывания ATS не было; существующие данные сохранены'
  fi
  exit "$result"
}
trap restore_previous ERR
compose build web backup
app_services=(web worker scheduler backup)
if [[ "$APP_ASR_ENABLED" == true ]]; then
  compose --profile asr build asr
  compose --profile asr run --rm --no-deps --user 0 --cap-add DAC_OVERRIDE --volume hr-ats_asr-models:/models:rw asr python -m core.asr_bootstrap
  app_services+=(asr)
fi
compose up -d --wait --wait-timeout 120 postgres
compose run --rm --no-deps web python manage.py check
compose run --rm --no-deps web python manage.py migrate --noinput
compose run --rm --no-deps web python manage.py bootstrap
deployment_changed=true
compose --profile asr up -d --wait --wait-timeout 240 "${app_services[@]}"
compose exec -T web python -c 'import urllib.request; assert urllib.request.urlopen("http://localhost:8000/health/ready",timeout=5).status==200; assert urllib.request.urlopen("http://localhost:8000/login/",timeout=5).status==200; print("HTTP readiness и форма входа: OK")'
compose ps
trap - ERR
printf 'HR ATS готов. Привязка: %s:%s. Внешнюю достижимость проверяйте с клиентской машины.\n' "$APP_BIND_IP" "$APP_WEB_PORT"
