#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
VENV_DIR="$REPO_DIR/.venv"

echo "==> NetWatch installer"
echo "    repo: $REPO_DIR"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed." >&2
    exit 1
fi

mkdir -p "$BIN_DIR"

if [ ! -d "$VENV_DIR" ]; then
    echo "==> Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
fi

echo "==> Installing NetWatch (editable install)..."
"$VENV_DIR/bin/pip" install --upgrade pip >/dev/null 2>&1
"$VENV_DIR/bin/pip" install -e "$REPO_DIR"

echo "==> Installing launcher to $BIN_DIR..."
cat << LAUNCHER > "$BIN_DIR/netwatch"
#!/usr/bin/env bash
exec "$VENV_DIR/bin/netwatch" "\$@"
LAUNCHER
chmod +x "$BIN_DIR/netwatch"

add_to_path() {
    local rcfile="$1"
    if [ -f "$rcfile" ] && ! grep -q "\.local/bin" "$rcfile"; then
        echo "export PATH=\"\$HOME/.local/bin:\$PATH\"" >> "$rcfile"
        echo "    Added to $rcfile"
    fi
}

echo "==> Setting up PATH..."
add_to_path "$HOME/.bashrc"
add_to_path "$HOME/.zshrc"
add_to_path "$HOME/.profile"

FISH_CONFIG="$HOME/.config/fish/config.fish"
if [ -d "$HOME/.config/fish" ]; then
    mkdir -p "$HOME/.config/fish"
    touch "$FISH_CONFIG"
    if ! grep -q "\.local/bin" "$FISH_CONFIG"; then
        echo "fish_add_path -g \"\$HOME/.local/bin\"" >> "$FISH_CONFIG"
        echo "    Added to $FISH_CONFIG"
    fi
fi

export PATH="$BIN_DIR:$PATH"

echo "==> Verifying installation..."
"$BIN_DIR/netwatch" --version
echo "==> Done."
