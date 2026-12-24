#!/usr/bin/env sh
# mcp-dj - instalación rápida en Linux / macOS
#   curl -LsSf https://raw.githubusercontent.com/TU_USUARIO/mcp-dj/main/install.sh | sh
set -e
REPO="${MCPDJ_REPO:-TU_USUARIO/mcp-dj}"
BRANCH="${MCPDJ_BRANCH:-main}"
if ! command -v uv >/dev/null 2>&1; then
  echo "Instalando uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
fi
DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo .)"
if [ -f "$DIR/pyproject.toml" ]; then
  uv tool install --python 3.12 --force "mcp-dj[all] @ file://$DIR"
else
  uv tool install --python 3.12 --force "mcp-dj[all] @ https://github.com/$REPO/archive/refs/heads/$BRANCH.zip"
fi
uv tool update-shell >/dev/null 2>&1 || true
PATH="$HOME/.local/bin:$PATH" mcp-dj setup
