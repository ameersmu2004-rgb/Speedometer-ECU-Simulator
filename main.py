#!/usr/bin/env python3
# main.py — Entry point for the Speedometer ECU Simulator

import sys
import tkinter as tk

# Logging must be initialised before any other project import
try:
    from logger import ECULogger as _ECULogger
    _log = _ECULogger("main")
except ImportError:
    class _FakeLog:
        def __getattr__(self, _): return lambda *a, **k: None
    _log = _FakeLog()


def _install_excepthook():
    """Redirect unhandled top-level exceptions to the ECU error log."""
    orig = sys.excepthook
    def _hook(et, ev, tb):
        import traceback
        tb_str = "".join(traceback.format_exception(et, ev, tb))
        _log.error(f"[UNHANDLED] {et.__name__}: {ev}\n{tb_str}")
        orig(et, ev, tb)
    sys.excepthook = _hook


from speedo_gui import SpeedoGUI


if __name__ == "__main__":
    _install_excepthook()
    _log.info("[SYSTEM] Speedometer ECU Simulator starting")

    root = tk.Tk()
    app  = SpeedoGUI(root)

    try:
        _log.info("[SYSTEM] Entering Tk main loop")
        root.mainloop()
    except KeyboardInterrupt:
        _log.info("[SYSTEM] KeyboardInterrupt — shutting down")
    finally:
        _log.info("[SYSTEM] Speedometer ECU Simulator exited")
