#!/usr/bin/env bash
# The runner only interprets this script from protected main. Neither checkout
# carries persisted credentials. Only the container reads Python from the PR.
set -euo pipefail
[[ "$PR_HEAD" =~ ^[0-9a-f]{40}$ && "$(git -C candidate rev-parse HEAD)" == "$PR_HEAD" ]]
docker build --file main/Dockerfile.selfhost --tag m5-keyless main
# Discard stderr. Bound stdout and accept a single digest or stage bitmap.
# Mount the main test harness separately ahead of the candidate's import root.
result=$(
    printf '%s' "${TURNS:-}" |
        timeout 90 docker run --rm -i --read-only --network none --cap-drop ALL \
            --security-opt no-new-privileges --memory 2g --pids-limit 128 \
            --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m --log-driver none \
            --mount "type=bind,src=$PWD/candidate,dst=/app,readonly" \
            --mount "type=bind,src=$PWD/main/tests,dst=/fixture/tests,readonly" \
            --mount "type=bind,src=$PWD/main/scripts/model_check,dst=/fixture/model_check,readonly" \
            --env PYTHONPATH=/fixture:/app --entrypoint python m5-keyless /fixture/model_check/candidate.py 2>/dev/null |
        head -c 128
)
if [[ -z "${TURNS:-}" && "$result" =~ ^[0-9a-f]{64}$ ]]; then
    echo "probe=$result" >> "$GITHUB_OUTPUT"
elif [[ -n "${TURNS:-}" && "$result" =~ ^([01]{5}|mismatch)$ ]]; then
    echo "stages=$result" >> "$GITHUB_OUTPUT"
else
    exit 1
fi
