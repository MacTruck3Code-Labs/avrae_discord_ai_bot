#!/usr/bin/env bash
# The runner only interprets this script from protected main. Neither checkout
# carries persisted credentials. Only the container reads Python from the PR.
set -euo pipefail
[[ "$PR_HEAD" =~ ^[0-9a-f]{40}$ && "$(git -C candidate rev-parse HEAD)" == "$PR_HEAD" ]]
if [[ -f main/ai_dm/integrations/chat_api.py ]]; then
    [[ -f candidate/ai_dm/integrations/chat_api.py ]]
fi
docker build --file main/Dockerfile.selfhost --tag m5-keyless main
# Keep stdout away from the runner. A host-side stdlib filter checks the
# candidate return value against the prior protected job's own transcript.
printf '%s' "$STATE" |
    timeout 90 docker run --rm -i --read-only --network none --cap-drop ALL \
        --security-opt no-new-privileges --memory 2g --pids-limit 128 \
        --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m --log-driver none \
        --mount "type=bind,src=$PWD/candidate,dst=/app,readonly" \
        --mount "type=bind,src=$PWD/main/tests,dst=/fixture/tests,readonly" \
        --mount "type=bind,src=$PWD/main/scripts/model_check,dst=/fixture/model_check,readonly" \
        --env PYTHONPATH=/fixture:/app --entrypoint python m5-keyless /fixture/model_check/candidate.py 2>/dev/null |
    python3 -I -S main/scripts/model_check/workflow.py filter
