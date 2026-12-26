#!/bin/sh
# free-token-manager 一键安装：把 ftm 装到 ~/.local/bin，装完直接敲 ftm。
# 用法：curl -fsSL https://raw.githubusercontent.com/mai-senpai-1202/free-token-manager/main/install.sh | sh
set -eu

RAW="https://raw.githubusercontent.com/mai-senpai-1202/free-token-manager/main/ftm.py"
BIN_DIR="${FTM_BIN_DIR:-$HOME/.local/bin}"
TARGET="$BIN_DIR/ftm"

command -v python3 >/dev/null 2>&1 || {
  echo "需要 Python 3.8+，请先安装 python3 再运行本脚本。" >&2
  exit 1
}

mkdir -p "$BIN_DIR"

# 仓库里直接跑时优先用同目录的 ftm.py（离线也能装）；否则从 GitHub 下载
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || echo "")
if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/ftm.py" ] && [ "$SCRIPT_DIR/ftm.py" != "$TARGET" ]; then
  cp "$SCRIPT_DIR/ftm.py" "$TARGET"
else
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$RAW" -o "$TARGET.tmp"
  elif command -v wget >/dev/null 2>&1; then
    wget -qO "$TARGET.tmp" "$RAW"
  else
    echo "需要 curl 或 wget 才能下载。" >&2
    exit 1
  fi
  mv "$TARGET.tmp" "$TARGET"
fi
chmod +x "$TARGET"

echo "已安装：$TARGET"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    echo "注意：$BIN_DIR 还不在 PATH 里，把下面这行加进 ~/.bashrc 或 ~/.zshrc 后重开终端："
    echo "  export PATH=\"$BIN_DIR:\$PATH\""
    ;;
esac
echo "下一步：ftm init 生成配置（在 ~/.config/free-token-manager/config.json），填好 api_key 后 ftm list"
