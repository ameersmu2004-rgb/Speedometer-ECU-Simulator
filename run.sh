#!/bin/bash
# run.sh — Launch the Speedometer ECU Simulator

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo ""
echo "  ◈  SPEEDOMETER ECU SIMULATOR"
echo "  ─────────────────────────────────"
echo ""

# Python check
if ! command -v python3 &>/dev/null; then
    echo "  [ERROR] python3 not found. Install with: sudo apt install python3"
    exit 1
fi

# Dependency check + install
echo "  Checking dependencies..."

MISSING=""
python3 -c "import tkinter" 2>/dev/null || MISSING="$MISSING python3-tk"
python3 -c "import can"     2>/dev/null || MISSING="$MISSING python-can"

if [ -n "$MISSING" ]; then
    echo "  Installing:$MISSING"
    sudo apt-get update -qq 2>/dev/null || true
    for pkg in $MISSING; do
        case "$pkg" in
            python3-tk)
                sudo apt-get install -y python3-tk 2>/dev/null || pip3 install tk --break-system-packages 2>/dev/null || true
                ;;
            python-can)
                pip3 install python-can --break-system-packages 2>/dev/null || pip install python-can 2>/dev/null || true
                ;;
        esac
    done
fi

# Virtual CAN setup (non-fatal if unavailable)
if command -v ip &>/dev/null; then
    if ! ip link show vcan0 &>/dev/null; then
        echo "  Setting up virtual CAN (vcan0)..."
        sudo modprobe vcan 2>/dev/null || true
        sudo ip link add dev vcan0 type vcan 2>/dev/null || true
        sudo ip link set up vcan0 2>/dev/null || true
    else
        echo "  vcan0 already active"
    fi
fi

mkdir -p logs

echo "  Launching Speedometer ECU Simulator..."
echo ""

python3 main_speedo.py "$@"
