#!/usr/bin/env bash
#
# Load .env and run manage.py with the project's virtual environment.
#
# Usage:
#   ./dev.sh
#   ./dev.sh migrate
#   ./dev.sh test mainapp
#
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR" && pwd)"
cd "$PROJECT_ROOT"

VENV_ROOT="${VENV_PATH:-$PROJECT_ROOT/.venv}"

if [[ -x "$VENV_ROOT/bin/python" ]]; then
    VENV_PYTHON="$VENV_ROOT/bin/python"
elif [[ -x "$VENV_ROOT/Scripts/python.exe" ]]; then
    VENV_PYTHON="$VENV_ROOT/Scripts/python.exe"
else
    cat >&2 <<EOF
[dev] No project virtual environment found at '$VENV_ROOT'.
[dev] Create it with 'uv sync' (recommended), then re-run this script.
[dev] Or create a venv and install the dependencies from pyproject.toml.
EOF
    exit 1
fi

ENV_FILE="$PROJECT_ROOT/.env"
if [[ -f "$ENV_FILE" ]]; then
    set -a
    # Strip CRLF endings so a .env created on Windows still sources cleanly.
    # shellcheck disable=SC1090
    source <(sed 's/\r$//' "$ENV_FILE")
    set +a
    echo "[dev] Loaded environment from $ENV_FILE"
else
    echo "[dev] Warning: no .env file found. Copy .env.example to .env." >&2
fi

if [[ $# -eq 0 ]]; then
    set -- runserver
fi

echo "[dev] Python: $VENV_PYTHON"
echo "[dev] Command: manage.py $*"
exec "$VENV_PYTHON" manage.py "$@"
