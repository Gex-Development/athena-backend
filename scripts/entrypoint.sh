#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "chill" ]]; then
    python -c "from athena.config.settings import get_settings; get_settings()"
    exec sleep infinity
fi

if [[ "${1:-}" == "uvicorn" ]]; then
    alembic upgrade head
fi

exec "$@"
