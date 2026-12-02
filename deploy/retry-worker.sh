#!/usr/bin/env bash
set -euo pipefail
umask 077
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root=${1:-$script_dir}
action=${2:-start}
[[ "$root" == /* && "$root" != / && "$action" =~ ^(start|stop|status)$ ]] || exit 2
root=$(cd -- "$root" && pwd -P)
[[ -f "$root/.env" && -f "$root/compose.yaml" && -f "$root/retry.compose.yaml" && ! -L "$root/.env" ]] || exit 2
project=${VALUEFLOW_PROJECT:-valueflow-server}
[[ "$project" =~ ^valueflow[-a-z0-9]*$ ]] || exit 2
export VALUEFLOW_RETRY_ROOT="$root" VALUEFLOW_RETRY_UID="$(id -u)" VALUEFLOW_RETRY_GID="$(id -g)"
compose=(docker compose --project-name "$project" --project-directory "$root" --env-file "$root/.env" --file "$root/compose.yaml" --file "$root/retry.compose.yaml" --profile data-retry)
if [[ "$action" == status ]]; then
  "${compose[@]}" ps retry-worker
  exit
fi
mkdir -p -- "$root/.state" "$root/data/raw" "$root/data/processed"
exec 9>"$root/.state/deploy.lock"
flock -n 9 || { echo 'A deployment or refresh holds the shared lock; try again later.' >&2; exit 3; }
# Check the Compose project owner before touching any existing container.
for container in $(docker ps --all --quiet --filter "label=com.docker.compose.project=$project"); do
  owner=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$container")
  [[ "$owner" == "$root" ]] || { echo 'Compose project belongs to another directory.' >&2; exit 1; }
done
if [[ "$action" == stop ]]; then
  "${compose[@]}" stop retry-worker
else
  "${compose[@]}" run --rm --no-deps -T retry-worker python -m app.jobs.retry_worker --check-config
  "${compose[@]}" up --detach --no-deps --force-recreate retry-worker
fi
