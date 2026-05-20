#!/bin/bash
echo "==================================================="
echo "  VIDEO FACTORY AI - MAC SETUP"
echo "==================================================="
echo ""

# ── Find the best Python (need Tk 9.0+ for dark mode) ──
PYTHON=""
for candidate in python3.13 python3.14 python3.12; do
    if command -v "$candidate" &> /dev/null; then
        PYTHON="$candidate"
        break
    fi
done

# Fallback: install via Homebrew if no modern Python found
if [ -z "$PYTHON" ]; then
    if command -v brew &> /dev/null; then
        echo "[0/4] Installing Python 3.13 via Homebrew (required for Tk 9.0 dark mode)..."
        brew install python@3.13 python-tk@3.13
        PYTHON="python3.13"
    else
        echo "⚠  No Python 3.12+ found. Install Homebrew first: https://brew.sh"
        echo "   Then run: brew install python@3.13 python-tk@3.13"
        exit 1
    fi
fi

echo "Using: $PYTHON ($($PYTHON --version 2>&1))"
echo ""

# ── Create virtual environment ──
echo "[1/5] Creating virtual environment..."
if [ -d ".venv" ]; then
    echo "  Removing old .venv..."
    rm -rf .venv
fi
$PYTHON -m venv .venv
source .venv/bin/activate

echo "[2/5] Installing Python requirements..."
pip install --upgrade pip -q
pip install -r requirements.txt

echo "[3/5] Installing Playwright browser (Chromium)..."
playwright install chromium

echo "[4/5] Creating directories..."
mkdir -p assets/music assets/characters output temp .browser_data

# ── Verify Tk version ──
TK_VER=$(python -c "import tkinter; r=tkinter.Tk(); r.withdraw(); print(r.tk.call('info','patchlevel')); r.destroy()" 2>/dev/null)
echo ""
echo "[5/5] Tk version: $TK_VER"
if [[ "$TK_VER" == 8.5* ]]; then
    echo "  ⚠  Tk $TK_VER detected — dark mode will NOT work!"
    echo "  →  Install: brew install python@3.13 python-tk@3.13"
    echo "  →  Then re-run this setup script."
else
    echo "  ✓  Tk $TK_VER — dark mode supported!"
fi

echo ""
echo "==================================================="
echo "  ✓ Setup complete!"
echo "  To run: bash run.sh"
echo "==================================================="
