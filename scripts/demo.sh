#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
export APP_MODE=demo DATABASE_URL=sqlite:///./demo.db APP_ORIGIN=http://127.0.0.1:8000
python -m app.setup --demo
exec uvicorn app.main:app --host 127.0.0.1 --port 8000
