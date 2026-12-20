#!/bin/sh
set -eu
: "${GITHUB_REPOSITORY:?owner/repo required}"
: "${GITHUB_TOKEN_FILE:?read-only metadata token file required}"
: "${COMPOSE_PROJECT_DIR:?operator Compose directory required}"
: "${COMPOSE_FILE:?operator Compose file required}"
: "${SERVICE_NAME:?dashboard Compose service required}"
: "${HEALTH_URL:?private health URL required}"
: "${IMAGE:?GHCR image name required}"
EXPECTED_IMAGE="ghcr.io/$(printf %s "$GITHUB_REPOSITORY" | cut -d/ -f1 | tr A-Z a-z)/codex-dashboard"
[ "$IMAGE" = "$EXPECTED_IMAGE" ] || { echo "IMAGE must match protected workflow package $EXPECTED_IMAGE" >&2; exit 1; }
TOKEN=$(cat "$GITHUB_TOKEN_FILE")
[ -n "$TOKEN" ] || { echo 'empty metadata token' >&2; exit 1; }
API="https://api.github.com/repos/$GITHUB_REPOSITORY/actions/runs?branch=main&event=push&status=completed&per_page=100"
github_get() { printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github+json"\n' "$TOKEN" | curl --config - --fail --silent --show-error "$1"; }
github_download() { printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github+json"\n' "$TOKEN" | curl --config - --location --fail --silent --show-error --output "$2" "$1"; }
RUN=$(github_get "$API" | jq -er '[.workflow_runs[] | select(.conclusion=="success" and .head_branch=="main" and .path==".github/workflows/dashboard.yml")] | sort_by(.run_number) | last')
RUN_ID=$(printf '%s' "$RUN" | jq -er '.id | numbers')
SHA=$(printf '%s' "$RUN" | jq -er '.head_sha | select(test("^[0-9a-f]{40}$"))')
JOBS=$(github_get "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/runs/$RUN_ID/jobs?per_page=100")
printf '%s' "$JOBS" | jq -e '[.jobs[] | select(.name=="dashboard-image" and .conclusion=="success")] | length == 1' >/dev/null
ARTIFACT=$(github_get "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/runs/$RUN_ID/artifacts?per_page=100" | jq -er '[.artifacts[] | select(.name=="dashboard-image-digest" and .expired==false)] | last')
ARTIFACT_ID=$(printf '%s' "$ARTIFACT" | jq -er '.id | numbers')
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT HUP INT TERM
github_download "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/artifacts/$ARTIFACT_ID/zip" "$TMP/digest.zip"
DIGEST=$(unzip -p "$TMP/digest.zip" dashboard-image-digest.txt | tr -d '\r\n')
printf '%s' "$DIGEST" | grep -Eq '^sha256:[0-9a-f]{64}$'
[ "${DRY_RUN:-0}" = 1 ] && { printf 'verified protected-main release %s@%s\n' "$IMAGE" "$DIGEST"; exit 0; }
cd "$COMPOSE_PROJECT_DIR"
CID=$(docker compose -f "$COMPOSE_FILE" ps -q "$SERVICE_NAME" 2>/dev/null || true)
OLD=""
[ -z "$CID" ] || OLD=$(docker inspect --format '{{.Config.Image}}' "$CID")
docker pull "$IMAGE@$DIGEST"
NEW="$IMAGE@$DIGEST"
docker image inspect "$NEW" >/dev/null
healthy() { i=0; while [ "$i" -lt 12 ]; do if curl --fail --silent --max-time 3 "$HEALTH_URL" >/dev/null; then return 0; fi; i=$((i+1)); sleep 5; done; return 1; }
rollback() {
  if [ -n "$OLD" ]; then
    docker image inspect "$OLD" >/dev/null 2>&1 || return 1
    DASHBOARD_IMAGE="$OLD" docker compose -f "$COMPOSE_FILE" up -d --no-deps "$SERVICE_NAME" || return 1
    healthy
  else
    docker compose -f "$COMPOSE_FILE" rm -sf "$SERVICE_NAME" >/dev/null 2>&1 || true
    return 0
  fi
}
if ! DASHBOARD_IMAGE="$NEW" docker compose -f "$COMPOSE_FILE" up -d --no-deps "$SERVICE_NAME" || ! healthy; then
  rollback || echo 'rollback health verification failed' >&2
  exit 1
fi
