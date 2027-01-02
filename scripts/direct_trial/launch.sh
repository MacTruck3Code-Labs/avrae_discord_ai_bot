#!/usr/bin/env bash
# Only the last protected step receives the dedicated environment secret.
set +x
set -euo pipefail
umask 077
key=${TRIAL_KEY:-}
unset TRIAL_KEY
[[ -n "$key" && -z "${RUNNER_DEBUG:-}" && "$RUNNER_ENVIRONMENT" == github-hosted ]]
[[ "$GITHUB_EVENT_NAME" == workflow_dispatch && "$GITHUB_REF" == refs/heads/main ]]
[[ "$GITHUB_REF_PROTECTED" == true && "$GITHUB_RUN_ATTEMPT" == 1 ]]
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ && "$TRIAL_SHA" == "$GITHUB_SHA" && "$GITHUB_WORKFLOW_SHA" == "$GITHUB_SHA" ]]
[[ "$TRIAL_RUN_ID" == "$GITHUB_RUN_ID" && "$TRIAL_ACCOUNT" == dedicated-free-no-byok-v1 ]]
[[ "$(git rev-parse HEAD)" == "$TRIAL_SHA" && -z "$(git status --porcelain)" ]]
image=$(cat "$RUNNER_TEMP/trial-image")
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
current_main() {
    [[ "$(git ls-remote --exit-code origin refs/heads/main)" == "$TRIAL_SHA"$'\trefs/heads/main' ]]
}
current_main
work=$(mktemp -d "$RUNNER_TEMP/avrae.XXXXXXXX")
name="avrae-direct-$GITHUB_RUN_ID"
cleanup() {
    docker rm -f "$name" >/dev/null 2>&1 || true
    rm -f -- "$work/key/llm_api_key" "$work/result"
    rmdir -- "$work/key" "$work"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
mkdir -m 700 "$work/key"
printf '%s' "$key" > "$work/key/llm_api_key"
unset key
chmod 400 "$work/key/llm_api_key"

# Keep GitHub command files, host credentials, caches and the Docker socket outside the container.
timeout 180 docker run --rm --name "$name" --pull=never --log-driver none \
    --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 128 --memory 2g \
    --user "$(id -u):$(id -g)" --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m \
    --mount "type=bind,src=$work/key,dst=/run/secrets,readonly" \
    --mount "type=bind,src=$PWD/tests,dst=/app/tests,readonly" \
    --mount "type=bind,src=$PWD/scripts/direct_trial,dst=/app/scripts/direct_trial,readonly" \
    -e GITHUB_ACTIONS -e GITHUB_REF -e GITHUB_REF_PROTECTED -e GITHUB_RUN_ATTEMPT -e GITHUB_EVENT_NAME \
    -e GITHUB_SHA -e GITHUB_WORKFLOW_SHA -e GITHUB_WORKFLOW_REF -e GITHUB_RUN_ID \
    -e GITHUB_REPOSITORY -e GITHUB_REPOSITORY_ID -e TRIAL_SHA -e TRIAL_RUN_ID -e TRIAL_ACCOUNT \
    --entrypoint python "$image" -B -m scripts.direct_trial.run > "$work/result" 2>/dev/null
current_main
python3 -I -S scripts/direct_trial/evidence.py < "$work/result"
