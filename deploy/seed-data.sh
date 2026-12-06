#!/usr/bin/env bash
set -euo pipefail
umask 077

# Install the bundled public-data snapshots and RAG index into the deployment's data/ folder, then
# import, verify and load them with the deployed image. Run from the extracted bundle folder:
#   bash seed-data.sh "$HOME/Documents/ValueFlow"
[[ $# == 1 ]] || { echo 'Usage: seed-data.sh ABSOLUTE_DEPLOY_DIR' >&2; exit 2; }
[[ "$1" == /* && "$1" != / ]] || exit 2
root=$(cd -- "$1" && pwd -P)
bundle=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ -f "$root/.env" && -f "$root/compose.yaml" ]] || {
  echo 'Complete first-start.sh before importing data.' >&2; exit 2;
}
for program in docker flock sha256sum cmp; do command -v "$program" >/dev/null; done
(cd -- "$bundle" && sha256sum --check --quiet files.sha256)
mapfile -t files < <(cut -d' ' -f3- "$bundle/files.sha256")
for name in "${files[@]}"; do
  [[ "$name" == data/* && "$name" != *..* ]] || { echo "Unexpected path $name" >&2; exit 2; }
done

compose=(docker compose --project-name "${VALUEFLOW_PROJECT:-valueflow-server}" --project-directory "$root"
         --env-file "$root/.env" --file "$root/compose.yaml")
database=$("${compose[@]}" ps --quiet db)
[[ -n "$database" ]] || { echo 'Start the ValueFlow database first.' >&2; exit 1; }
owner=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$database")
[[ "$owner" == "$root" ]] || { echo 'Database belongs to another deployment directory.' >&2; exit 1; }
mkdir -p -- "$root/.state" "$root/backups" "$root/data"
exec 9>"$root/.state/deploy.lock"
flock -n 9 || { echo 'Another deployment, data refresh or import is running.' >&2; exit 3; }

# Snapshots already on the server may be newer than this bundle: never replace them. Identical
# files are fine, so a rerun after a failed import continues.
for name in "${files[@]}"; do
  if [[ -e "$root/$name" ]] && ! cmp -s -- "$bundle/$name" "$root/$name"; then
    echo "$name already exists with other content; this bundle is only for a server without it." >&2
    exit 2
  fi
done

backup="$root/backups/before-data-$(date -u +%Y%m%dT%H%M%SZ)-$$.dump"
"${compose[@]}" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$backup.pending"
[[ -s "$backup.pending" ]]
mv -- "$backup.pending" "$backup"
echo "Database backup: $backup"

for name in "${files[@]}"; do
  [[ -e "$root/$name" ]] && continue
  mkdir -p -- "$(dirname -- "$root/$name")"
  cp -- "$bundle/$name" "$root/$name.pending"
  mv -- "$root/$name.pending" "$root/$name"
done
echo "Installed ${#files[@]} files under $root/data"

# Same one-off container as refresh.sh (deployed image, DB network, data/ read-write), with the
# import memory limit of seed.compose.yaml. The API service is not restarted.
run=("${compose[@]}" --file "$bundle/seed.compose.yaml" run --rm --no-deps -T --user "$(id -u):$(id -g)"
     --volume "$root/data:/opt/valueflow/data:rw" api)
"${run[@]}" alembic upgrade head
# Imports and verifies all sources. Without an embedding environment the RAG build steps are
# skipped (no_embed_env); the index built from these same snapshots is loaded next.
"${run[@]}" python -m app.jobs.daily_refresh --skip-refresh --verify
# EPIS (농정원) recipes come only with an index built from them. daily_refresh imports them only
# with --source (a refresh), so import here and map their ingredients before loading the index.
if [[ -f "$bundle/data/raw/recipes/epis_recipes.json" ]]; then
  "${run[@]}" python -m app.jobs.import_epis_recipes --apply
  "${run[@]}" python -m app.jobs.import_epis_recipes --verify
  "${run[@]}" python -m app.jobs.map_recipe_foods --apply
fi
"${run[@]}" python -m app.jobs.load_rag_index --apply
"${run[@]}" python -m app.jobs.load_rag_index --verify
echo 'Public data imported and verified; RAG index loaded (in each chunks entry, loaded should equal in_index).'
