#!/bin/bash
echo "==================================================="
echo "  VIDEO FACTORY AI - MAC SETUP"
echo "==================================================="

# Install python-tk for macOS UI support
if command -v brew &> /dev/null; then
    echo "[0/4] Installing python-tk via Homebrew..."
    brew install python-tk@3.14
fi

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

echo "[1/4] Installing Python requirements..."
pip install -r requirements.txt

echo "[2/4] Installing Playwright browser (Chromium)..."
playwright install chromium

echo "[3/4] Creating directories..."
mkdir -p assets/music assets/characters output temp .browser_data

echo "[4/4] Setup complete!"
echo "==================================================="
echo "To run the app: ./run.sh"
echo "==================================================="
