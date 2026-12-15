#!/usr/bin/env bash
# Lightpanda URL→Markdown 服务安装脚本（Linux / macOS）
# 用法: ./install.sh [--force]
# 环境变量: LIGHTPANDA_VERSION（默认 1.0.9）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIGHTPANDA_VERSION="${LIGHTPANDA_VERSION:-1.0.9}"
BIN_DIR="$ROOT/bin"
BIN="$BIN_DIR/lightpanda"
FORCE=0
PORT="${PORT:-9710}"

case "${1:-}" in
  --force) FORCE=1 ;;
  --help|-h)
    echo "用法: $0 [--force]"
    echo "  --force   重新下载 lightpanda 二进制（即使已存在）"
    echo "环境变量: LIGHTPANDA_VERSION=<tag>（默认 1.0.9）"
    exit 0
    ;;
  "") ;;
  *) echo "未知参数: $1（--help 查看用法）" >&2; exit 1 ;;
esac

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m错误:\033[0m %s\n' "$*" >&2; exit 1; }

command -v curl >/dev/null 2>&1 || die "需要 curl，请先安装 curl"

OS=""
ARCH=""
case "$(uname -s)" in
  Linux) OS="linux" ;;
  Darwin) OS="macos" ;;
  *) die "不支持的系统: $(uname -s)（仅支持 Linux / macOS）" ;;
esac
case "$(uname -m)" in
  x86_64|amd64) ARCH="x86_64" ;;
  arm64|aarch64) ARCH="aarch64" ;;
  *) die "不支持的架构: $(uname -m)" ;;
esac

install_binary() {
  mkdir -p "$BIN_DIR"
  if [ "$FORCE" = 0 ] && [ -x "$BIN" ] && "$BIN" version >/dev/null 2>&1; then
    log "lightpanda 已存在: $("$BIN" version)"
    return 0
  fi

  local url="https://github.com/lightpanda-io/browser/releases/download/${LIGHTPANDA_VERSION}/lightpanda-${ARCH}-${OS}"
  local tmp="$BIN.tmp.$$"
  log "下载 lightpanda ${LIGHTPANDA_VERSION}（${ARCH}-${OS}）..."
  # 先写临时文件并校验，失败时绝不覆盖已有二进制
  if ! curl -fsSL -o "$tmp" "$url"; then
    rm -f "$tmp"
    die "下载失败: $url"
  fi
  chmod +x "$tmp"
  if ! "$tmp" version >/dev/null 2>&1; then
    rm -f "$tmp"
    die "下载的文件无法执行（架构不匹配或文件损坏）: $url"
  fi
  mv -f "$tmp" "$BIN"
  log "已安装: $("$BIN" version)"
}

ensure_uv() {
  if command -v uv >/dev/null 2>&1; then
    log "uv 已安装: $(uv --version)"
    return 0
  fi
  log "未找到 uv，安装 uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null 2>&1 || die "uv 安装失败，请手动安装: https://docs.astral.sh/uv/"
  log "uv 已安装: $(uv --version)"
}

sync_deps() {
  cd "$ROOT"
  log "安装 Python 依赖（uv sync，创建/更新 .venv）..."
  uv sync -q
  "$ROOT/.venv/bin/python" -c "import fastapi, uvicorn" \
    || die ".venv 依赖异常，请检查 uv sync 输出"
}

verify() {
  log "验证服务..."
  if curl --noproxy '*' -fsS -m 3 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
    log "检测到 ${PORT} 端口已有服务在运行，跳过临时启动验证"
    return 0
  fi

  local logfile pid i
  logfile="$(mktemp)"
  "$ROOT/.venv/bin/python" -m uvicorn app.server:app \
    --host 127.0.0.1 --port "$PORT" --log-level warning >"$logfile" 2>&1 &
  pid=$!
  # 无论成功失败都清理临时进程
  trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; rm -f "$logfile"' EXIT

  for i in $(seq 1 50); do
    if curl --noproxy '*' -fsS -m 1 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.2
  done
  if ! curl --noproxy '*' -fsS -m 3 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
    cat "$logfile" >&2
    die "服务启动验证失败"
  fi

  if curl --noproxy '*' -fsS -m 30 -X POST "http://127.0.0.1:${PORT}/convert" \
      -H 'Content-Type: application/json' \
      -d '{"url":"https://example.com"}' | grep -q '"markdown"'; then
    log "URL → Markdown 抓取验证通过"
  else
    die "示例抓取失败（如为境外站点受限，请检查代理环境）"
  fi

  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  rm -f "$logfile"
  trap - EXIT
}

log "安装目录: $ROOT（平台: ${OS}-${ARCH}）"
install_binary
ensure_uv
sync_deps
verify

cat <<EOF

安装完成。

启动服务（前台）:
  cd $ROOT && .venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port $PORT

后台常驻（Linux systemd）见 README「部署」章节（本脚本不修改系统服务）。
EOF
