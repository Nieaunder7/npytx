#!/usr/bin/env bash
# npytx 서버 시작 스크립트
# 사용법: ./start.sh [PORT]

set -e

PORT=${1:-9100}
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

cd "$SCRIPT_DIR"

# 이미 실행 중이면 알리고 종료
if lsof -ti ":$PORT" &>/dev/null; then
    echo "이미 포트 $PORT 에서 실행 중입니다." >&2
    echo "재시작하려면: pkill -f 'uvicorn main:app' && $0 $PORT" >&2
    exit 1
fi

mkdir -p /tmp/npytx-logs

echo "npytx 서버 시작 (포트 $PORT)..."
exec uvicorn main:app --host 0.0.0.0 --port "$PORT" --log-level warning
