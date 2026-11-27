"""Smartphone-shaped desktop GUI for the RF Gate Controller."""

from __future__ import annotations

import ctypes
import math
import sys
import time
import tkinter as tk
from pathlib import Path
from typing import Callable, Optional

from rf_controller import (
    ARDUINO_RF_BRIDGE_SKETCH,
    FREQUENCIES_MHZ,
    PROTOCOLS,
    GateCommand,
    GateController,
    GateState,
    list_serial_ports,
)

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows fallback
    winsound = None

TRANSPARENT_KEY = "#010101"

# Color palette (OLED Dark Smartphone Theme)
BG_BEZEL_OUTER = "#3B475C"
BG_BEZEL_BODY = "#182030"
BG_BEZEL_INNER = "#060911"
BG_SCREEN = "#0B111E"
BG_CARD = "#131C2E"
BG_CARD_ALT = "#1A253B"
BORDER_SUBTLE = "#24324B"
TEXT_PRIMARY = "#F8FAFC"
TEXT_SECONDARY = "#94A3B8"
TEXT_MUTED = "#64748B"

ACCENT_CYAN = "#38BDF8"
ACCENT_BLUE = "#0284C7"
ACCENT_BLUE_HOVER = "#0EA5E9"
ACCENT_GREEN = "#10B981"
ACCENT_GREEN_DARK = "#059669"
ACCENT_AMBER = "#F59E0B"
ACCENT_AMBER_DARK = "#D97706"
ACCENT_RED = "#F43F5E"
ACCENT_RED_DARK = "#E11D48"


def _rounded_rect_points(x0: float, y0: float, x1: float, y1: float, r: float) -> list[float]:
    """Return polygon points for a smooth rounded rectangle."""
    r = min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0)
    return [
        x0 + r, y0,
        x1 - r, y0,
        x1, y0,
        x1, y0 + r,
        x1, y1 - r,
        x1, y1,
        x1 - r, y1,
        x0 + r, y1,
        x0, y1,
        x0, y1 - r,
        x0, y0 + r,
        x0, y0,
    ]


def draw_rounded_rect(canvas: tk.Canvas, x0: float, y0: float, x1: float, y1: float, r: float, **kwargs) -> int:
    """Draw a smooth rounded rectangle on a Tkinter Canvas."""
    pts = _rounded_rect_points(x0, y0, x1, y1, r)
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


class PhoneButton(tk.Canvas):
    """Tactile rounded button widget tailored for the smartphone UI."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        width: int = 120,
        height: int = 44,
        radius: int = 12,
        bg_color: str = ACCENT_BLUE,
        hover_color: str = ACCENT_BLUE_HOVER,
        fg_color: str = TEXT_PRIMARY,
        border_color: str = "",
        font: tuple = ("Segoe UI", 10, "bold"),
        parent_bg: str = BG_SCREEN,
    ):
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._text = text
        self._command = command
        self._width = width
        self._height = height
        self._radius = radius
        self._bg_color = bg_color
        self._hover_color = hover_color
        self._fg_color = fg_color
        self._border_color = border_color or bg_color
        self._font = font
        self._pressed = False

        self._shape_id = draw_rounded_rect(
            self,
            1,
            1,
            width - 2,
            height - 2,
            radius,
            fill=bg_color,
            outline=self._border_color,
            width=1,
        )
        self._label_id = self.create_text(
            width / 2,
            height / 2,
            text=text,
            fill=fg_color,
            font=font,
        )

        self.bind("<Enter>", lambda _e: self._set_fill(self._hover_color))
        self.bind("<Leave>", lambda _e: self._set_fill(self._bg_color))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _set_fill(self, color: str) -> None:
        self.itemconfigure(self._shape_id, fill=color)

    def _on_press(self, _event: tk.Event) -> None:
        self._pressed = True
        self.move(self._label_id, 0, 1)

    def _on_release(self, event: tk.Event) -> None:
        if self._pressed:
            self.move(self._label_id, 0, -1)
            self._pressed = False
            if 0 <= event.x <= self._width and 0 <= event.y <= self._height:
                self._command()

    def set_colors(self, bg_color: str, hover_color: Optional[str] = None, border_color: Optional[str] = None) -> None:
        """Update button colors dynamically (e.g. for active pill selection)."""
        self._bg_color = bg_color
        self._hover_color = hover_color or bg_color
        self._border_color = border_color or bg_color
        self.itemconfigure(self._shape_id, fill=bg_color, outline=self._border_color)

    def set_text(self, text: str) -> None:
        """Update button label text."""
        self._text = text
        self.itemconfigure(self._label_id, text=text)


class PhoneGateApp:
    """Main smartphone-shaped RF Gate remote desktop application."""

    WIN_W = 368
    WIN_H = 716
    SCREEN_X0 = 20
    SCREEN_Y0 = 18
    SCREEN_W = 328
    SCREEN_H = 680

    def __init__(self, controller: Optional[GateController] = None):
        self.controller = controller or GateController()
        self.root = tk.Tk()
        self.root.title("Portão RF — Controle Celular")
        self.root.configure(bg=TRANSPARENT_KEY)
        self.root.resizable(False, False)

        # Center phone on screen
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        pos_x = max(20, (screen_w - self.WIN_W) // 2)
        pos_y = max(10, (screen_h - self.WIN_H) // 2)
        self.root.geometry(f"{self.WIN_W}x{self.WIN_H}+{pos_x}+{pos_y}")

        self._apply_window_icon()
        self.root.overrideredirect(True)
        if sys.platform == "win32":
            self.root.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
            self.root.after(20, self._enable_taskbar_icon)

        self._drag_origin = (0, 0)
        self._minimizing = False
        self._active_tab = "control"
        self._tx_pulse_alpha = 0.0
        self._last_tick = time.monotonic()
        self._blink_phase = 0.0
        self._sketch_overlay: Optional[tk.Frame] = None

        self._build_phone_shell()
        self._build_status_bar()
        self._build_screen_container()
        self._build_control_tab()
        self._build_config_tab()
        self._build_history_tab()
        self._build_bottom_nav()

        self.root.bind("<Map>", self._on_window_map)
        self.switch_tab("control")
        self._animate_loop()

    def _apply_window_icon(self) -> None:
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        ico_path = base_dir / "app.ico"
        if ico_path.exists():
            try:
                self.root.iconbitmap(default=str(ico_path))
            except Exception:
                pass

    def _enable_taskbar_icon(self) -> None:
        """Ensure borderless window still appears in Windows taskbar & Alt+Tab."""
        if sys.platform != "win32":
            return
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            style = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            self.root.withdraw()
            self.root.after(10, self.root.deiconify)
        except Exception:
            pass

    def _minimize_window(self) -> None:
        self._minimizing = True
        self.root.overrideredirect(False)
        self.root.iconify()

    def _on_window_map(self, _event: tk.Event) -> None:
        if self._minimizing and self.root.state() == "normal":
            self._minimizing = False
            self.root.overrideredirect(True)
            if sys.platform == "win32":
                self.root.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
                self.root.after(15, self._enable_taskbar_icon)

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag(self, event: tk.Event) -> None:
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self.root.geometry(f"+{x}+{y}")

    def _build_phone_shell(self) -> None:
        """Draw the physical smartphone body, side buttons, and inner OLED bezel."""
        self.shell_canvas = tk.Canvas(
            self.root,
            width=self.WIN_W,
            height=self.WIN_H,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
        )
        self.shell_canvas.pack(fill="both", expand=True)

        # Side hardware buttons (left: mute + volume up/down, right: power)
        draw_rounded_rect(self.shell_canvas, 3, 128, 12, 154, 3, fill="#475569", outline="#64748B", width=1)
        draw_rounded_rect(self.shell_canvas, 2, 174, 12, 222, 3, fill="#475569", outline="#64748B", width=1)
        draw_rounded_rect(self.shell_canvas, 2, 232, 12, 280, 3, fill="#475569", outline="#64748B", width=1)
        draw_rounded_rect(
            self.shell_canvas,
            self.WIN_W - 12,
            195,
            self.WIN_W - 2,
            262,
            3,
            fill="#475569",
            outline="#64748B",
            width=1,
        )

        # Outer metallic rim
        draw_rounded_rect(
            self.shell_canvas,
            8,
            4,
            self.WIN_W - 8,
            self.WIN_H - 4,
            46,
            fill=BG_BEZEL_OUTER,
            outline="#64748B",
            width=1.5,
        )
        # Main dark titanium frame
        draw_rounded_rect(
            self.shell_canvas,
            11,
            7,
            self.WIN_W - 11,
            self.WIN_H - 7,
            44,
            fill=BG_BEZEL_BODY,
            outline="#0F172A",
            width=1,
        )
        # Inner black glass border
        draw_rounded_rect(
            self.shell_canvas,
            16,
            13,
            self.WIN_W - 16,
            self.WIN_H - 13,
            38,
            fill=BG_BEZEL_INNER,
            outline="#020617",
            width=1,
        )
        # OLED screen surface
        draw_rounded_rect(
            self.shell_canvas,
            self.SCREEN_X0,
            self.SCREEN_Y0,
            self.SCREEN_X0 + self.SCREEN_W,
            self.SCREEN_Y0 + self.SCREEN_H,
            34,
            fill=BG_SCREEN,
            outline="#1E293B",
            width=1,
        )

        # Bind bezel drag to move the phone window
        self.shell_canvas.bind("<ButtonPress-1>", self._start_drag)
        self.shell_canvas.bind("<B1-Motion>", self._on_drag)

        # Main screen container placed neatly inside the rounded OLED bezel
        self.screen_frame = tk.Frame(
            self.shell_canvas,
            bg=BG_SCREEN,
            width=self.SCREEN_W - 8,
            height=self.SCREEN_H - 26,
        )
        self.screen_frame.pack_propagate(False)
        self.shell_canvas.create_window(
            self.SCREEN_X0 + 4,
            self.SCREEN_Y0 + 13,
            anchor="nw",
            window=self.screen_frame,
            width=self.SCREEN_W - 8,
            height=self.SCREEN_H - 26,
        )

    def _build_status_bar(self) -> None:
        """Top smartphone status bar with Dynamic Island, live clock, RF icon, and window controls."""
        self.status_bar = tk.Canvas(
            self.screen_frame,
            width=self.SCREEN_W - 8,
            height=34,
            bg=BG_SCREEN,
            highlightthickness=0,
            bd=0,
        )
        self.status_bar.pack(fill="x", side="top")

        # Drag by status bar as well
        self.status_bar.bind("<ButtonPress-1>", self._start_drag)
        self.status_bar.bind("<B1-Motion>", self._on_drag)

        # Clock on the left
        self.clock_text_id = self.status_bar.create_text(
            26,
            17,
            text=time.strftime("%H:%M"),
            fill=TEXT_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )

        # Dynamic Island pill in center
        cx = (self.SCREEN_W - 8) / 2
        draw_rounded_rect(
            self.status_bar,
            cx - 48,
            5,
            cx + 48,
            27,
            11,
            fill="#020617",
            outline="#1E293B",
            width=1,
        )
        # Speaker slot & camera lens
        draw_rounded_rect(self.status_bar, cx - 18, 14, cx + 10, 18, 2, fill="#1E293B", outline="")
        self.status_bar.create_oval(cx + 20, 11, cx + 30, 21, fill="#0F172A", outline="#1E3A8A", width=1)
        self.tx_island_dot = self.status_bar.create_oval(
            cx - 36,
            13,
            cx - 28,
            21,
            fill="#1E293B",
            outline="",
        )

        # Signal bars & micro minimize / close buttons on the right
        rx = self.SCREEN_W - 8
        for i, h in enumerate((4, 7, 10, 13)):
            bx = rx - 82 + i * 5
            self.status_bar.create_rectangle(
                bx,
                22 - h,
                bx + 3,
                22,
                fill=ACCENT_CYAN if i < 3 else TEXT_MUTED,
                outline="",
            )

        # Minimize button
        min_btn = tk.Label(
            self.status_bar,
            text="—",
            bg="#172236",
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            width=2,
        )
        min_btn.bind("<Button-1>", lambda _e: self._minimize_window())
        self.status_bar.create_window(rx - 44, 17, window=min_btn, width=20, height=18)

        # Close button
        close_btn = tk.Label(
            self.status_bar,
            text="✕",
            bg="#2A1622",
            fg="#FDA4AF",
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            width=2,
        )
        close_btn.bind("<Button-1>", lambda _e: self.root.destroy())
        self.status_bar.create_window(rx - 20, 17, window=close_btn, width=20, height=18)

    def _build_screen_container(self) -> None:
        self.content_area = tk.Frame(self.screen_frame, bg=BG_SCREEN)
        self.content_area.pack(fill="both", expand=True, padx=10, pady=(2, 2))

        self.tabs: dict[str, tk.Frame] = {
            "control": tk.Frame(self.content_area, bg=BG_SCREEN),
            "config": tk.Frame(self.content_area, bg=BG_SCREEN),
            "history": tk.Frame(self.content_area, bg=BG_SCREEN),
        }

    def _build_control_tab(self) -> None:
        tab = self.tabs["control"]

        # Header row
        hdr = tk.Frame(tab, bg=BG_SCREEN)
        hdr.pack(fill="x", pady=(4, 6))
        tk.Label(
            hdr,
            text="PORTÃO RF",
            bg=BG_SCREEN,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 14, "bold"),
        ).pack(side="left")

        self.mode_badge = tk.Label(
            hdr,
            text="SIMULAÇÃO",
            bg="#112A3E",
            fg=ACCENT_CYAN,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        )
        self.mode_badge.pack(side="right")

        self.freq_badge = tk.Label(
            hdr,
            text="433.92 MHz",
            bg=BG_CARD_ALT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        )
        self.freq_badge.pack(side="right", padx=(0, 6))

        # Animated Gate Canvas Card
        self.gate_canvas = tk.Canvas(
            tab,
            width=300,
            height=188,
            bg=BG_SCREEN,
            highlightthickness=0,
            bd=0,
        )
        self.gate_canvas.pack(pady=(2, 8))
        self._draw_gate_scene()

        # Primary 1-button RF Pulse/Toggle button
        self.pulse_btn = PhoneButton(
            tab,
            text="⚡ ACIONAR / PULSO (1 BOTÃO)",
            command=lambda: self._handle_command(GateCommand.PULSE),
            width=300,
            height=48,
            radius=14,
            bg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            border_color="#38BDF8",
            font=("Segoe UI", 10, "bold"),
        )
        self.pulse_btn.pack(pady=(2, 8))

        # 3-button row: ABRIR | PARAR | FECHAR
        row = tk.Frame(tab, bg=BG_SCREEN)
        row.pack(fill="x", pady=(0, 10))

        self.open_btn = PhoneButton(
            row,
            text="▲ ABRIR",
            command=lambda: self._handle_command(GateCommand.OPEN),
            width=95,
            height=54,
            radius=14,
            bg_color=ACCENT_GREEN_DARK,
            hover_color=ACCENT_GREEN,
            border_color="#34D399",
            font=("Segoe UI", 9, "bold"),
        )
        self.open_btn.pack(side="left", padx=(0, 7))

        self.stop_btn = PhoneButton(
            row,
            text="■ PARAR",
            command=lambda: self._handle_command(GateCommand.STOP),
            width=95,
            height=54,
            radius=14,
            bg_color=ACCENT_AMBER_DARK,
            hover_color=ACCENT_AMBER,
            border_color="#FBBF24",
            font=("Segoe UI", 9, "bold"),
        )
        self.stop_btn.pack(side="left", padx=(0, 7))

        self.close_btn = PhoneButton(
            row,
            text="▼ FECHAR",
            command=lambda: self._handle_command(GateCommand.CLOSE),
            width=95,
            height=54,
            radius=14,
            bg_color=ACCENT_RED_DARK,
            hover_color=ACCENT_RED,
            border_color="#FB7185",
            font=("Segoe UI", 9, "bold"),
        )
        self.close_btn.pack(side="left")

        # RF Telemetry Card
        tele = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        tele.pack(fill="both", expand=True, pady=(0, 4))

        tk.Label(
            tele,
            text="TELEMETRIA DO TRANSMISSOR RF",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=12, pady=(8, 4))

        self.tele_proto_lbl = tk.Label(
            tele,
            text="Protocolo: HT6P20B (Código Fixo)",
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        )
        self.tele_proto_lbl.pack(anchor="w", padx=12, pady=1)

        self.tele_code_lbl = tk.Label(
            tele,
            text="Frame Hex: —",
            bg=BG_CARD,
            fg=ACCENT_CYAN,
            font=("Consolas", 10, "bold"),
        )
        self.tele_code_lbl.pack(anchor="w", padx=12, pady=1)

        self.tele_status_lbl = tk.Label(
            tele,
            text="Pronto para transmitir sinal RF",
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8),
            wraplength=274,
            justify="left",
        )
        self.tele_status_lbl.pack(anchor="w", padx=12, pady=(4, 8))

    def _draw_gate_scene(self) -> None:
        """Render the animated motorized gate + RF radio waves onto gate_canvas."""
        c = self.gate_canvas
        c.delete("all")

        # Card background
        draw_rounded_rect(c, 1, 1, 299, 187, 16, fill=BG_CARD, outline=BORDER_SUBTLE, width=1)

        # Night sky & ground
        draw_rounded_rect(c, 10, 10, 290, 144, 12, fill="#0D1526", outline="#1E293B", width=1)
        c.create_rectangle(11, 126, 289, 143, fill="#1E293B", outline="")

        # Driveway opening area
        c.create_rectangle(52, 62, 248, 126, fill="#070B14", outline="")

        # Sliding gate leaf (position 0.0 = closed across [52..248], 1.0 = slid open to the right/behind pillar)
        gate_span = 196
        pos = self.controller.position
        offset_x = pos * (gate_span - 14)
        gx0 = 52 + offset_x
        gx1 = min(248, gx0 + gate_span)

        if gx1 > gx0 + 2:
            c.create_rectangle(gx0, 68, gx1, 124, fill="#1E3A5F", outline=ACCENT_CYAN, width=1.5)
            # Vertical gate bars
            bar_x = gx0 + 12
            while bar_x < gx1 - 6:
                c.create_line(bar_x, 70, bar_x, 123, fill="#38BDF8", width=1.5)
                bar_x += 14
            # Horizontal mid rail
            c.create_line(gx0, 96, gx1, 96, fill="#7DD3FC", width=1.5)

        # Left & right concrete pillars (drawn above gate edge so gate slides behind right wall)
        c.create_rectangle(248, 56, 290, 143, fill="#0D1526", outline="")
        c.create_rectangle(28, 56, 52, 128, fill="#334155", outline="#475569", width=1)
        c.create_rectangle(248, 56, 272, 128, fill="#334155", outline="#475569", width=1)
        c.create_rectangle(25, 52, 55, 58, fill="#475569", outline="")
        c.create_rectangle(245, 52, 275, 58, fill="#475569", outline="")

        # Beacon lamp on right pillar
        state = self.controller.state
        beacon_on = False
        beacon_color = "#475569"
        if state in (GateState.OPENING, GateState.CLOSING):
            beacon_on = (int(self._blink_phase * 4) % 2) == 0
            beacon_color = ACCENT_AMBER if beacon_on else "#451A03"
        elif state == GateState.OPEN:
            beacon_color = ACCENT_GREEN
        elif state == GateState.STOPPED:
            beacon_color = ACCENT_AMBER
        else:
            beacon_color = "#7F1D1D"

        c.create_oval(255, 41, 265, 51, fill=beacon_color, outline="#94A3B8", width=1)

        # RF emitter + expanding wave arcs when transmitting
        ex, ey = 150, 38
        c.create_oval(ex - 4, ey - 4, ex + 4, ey + 4, fill=ACCENT_CYAN if self._tx_pulse_alpha > 0 else "#334155", outline="")
        if self._tx_pulse_alpha > 0:
            for idx in range(3):
                prog = (1.0 - self._tx_pulse_alpha) + idx * 0.22
                if 0.05 < prog < 1.0:
                    rad = 8 + prog * 34
                    c.create_arc(
                        ex - rad,
                        ey - rad,
                        ex + rad,
                        ey + rad,
                        start=20,
                        extent=140,
                        style="arc",
                        outline=ACCENT_CYAN,
                        width=2,
                    )

        # Status & percentage row inside bottom of gate card
        pct = int(round(pos * 100))
        badge_color = {
            GateState.CLOSED: "#94A3B8",
            GateState.OPEN: ACCENT_GREEN,
            GateState.OPENING: ACCENT_CYAN,
            GateState.CLOSING: ACCENT_AMBER,
            GateState.STOPPED: ACCENT_AMBER,
        }[state]

        c.create_text(18, 164, text=f"ESTADO: {state.value}", fill=badge_color, font=("Segoe UI", 9, "bold"), anchor="w")
        c.create_text(282, 164, text=f"{pct}%", fill=TEXT_PRIMARY, font=("Segoe UI", 9, "bold"), anchor="e")

        # Progress bar track
        c.create_rectangle(16, 174, 284, 179, fill="#1E293B", outline="")
        if pct > 0:
            fill_w = 16 + (268 * pos)
            c.create_rectangle(16, 174, fill_w, 179, fill=badge_color, outline="")

    def _build_config_tab(self) -> None:
        tab = self.tabs["config"]

        tk.Label(
            tab,
            text="CONFIGURAÇÃO RF & HARDWARE",
            bg=BG_SCREEN,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w", pady=(4, 8))

        # Frequency section
        tk.Label(tab, text="Frequência da Portadora (MHz)", bg=BG_SCREEN, fg=TEXT_SECONDARY, font=("Segoe UI", 8, "bold")).pack(
            anchor="w"
        )
        freq_row = tk.Frame(tab, bg=BG_SCREEN)
        freq_row.pack(fill="x", pady=(4, 8))
        self.freq_btns: dict[str, PhoneButton] = {}
        for freq in FREQUENCIES_MHZ:
            btn = PhoneButton(
                freq_row,
                text=freq,
                command=lambda f=freq: self._set_frequency(f),
                width=70,
                height=30,
                radius=9,
                bg_color=BG_CARD_ALT,
                hover_color="#253552",
                border_color=BORDER_SUBTLE,
                font=("Segoe UI", 8, "bold"),
            )
            btn.pack(side="left", padx=(0, 6))
            self.freq_btns[freq] = btn

        # Protocol section
        tk.Label(tab, text="Codificação / Protocolo", bg=BG_SCREEN, fg=TEXT_SECONDARY, font=("Segoe UI", 8, "bold")).pack(
            anchor="w"
        )
        proto_row = tk.Frame(tab, bg=BG_SCREEN)
        proto_row.pack(fill="x", pady=(4, 8))
        self.proto_btns: dict[str, PhoneButton] = {}
        for proto in PROTOCOLS:
            short = "HT6P20B Fixo" if "Fixo" in proto else "HCS301 Rolling"
            btn = PhoneButton(
                proto_row,
                text=short,
                command=lambda p=proto: self._set_protocol(p),
                width=146,
                height=32,
                radius=9,
                bg_color=BG_CARD_ALT,
                hover_color="#253552",
                border_color=BORDER_SUBTLE,
                font=("Segoe UI", 8, "bold"),
            )
            btn.pack(side="left", padx=(0, 8))
            self.proto_btns[proto] = btn

        # Device Code + Travel Time
        code_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        code_card.pack(fill="x", pady=(0, 8))

        code_top = tk.Frame(code_card, bg=BG_CARD)
        code_top.pack(fill="x", padx=10, pady=(8, 6))
        tk.Label(code_top, text="Código ID (Hex):", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 8, "bold")).pack(
            side="left"
        )
        self.code_var = tk.StringVar(value=self.controller.config.device_code)
        code_entry = tk.Entry(
            code_top,
            textvariable=self.code_var,
            bg="#0A101D",
            fg=ACCENT_CYAN,
            insertbackground=ACCENT_CYAN,
            relief="flat",
            font=("Consolas", 10, "bold"),
            width=10,
        )
        code_entry.pack(side="left", padx=8)
        code_entry.bind("<FocusOut>", lambda _e: self._save_code_input())
        code_entry.bind("<Return>", lambda _e: self._save_code_input())

        PhoneButton(
            code_top,
            text="Gerar",
            command=self._generate_code,
            width=64,
            height=26,
            radius=8,
            bg_color=BG_CARD_ALT,
            hover_color="#253552",
            border_color=ACCENT_CYAN,
            font=("Segoe UI", 8, "bold"),
            parent_bg=BG_CARD,
        ).pack(side="right")

        travel_row = tk.Frame(code_card, bg=BG_CARD)
        travel_row.pack(fill="x", padx=10, pady=(0, 8))
        tk.Label(travel_row, text="Percurso do Portão:", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 8, "bold")).pack(
            side="left"
        )
        self.travel_lbl = tk.Label(
            travel_row,
            text=f"{self.controller.config.travel_time_sec:.0f}s",
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            width=4,
        )
        self.travel_lbl.pack(side="right")
        PhoneButton(
            travel_row,
            text="+",
            command=lambda: self._adjust_travel(1.0),
            width=28,
            height=24,
            radius=6,
            bg_color=BG_CARD_ALT,
            hover_color="#253552",
            parent_bg=BG_CARD,
        ).pack(side="right", padx=2)
        PhoneButton(
            travel_row,
            text="-",
            command=lambda: self._adjust_travel(-1.0),
            width=28,
            height=24,
            radius=6,
            bg_color=BG_CARD_ALT,
            hover_color="#253552",
            parent_bg=BG_CARD,
        ).pack(side="right", padx=2)

        # Hardware output mode
        tk.Label(tab, text="Saída do Transmissor RF", bg=BG_SCREEN, fg=TEXT_SECONDARY, font=("Segoe UI", 8, "bold")).pack(
            anchor="w"
        )
        mode_row = tk.Frame(tab, bg=BG_SCREEN)
        mode_row.pack(fill="x", pady=(4, 6))
        self.mode_btns: dict[str, PhoneButton] = {}
        mode_labels = [("simulation", "Simular"), ("shelly", "Shelly Gen3"), ("serial", "USB"), ("http", "HTTP")]
        for key, label in mode_labels:
            btn = PhoneButton(
                mode_row,
                text=label,
                command=lambda m=key: self._set_tx_mode(m),
                width=71,
                height=30,
                radius=9,
                bg_color=BG_CARD_ALT,
                hover_color="#253552",
                border_color=BORDER_SUBTLE,
                font=("Segoe UI", 8, "bold"),
            )
            btn.pack(side="left", padx=(0, 5))
            self.mode_btns[key] = btn

        # Dynamic Hardware Parameters Card
        self.hw_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        self.hw_card.pack(fill="x", pady=(0, 8))

        self.shelly_frame = tk.Frame(self.hw_card, bg=BG_CARD)
        tk.Label(
            self.shelly_frame,
            text="IP do Shelly 1 Gen3 (ative Auto Off = 1s):",
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=8, pady=(6, 2))
        self.shelly_var = tk.StringVar(value=self.controller.config.shelly_host)
        shelly_entry = tk.Entry(
            self.shelly_frame,
            textvariable=self.shelly_var,
            bg="#0A101D",
            fg=ACCENT_CYAN,
            insertbackground=ACCENT_CYAN,
            relief="flat",
            font=("Consolas", 9, "bold"),
        )
        shelly_entry.pack(fill="x", padx=8, pady=(0, 8))
        shelly_entry.bind("<FocusOut>", lambda _e: self._save_shelly_host())
        shelly_entry.bind("<Return>", lambda _e: self._save_shelly_host())

        self.serial_frame = tk.Frame(self.hw_card, bg=BG_CARD)
        tk.Label(self.serial_frame, text="Porta COM:", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 8)).pack(
            side="left", padx=(8, 4), pady=8
        )
        self.port_var = tk.StringVar(value=self.controller.config.serial_port)
        self.port_menu = tk.OptionMenu(self.serial_frame, self.port_var, *list_serial_ports(), command=self._on_port_selected)
        self.port_menu.configure(
            bg="#0A101D",
            fg=TEXT_PRIMARY,
            activebackground=BG_CARD_ALT,
            activeforeground=TEXT_PRIMARY,
            highlightthickness=0,
            bd=0,
            font=("Segoe UI", 8),
        )
        self.port_menu.pack(side="left", padx=4, pady=6)
        PhoneButton(
            self.serial_frame,
            text="Atualizar",
            command=self._refresh_ports,
            width=72,
            height=26,
            radius=8,
            bg_color=BG_CARD_ALT,
            hover_color="#253552",
            font=("Segoe UI", 8),
            parent_bg=BG_CARD,
        ).pack(side="right", padx=8, pady=6)

        self.http_frame = tk.Frame(self.hw_card, bg=BG_CARD)
        tk.Label(self.http_frame, text="URL Ponte RF:", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 8)).pack(
            anchor="w", padx=8, pady=(6, 2)
        )
        self.http_var = tk.StringVar(value=self.controller.config.http_endpoint)
        http_entry = tk.Entry(
            self.http_frame,
            textvariable=self.http_var,
            bg="#0A101D",
            fg=TEXT_PRIMARY,
            insertbackground=ACCENT_CYAN,
            relief="flat",
            font=("Consolas", 8),
        )
        http_entry.pack(fill="x", padx=8, pady=(0, 8))
        http_entry.bind("<FocusOut>", lambda _e: self._save_http_endpoint())
        http_entry.bind("<Return>", lambda _e: self._save_http_endpoint())

        self.sim_frame = tk.Frame(self.hw_card, bg=BG_CARD)
        tk.Label(
            self.sim_frame,
            text="Modo Simulação ativo: sem necessidade de hardware RF externo.",
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8),
            wraplength=280,
            justify="left",
        ).pack(anchor="w", padx=10, pady=8)

        # Sound toggle + Sketch viewer buttons
        bottom_actions = tk.Frame(tab, bg=BG_SCREEN)
        bottom_actions.pack(fill="x", pady=(2, 4))

        self.sound_btn = PhoneButton(
            bottom_actions,
            text="🔊 Som: Ligado",
            command=self._toggle_sound,
            width=136,
            height=34,
            radius=10,
            bg_color=BG_CARD_ALT,
            hover_color="#253552",
            border_color=BORDER_SUBTLE,
            font=("Segoe UI", 8, "bold"),
        )
        self.sound_btn.pack(side="left", padx=(0, 8))

        PhoneButton(
            bottom_actions,
            text="</> Código Arduino",
            command=self._show_arduino_sketch,
            width=156,
            height=34,
            radius=10,
            bg_color="#112A3E",
            hover_color="#163B57",
            border_color=ACCENT_CYAN,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        self._sync_config_ui()

    def _build_history_tab(self) -> None:
        tab = self.tabs["history"]
        hdr = tk.Frame(tab, bg=BG_SCREEN)
        hdr.pack(fill="x", pady=(4, 8))
        tk.Label(
            hdr,
            text="HISTÓRICO DE SINAIS",
            bg=BG_SCREEN,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left")

        PhoneButton(
            hdr,
            text="Limpar",
            command=self._clear_history,
            width=64,
            height=28,
            radius=8,
            bg_color="#2A1622",
            hover_color="#4C1D33",
            border_color=ACCENT_RED_DARK,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="right")

        list_wrap = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        list_wrap.pack(fill="both", expand=True, pady=(0, 6))

        self.history_listbox = tk.Listbox(
            list_wrap,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectbackground="#1E3A5F",
            selectforeground=TEXT_PRIMARY,
            bd=0,
            highlightthickness=0,
            font=("Consolas", 8),
            activestyle="none",
        )
        self.history_listbox.pack(fill="both", expand=True, padx=6, pady=6)
        self._refresh_history_list()

    def _build_bottom_nav(self) -> None:
        """Bottom smartphone navigation bar & gesture indicator pill."""
        nav_wrap = tk.Frame(self.screen_frame, bg=BG_SCREEN)
        nav_wrap.pack(fill="x", side="bottom", padx=10, pady=(2, 6))

        bar = tk.Frame(nav_wrap, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        bar.pack(fill="x", pady=(0, 6))

        self.nav_btns: dict[str, PhoneButton] = {}
        items = [("control", "Controle"), ("config", "RF / Config"), ("history", "Histórico")]
        for key, label in items:
            btn = PhoneButton(
                bar,
                text=label,
                command=lambda k=key: self.switch_tab(k),
                width=96,
                height=34,
                radius=10,
                bg_color=BG_CARD,
                hover_color=BG_CARD_ALT,
                border_color=BG_CARD,
                font=("Segoe UI", 8, "bold"),
                parent_bg=BG_CARD,
            )
            btn.pack(side="left", padx=2, pady=3)
            self.nav_btns[key] = btn

        # Home gesture pill
        pill_canvas = tk.Canvas(nav_wrap, width=300, height=8, bg=BG_SCREEN, highlightthickness=0, bd=0)
        pill_canvas.pack()
        draw_rounded_rect(pill_canvas, 95, 2, 205, 6, 2, fill="#475569", outline="")

    def switch_tab(self, tab_key: str) -> None:
        """Switch visible smartphone screen tab."""
        self._active_tab = tab_key
        for key, frame in self.tabs.items():
            frame.pack_forget()
            if key == tab_key:
                self.nav_btns[key].set_colors("#112A3E", "#163B57", ACCENT_CYAN)
            else:
                self.nav_btns[key].set_colors(BG_CARD, BG_CARD_ALT, BG_CARD)
        self.tabs[tab_key].pack(fill="both", expand=True)
        if tab_key == "history":
            self._refresh_history_list()

    def _handle_command(self, command: GateCommand) -> None:
        self._save_code_input()
        self._save_shelly_host()
        self._save_http_endpoint()
        result = self.controller.send_command(command)
        self._tx_pulse_alpha = 1.0
        self._play_rf_beep(result.success)

        self.tele_code_lbl.configure(text=f"Frame Hex: {result.payload_hex}")
        self.tele_status_lbl.configure(
            text=result.detail,
            fg=ACCENT_GREEN if result.success else ACCENT_RED,
        )
        self._refresh_history_list()
        self._draw_gate_scene()

    def _play_rf_beep(self, success: bool) -> None:
        if not self.controller.config.sound_enabled or winsound is None:
            return
        try:
            freq = 1480 if success else 420
            dur = 55 if success else 140
            self.root.after(1, lambda: winsound.Beep(freq, dur))
        except Exception:
            pass

    def _set_frequency(self, freq: str) -> None:
        self.controller.config.frequency_mhz = freq
        self.controller.save()
        self._sync_config_ui()

    def _set_protocol(self, proto: str) -> None:
        self.controller.config.protocol = proto
        self.controller.save()
        self._sync_config_ui()

    def _set_tx_mode(self, mode: str) -> None:
        self.controller.config.tx_mode = mode
        self.controller.save()
        self._sync_config_ui()

    def _generate_code(self) -> None:
        new_code = self.controller.generate_random_code()
        self.code_var.set(new_code)

    def _save_code_input(self) -> None:
        self.controller.config.device_code = self.code_var.get()
        clean = self.controller.config.normalized_device_code()
        self.controller.config.device_code = clean
        self.code_var.set(clean)
        self.controller.save()

    def _save_http_endpoint(self) -> None:
        val = self.http_var.get().strip()
        if val:
            self.controller.config.http_endpoint = val
            self.controller.save()

    def _save_shelly_host(self) -> None:
        val = self.shelly_var.get().strip()
        if val:
            self.controller.config.shelly_host = val
            self.controller.save()

    def _adjust_travel(self, delta: float) -> None:
        val = max(2.0, min(25.0, self.controller.config.travel_time_sec + delta))
        self.controller.config.travel_time_sec = val
        self.travel_lbl.configure(text=f"{val:.0f}s")
        self.controller.save()

    def _on_port_selected(self, port: str) -> None:
        self.controller.config.serial_port = port
        self.controller.save()

    def _refresh_ports(self) -> None:
        ports = list_serial_ports()
        menu = self.port_menu["menu"]
        menu.delete(0, "end")
        for p in ports:
            menu.add_command(label=p, command=lambda val=p: (self.port_var.set(val), self._on_port_selected(val)))
        if self.port_var.get() not in ports:
            self.port_var.set(ports[0])
            self._on_port_selected(ports[0])

    def _toggle_sound(self) -> None:
        self.controller.config.sound_enabled = not self.controller.config.sound_enabled
        self.controller.save()
        self._sync_config_ui()

    def _clear_history(self) -> None:
        self.controller.clear_history()
        self._refresh_history_list()

    def _refresh_history_list(self) -> None:
        self.history_listbox.delete(0, "end")
        if not self.controller.history:
            self.history_listbox.insert("end", "  Nenhuma transmissão registrada.")
            return
        for rec in self.controller.history:
            mark = "OK" if rec.success else "ERR"
            line = f"{rec.timestamp} {rec.command:<6} {rec.frequency_mhz}M {rec.payload_hex} [{mark}]"
            self.history_listbox.insert("end", line)

    def _sync_config_ui(self) -> None:
        cfg = self.controller.config
        self.freq_badge.configure(text=f"{cfg.frequency_mhz} MHz")
        mode_text = {
            "simulation": "SIMULAÇÃO",
            "shelly": "SHELLY GEN3",
            "serial": "USB SERIAL",
            "http": "WI-FI HTTP",
        }.get(cfg.tx_mode, "RF")
        self.mode_badge.configure(text=mode_text)
        self.tele_proto_lbl.configure(text=f"Protocolo: {cfg.protocol}")
        self.sound_btn.set_text("🔊 Som: Ligado" if cfg.sound_enabled else "🔇 Som: Mudo")

        for freq, btn in self.freq_btns.items():
            if freq == cfg.frequency_mhz:
                btn.set_colors(ACCENT_BLUE, ACCENT_BLUE_HOVER, ACCENT_CYAN)
            else:
                btn.set_colors(BG_CARD_ALT, "#253552", BORDER_SUBTLE)

        for proto, btn in self.proto_btns.items():
            if proto == cfg.protocol:
                btn.set_colors(ACCENT_BLUE, ACCENT_BLUE_HOVER, ACCENT_CYAN)
            else:
                btn.set_colors(BG_CARD_ALT, "#253552", BORDER_SUBTLE)

        for mode, btn in self.mode_btns.items():
            if mode == cfg.tx_mode:
                btn.set_colors(ACCENT_BLUE, ACCENT_BLUE_HOVER, ACCENT_CYAN)
            else:
                btn.set_colors(BG_CARD_ALT, "#253552", BORDER_SUBTLE)

        self.shelly_frame.pack_forget()
        self.serial_frame.pack_forget()
        self.http_frame.pack_forget()
        self.sim_frame.pack_forget()
        if cfg.tx_mode == "shelly":
            self.shelly_frame.pack(fill="x")
        elif cfg.tx_mode == "serial":
            self.serial_frame.pack(fill="x")
        elif cfg.tx_mode == "http":
            self.http_frame.pack(fill="x")
        else:
            self.sim_frame.pack(fill="x")

    def _show_arduino_sketch(self) -> None:
        if self._sketch_overlay is not None:
            return
        overlay = tk.Frame(self.screen_frame, bg=BG_SCREEN)
        overlay.place(relx=0, rely=0.06, relwidth=1.0, relheight=0.92)
        self._sketch_overlay = overlay

        hdr = tk.Frame(overlay, bg=BG_SCREEN)
        hdr.pack(fill="x", padx=12, pady=(8, 6))
        tk.Label(hdr, text="Código Ponte Arduino / ESP32", bg=BG_SCREEN, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(
            side="left"
        )
        PhoneButton(
            hdr,
            text="Fechar",
            command=self._close_arduino_sketch,
            width=64,
            height=26,
            radius=8,
            bg_color=ACCENT_RED_DARK,
            hover_color=ACCENT_RED,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="right")

        txt = tk.Text(
            overlay,
            bg="#060A13",
            fg="#A5F3FC",
            font=("Consolas", 8),
            relief="flat",
            wrap="none",
        )
        txt.insert("1.0", ARDUINO_RF_BRIDGE_SKETCH)
        txt.configure(state="disabled")
        txt.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        def copy_code() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(ARDUINO_RF_BRIDGE_SKETCH)
            copy_btn.set_text("✓ Copiado!")

        copy_btn = PhoneButton(
            overlay,
            text="Copiar Código",
            command=copy_code,
            width=180,
            height=34,
            radius=10,
            bg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            font=("Segoe UI", 9, "bold"),
        )
        copy_btn.pack(pady=(0, 10))

    def _close_arduino_sketch(self) -> None:
        if self._sketch_overlay is not None:
            self._sketch_overlay.destroy()
            self._sketch_overlay = None

    def _animate_loop(self) -> None:
        now = time.monotonic()
        dt = min(0.1, now - self._last_tick)
        self._last_tick = now
        self._blink_phase += dt

        prev_pos = self.controller.position
        prev_state = self.controller.state
        self.controller.tick(dt)

        if self._tx_pulse_alpha > 0.0:
            self._tx_pulse_alpha = max(0.0, self._tx_pulse_alpha - dt * 1.4)
            dot_color = ACCENT_CYAN if self._tx_pulse_alpha > 0.1 else "#1E293B"
            self.status_bar.itemconfigure(self.tx_island_dot, fill=dot_color)

        # Update clock once per loop cheaply
        self.status_bar.itemconfigure(self.clock_text_id, text=time.strftime("%H:%M"))

        needs_redraw = (
            abs(self.controller.position - prev_pos) > 1e-4
            or self.controller.state != prev_state
            or self._tx_pulse_alpha > 0.0
            or self.controller.state in (GateState.OPENING, GateState.CLOSING)
        )
        if needs_redraw and self._active_tab == "control":
            self._draw_gate_scene()

        self.root.after(33, self._animate_loop)

    def run(self) -> None:
        """Start the Tkinter main event loop."""
        self.root.mainloop()
