#!/usr/bin/env bash
set -euo pipefail
umask 077

# ValueFlow Scheduled Data Refresh Runner
# Runs public-data refresh inside a one-off API container with shared DB and persisted data.

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ $# -gt 0 && "$1" == /* ]]; then
  root=$1
  shift
else
  root=$script_dir
fi
root=$(cd -- "$root" && pwd -P)

[[ -f "$root/.env" && -f "$root/compose.yaml" ]] || {
  echo "ValueFlow deployment configuration not found in $root." >&2
  exit 2
}

project=${VALUEFLOW_PROJECT:-valueflow-server}
mkdir -p -- "$root/.state" "$root/data/raw" "$root/data/processed"

# Shared deployment / refresh lock to avoid conflicts
exec 9>"$root/.state/deploy.lock"
flock -n 9 || {
  echo "Another deployment or refresh is holding deploy.lock; skipping this run." >&2
  exit 3
}

# Receive an approved key through stdin; never put it in argv or refresh logs.
if [[ "${1:-}" == "--set-mafra-key" ]]; then
  [[ $# == 1 ]] || { echo 'The --set-mafra-key mode does not accept other arguments.' >&2; exit 2; }
  [[ -f "$root/.env" && ! -L "$root/.env" ]] || {
    echo 'Server .env must be a regular file; MAFRA_API_KEY was not changed.' >&2
    exit 1
  }
  mafra_key=
  IFS= read -r mafra_key || [[ -n "$mafra_key" ]]
  [[ "${#mafra_key}" -ge 32 && "${#mafra_key}" -le 512 && "$mafra_key" =~ ^[A-Za-z0-9+/=_-]+$ ]] || {
    echo 'A valid MAFRA_API_KEY is required on stdin.' >&2
    exit 2
  }
  mkdir -p -- "$root/backups"
  backup="$root/backups/before-mafra-key-$(date -u +%Y%m%dT%H%M%SZ)-$$.env"
  cp -p -- "$root/.env" "$backup"
  chmod 600 -- "$backup"
  temporary=$(mktemp "$root/.env.mafra.XXXXXX")
  trap 'rm -f -- "$temporary"' EXIT
  awk '!/^MAFRA_API_KEY=/' "$root/.env" > "$temporary"
  [[ ! -s "$temporary" || "$(tail -c 1 "$temporary" | wc -l)" -eq 1 ]] || printf '\n' >> "$temporary"
  printf 'MAFRA_API_KEY=%s\n' "$mafra_key" >> "$temporary"
  chmod 600 -- "$temporary"
  mv -f -- "$temporary" "$root/.env"
  trap - EXIT
  echo "MAFRA_API_KEY updated; previous server .env backed up to $backup"
  exit 0
fi

compose=(docker compose --project-name "$project" --project-directory "$root" --env-file "$root/.env" --file "$root/compose.yaml")
# Public data keys (from .env) and the import memory limit apply only to this one-off container.
if [[ -f "$root/refresh.compose.yaml" ]]; then
  compose+=(--file "$root/refresh.compose.yaml")
else
  echo "refresh.compose.yaml not found: public data keys are not passed, collection will fail." >&2
fi

# Verify database container is running and healthy
db_container=$("${compose[@]}" ps --quiet db)
[[ -n "$db_container" ]] || {
  echo "ValueFlow database service is not running." >&2
  exit 1
}

# EPIS is deliberately imported without running the general daily_refresh job:
# that job reimports every source even when only one source was collected.
if [[ "${1:-}" == "--epis-only" ]]; then
  [[ $# == 1 ]] || { echo 'The --epis-only mode does not accept other arguments.' >&2; exit 2; }
  [[ -f "$root/refresh.compose.yaml" ]] || {
    echo "refresh.compose.yaml not found: EPIS API keys are not passed." >&2
    exit 1
  }
  owner=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$db_container")
  [[ "$owner" == "$root" ]] || { echo 'Database belongs to another deployment directory.' >&2; exit 1; }

  mkdir -p -- "$root/backups"
  backup="$root/backups/before-epis-recipes-$(date -u +%Y%m%dT%H%M%SZ)-$$.dump"
  "${compose[@]}" exec -T db sh -eu -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner' > "$backup.pending"
  [[ -s "$backup.pending" ]] || { echo 'Database backup is empty; EPIS import stopped.' >&2; exit 1; }
  mv -- "$backup.pending" "$backup"
  echo "Database backup: $backup"

  # Keep the approved source keys inside the one-off refresh container only.
  epis_run=("${compose[@]}" run --rm --no-deps -T
    --user "$(id -u):$(id -g)"
    --volume "$root/data:/opt/valueflow/data:rw"
    api)
  "${epis_run[@]}" python -m agetech_data.refresh --source epis_recipes
  "${epis_run[@]}" python -m app.jobs.import_epis_recipes --apply
  "${epis_run[@]}" python -m app.jobs.import_epis_recipes --verify
  echo 'EPIS import: applied and verified'
  # A re-import gives changed EPIS recipes new revisions. Their ingredient nutrition is stored per
  # revision, so map again (as daily_refresh does after its imports) instead of waiting for the
  # weekly full refresh.
  "${epis_run[@]}" python -m app.jobs.map_recipe_foods --apply
  "${epis_run[@]}" python -m app.jobs.map_recipe_foods --verify
  echo 'Recipe food mapping: applied and verified'
  # EPIS recipes are RAG sources. Rebind the existing index to the new revisions (chunks are matched
  # by the published row hash, so unchanged recipes stay searchable); chunks for new or changed
  # recipe text are built by the next full refresh, which has the embedding preflight.
  if [[ -f "$root/data/processed/rag/manifest.json" && -f "$root/data/processed/rag/rag_chunk.csv" ]]; then
    "${epis_run[@]}" python -m app.jobs.load_rag_index --apply \
      || { echo "RAG index: failed (rag_load)"; exit 4; }
    # --apply exits 0 without switching when the rebound version was active before (rollback);
    # --verify reports that the active version does not match the published rows.
    "${epis_run[@]}" python -m app.jobs.load_rag_index --verify \
      || { echo "RAG index: failed (rag_load_verify)"; exit 4; }
    echo 'RAG index: existing index rebound (new EPIS text is indexed by the next full refresh)'
  else
    echo 'RAG index: not rebuilt (no index files to rebind)'
  fi
  exit 0
fi

# Run daily_refresh in a one-off API container
# -T ensures non-interactive execution for cron / CI
api_run=("${compose[@]}" run --rm --no-deps -T
  --user "$(id -u):$(id -g)"
  --volume "$root/data:/opt/valueflow/data:rw"
  api)
status=0
refresh_started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
"${api_run[@]}" python -m app.jobs.daily_refresh "$@" || status=$?

# RAG search index. The API image has no embedding model, so daily_refresh skips its rag_index step
# (no_embed_env). Build the index in the embedding image (same model and security limits as the
# running query worker, as a one-off container) and load it from the API image. Only chunks whose text
# changed are embedded; the rest reuse earlier vectors (embed cache, or rag_chunk.csv on first use).
# Every "RAG index:" line below is read by .github/workflows/data-refresh.yml.
dry_run=false
verify=false
for arg in "$@"; do
  case "$arg" in
    --dry-run) dry_run=true ;;
    --verify) verify=true ;;
  esac
done
if (( status != 0 )); then
  echo "RAG index: not rebuilt (refresh failed with exit $status)"
  exit "$status"
fi
if [[ $dry_run == true ]]; then
  echo "RAG index: not rebuilt (dry run)"
  exit 0
fi
rag_compose=(docker compose --project-name "$project" --project-directory "$root" --env-file "$root/.env" --file "$root/compose.yaml" --profile rag)
if [[ -z "$("${rag_compose[@]}" ps --status running --quiet embedding)" ]]; then
  echo "RAG index: not rebuilt (embedding service is not running)"
  exit 0
fi
preflight=0
"${api_run[@]}" python -m app.jobs.daily_refresh --rag-preflight --not-before "$refresh_started" || preflight=$?
if (( preflight == 3 )); then
  echo "RAG index: not rebuilt (inputs not ready)"
  exit 0
elif (( preflight != 0 )); then
  echo "RAG index: failed (input preflight)"
  exit 4
fi
# The embedding image is built by hand and keeps the agetech_data it was built with (2026-11-26).
# Index with the data package of the deployed API image (current main) instead, mounted read-only
# over the baked copy: the embedding image only supplies torch and the model.
code="$root/.state/rag-code"
rm -rf -- "$code"
mkdir -p -- "$code"
"${api_run[@]}" tar -C /opt/valueflow/src/data -cf - agetech_data | tar -C "$code" -xf - \
  || { echo "RAG index: failed (copy_code)"; exit 4; }
embed_run=("${rag_compose[@]}" run --rm --no-deps -T
  --user "$(id -u):$(id -g)"
  --env HOME=/tmp --env HF_HUB_OFFLINE=1
  --volume "$root/data:/opt/valueflow/data:rw"
  --volume "$code/agetech_data:/opt/valueflow/src/data/agetech_data:ro"
  embedding)
rag_steps=(
  "rag_index:embed:python -m agetech_data.rag.index --threads 2 --batch-size 8"
  "rag_export:embed:python -m agetech_data.rag.export"
  "rag_load:api:python -m app.jobs.load_rag_index --apply"
)
if [[ $verify == true ]]; then
  rag_steps+=("rag_load_verify:api:python -m app.jobs.load_rag_index --verify")
fi
for entry in "${rag_steps[@]}"; do
  IFS=: read -r name runtime command <<< "$entry"
  read -r -a argv <<< "$command"
  if [[ $runtime == embed ]]; then
    "${embed_run[@]}" "${argv[@]}" || { echo "RAG index: failed ($name)"; exit 4; }
  else
    "${api_run[@]}" "${argv[@]}" || { echo "RAG index: failed ($name)"; exit 4; }
  fi
done
echo "RAG index: rebuilt"
