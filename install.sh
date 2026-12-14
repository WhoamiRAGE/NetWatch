#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

echo "[1/3] Creating virtual environment (.venv)..."
python3 -m venv .venv

echo "[2/3] Installing NetWatch and dependencies..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -e .

mkdir -p "$HOME/.local/bin"
ln -sf "$PROJECT_DIR/.venv/bin/netwatch" "$HOME/.local/bin/netwatch"

echo "[3/3] Installation complete!"
echo "Global command: netwatch (linked to ~/.local/bin/netwatch)"
echo "Fish venv:      source .venv/bin/activate.fish"
echo "Bash/Zsh venv:  source .venv/bin/activate"
