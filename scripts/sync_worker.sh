#!/bin/sh
# 同步 core/ 与 output/*.yaml（含 .anchor.yaml）到 worker 目录
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
WORKER_DIR="$ROOT/cloudflare/worker/cf-clash-config"

rm -rf "$WORKER_DIR/src/core" "$WORKER_DIR/assets"
# core 必须放在入口文件同目录（src/）下：Python 模块解析相对入口目录
cp -R "$ROOT/core" "$WORKER_DIR/src/core"
mkdir -p "$WORKER_DIR/assets"
cp "$ROOT"/output/*.yaml "$WORKER_DIR/assets/"
if [ -f "$ROOT/output/traffic.json" ]; then
  cp "$ROOT/output/traffic.json" "$WORKER_DIR/assets/"
fi
echo "src/core 与 assets/ 已同步到 $WORKER_DIR"
