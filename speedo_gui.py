# speedo_gui.py — Futuristic Speedometer ECU Simulator GUI
# Aesthetic: Holographic HUD × Automotive Racing Telemetry × Cyberpunk Dashboard
# All animations via root.after() — zero blocking threads in UI

import time
import os
import math
import threading
import tkinter as tk
from tkinter import ttk, filedialog
import can

from speedo_ecu import SpeedoECU
from speedo_state import SpeedoState

try:
    from vulnerability_config import VulnerabilityConfig
    from vulnerability_engine import VulnerabilityEngine
    VULN_AVAILABLE = True
except ImportError:
    VULN_AVAILABLE = False

try:
    from logger import ECULogger
    _elog = ECULogger("speedo_gui")
except ImportError:
    class _FakeLog:
        def __getattr__(self, _): return lambda *a, **k: None
    _elog = _FakeLog()

try:
    from isotp_server import ISOTPServer
    from config import INTERFACE, ECU_RX_ID, ECU_TX_ID, VULN_JSON_PATH
    ISOTP_AVAILABLE = True
except Exception:
    ISOTP_AVAILABLE = False

# ═══════════════════════════════════════════════════════════════════════════════
# COLOUR PALETTE — Holographic Teal / Cyan on Deep Space Black
# ═══════════════════════════════════════════════════════════════════════════════
C = {
    # Backgrounds
    "bg":           "#080C10",   # deep space black
    "bg2":          "#0C1218",   # panel bg
    "bg3":          "#111820",   # widget surface
    "bg4":          "#161E28",   # raised panel
    "border":       "#1A2535",
    "border_hi":    "#243040",

    # Primary — Holographic Teal/Cyan
    "teal":         "#00E5CC",
    "teal_dim":     "#007A6E",
    "teal_lo":      "#003A34",
    "cyan":         "#00CFFF",
    "cyan_dim":     "#006680",

    # Speed / RPM accent — Electric Blue
    "blue":         "#0090FF",
    "blue_dim":     "#003866",
    "blue_lo":      "#001833",

    # Warning — Amber
    "amber":        "#FFAA00",
    "amber_dim":    "#7A5000",
    "amber_lo":     "#3A2500",

    # Danger — Red
    "red":          "#FF3333",
    "red_dim":      "#7A0000",
    "red_lo":       "#330000",

    # RPM zones
    "rpm_safe":     "#00E5CC",
    "rpm_mid":      "#FFAA00",
    "rpm_danger":   "#FF3333",

    # Text
    "white":        "#F0F8FF",
    "mid":          "#6A8FA0",
    "dim":          "#3A5060",

    # Fonts
    "font_main":    "Consolas",
    "font_hud":     "Consolas",
    "font_speed":   "Consolas",
}

GEAR_LABELS = {0: "N", 9: "R", 10: "P"}
SIM_MODE_COLORS = {
    "parked":       C["mid"],
    "accelerating": C["teal"],
    "cruising":     C["cyan"],
    "braking":      C["amber"],
}


# ═══════════════════════════════════════════════════════════════════════════════
# ANIMATION ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

class Animator:
    def __init__(self, root):
        self.root = root
        self._tasks = []
        self._running = True
        self._tick()

    def _tick(self):
        if not self._running:
            return
        now = time.monotonic()
        for t in list(self._tasks):
            if now >= t["next"]:
                try:
                    keep = t["fn"]()
                except Exception:
                    keep = False
                if keep is False:
                    self._tasks.remove(t)
                else:
                    t["next"] = now + t["interval"]
        self.root.after(16, self._tick)

    def repeat(self, interval_ms, fn):
        task = {"fn": fn, "interval": interval_ms / 1000, "next": time.monotonic()}
        self._tasks.append(task)
        return task

    def once(self, delay_ms, fn):
        def _w():
            fn()
            return False
        self.repeat(delay_ms, _w)

    def cancel(self, task):
        if task in self._tasks:
            self._tasks.remove(task)

    def stop(self):
        self._running = False


# ═══════════════════════════════════════════════════════════════════════════════
# SPEEDOMETER DIAL — The centrepiece
# ═══════════════════════════════════════════════════════════════════════════════

class SpeedometerDial(tk.Canvas):
    """
    Futuristic analogue speedometer dial.
    • Arc background with zone shading
    • Smooth animated needle with glow
    • Digital speed readout in centre
    • RPM arc ring on outer edge
    • Gear indicator
    """

    DIAL_SIZE = 380
    CX = DIAL_SIZE // 2
    CY = DIAL_SIZE // 2 + 10
    RADIUS_OUTER = 165
    RADIUS_INNER = 130
    RADIUS_TICK  = 155
    RADIUS_LABEL = 118

    MAX_SPEED = 300
    START_ANGLE = 220    # degrees (counterclockwise from 3 o'clock, tkinter style)
    SWEEP_ANGLE = 260    # total sweep

    MAX_RPM = 8000

    def __init__(self, parent, **kw):
        super().__init__(parent,
                         width=self.DIAL_SIZE, height=self.DIAL_SIZE + 20,
                         bg=C["bg"], bd=0, highlightthickness=0, **kw)
        self._speed = 0.0
        self._speed_display = 0.0   # smoothed display value
        self._rpm = 800.0
        self._rpm_display = 800.0
        self._gear = 0
        self._warning = False
        self._phase = 0.0

        self._build_static()

    # ------------------------------------------------------------------
    def _build_static(self):
        """Draw all non-animated elements once."""
        cx, cy = self.CX, self.CY
        D = self.DIAL_SIZE

        # ── Outer glow ring (gradient-faked with multiple arcs) ──────
        for i in range(12, 0, -1):
            alpha = i / 12
            r = self.RADIUS_OUTER + 8 + i
            col = self._blend(C["bg"], C["teal_lo"], alpha * 0.15)
            self.create_oval(cx-r, cy-r, cx+r, cy+r,
                             outline=col, fill="", width=1)

        # ── Speed zone arcs (background) ────────────────────────────
        # Green zone 0–120
        self._draw_arc_zone(0, 120, C["teal_lo"], width=12, radius_offset=0)
        # Amber zone 120–200
        self._draw_arc_zone(120, 200, C["amber_lo"], width=12, radius_offset=0)
        # Red zone 200–300
        self._draw_arc_zone(200, 300, C["red_lo"], width=12, radius_offset=0)

        # ── Outer border ring ────────────────────────────────────────
        r = self.RADIUS_OUTER + 4
        self.create_oval(cx-r, cy-r, cx+r, cy+r,
                         outline=C["border_hi"], fill="", width=1)

        # ── Tick marks + labels ──────────────────────────────────────
        for spd in range(0, 301, 10):
            angle_deg = self._speed_to_angle(spd)
            angle_rad = math.radians(angle_deg)
            is_major = (spd % 20 == 0)
            r_outer = self.RADIUS_TICK
            r_inner = self.RADIUS_TICK - (12 if is_major else 6)
            x1 = cx + r_outer * math.cos(angle_rad)
            y1 = cy - r_outer * math.sin(angle_rad)
            x2 = cx + r_inner * math.cos(angle_rad)
            y2 = cy - r_inner * math.sin(angle_rad)
            col = C["teal_dim"] if spd <= 120 else (C["amber_dim"] if spd <= 200 else C["red_dim"])
            self.create_line(x1, y1, x2, y2,
                             fill=col if not is_major else self._brighten(col),
                             width=2 if is_major else 1)
            if is_major and spd % 40 == 0:
                rl = self.RADIUS_LABEL
                xl = cx + rl * math.cos(angle_rad)
                yl = cy - rl * math.sin(angle_rad)
                self.create_text(xl, yl, text=str(spd),
                                 fill=C["mid"], font=(C["font_hud"], 9, "bold"))

        # ── Inner circle (dark face) ─────────────────────────────────
        ri = self.RADIUS_INNER - 5
        self.create_oval(cx-ri, cy-ri, cx+ri, cy+ri,
                         fill=C["bg2"], outline=C["border"], width=1)

        # ── Decorative inner rings ───────────────────────────────────
        for r_off, col, w in [(ri-5, C["border_hi"], 1), (ri-12, C["border"], 1)]:
            r2 = ri - r_off + r_off
            self.create_oval(cx-r2, cy-r2, cx+r2, cy+r2,
                             outline=col, fill="", width=w)

        # Small teal inner ring
        r3 = ri - 15
        self.create_oval(cx-r3, cy-r3, cx+r3, cy+r3,
                         outline=C["teal_lo"], fill="", width=1)

        # ── Centre decorative dot ────────────────────────────────────
        for sz, col in [(10, C["teal_lo"]), (6, C["teal_dim"]), (3, C["teal"])]:
            self.create_oval(cx-sz, cy-sz, cx+sz, cy+sz,
                             fill=col, outline="")

        # ── RPM arc ring (dynamic — placeholder, drawn in update) ────
        self._rpm_arc_id = self.create_arc(
            cx - (self.RADIUS_OUTER+2), cy - (self.RADIUS_OUTER+2),
            cx + (self.RADIUS_OUTER+2), cy + (self.RADIUS_OUTER+2),
            start=self._speed_to_angle(0) - 90,
            extent=1,
            outline=C["teal"], style="arc", width=3)

        # ── Dynamic elements (will be repositioned in update) ────────
        # Speed needle
        self._needle_glow = []
        for i in range(5):
            nid = self.create_line(cx, cy, cx, cy, fill=C["teal_lo"], width=8-i*1.5,
                                   capstyle="round")
            self._needle_glow.append(nid)
        self._needle = self.create_line(cx, cy, cx, cy, fill=C["teal"], width=2,
                                        capstyle="round")

        # Digital speed display
        self._speed_text = self.create_text(cx, cy + 20,
                                            text="000",
                                            fill=C["teal"],
                                            font=(C["font_speed"], 52, "bold"))
        self._unit_text = self.create_text(cx, cy + 58,
                                           text="km/h",
                                           fill=C["teal_dim"],
                                           font=(C["font_hud"], 12))

        # Gear indicator
        self._gear_text = self.create_text(cx - 60, cy + 30,
                                           text="N",
                                           fill=C["cyan"],
                                           font=(C["font_hud"], 26, "bold"))
        self._gear_label_text = self.create_text(cx - 60, cy + 52,
                                                  text="GEAR",
                                                  fill=C["dim"],
                                                  font=(C["font_hud"], 8))

        # Warning overlay
        self._warn_text = self.create_text(cx + 58, cy + 30,
                                           text="",
                                           fill=C["red"],
                                           font=(C["font_hud"], 11, "bold"))

        # Speed limit warning
        self._limit_text = self.create_text(cx, cy - 80,
                                            text="",
                                            fill=C["amber"],
                                            font=(C["font_hud"], 10, "bold"))

    # ------------------------------------------------------------------
    def _draw_arc_zone(self, spd_start, spd_end, color, width=8, radius_offset=0):
        cx, cy = self.CX, self.CY
        r = self.RADIUS_OUTER - width // 2 + radius_offset
        a_start = self._speed_to_angle(spd_start)
        a_end   = self._speed_to_angle(spd_end)
        # tkinter arc: start is CCW from 3-o'clock, extent is CCW
        # we want CW sweep, so extent is negative
        extent = a_end - a_start
        self.create_arc(cx-r, cy-r, cx+r, cy+r,
                        start=a_start, extent=extent,
                        outline=color, style="arc", width=width)

    # ------------------------------------------------------------------
    def _speed_to_angle(self, speed: float) -> float:
        """Convert speed to tkinter arc angle (degrees, CCW from 3-o'clock)."""
        fraction = max(0.0, min(1.0, speed / self.MAX_SPEED))
        # We sweep from START_ANGLE CCW by SWEEP_ANGLE
        # tkinter: angle increases CCW
        return self.START_ANGLE - fraction * self.SWEEP_ANGLE + 90

    def _rpm_to_fraction(self, rpm: float) -> float:
        return max(0.0, min(1.0, rpm / self.MAX_RPM))

    # ------------------------------------------------------------------
    def update(self, speed: float, rpm: float, gear: int,
               speed_limit_warn: bool, sim_mode: str):
        """Smooth the needle and redraw dynamic elements."""
        # Smooth interpolation
        alpha = 0.15
        self._speed_display += (speed - self._speed_display) * alpha
        self._rpm_display   += (rpm   - self._rpm_display)   * alpha

        self._speed   = speed
        self._rpm     = rpm
        self._gear    = gear
        self._warning = speed_limit_warn

        self._phase = (self._phase + 0.05) % (2 * math.pi)
        glow = 0.5 + 0.5 * math.sin(self._phase)

        cx, cy = self.CX, self.CY

        # ── Needle ────────────────────────────────────────────────────
        angle_deg = self._speed_to_angle(self._speed_display)
        angle_rad = math.radians(angle_deg)
        nx = cx + self.RADIUS_TICK * math.cos(angle_rad)
        ny = cy - self.RADIUS_TICK * math.sin(angle_rad)

        # Needle colour by speed zone
        if speed > 200:
            needle_col = self._lerp(C["amber"], C["red"], (speed-200)/100)
        elif speed > 120:
            needle_col = self._lerp(C["teal"], C["amber"], (speed-120)/80)
        else:
            needle_col = C["teal"]

        # Glow layers
        glow_widths = [10, 7, 5, 3, 2]
        for i, nid in enumerate(self._needle_glow):
            w = glow_widths[i]
            alpha_g = (0.06 - i * 0.01) * glow
            gcol = self._blend_alpha(needle_col, alpha_g)
            self.coords(nid, cx, cy, nx, ny)
            self.itemconfig(nid, fill=gcol, width=w)
        self.coords(self._needle, cx, cy, nx, ny)
        self.itemconfig(self._needle, fill=needle_col)

        # ── Digital readout ───────────────────────────────────────────
        spd_int = int(self._speed_display)
        self.itemconfig(self._speed_text,
                        text=f"{spd_int:03d}",
                        fill=needle_col)

        # ── Gear ─────────────────────────────────────────────────────
        glabel = GEAR_LABELS.get(gear, str(gear))
        gear_col = C["cyan"] if gear > 0 else C["mid"]
        self.itemconfig(self._gear_text, text=glabel, fill=gear_col)

        # ── RPM arc ring ──────────────────────────────────────────────
        rpm_frac = self._rpm_to_fraction(self._rpm_display)
        rpm_col = C["rpm_danger"] if rpm_frac > 0.8 else (
                  C["rpm_mid"]    if rpm_frac > 0.6 else C["rpm_safe"])
        rpm_extent = rpm_frac * self.SWEEP_ANGLE
        r = self.RADIUS_OUTER + 6
        self.itemconfig(self._rpm_arc_id,
                        start=self.START_ANGLE + 90,
                        extent=-rpm_extent,
                        outline=rpm_col, width=4)
        bbox_r = [cx - r, cy - r, cx + r, cy + r]
        self.coords(self._rpm_arc_id, *bbox_r)

        # ── Speed limit warning ───────────────────────────────────────
        if speed_limit_warn and int(self._phase * 4) % 2 == 0:
            self.itemconfig(self._limit_text, text="⚠ SPEED LIMIT")
        else:
            self.itemconfig(self._limit_text, text="")

        # ── Warning text ──────────────────────────────────────────────
        mode_text = sim_mode.upper()
        mode_col  = SIM_MODE_COLORS.get(sim_mode, C["mid"])
        self.itemconfig(self._warn_text, text=mode_text, fill=mode_col)

    # ------------------------------------------------------------------
    @staticmethod
    def _speed_to_angle_static(speed, max_speed=300, start=220, sweep=260):
        fraction = max(0.0, min(1.0, speed / max_speed))
        return start - fraction * sweep + 90

    @staticmethod
    def _lerp(hex_a, hex_b, t):
        t = max(0.0, min(1.0, t))
        def p(h): h=h.lstrip("#"); return int(h[0:2],16),int(h[2:4],16),int(h[4:6],16)
        ar,ag,ab=p(hex_a); br,bg,bb=p(hex_b)
        return "#{:02x}{:02x}{:02x}".format(int(ar+(br-ar)*t),int(ag+(bg-ag)*t),int(ab+(bb-ab)*t))

    @staticmethod
    def _blend(hex_a, hex_b, t):
        def p(h): h=h.lstrip("#"); return int(h[0:2],16),int(h[2:4],16),int(h[4:6],16)
        ar,ag,ab=p(hex_a); br,bg,bb=p(hex_b)
        return "#{:02x}{:02x}{:02x}".format(int(ar+(br-ar)*t),int(ag+(bg-ag)*t),int(ab+(bb-ab)*t))

    @staticmethod
    def _blend_alpha(hex_color, alpha):
        h=hex_color.lstrip("#"); r,g,b=int(h[0:2],16),int(h[2:4],16),int(h[4:6],16)
        br,bg_,bb=8,12,16
        return "#{:02x}{:02x}{:02x}".format(int(br+(r-br)*alpha),int(bg_+(g-bg_)*alpha),int(bb+(b-bb)*alpha))

    @staticmethod
    def _brighten(hex_color):
        h=hex_color.lstrip("#"); r,g,b=int(h[0:2],16),int(h[2:4],16),int(h[4:6],16)
        return "#{:02x}{:02x}{:02x}".format(min(255,int(r*1.6)),min(255,int(g*1.6)),min(255,int(b*1.6)))


# ═══════════════════════════════════════════════════════════════════════════════
# MINI GAUGE — Fuel / Temp / Battery
# ═══════════════════════════════════════════════════════════════════════════════

class MiniGauge(tk.Canvas):
    """Compact arc gauge for secondary telemetry."""

    SIZE = 110

    def __init__(self, parent, label="", unit="", max_val=100,
                 low_warn=None, high_warn=None, color=None, **kw):
        super().__init__(parent, width=self.SIZE, height=self.SIZE + 20,
                         bg=C["bg"], bd=0, highlightthickness=0, **kw)
        self._max     = max_val
        self._low     = low_warn
        self._high    = high_warn
        self._color   = color or C["teal"]
        self._label   = label
        self._unit    = unit
        self._value   = 0.0
        self._display = 0.0
        self._phase   = 0.0
        self._build()

    def _build(self):
        cx = cy = self.SIZE // 2
        r = cx - 10

        # Track arc
        self.create_arc(cx-r, cy-r, cx+r, cy+r,
                        start=-30, extent=-300,
                        outline=C["border"], style="arc", width=3)

        # Tick marks
        for i in range(11):
            frac = i / 10
            angle = math.radians(-30 - frac * 300 + 90)
            x1 = cx + (r-2) * math.cos(angle)
            y1 = cy - (r-2) * math.sin(angle)
            x2 = cx + (r-8 if i%2==0 else r-5) * math.cos(angle)
            y2 = cy - (r-8 if i%2==0 else r-5) * math.sin(angle)
            self.create_line(x1,y1,x2,y2, fill=C["border_hi"], width=1)

        # Value arc (dynamic)
        self._arc = self.create_arc(cx-r, cy-r, cx+r, cy+r,
                                    start=-30+90, extent=-1,
                                    outline=self._color, style="arc", width=4)

        # Centre value
        self._val_text = self.create_text(cx, cy - 4, text="0",
                                          fill=self._color,
                                          font=(C["font_hud"], 16, "bold"))
        self._unit_text = self.create_text(cx, cy + 14, text=self._unit,
                                           fill=C["dim"],
                                           font=(C["font_hud"], 8))
        # Label
        self.create_text(cx, self.SIZE + 10, text=self._label,
                         fill=C["mid"], font=(C["font_hud"], 9, "bold"))

    def update(self, value: float):
        self._value   = value
        alpha = 0.2
        self._display += (value - self._display) * alpha

        cx = cy = self.SIZE // 2
        r = cx - 10

        frac = max(0.0, min(1.0, self._display / self._max))
        extent = -frac * 300

        # Colour by warning zones
        if self._low and self._display < self._low:
            col = C["amber"]
        elif self._high and self._display > self._high:
            col = C["red"]
        else:
            col = self._color

        self.itemconfig(self._arc, extent=extent, outline=col)
        self.coords(self._arc, cx-r, cy-r, cx+r, cy+r)

        val_str = f"{value:.0f}"
        self.itemconfig(self._val_text, text=val_str, fill=col)


# ═══════════════════════════════════════════════════════════════════════════════
# LOG PANEL — PhosphorLog adapted for speedometer
# ═══════════════════════════════════════════════════════════════════════════════

class SpeedoLog(tk.Frame):
    TAG_STYLES = {
        "normal":  "#6AF0D0",
        "warn":    "#FFAA44",
        "error":   "#FF5555",
        "oracle":  "#FFE044",
        "system":  "#44CFFF",
        "rx":      "#44D4A4",
        "tx":      "#88FFCC",
        "dim":     "#2A6050",
    }

    def __init__(self, parent, title="", **kw):
        super().__init__(parent, bg=C["bg2"], **kw)
        hdr = tk.Frame(self, bg=C["bg2"], pady=3)
        hdr.pack(fill="x")
        tk.Label(hdr, text=title, bg=C["bg2"], fg=C["teal_dim"],
                 font=(C["font_hud"], 10, "bold")).pack(side="left", padx=8)
        self._count_var = tk.StringVar(value="0")
        tk.Label(hdr, textvariable=self._count_var,
                 bg=C["bg2"], fg=C["dim"],
                 font=(C["font_hud"], 9)).pack(side="right", padx=8)

        border = tk.Frame(self, bg=C["border"], padx=1, pady=1)
        border.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self._text = tk.Text(border, bg=C["bg"], fg=C["teal_dim"],
                             insertbackground=C["teal"],
                             font=(C["font_hud"], 12),
                             wrap="none", bd=0, relief="flat",
                             width=1, selectbackground=C["border_hi"],
                             selectforeground=C["white"],
                             spacing1=1, spacing3=1)
        sb = tk.Scrollbar(border, orient="vertical", command=self._text.yview,
                          bg=C["bg3"], troughcolor=C["bg2"], width=8)
        self._text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._text.pack(side="left", fill="both", expand=True)

        for tag, col in self.TAG_STYLES.items():
            self._text.tag_config(tag, foreground=col)

        self._count = 0

    def _classify(self, msg):
        m = msg.upper()
        if any(x in m for x in ("[ERR]", "FAULT", "CRASH")): return "error"
        if any(x in m for x in ("[WARN]", "VULN", "OVERFLOW")): return "warn"
        if any(x in m for x in ("[SYSTEM]", "[INIT]")): return "system"
        if "[TX]" in m: return "tx"
        if "[RX]" in m: return "rx"
        return "normal"

    def append(self, msg, tag=None):
        ts   = time.strftime("%H:%M:%S")
        line = f"[{ts}]  {msg}\n"
        tag  = tag or self._classify(msg)
        self._text.config(state="normal")
        start = self._text.index("end-1c")
        self._text.insert("end", line, (tag,))
        end = self._text.index("end-1c")
        fl = f"fl_{self._count}"
        self._text.tag_config(fl, background="#0A2018")
        self._text.tag_add(fl, start, end)
        self._text.after(120, lambda t=fl: self._clear_flash(t))
        self._text.config(state="disabled")
        self._text.see("end")
        self._count += 1
        self._count_var.set(f"{self._count} msgs")

    def _clear_flash(self, tag):
        try: self._text.tag_delete(tag)
        except: pass

    def clear(self):
        self._text.config(state="normal")
        self._text.delete("1.0", "end")
        self._text.config(state="disabled")
        self._count = 0
        self._count_var.set("0")


# ═══════════════════════════════════════════════════════════════════════════════
# LED indicator
# ═══════════════════════════════════════════════════════════════════════════════

class LED(tk.Canvas):
    def __init__(self, parent, color="#00E5CC", size=12, **kw):
        super().__init__(parent, width=size+8, height=size+8,
                         bg=C["bg"], bd=0, highlightthickness=0, **kw)
        self._color = color
        self._size  = size
        self._on    = True
        self._glow  = 0.0
        self._phase = 0.0
        cx = cy = (size+8)//2
        r = size//2
        self._halo = self.create_oval(cx-r-3,cy-r-3,cx+r+3,cy+r+3, fill="",outline="",width=0)
        self._core = self.create_oval(cx-r,cy-r,cx+r,cy+r, fill=color,
                                      outline=self._dim(color,0.5),width=1)

    @staticmethod
    def _dim(h, f):
        h=h.lstrip("#"); r,g,b=int(h[0:2],16),int(h[2:4],16),int(h[4:6],16)
        return "#{:02x}{:02x}{:02x}".format(int(r*f),int(g*f),int(b*f))

    @staticmethod
    def _blend(ha, hb, t):
        def p(h): h=h.lstrip("#"); return int(h[0:2],16),int(h[2:4],16),int(h[4:6],16)
        ar,ag,ab=p(ha); br,bg,bb=p(hb)
        return "#{:02x}{:02x}{:02x}".format(int(ar+(br-ar)*t),int(ag+(bg-ag)*t),int(ab+(bb-ab)*t))

    def _redraw(self):
        if self._on:
            cc = self._blend(self._dim(self._color,0.3), self._color, self._glow)
            hc = self._dim(self._color, self._glow*0.3)
            oc = self._dim(self._color, 0.6)
        else:
            cc = self._dim(self._color, 0.1)
            hc = ""
            oc = self._dim(self._color, 0.15)
        self.itemconfig(self._core, fill=cc, outline=oc)
        self.itemconfig(self._halo, fill=hc)

    def pulse(self, speed=0.07):
        self._phase = (self._phase + speed) % (2*math.pi)
        self._glow  = 0.5 + 0.5*math.sin(self._phase)
        self._on    = True
        self._redraw()

    def blink_once(self, on_ms=80):
        self._on   = True
        self._glow = 1.0
        self._redraw()
        def _off():
            self._on=True; self._glow=0.1; self._redraw()
        self.after(on_ms, _off)

    def set_state(self, on):
        self._on   = on
        self._glow = 1.0 if on else 0.0
        self._redraw()

    def set_color(self, color):
        self._color = color
        self._redraw()


# ═══════════════════════════════════════════════════════════════════════════════
# TELEMETRY STRIP — small value badges
# ═══════════════════════════════════════════════════════════════════════════════

class TeleBadge(tk.Frame):
    def __init__(self, parent, label, initial="—", color=None, **kw):
        super().__init__(parent, bg=C["bg3"], padx=10, pady=4, **kw)
        self._color = color or C["teal"]
        tk.Frame(self, bg=self._color, height=2).pack(fill="x")
        self._var = tk.StringVar(value=initial)
        self._lbl = tk.Label(self, textvariable=self._var,
                             bg=C["bg3"], fg=self._color,
                             font=(C["font_hud"], 14, "bold"))
        self._lbl.pack()
        tk.Label(self, text=label, bg=C["bg3"], fg=C["dim"],
                 font=(C["font_hud"], 8)).pack()

    def set(self, value, color=None):
        self._var.set(value)
        if color:
            self._color = color
            self._lbl.config(fg=color)

    def flash(self):
        orig = self._color
        self._lbl.config(fg=C["white"])
        self.after(100, lambda: self._lbl.config(fg=orig))


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN GUI
# ═══════════════════════════════════════════════════════════════════════════════

class SpeedoGUI:

    def __init__(self, root):
        self.root = root
        self.root.title("⚡ Speedometer ECU Simulator  ·  Telemetry Console")
        self.root.geometry("1680x980")
        self.root.configure(bg=C["bg"])
        self.root.resizable(True, True)

        self._can_bucket = 0

        self._build_ui()

        # ECU engine
        self.ecu = SpeedoECU(self.log_uds, self.log_oracle)
        if VULN_AVAILABLE:
            try:
                self.ecu.cfg = VulnerabilityConfig(
                    VULN_JSON_PATH if ISOTP_AVAILABLE else "./speedometer_vulns.json",
                    self.log_uds, self.log_oracle)
                if self.ecu.cfg.load():
                    self.ecu.vuln_engine = VulnerabilityEngine(
                        self.ecu.cfg, self.ecu.state, self.log_uds, self.log_oracle)
                    self._btn_unload.config(state="normal", fg=C["amber"])
            except Exception:
                pass

        self.ecu_thread = threading.Thread(target=self._ecu_loop, daemon=True)
        self.ecu_thread.start()

        self.anim = Animator(self.root)
        self._start_animations()

        self.root.after(100, self._poll)

    # ------------------------------------------------------------------
    # ECU loop — runs in thread, handles UDS over virtual CAN / socket
    # ------------------------------------------------------------------
    def _ecu_loop(self):
        self.ecu.start()

        # Try to attach ISO-TP server for real CAN traffic
        if ISOTP_AVAILABLE:
            try:
                tp = ISOTPServer(INTERFACE, ECU_RX_ID, ECU_TX_ID, self.log_uds)
                while self.ecu.running:
                    tp.process()
                    if tp.available():
                        req  = tp.recv()
                        resp = self.ecu.handle_request(req)
                        if resp:
                            tp.send(resp)
                    time.sleep(0.002)
            except Exception as exc:
                self.log_uds(f"[SYSTEM] ISO-TP unavailable: {exc}")

    # ------------------------------------------------------------------
    # UI BUILD
    # ------------------------------------------------------------------

    def _build_ui(self):
        self._build_title_bar()
        self._build_centre()
        self._build_log_panels()

    def _build_title_bar(self):
        bar = tk.Frame(self.root, bg=C["bg"], pady=5)
        bar.pack(fill="x", padx=10)

        left = tk.Frame(bar, bg=C["bg"])
        left.pack(side="left")
        tk.Label(left, text="◈", bg=C["bg"], fg=C["teal"],
                 font=(C["font_hud"], 16, "bold")).pack(side="left")
        tk.Label(left, text="  SPEEDOMETER ECU SIMULATOR",
                 bg=C["bg"], fg=C["teal"],
                 font=(C["font_hud"], 14, "bold")).pack(side="left")
        tk.Label(left, text="  DIAGNOSTIC CONSOLE v1.0",
                 bg=C["bg"], fg=C["mid"],
                 font=(C["font_hud"], 10)).pack(side="left", pady=2)

        right = tk.Frame(bar, bg=C["bg"])
        right.pack(side="right")

        self._make_btn(right, "LOAD JSON",   self._load_vuln_json).pack(side="left", padx=3)
        self._btn_unload = self._make_btn(right, "UNLOAD JSON", self._unload_vuln_json,
                                          color=C["amber_dim"])
        self._btn_unload.pack(side="left", padx=3)
        self._btn_unload.config(state="disabled")
        self._make_btn(right, "EXPORT LOG",  self._export_log).pack(side="left", padx=3)
        self._make_btn(right, "CLEAR",       self._clear_logs, color=C["dim"]).pack(side="left", padx=3)
        self._make_btn(right, "EXIT",        self._exit, color=C["red"]).pack(side="left", padx=3)

        tk.Frame(self.root, bg=C["teal_lo"], height=1).pack(fill="x", padx=10)

    def _build_centre(self):
        """Centre section: speedometer + mini gauges + telemetry badges + status LEDs."""
        centre = tk.Frame(self.root, bg=C["bg"])
        centre.pack(fill="x", padx=10, pady=4)

        # ── Left column: session/security status ──────────────────────
        left_col = tk.Frame(centre, bg=C["bg"], width=220)
        left_col.pack(side="left", fill="y", padx=(0, 8))
        left_col.pack_propagate(False)
        self._build_status_column(left_col)

        # ── Centre: Speedometer Dial ──────────────────────────────────
        dial_frame = tk.Frame(centre, bg=C["bg"])
        dial_frame.pack(side="left", padx=8)

        self.dial = SpeedometerDial(dial_frame)
        self.dial.pack()

        # ── Right: Mini gauges + telemetry ───────────────────────────
        right_col = tk.Frame(centre, bg=C["bg"])
        right_col.pack(side="left", fill="y", padx=(8, 0))
        self._build_right_column(right_col)

    def _build_status_column(self, parent):
        """Left column: LEDs, session badge, UDS state."""
        tk.Label(parent, text="◈ ECU STATUS", bg=C["bg"], fg=C["dim"],
                 font=(C["font_hud"], 9, "bold")).pack(anchor="w", padx=6, pady=(8,0))
        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=3)

        # LED row
        led_frame = tk.Frame(parent, bg=C["bg"])
        led_frame.pack(fill="x", padx=4, pady=4)
        self.led_ecu    = self._led_block(led_frame, "ECU",     C["teal"])
        self.led_conn   = self._led_block(led_frame, "CAN BUS", C["cyan"])
        self.led_proc   = self._led_block(led_frame, "UDS",     C["blue"])
        self.led_warn   = self._led_block(led_frame, "WARN",    C["amber"])
        for l in (self.led_ecu, self.led_conn, self.led_proc, self.led_warn):
            l.pack(side="left", padx=5)

        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=4)

        # Session badge
        sess_f = tk.Frame(parent, bg=C["bg3"], padx=8, pady=6)
        sess_f.pack(fill="x", padx=6, pady=2)
        tk.Label(sess_f, text="SESSION", bg=C["bg3"], fg=C["dim"],
                 font=(C["font_hud"], 8)).pack()
        self._session_var = tk.StringVar(value="DEFAULT")
        self._session_lbl = tk.Label(sess_f, textvariable=self._session_var,
                                     bg=C["bg3"], fg=C["cyan"],
                                     font=(C["font_hud"], 13, "bold"))
        self._session_lbl.pack()

        # Security badge
        sec_f = tk.Frame(parent, bg=C["bg3"], padx=8, pady=6)
        sec_f.pack(fill="x", padx=6, pady=2)
        tk.Label(sec_f, text="SECURITY", bg=C["bg3"], fg=C["dim"],
                 font=(C["font_hud"], 8)).pack()
        self._security_var = tk.StringVar(value="LOCKED")
        self._security_lbl = tk.Label(sec_f, textvariable=self._security_var,
                                      bg=C["bg3"], fg=C["red"],
                                      font=(C["font_hud"], 13, "bold"))
        self._security_lbl.pack()

        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=4)

        # Telemetry badges
        badges_top = tk.Frame(parent, bg=C["bg"])
        badges_top.pack(fill="x", padx=4)
        self.b_rpm      = TeleBadge(badges_top, "RPM",       "800",   color=C["teal"])
        self.b_odometer = TeleBadge(badges_top, "ODOMETER",  "—",     color=C["cyan"])
        self.b_rpm.pack(side="left", padx=2, pady=2)
        self.b_odometer.pack(side="left", padx=2, pady=2)

        badges_mid = tk.Frame(parent, bg=C["bg"])
        badges_mid.pack(fill="x", padx=4)
        self.b_trip  = TeleBadge(badges_mid, "TRIP km",  "0.0",  color=C["blue"])
        self.b_batt  = TeleBadge(badges_mid, "BATT V",   "12.6", color=C["teal"])
        self.b_trip.pack(side="left", padx=2, pady=2)
        self.b_batt.pack(side="left", padx=2, pady=2)

        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=4)

        # Auth attempts
        self.b_auth = TeleBadge(parent, "AUTH ATTEMPTS", "0/3", color=C["mid"])
        self.b_auth.pack(padx=6, pady=2)

        # Clock
        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=4)
        self._clock_var = tk.StringVar(value="00:00:00")
        tk.Label(parent, textvariable=self._clock_var,
                 bg=C["bg"], fg=C["teal_dim"],
                 font=(C["font_hud"], 20, "bold")).pack(pady=4)

        # Sim mode
        self._simmode_var = tk.StringVar(value="PARKED")
        tk.Label(parent, textvariable=self._simmode_var,
                 bg=C["bg"], fg=C["mid"],
                 font=(C["font_hud"], 10)).pack()

    def _build_right_column(self, parent):
        """Right column: mini gauges (fuel/temp/battery), warning icons."""
        tk.Label(parent, text="◈ TELEMETRY", bg=C["bg"], fg=C["dim"],
                 font=(C["font_hud"], 9, "bold")).pack(anchor="w", padx=6, pady=(8,0))
        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=3)

        gauges = tk.Frame(parent, bg=C["bg"])
        gauges.pack(padx=4, pady=4)

        self.gauge_fuel  = MiniGauge(gauges, label="FUEL",     unit="%",
                                     max_val=100, low_warn=15,
                                     color=C["teal"])
        self.gauge_temp  = MiniGauge(gauges, label="COOLANT",  unit="°C",
                                     max_val=130, high_warn=105,
                                     color=C["blue"])
        self.gauge_batt  = MiniGauge(gauges, label="BATTERY",  unit="V",
                                     max_val=16, low_warn=11,
                                     color=C["cyan"])

        self.gauge_fuel.grid(row=0, column=0, padx=4)
        self.gauge_temp.grid(row=0, column=1, padx=4)
        self.gauge_batt.grid(row=0, column=2, padx=4)

        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=6)

        # Warning icons row
        warn_f = tk.Frame(parent, bg=C["bg"])
        warn_f.pack(padx=4, pady=2)

        tk.Label(warn_f, text="ACTIVE WARNINGS", bg=C["bg"], fg=C["dim"],
                 font=(C["font_hud"], 8)).pack()

        icons_f = tk.Frame(warn_f, bg=C["bg"])
        icons_f.pack()

        def warn_icon(txt, col_on, col_off):
            v = tk.StringVar(value=txt)
            lbl = tk.Label(icons_f, textvariable=v, bg=C["bg"],
                           fg=col_off, font=(C["font_hud"], 10, "bold"))
            lbl.pack(side="left", padx=4, pady=2)
            return lbl, col_on, col_off

        self._wi_spd,  *self._wi_spd_cols  = warn_icon("SPD LIM", C["amber"], C["border_hi"])
        self._wi_abs,  *self._wi_abs_cols  = warn_icon("ABS",     C["teal"],  C["border_hi"])
        self._wi_tcs,  *self._wi_tcs_cols  = warn_icon("TCS",     C["cyan"],  C["border_hi"])
        self._wi_fuel, *self._wi_fuel_cols = warn_icon("LOW FUEL",C["amber"], C["border_hi"])
        self._wi_temp, *self._wi_temp_cols = warn_icon("OVERHEAT",C["red"],   C["border_hi"])

        tk.Frame(parent, bg=C["border"], height=1).pack(fill="x", padx=6, pady=6)

        # Ambient temp + turn signal
        env_f = tk.Frame(parent, bg=C["bg"])
        env_f.pack(fill="x", padx=4)
        self.b_ambient = TeleBadge(env_f, "AMBIENT °C", "22", color=C["mid"])
        self.b_ambient.pack(side="left", padx=2)
        self.b_signal  = TeleBadge(env_f, "TURN SIGNAL", "OFF", color=C["amber"])
        self.b_signal.pack(side="left", padx=2)

    def _build_log_panels(self):
        panels = tk.Frame(self.root, bg=C["bg"])
        panels.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        panels.columnconfigure(0, weight=1, uniform="lc")
        panels.columnconfigure(1, weight=1, uniform="lc")
        panels.columnconfigure(2, weight=1, uniform="lc")
        panels.rowconfigure(0, weight=1)

        self.log_uds_panel    = SpeedoLog(panels, title="◈ UDS DIAGNOSTIC LOG")
        self.log_raw_panel    = SpeedoLog(panels, title="◈ RAW FRAME LOG")
        self.log_oracle_panel = SpeedoLog(panels, title="◈ ORACLE / VULN LOG")

        self.log_uds_panel.grid(   row=0, column=0, sticky="nsew", padx=(0,3))
        self.log_raw_panel.grid(   row=0, column=1, sticky="nsew", padx=3)
        self.log_oracle_panel.grid(row=0, column=2, sticky="nsew", padx=(3,0))

    # ------------------------------------------------------------------
    # Widget factories
    # ------------------------------------------------------------------
    def _led_block(self, parent, label, color):
        f = tk.Frame(parent, bg=C["bg"])
        led = LED(f, color=color, size=12)
        led.pack()
        tk.Label(f, text=label, bg=C["bg"], fg=C["dim"],
                 font=(C["font_hud"], 7)).pack()
        return led

    def _make_btn(self, parent, text, cmd, color=None):
        col = color or C["teal_dim"]
        btn = tk.Button(parent, text=text, command=cmd,
                        bg=C["bg3"], fg=col, activebackground=C["border_hi"],
                        activeforeground=col, relief="flat", bd=0,
                        padx=10, pady=4, font=(C["font_hud"], 9, "bold"), cursor="hand2")
        btn.bind("<Enter>", lambda e, b=btn, c=col: b.config(fg=C["white"], bg=C["border_hi"]))
        btn.bind("<Leave>", lambda e, b=btn, c=col: b.config(fg=c, bg=C["bg3"]))
        return btn

    # ------------------------------------------------------------------
    # Animations
    # ------------------------------------------------------------------
    def _start_animations(self):
        a = self.anim
        a.repeat(30,   lambda: self.led_ecu.pulse(0.05))
        a.repeat(40,   lambda: self.led_conn.pulse(0.04))
        a.repeat(1000, self._update_clock)
        a.repeat(50,   self._update_dial)   # 20 Hz dial refresh

    def _update_clock(self):
        self._clock_var.set(time.strftime("%H:%M:%S"))

    def _update_dial(self):
        """Push live ECU state to the speedometer dial and gauges."""
        st = self.ecu.state
        self.dial.update(
            speed=st.speed_kmh,
            rpm=st.engine_rpm,
            gear=st.gear,
            speed_limit_warn=st.speed_limit_warn,
            sim_mode=st.sim_mode,
        )
        self.gauge_fuel.update(st.fuel_pct)
        self.gauge_temp.update(st.coolant_temp_c)
        self.gauge_batt.update(st.battery_mv / 1000.0)

    # ------------------------------------------------------------------
    # Callbacks from ECU
    # ------------------------------------------------------------------
    def log_uds(self, msg):
        self.root.after(0, lambda: self._append_uds(msg))

    def _append_uds(self, msg):
        self.log_uds_panel.append(msg)
        self.led_proc.blink_once(150)

    def log_oracle(self, msg):
        self.root.after(0, lambda: self._append_oracle(msg))

    def _append_oracle(self, msg):
        self.log_oracle_panel.append(msg, tag="oracle")
        self.led_warn.blink_once(300)

    def log_raw(self, msg):
        self.root.after(0, lambda: self.log_raw_panel.append(msg))

    # ------------------------------------------------------------------
    # Status poll
    # ------------------------------------------------------------------
    def _poll(self):
        try:
            st = self.ecu.state

            # Session
            sess_names = {0x01: "DEFAULT", 0x02: "PROGRAMMING", 0x03: "EXTENDED"}
            sname = sess_names.get(st.session, f"0x{st.session:02X}")
            sess_cols = {0x01: C["cyan"], 0x02: C["red"], 0x03: C["amber"]}
            self._session_var.set(sname)
            self._session_lbl.config(fg=sess_cols.get(st.session, C["teal"]))

            # Security
            if st.security_level > 0:
                self._security_var.set(f"UNLOCKED L{st.security_level}")
                self._security_lbl.config(fg=C["teal"])
            else:
                self._security_var.set("LOCKED")
                self._security_lbl.config(fg=C["red"])

            # Telemetry badges
            self.b_rpm.set(f"{int(st.engine_rpm):,}")
            self.b_odometer.set(f"{st.odometer_km:,.0f} km")
            self.b_trip.set(f"{st.trip_km:.1f}")
            self.b_batt.set(f"{st.battery_mv/1000:.2f}")
            self.b_ambient.set(f"{st.ambient_temp_c:.1f}")
            sig_labels = {0:"OFF", 1:"◄ LEFT", 2:"RIGHT ►", 3:"◄► HAZ"}
            self.b_signal.set(sig_labels.get(st.turn_signal, "OFF"))

            # Auth attempts
            attempts = st.auth_failures_ram
            col = C["red"] if attempts >= st.max_attempts else (C["amber"] if attempts > 0 else C["mid"])
            self.b_auth.set(f"{attempts}/{st.max_attempts}", color=col)

            # Sim mode
            self._simmode_var.set(st.sim_mode.upper())

            # Warning icons
            self._set_warn(self._wi_spd, self._wi_spd_cols, st.speed_limit_warn)
            self._set_warn(self._wi_abs, self._wi_abs_cols, st.abs_active)
            self._set_warn(self._wi_tcs, self._wi_tcs_cols, st.traction_active)
            self._set_warn(self._wi_fuel, self._wi_fuel_cols, st.fuel_pct < 15)
            self._set_warn(self._wi_temp, self._wi_temp_cols, st.coolant_temp_c > 105)

        except Exception as exc:
            _elog.warning(f"[GUI] Poll error: {exc}")

        self.root.after(200, self._poll)

    @staticmethod
    def _set_warn(lbl, cols, active):
        lbl.config(fg=cols[0] if active else cols[1])

    # ------------------------------------------------------------------
    # Controls
    # ------------------------------------------------------------------
    def _load_vuln_json(self):
        path = filedialog.askopenfilename(
            title="Select Vulnerability JSON",
            filetypes=(("JSON files", "*.json"), ("All files", "*.*")),
        )
        if not path or not VULN_AVAILABLE:
            return
        self.log_uds(f"[SYSTEM] Loading: {os.path.basename(path)}")
        try:
            self.ecu.cfg = VulnerabilityConfig(path, self.log_uds, self.log_oracle)
            if self.ecu.cfg.load():
                self.ecu.vuln_engine = VulnerabilityEngine(
                    self.ecu.cfg, self.ecu.state, self.log_uds, self.log_oracle)
                n = len(self.ecu.cfg.vulnerabilities)
                self.log_uds(f"[SYSTEM] Loaded {n} vulnerabilities")
                self._btn_unload.config(fg=C["amber"], state="normal")
        except Exception as exc:
            self.log_uds(f"[SYSTEM][ERR] Load failed: {exc}")

    def _unload_vuln_json(self):
        if not self.ecu.cfg or not self.ecu.cfg.vulnerabilities:
            self.log_uds("[SYSTEM] No vulnerability file loaded")
            return
        count = len(self.ecu.cfg.vulnerabilities)
        self.ecu.cfg.unload()
        self.ecu.vuln_engine = None
        self.log_uds(f"[SYSTEM] Unloaded {count} vulnerabilities")
        self._btn_unload.config(fg=C["amber_dim"], state="disabled")

    def _export_log(self):
        dest = filedialog.asksaveasfilename(
            title="Export Log",
            defaultextension=".log",
            filetypes=(("Log files","*.log"),("JSONL","*.jsonl"),("All","*.*")),
            initialfile="speedo_ecu_export.log",
        )
        if not dest:
            return
        try:
            from shutil import copyfile
            os.makedirs("logs", exist_ok=True)
            if os.path.exists("logs/ecu_simulation.log"):
                copyfile("logs/ecu_simulation.log", dest)
            else:
                # Write raw panel content
                content = self.log_uds_panel._text.get("1.0", "end")
                with open(dest, "w") as f:
                    f.write(content)
            self.log_uds(f"[SYSTEM] Exported → {dest}")
        except Exception as exc:
            self.log_uds(f"[SYSTEM][ERR] Export failed: {exc}")

    def _clear_logs(self):
        self.log_uds_panel.clear()
        self.log_raw_panel.clear()
        self.log_oracle_panel.clear()

    def _exit(self):
        self.anim.stop()
        self.ecu.stop()
        self.root.destroy()
