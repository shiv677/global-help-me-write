import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import signal
import sys
import time

from dotenv import load_dotenv
import pyperclip
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)
import win32api
import win32gui
import win32process

import llm

load_dotenv(Path(__file__).resolve().parent / ".env")

HOTKEY_STR = os.getenv("HOTKEY", "alt+space").strip() or "alt+space"

user32 = ctypes.windll.user32

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

VK_CONTROL = 0x11
VK_C = 0x43
VK_V = 0x56
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13

MOD_VKS = (
    (0xA4, 0),                      # VK_LMENU
    (0xA5, KEYEVENTF_EXTENDEDKEY),  # VK_RMENU
    (0x5B, KEYEVENTF_EXTENDEDKEY),  # VK_LWIN
    (0x5C, KEYEVENTF_EXTENDEDKEY),  # VK_RWIN
    (0xA2, 0),                      # VK_LCONTROL
    (0xA3, KEYEVENTF_EXTENDEDKEY),  # VK_RCONTROL
    (0xA0, 0),                      # VK_LSHIFT
    (0xA1, 0),                      # VK_RSHIFT
)

SPECIAL_VKS = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
}


def parse_hotkey(hotkey_str: str) -> tuple[int, int]:
    mods = MOD_NOREPEAT
    vk = 0x20
    for part in hotkey_str.lower().replace(" ", "").split("+"):
        if part == "alt":
            mods |= MOD_ALT
        elif part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "meta", "super"):
            mods |= MOD_WIN
        elif part in SPECIAL_VKS:
            vk = SPECIAL_VKS[part]
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x6F + int(part[1:])
        elif len(part) == 1:
            if part.isalnum():
                vk = ord(part.upper())
            else:
                scan = win32api.VkKeyScan(part)
                if scan != -1:
                    vk = scan & 0xFF
    return mods, vk


def format_hotkey_label(hotkey_str: str) -> str:
    return "+".join(p.capitalize() for p in hotkey_str.replace(" ", "").split("+") if p)


def release_modifiers() -> None:
    held = [(vk, ext) for vk, ext in MOD_VKS if user32.GetAsyncKeyState(vk) & 0x8000]
    if not held:
        return
    if any(vk in (0xA4, 0xA5, 0x5B, 0x5C) for vk, _ in held):
        # Mask key prevents target apps from activating their Alt/Win menu bar on release
        user32.keybd_event(0xE8, 0, 0, 0)
        user32.keybd_event(0xE8, 0, KEYEVENTF_KEYUP, 0)
    for vk, ext in held:
        scan = user32.MapVirtualKeyW(vk, 0)
        user32.keybd_event(vk, scan, ext | KEYEVENTF_KEYUP, 0)


def send_ctrl_key(vk: int) -> None:
    ctrl_scan = user32.MapVirtualKeyW(VK_CONTROL, 0)
    key_scan = user32.MapVirtualKeyW(vk, 0)
    user32.keybd_event(VK_CONTROL, ctrl_scan, 0, 0)
    user32.keybd_event(vk, key_scan, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk, key_scan, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, ctrl_scan, KEYEVENTF_KEYUP, 0)


def safe_clipboard_get():
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    try:
        return pyperclip.paste()
    except Exception:
        return None


def safe_clipboard_set(text: str) -> bool:
    try:
        pyperclip.copy(text)
        return True
    except Exception:
        return False


def grab_selected_text() -> str:
    release_modifiers()
    time.sleep(0.05)
    saved_clip = safe_clipboard_get()
    seq = user32.GetClipboardSequenceNumber()
    send_ctrl_key(VK_C)

    copied = None
    deadline = time.monotonic() + 0.35
    while time.monotonic() < deadline:
        if user32.GetClipboardSequenceNumber() != seq:
            copied = safe_clipboard_get()
            if copied:
                break
        time.sleep(0.015)

    if user32.GetClipboardSequenceNumber() != seq and saved_clip is not None:
        safe_clipboard_set(saved_clip)
    return copied or ""


def focus_window(hwnd: int) -> None:
    if not hwnd or not win32gui.IsWindow(hwnd):
        return
    if win32gui.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    try:
        win32gui.SetForegroundWindow(hwnd)
        if win32gui.GetForegroundWindow() == hwnd:
            return
    except Exception:
        pass

    fg = win32gui.GetForegroundWindow()
    cur_tid = win32api.GetCurrentThreadId()
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    target_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid not in (cur_tid, fg_tid):
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    finally:
        if attached_target:
            user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


def paste_into_window(hwnd: int, text: str) -> None:
    saved_clip = safe_clipboard_get()
    if not safe_clipboard_set(text):
        return
    if not hwnd or not win32gui.IsWindow(hwnd):
        return

    focus_window(hwnd)
    deadline = time.monotonic() + 0.20
    while win32gui.GetForegroundWindow() != hwnd and time.monotonic() < deadline:
        time.sleep(0.015)
    if win32gui.GetForegroundWindow() != hwnd:
        # Leave rewritten text on clipboard so user can manually Ctrl+V
        return

    time.sleep(0.03)
    release_modifiers()
    send_ctrl_key(VK_V)
    if saved_clip is not None and saved_clip != text:
        QTimer.singleShot(
            400,
            lambda: safe_clipboard_set(saved_clip) if safe_clipboard_get() == text else None,
        )


def make_icon(kind: str, color: str, size: int = 14) -> QIcon:
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.setDevicePixelRatio(scale)
    pm.fill(Qt.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(size / 15.0, size / 15.0)

    c = QColor(color)
    pen = QPen(c, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)

    if kind == "polish":
        pen.setWidthF(1.5)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(2.7, 7.5)
        path.lineTo(6.0, 10.8)
        path.lineTo(12.3, 4.2)
        p.drawPath(path)

    elif kind == "elaborate":
        pen.setWidthF(1.25)
        p.setPen(pen)
        p.drawLine(QPointF(3.5, 1.9), QPointF(11.5, 1.9))
        p.drawLine(QPointF(3.5, 13.1), QPointF(11.5, 13.1))
        p.drawLine(QPointF(7.5, 4.3), QPointF(7.5, 10.7))
        up = QPainterPath()
        up.moveTo(5.7, 5.9)
        up.lineTo(7.5, 4.2)
        up.lineTo(9.3, 5.9)
        p.drawPath(up)
        dn = QPainterPath()
        dn.moveTo(5.7, 9.1)
        dn.lineTo(7.5, 10.8)
        dn.lineTo(9.3, 9.1)
        p.drawPath(dn)

    elif kind == "formalize":
        pen.setWidthF(1.4)
        p.setPen(pen)
        p.drawRoundedRect(QRectF(2.0, 4.8, 11.0, 7.7), 1.6, 1.6)
        handle = QPainterPath()
        handle.moveTo(5.7, 4.8)
        handle.lineTo(5.7, 3.2)
        handle.quadTo(5.7, 2.6, 6.3, 2.6)
        handle.lineTo(8.7, 2.6)
        handle.quadTo(9.3, 2.6, 9.3, 3.2)
        handle.lineTo(9.3, 4.8)
        p.drawPath(handle)

    elif kind == "create":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        star = QPainterPath()
        cx, cy, r, ri = 4.0, 4.0, 2.9, 0.9
        star.moveTo(cx, cy - r)
        star.quadTo(cx + ri * 0.5, cy - ri * 0.5, cx + r, cy)
        star.quadTo(cx + ri * 0.5, cy + ri * 0.5, cx, cy + r)
        star.quadTo(cx - ri * 0.5, cy + ri * 0.5, cx - r, cy)
        star.quadTo(cx - ri * 0.5, cy - ri * 0.5, cx, cy - r)
        p.drawPath(star)

        body = QPainterPath()
        body.moveTo(5.8, 12.6)
        body.lineTo(6.4, 10.2)
        body.lineTo(11.3, 5.3)
        body.lineTo(13.1, 7.1)
        body.lineTo(8.2, 12.0)
        body.closeSubpath()
        p.drawPath(body)

    elif kind == "close":
        pen.setWidthF(1.35)
        p.setPen(pen)
        p.drawLine(QPointF(3.2, 3.2), QPointF(11.8, 11.8))
        p.drawLine(QPointF(11.8, 3.2), QPointF(3.2, 11.8))

    p.end()
    return QIcon(pm)


def make_tray_icon() -> QIcon:
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    p.setBrush(QColor("#1F2019"))
    p.setPen(QPen(QColor("#45473D"), 3))
    p.drawRoundedRect(QRectF(4, 4, 56, 56), 14, 14)

    def draw_star(cx: float, cy: float, r: float):
        star = QPainterPath()
        star.moveTo(cx, cy - r)
        star.quadTo(cx + r * 0.16, cy - r * 0.16, cx + r, cy)
        star.quadTo(cx + r * 0.16, cy + r * 0.16, cx, cy + r)
        star.quadTo(cx - r * 0.16, cy + r * 0.16, cx - r, cy)
        star.quadTo(cx - r * 0.16, cy - r * 0.16, cx, cy - r)
        p.drawPath(star)

    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#B9CD6F"))
    draw_star(28, 34, 17)
    draw_star(46, 18, 7)
    p.end()
    return QIcon(pm)


class HotkeyThread(QThread):
    triggered = Signal()
    register_failed = Signal(str)

    def __init__(self, hotkey_str: str):
        super().__init__()
        self.hotkey_str = hotkey_str
        self.modifiers, self.vk = parse_hotkey(hotkey_str)
        self._tid = 0

    def run(self) -> None:
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._tid = win32api.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, 1, self.modifiers, self.vk):
            self._tid = 0
            self.register_failed.emit(self.hotkey_str)
            return

        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == 1:
                    self.triggered.emit()
        finally:
            self._tid = 0
            user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if self.isRunning() and self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        self.wait(1000)


class RewriteWorker(QThread):
    done = Signal(int, str)
    failed = Signal(int, str)

    def __init__(self, req_id: int, text: str, tone: str):
        super().__init__()
        self.req_id = req_id
        self.text = text
        self.tone = tone

    def run(self) -> None:
        try:
            result = llm.rewrite_text(self.text, self.tone)
            self.done.emit(self.req_id, result)
        except Exception as exc:
            self.failed.emit(self.req_id, str(exc))


class PromptEdit(QPlainTextEdit):
    submit_requested = Signal()
    cancel_requested = Signal()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key_Escape:
            self.cancel_requested.emit()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)
                return
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


class HelpMeWritePopup(QWidget):
    TONES = (("polish", "Polish"), ("elaborate", "Elaborate"), ("formalize", "Formalize"))

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self.tone = "polish"
        self.state = "compose"
        self._prev_state = "compose"
        self.original_text = ""
        self.had_selection = False
        self.prev_hwnd = 0
        self.req_id = 0
        self._active_workers: list[RewriteWorker] = []
        self._drag_offset = None
        self.hotkey_label = format_hotkey_label(HOTKEY_STR)
        self.model_name = llm.model_display_name()

        self._build_ui()
        self._set_tone("polish")
        self._set_state("compose")

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 16)

        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setFixedWidth(440)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 150))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 2)
        title = QLabel("Help me write")
        title.setObjectName("title")
        self.close_btn = QPushButton()
        self.close_btn.setObjectName("closeBtn")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setFocusPolicy(Qt.NoFocus)
        self.close_btn.setIcon(make_icon("close", "#C2C5B8", 14))
        self.close_btn.setIconSize(QSize(14, 14))
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.cancel_and_hide)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.close_btn)
        layout.addLayout(header)

        # Textarea
        self.editor = PromptEdit()
        self.editor.setObjectName("editor")
        self.editor.setPlaceholderText("Describe what you'd like to write...")
        self.editor.setFixedHeight(90)
        pal = self.editor.palette()
        pal.setColor(QPalette.PlaceholderText, QColor("#8E9282"))
        self.editor.setPalette(pal)
        self.editor.submit_requested.connect(self._on_ctrl_enter)
        self.editor.cancel_requested.connect(self.cancel_and_hide)
        layout.addWidget(self.editor)

        # Tone pill buttons
        tones_row = QHBoxLayout()
        tones_row.setSpacing(8)
        self.tone_buttons: dict[str, QPushButton] = {}
        for key, label in self.TONES:
            btn = QPushButton(f" {label}")
            btn.setObjectName("toneBtn")
            btn.setFixedHeight(30)
            btn.setIconSize(QSize(14, 14))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, t=key: self._on_tone_clicked(t))
            self.tone_buttons[key] = btn
            tones_row.addWidget(btn)
        tones_row.addStretch()
        layout.addLayout(tones_row)

        # Footer
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 8, 0, 0)
        footer.setSpacing(6)

        self.caption = QLabel()
        self.caption.setObjectName("caption")
        self.caption.setWordWrap(True)
        footer.addWidget(self.caption, 1)

        self.undo_btn = QPushButton("Undo")
        self.undo_btn.setObjectName("secondaryBtn")
        self.undo_btn.setFixedHeight(32)
        self.undo_btn.setCursor(Qt.PointingHandCursor)
        self.undo_btn.clicked.connect(self._on_undo)
        footer.addWidget(self.undo_btn)

        self.retry_btn = QPushButton("Retry")
        self.retry_btn.setObjectName("secondaryBtn")
        self.retry_btn.setFixedHeight(32)
        self.retry_btn.setCursor(Qt.PointingHandCursor)
        self.retry_btn.clicked.connect(self._on_retry)
        footer.addWidget(self.retry_btn)

        self.create_btn = QPushButton(" Create")
        self.create_btn.setObjectName("primaryBtn")
        self.create_btn.setFixedHeight(36)
        self.create_btn.setIcon(make_icon("create", "#1F2708", 15))
        self.create_btn.setIconSize(QSize(15, 15))
        self.create_btn.setCursor(Qt.PointingHandCursor)
        self.create_btn.clicked.connect(self._start_generate)
        footer.addWidget(self.create_btn)

        self.apply_btn = QPushButton("Insert")
        self.apply_btn.setObjectName("primaryBtn")
        self.apply_btn.setFixedHeight(36)
        self.apply_btn.setCursor(Qt.PointingHandCursor)
        self.apply_btn.clicked.connect(self._apply_result)
        footer.addWidget(self.apply_btn)

        layout.addLayout(footer)

        self.setStyleSheet(
            """
            QFrame#card {
                background-color: #1F2019;
                border: 1px solid #45473D;
                border-radius: 12px;
            }
            QLabel#title {
                color: #ECEEE4;
                font-family: "Segoe UI";
                font-size: 15px;
                font-weight: 600;
            }
            QPushButton#closeBtn {
                background-color: transparent;
                border: none;
                border-radius: 14px;
            }
            QPushButton#closeBtn:hover {
                background-color: #2F3127;
            }
            QPlainTextEdit#editor {
                background-color: #1F2019;
                border: 1px solid #757968;
                border-radius: 8px;
                padding: 10px 12px;
                color: #ECEEE4;
                font-family: "Segoe UI";
                font-size: 12px;
                selection-background-color: #3D4E07;
                selection-color: #E6EAE0;
            }
            QPlainTextEdit#editor:focus {
                border: 1.5px solid #B9CD6F;
            }
            QPlainTextEdit#editor QScrollBar:vertical {
                background: transparent;
                width: 8px;
                margin: 4px 2px;
            }
            QPlainTextEdit#editor QScrollBar::handle:vertical {
                background: #474A3C;
                border-radius: 4px;
                min-height: 24px;
            }
            QPlainTextEdit#editor QScrollBar::add-line:vertical,
            QPlainTextEdit#editor QScrollBar::sub-line:vertical {
                height: 0px;
            }
            QLabel#caption {
                color: #9FA392;
                font-family: "Segoe UI";
                font-size: 11px;
            }
            QPushButton#primaryBtn {
                background-color: #B9CD6F;
                color: #1F2708;
                border: none;
                border-radius: 18px;
                padding: 0 18px;
                font-family: "Segoe UI";
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton#primaryBtn:hover {
                background-color: #C8DC7E;
            }
            QPushButton#primaryBtn:pressed {
                background-color: #A8BC5E;
            }
            QPushButton#primaryBtn:disabled {
                background-color: #4A5230;
                color: #8E9578;
            }
            QPushButton#secondaryBtn {
                background-color: #26281F;
                color: #D8DCD0;
                border: 1px solid #4A4E3F;
                border-radius: 16px;
                padding: 0 10px;
                font-family: "Segoe UI";
                font-size: 12px;
                font-weight: 500;
            }
            QPushButton#secondaryBtn:hover {
                background-color: #32352A;
            }
            """
        )

    def _set_tone(self, tone: str) -> None:
        self.tone = tone
        for key, btn in self.tone_buttons.items():
            active = key == tone
            if active:
                btn.setStyleSheet(
                    """
                    QPushButton {
                        background-color: #3D4E07;
                        border: 1px solid #3D4E07;
                        border-radius: 8px;
                        padding: 0 13px 0 10px;
                        color: #E6EAE0;
                        font-family: "Segoe UI";
                        font-size: 12px;
                        font-weight: 500;
                    }
                    """
                )
                btn.setIcon(make_icon(key, "#E6EAE0", 14))
            else:
                btn.setStyleSheet(
                    """
                    QPushButton {
                        background-color: #1F2019;
                        border: 1px solid #6F7265;
                        border-radius: 8px;
                        padding: 0 13px 0 10px;
                        color: #E6EAE0;
                        font-family: "Segoe UI";
                        font-size: 12px;
                        font-weight: 500;
                    }
                    QPushButton:hover {
                        background-color: #2A2C22;
                    }
                    """
                )
                btn.setIcon(make_icon(key, "#B9CD6F", 14))

    def _set_state(self, state: str, error_msg: str = "") -> None:
        self.state = state
        thinking = state == "thinking"
        is_result = state == "result"

        self.editor.setReadOnly(thinking)
        for btn in self.tone_buttons.values():
            btn.setEnabled(not thinking)

        self.create_btn.setVisible(not is_result)
        self.create_btn.setEnabled(not thinking)
        self.create_btn.setText(" Writing..." if thinking else " Create")

        self.undo_btn.setVisible(is_result)
        self.retry_btn.setVisible(is_result)
        self.apply_btn.setVisible(is_result)
        if not self.prev_hwnd:
            self.apply_btn.setText("Copy")
        else:
            self.apply_btn.setText("Replace" if self.had_selection else "Insert")

        is_local = llm.is_ollama_model()
        zero_vram = is_local and str(llm.KEEP_ALIVE).strip() == "0"

        if error_msg:
            first_line = (error_msg.strip().splitlines() or ["Request failed"])[0]
            short = first_line[:34] + ("..." if len(first_line) > 34 else "")
            self.caption.setStyleSheet("color: #F2B8B5; font-family: 'Segoe UI'; font-size: 11px;")
            self.caption.setText(f"Error: {short}\nCheck Ollama or .env and try again.")
        else:
            self.caption.setStyleSheet("color: #9FA392; font-family: 'Segoe UI'; font-size: 11px;")
            if thinking:
                sub = "Unloads VRAM right after." if zero_vram else "Generating via LiteLLM..."
                prefix = "Thinking offline" if is_local else "Thinking"
                self.caption.setText(f"{prefix} ({self.model_name})...\n{sub}")
            elif is_result:
                action = self.apply_btn.text().lower()
                self.caption.setText(
                    "Click a tone to refine\n"
                    f"Enter to {action} \u2022 Esc to cancel"
                )
            else:
                mode = f"Offline \u2022 {self.model_name}" if is_local else f"LiteLLM \u2022 {self.model_name}"
                if zero_vram:
                    mode += " (0 VRAM)"
                self.caption.setText(f"{mode}\n{self.hotkey_label} \u2022 Enter to create")

    def open_from_hotkey(self) -> None:
        fg = win32gui.GetForegroundWindow()
        if fg and win32process.GetWindowThreadProcessId(fg)[1] == os.getpid():
            if self.isVisible():
                self.cancel_and_hide()
            return

        self.prev_hwnd = fg
        cursor_pos = QCursor.pos()
        if fg and win32gui.IsWindow(fg):
            try:
                cx, cy = win32gui.GetCursorPos()
                l, t, r, b = win32gui.GetWindowRect(fg)
                if not (l <= cx <= r and t <= cy <= b):
                    cursor_pos = None
            except Exception:
                pass
        grabbed = grab_selected_text()
        self._open_popup(grabbed, cursor_pos)

    def open_from_tray(self) -> None:
        self.prev_hwnd = 0
        self._open_popup("", None)

    def _open_popup(self, text: str, cursor_pos: QPoint | None) -> None:
        self.req_id += 1
        self.original_text = text
        self.had_selection = bool(text)
        self.editor.setPlainText(text)
        self.editor.document().setModified(False)
        self._set_tone(self.tone)
        self._set_state("compose")

        self._position_popup(cursor_pos)
        self.show()
        self.raise_()
        self.activateWindow()
        focus_window(int(self.winId()))
        self.editor.setFocus()
        cursor = self.editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.editor.setTextCursor(cursor)

    def _screen_for_hwnd(self, hwnd: int):
        if hwnd and win32gui.IsWindow(hwnd):
            try:
                mon = win32api.MonitorFromWindow(hwnd, 2)
                dev = win32api.GetMonitorInfo(mon).get("Device")
                for s in QApplication.screens():
                    if s.name() == dev:
                        return s
            except Exception:
                pass
        return None

    def _position_popup(self, cursor_pos: QPoint | None) -> None:
        screen = (
            QApplication.screenAt(cursor_pos)
            if cursor_pos is not None
            else self._screen_for_hwnd(self.prev_hwnd) or QApplication.screenAt(QCursor.pos())
        ) or QApplication.primaryScreen()

        if self.windowHandle() is None:
            self.winId()
        if self.windowHandle() is not None:
            self.windowHandle().setScreen(screen)
        self.adjustSize()

        avail = screen.availableGeometry()
        w, h = self.width(), self.height()

        if cursor_pos is not None:
            x = cursor_pos.x() - w // 2
            y = cursor_pos.y() + 18
            if y + h > avail.bottom():
                y = cursor_pos.y() - h - 18
        else:
            x = avail.center().x() - w // 2
            y = avail.center().y() - h // 2

        x = max(avail.left() + 8, min(x, avail.right() - w - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - h - 8))
        self.move(x, y)

    def _on_tone_clicked(self, tone: str) -> None:
        self._set_tone(tone)
        if self.state == "compose":
            self.editor.setFocus()
            return
        if self.state == "result":
            src = (
                self.editor.toPlainText().strip()
                if self.editor.document().isModified()
                else self.original_text.strip()
            )
            if src:
                self._run_llm(src, tone)

    def _on_ctrl_enter(self) -> None:
        if self.state == "compose":
            self._start_generate()
        elif self.state == "result":
            self._apply_result()

    def _start_generate(self) -> None:
        text = self.editor.toPlainText().strip()
        if not text:
            self.editor.setFocus()
            return
        self.original_text = text
        self._run_llm(text, self.tone)

    def _run_llm(self, text: str, tone: str) -> None:
        self.req_id += 1
        req_id = self.req_id
        self._prev_state = self.state
        self._set_state("thinking")

        worker = RewriteWorker(req_id, text, tone)
        self._active_workers.append(worker)
        worker.done.connect(self._on_llm_done)
        worker.failed.connect(self._on_llm_failed)
        worker.finished.connect(
            lambda w=worker: (
                self._active_workers.remove(w) if w in self._active_workers else None,
                w.deleteLater(),
            )
        )
        worker.start()

    def _on_llm_done(self, req_id: int, result: str) -> None:
        if req_id != self.req_id or not self.isVisible():
            return
        self.editor.setPlainText(result)
        self.editor.document().setModified(False)
        self._set_state("result")
        self.apply_btn.setFocus()

    def _on_llm_failed(self, req_id: int, err: str) -> None:
        if req_id != self.req_id or not self.isVisible():
            return
        self._set_state(self._prev_state, error_msg=err)
        self.editor.setFocus()

    def _on_undo(self) -> None:
        self.editor.setPlainText(self.original_text)
        self.editor.document().setModified(False)
        self._set_state("compose")
        self.editor.setFocus()

    def _on_retry(self) -> None:
        if self.original_text.strip():
            self._run_llm(self.original_text, self.tone)

    def _apply_result(self) -> None:
        final_text = self.editor.toPlainText()
        target = self.prev_hwnd
        self.req_id += 1
        if target:
            focus_window(target)
        self.hide()
        QApplication.processEvents()
        if final_text:
            QTimer.singleShot(20, lambda: paste_into_window(target, final_text))

    def cancel_and_hide(self) -> None:
        target = self.prev_hwnd
        self.req_id += 1
        if target:
            focus_window(target)
        self.hide()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key_Escape:
            self.cancel_and_hide()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ControlModifier:
                self._on_ctrl_enter()
                return
            if self.state == "compose":
                self._start_generate()
                return
            if self.state == "result":
                focused = self.focusWidget()
                if isinstance(focused, QPushButton) and focused is not self.apply_btn:
                    focused.click()
                else:
                    self._apply_result()
                return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    mutex = kernel32.CreateMutexW(None, False, "Local\\GlobalHelpMeWrite_SingleInstance")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        sys.exit(0)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    popup = HelpMeWritePopup()
    hotkey_label = format_hotkey_label(HOTKEY_STR)

    tray = QSystemTrayIcon(make_tray_icon(), app)
    tray.setToolTip(f"Global Help Me Write ({hotkey_label})")

    menu = QMenu()
    open_action = menu.addAction(f"Open ({hotkey_label})")
    open_action.triggered.connect(popup.open_from_tray)
    menu.addSeparator()
    quit_action = menu.addAction("Quit")
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: popup.open_from_tray() if reason == QSystemTrayIcon.Trigger else None
    )
    tray.show()

    hotkey_thread = HotkeyThread(HOTKEY_STR)
    hotkey_thread.triggered.connect(popup.open_from_hotkey)
    hotkey_thread.register_failed.connect(
        lambda hk: tray.showMessage(
            "Global Help Me Write",
            f"Could not register global hotkey '{hk}'. Change HOTKEY in .env.",
            QSystemTrayIcon.Warning,
            5000,
        )
    )
    hotkey_thread.start()

    def cleanup():
        popup.req_id += 1
        popup.hide()
        hotkey_thread.stop()
        for w in list(popup._active_workers):
            if not w.wait(1500):
                w.terminate()
                w.wait(500)
        tray.hide()
        if mutex:
            kernel32.CloseHandle(mutex)

    quit_action.triggered.connect(app.quit)
    app.aboutToQuit.connect(cleanup)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
