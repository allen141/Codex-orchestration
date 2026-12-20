#!/bin/sh
# Host-side fail-closed updater. Requires curl, jq, docker, and the existing operator Compose project.
set -eu
: "${GITHUB_REPOSITORY:?owner/repo required}"
: "${GITHUB_TOKEN_FILE:?read-only token file required}"
: "${COMPOSE_PROJECT_DIR:?operator Compose directory required}"
: "${COMPOSE_FILE:?operator Compose file required}"
: "${SERVICE_NAME:?dashboard service name required}"
: "${HEALTH_URL:?private dashboard health URL required}"
: "${IMAGE:?GHCR image name required}"
TOKEN=$(cat "$GITHUB_TOKEN_FILE")
[ -n "$TOKEN" ] || { echo 'empty metadata token' >&2; exit 1; }
API="https://api.github.com/repos/$GITHUB_REPOSITORY/actions/runs?branch=main&event=push&status=completed&per_page=100"
RUN=$(curl --fail --silent --show-error -H "Authorization: Bearer $TOKEN" -H 'Accept: application/vnd.github+json' "$API" | jq -er '[.workflow_runs[] | select(.conclusion=="success" and .head_branch=="main" and (.name=="Dashboard"))] | sort_by(.run_number) | last')
SHA=$(printf '%s' "$RUN" | jq -er '.head_sha | select(test("^[0-9a-f]{40}$"))')
[ "${DRY_RUN:-0}" = 1 ] && { printf 'verified release candidate %s:%s\n' "$IMAGE" "$SHA"; exit 0; }
OLD=$(docker inspect --format '{{.Image}}' "$SERVICE_NAME" 2>/dev/null || true)
docker pull "$IMAGE:$SHA"
NEW=$(docker image inspect --format '{{index .RepoDigests 0}}' "$IMAGE:$SHA")
[ -n "$NEW" ] || { echo 'image digest unavailable' >&2; exit 1; }
export DASHBOARD_IMAGE="$NEW"
if ! (cd "$COMPOSE_PROJECT_DIR" && docker compose -f "$COMPOSE_FILE" up -d --no-deps "$SERVICE_NAME"); then
  [ -n "$OLD" ] && docker image inspect "$OLD" >/dev/null 2>&1 && DASHBOARD_IMAGE="$OLD" docker compose -f "$COMPOSE_FILE" up -d --no-deps "$SERVICE_NAME" || true
  exit 1
fi
i=0
while [ "$i" -lt 12 ]; do
  if curl --fail --silent --max-time 3 "$HEALTH_URL" >/dev/null; then exit 0; fi
  i=$((i+1)); sleep 5
done
if [ -n "$OLD" ] && docker image inspect "$OLD" >/dev/null 2>&1; then
  DASHBOARD_IMAGE="$OLD" docker compose -f "$COMPOSE_FILE" up -d --no-deps "$SERVICE_NAME"
fi
echo 'health check failed; attempted rollback to previous image' >&2
exit 1
