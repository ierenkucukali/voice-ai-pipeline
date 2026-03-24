#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  Voice AI Pipeline Demo — First-time setup script
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

PYTHON=${PYTHON:-python3}
VENV_DIR=".venv"

echo ""
echo "╔════════════════════════════════════════════╗"
echo "║     Voice AI Pipeline Demo — Setup         ║"
echo "╚════════════════════════════════════════════╝"
echo ""

# ── Check Python version ──────────────────────────────────────────────────────
PY_VERSION=$($PYTHON -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
PY_MAJOR=$(echo $PY_VERSION | cut -d. -f1)
PY_MINOR=$(echo $PY_VERSION | cut -d. -f2)

if [ "$PY_MAJOR" -lt 3 ] || ([ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 11 ]); then
  echo "❌  Python 3.11+ required. Found: $PY_VERSION"
  echo "    Install from https://python.org or use pyenv."
  exit 1
fi

echo "✓  Python $PY_VERSION"

# ── Create virtual environment ────────────────────────────────────────────────
if [ ! -d "$VENV_DIR" ]; then
  echo "→  Creating virtual environment…"
  $PYTHON -m venv "$VENV_DIR"
  echo "✓  Created .venv"
else
  echo "✓  .venv already exists"
fi

# ── Activate and install deps ─────────────────────────────────────────────────
source "$VENV_DIR/bin/activate"
echo "→  Upgrading pip…"
pip install --quiet --upgrade pip

echo "→  Installing dependencies (this may take a moment)…"
pip install --quiet -r requirements.txt
echo "✓  Dependencies installed"

# ── Copy .env if needed ───────────────────────────────────────────────────────
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo ""
  echo "✓  Created .env from .env.example"
  echo ""
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  echo "  ACTION REQUIRED: Edit .env with your API keys"
  echo ""
  echo "  Required:"
  echo "    OPENAI_API_KEY=sk-..."
  echo "    ELEVENLABS_API_KEY=..."
  echo ""
  echo "  Optional (change model/voice):"
  echo "    OPENAI_MODEL=gpt-4o"
  echo "    ELEVENLABS_VOICE_ID=21m00Tcm4TlvDq8ikWAM"
  echo "    WHISPER_MODEL_SIZE=base"
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
else
  echo "✓  .env already exists"
fi

echo ""
echo "✅  Setup complete!"
echo ""
echo "  Next steps:"
echo "    1. Edit .env and add your API keys"
echo "    2. Run: source .venv/bin/activate"
echo "    3. Run: make dev"
echo "    4. Open: http://localhost:8000"
echo ""
