#!/bin/sh
# 启动 NapCat 容器（在 WSL 内以 root 执行）
set -u
LOG=/mnt/d/Code/Synthetic_Dawn/nexus-bot/logs/napcat_run.log
mkdir -p "$(dirname "$LOG")"
exec > "$LOG" 2>&1

DEPLOY=/mnt/d/Code/Synthetic_Dawn/nexus-bot/deploy
cd "$DEPLOY" || exit 1

echo "=== $(date) 启动 NapCat 容器 ==="
docker rm -f napcat >/dev/null 2>&1

ACCOUNT="${NAPCAT_ACCOUNT:-}"
echo "ACCOUNT='$ACCOUNT'"

docker run -d --name napcat --restart=always \
  -e ACCOUNT="$ACCOUNT" \
  -e NAPCAT_GID=0 -e NAPCAT_UID=0 \
  --add-host=host.docker.internal:host-gateway \
  -p 127.0.0.1:6099:6099 \
  -p 127.0.0.1:3000:3000 \
  -p 127.0.0.1:3001:3001 \
  -v "$DEPLOY/napcat/config:/app/napcat/config" \
  -v "$DEPLOY/napcat/qq:/app/.config/QQ" \
  mlikiowa/napcat-docker:latest

sleep 5
echo "--- docker ps ---"
docker ps -a --format "{{.Names}}  {{.Status}}"
echo "--- docker logs (tail 40) ---"
docker logs napcat 2>&1 | tail -40
echo "=== done ==="
