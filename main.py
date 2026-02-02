from __future__ import annotations

"""
Stateless AI agent with HUD-based memory overlay.

Architecture:
- HUD overlay is sole memory source (no conversation history).
- Model reads screenshot with HUD, outputs complete replacement memory via OpenAI tools API.
- Action execution precedes HUD rendering to maintain temporal consistency.
- Screen stability detection prevents half-rendered UI captures.

Workflow per iteration:
1. Capture screenshot including current HUD overlay.
2. Send to VLM with tools schema, receive tool call with action and memory.
3. Execute action (modifies screen state).
4. Wait for screen settle.
5. Render new memory as HUD overlay.
6. Loop: next screenshot shows action result with explanatory HUD.
"""

import base64
import ctypes
import ctypes.wintypes as w
import json
import struct
import time
import urllib.request
import urllib.error
import zlib
from dataclasses import dataclass
from enum import IntFlag
from functools import cache
from pathlib import Path
from typing import Any

MODEL_NAME = "qwen3-vl-2b-instruct"
API_URL = "http://localhost:1234/v1/chat/completions"
CONVERSATION_ID = "stateless-agent-singleton"

SCREENSHOT_QUALITY = 1
SCREEN_W, SCREEN_H = {1: (1536, 864), 2: (1024, 576), 3: (512, 288)}[SCREENSHOT_QUALITY]

INPUT_DELAY_S = 0.10
DELAY_AFTER_CLICK_S = 0.85
DELAY_AFTER_TYPE_S = 0.65
DELAY_AFTER_DRAG_S = 0.60
DELAY_MOVE_HOVER_S = 1.20
DELAY_SCROLL_S = 0.30
DELAY_START_MENU_OPEN_S = 1.05

SETTLE_ENABLED = True
SETTLE_MAX_S = 2.5
SETTLE_SAMPLE_W, SETTLE_SAMPLE_H = 256, 144
SETTLE_CHECK_INTERVAL_S = 0.10
SETTLE_REQUIRED_STABLE = 2
SETTLE_CHANGE_RATIO_THRESHOLD = 0.006

HUD_MARGIN = 10
HUD_MAX_WIDTH = 1400
HUD_FONT_SIZE_PRIORITY = -26
HUD_FONT_SIZE_DETAIL = -18
HUD_FONT_SIZE_FADE = -14
HUD_FONT_WEIGHT = 700
HUD_LINE_SPACING = 3
HUD_TEXT_COLOR = 0x00FFFFFF
HUD_OUTLINE_COLOR = 0x00000000
HUD_OUTLINE_PX = 2
HUD_BG_ENABLED = True
HUD_BG_COLOR_BGR = (0, 0, 0)
HUD_BG_ALPHA = 110

OVERLAY_REASSERT_PULSES = 2
OVERLAY_REASSERT_PAUSE_S = 0.05

DEFAULT_TASK = "Click Start menu icon"

@cache
def _dll(name: str) -> ctypes.WinDLL:
    return ctypes.WinDLL(name, use_last_error=True)

user32 = _dll("user32")
gdi32 = _dll("gdi32")
kernel32 = _dll("kernel32")

try:
    ctypes.WinDLL("Shcore", use_last_error=True).SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

class MouseEvent(IntFlag):
    MOVE = 0x0001
    ABSOLUTE = 0x8000
    LEFT_DOWN = 0x0002
    LEFT_UP = 0x0004
    WHEEL = 0x0800
    HWHEEL = 0x1000

class KeyEvent(IntFlag):
    KEYUP = 0x0002
    UNICODE = 0x0004

class WinStyle(IntFlag):
    EX_TOPMOST = 0x00000008
    EX_LAYERED = 0x00080000
    EX_TRANSPARENT = 0x00000020
    EX_NOACTIVATE = 0x08000000
    EX_TOOLWINDOW = 0x00000080
    POPUP = 0x80000000

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
WHEEL_DELTA = 120
SRCCOPY = 0x00CC0020
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 2
AC_SRC_ALPHA = 1
SWP_NOSIZE = 1
SWP_NOMOVE = 2
SWP_NOACTIVATE = 16
SWP_SHOWWINDOW = 64
HWND_TOPMOST = -1
CURSOR_SHOWING = 0x00000001
TRANSPARENT = 1
DT_LEFT = 0x00000000
DT_NOPREFIX = 0x00000800
DI_NORMAL = 0x0003

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, WPARAM, LPARAM)
ULONG_PTR = ctypes.c_size_t

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
        ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]

class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", w.DWORD), ("wParamL", w.WORD), ("wParamH", w.WORD)]

class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _INPUTunion)]

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
        ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
        ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG),
        ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD),
    ]

class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", ctypes.c_uint * 1)]

class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("flags", w.DWORD),
        ("hCursor", w.HANDLE), ("ptScreenPos", w.POINT),
    ]

class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
        ("hbmMask", w.HBITMAP), ("hbmColor", w.HBITMAP),
    ]

class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte),
    ]

class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", w.HINSTANCE), ("hIcon", w.HANDLE), ("hCursor", w.HANDLE),
        ("hbrBackground", w.HANDLE), ("lpszMenuName", w.LPCWSTR),
        ("lpszClassName", w.LPCWSTR),
    ]

user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
_SendInput = user32.SendInput
_SendInput.argtypes = (w.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
_SendInput.restype = w.UINT
user32.DrawTextW.argtypes = [w.HDC, w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.RECT), w.UINT]
user32.DrawTextW.restype = ctypes.c_int
gdi32.GetTextExtentPoint32W.argtypes = [w.HDC, w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.SIZE)]
gdi32.GetTextExtentPoint32W.restype = w.BOOL
gdi32.CreateCompatibleDC.argtypes = [w.HDC]
gdi32.CreateCompatibleDC.restype = w.HDC
gdi32.CreateDIBSection.argtypes = [
    w.HDC, ctypes.POINTER(BITMAPINFO), w.UINT,
    ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD
]
gdi32.CreateDIBSection.restype = w.HBITMAP
gdi32.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
gdi32.SelectObject.restype = w.HGDIOBJ
gdi32.BitBlt.argtypes = [
    w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD
]
gdi32.BitBlt.restype = w.BOOL
gdi32.DeleteObject.argtypes = [w.HGDIOBJ]
gdi32.DeleteObject.restype = w.BOOL
gdi32.DeleteDC.argtypes = [w.HDC]
gdi32.DeleteDC.restype = w.BOOL
gdi32.SetBkMode.argtypes = [w.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [w.HDC, w.DWORD]
gdi32.SetTextColor.restype = w.DWORD
gdi32.CreateFontW.restype = w.HFONT
user32.ReleaseDC.argtypes = [w.HWND, w.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
user32.GetCursorInfo.restype = w.BOOL
user32.GetIconInfo.argtypes = [w.HICON, ctypes.POINTER(ICONINFO)]
user32.GetIconInfo.restype = w.BOOL
user32.DrawIconEx.argtypes = [
    w.HDC, ctypes.c_int, ctypes.c_int, w.HICON, ctypes.c_int,
    ctypes.c_int, w.UINT, w.HBRUSH, w.UINT
]
user32.DrawIconEx.restype = w.BOOL
user32.UpdateLayeredWindow.argtypes = [
    w.HWND, w.HDC, ctypes.POINTER(w.POINT), ctypes.POINTER(w.SIZE), w.HDC,
    ctypes.POINTER(w.POINT), w.DWORD, ctypes.POINTER(BLENDFUNCTION), w.DWORD
]
user32.UpdateLayeredWindow.restype = w.BOOL
user32.SetWindowPos.argtypes = [
    w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT
]
user32.SetWindowPos.restype = w.BOOL

def get_screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

@dataclass(slots=True)
class CoordConverter:
    sw: int
    sh: int
    mw: int
    mh: int

    def norm_to_screen(self, xn: float, yn: float) -> tuple[int, int]:
        return int(xn * self.sw / 1000), int(yn * self.sh / 1000)

    def to_win32_normalized(self, x: int, y: int) -> tuple[int, int]:
        if self.sw <= 0 or self.sh <= 0:
            return 0, 0
        return (
            max(0, min(65535, int(x * 65535 / (self.sw - 1)))) if self.sw > 1 else 0,
            max(0, min(65535, int(y * 65535 / (self.sh - 1)))) if self.sh > 1 else 0,
        )

def _send_input(inputs: list[INPUT], *, delay_s: float = INPUT_DELAY_S) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    if _SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise ctypes.WinError(ctypes.get_last_error())
    if delay_s > 0:
        time.sleep(delay_s)

def mouse_move(x: int, y: int, conv: CoordConverter) -> None:
    ax, ay = conv.to_win32_normalized(x, y)
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(ax, ay, 0, MouseEvent.MOVE | MouseEvent.ABSOLUTE, 0, 0)
    _send_input([i])

def mouse_click(x: int, y: int, conv: CoordConverter) -> None:
    ax, ay = conv.to_win32_normalized(x, y)
    inputs = []
    for flag in (MouseEvent.MOVE, MouseEvent.LEFT_DOWN, MouseEvent.LEFT_UP):
        i = INPUT(type=INPUT_MOUSE)
        i.mi = MOUSEINPUT(ax, ay, 0, int(flag) | int(MouseEvent.ABSOLUTE), 0, 0)
        inputs.append(i)
    _send_input(inputs)

def mouse_drag(x1: int, y1: int, x2: int, y2: int, conv: CoordConverter) -> None:
    ax1, ay1 = conv.to_win32_normalized(x1, y1)
    ax2, ay2 = conv.to_win32_normalized(x2, y2)

    def send(flags: int, dx: int, dy: int, *, delay: float = INPUT_DELAY_S) -> None:
        inp = INPUT(type=INPUT_MOUSE)
        inp.mi = MOUSEINPUT(dx, dy, 0, flags, 0, 0)
        _send_input([inp], delay_s=delay)

    send(int(MouseEvent.MOVE | MouseEvent.ABSOLUTE), ax1, ay1)
    send(int(MouseEvent.LEFT_DOWN | MouseEvent.ABSOLUTE), ax1, ay1)

    for k in range(1, 15):
        t = k / 14
        dx = int(ax1 + (ax2 - ax1) * t)
        dy = int(ay1 + (ay2 - ay1) * t)
        send(int(MouseEvent.MOVE | MouseEvent.ABSOLUTE), dx, dy, delay=0.0)
        time.sleep(0.01)

    send(int(MouseEvent.LEFT_UP | MouseEvent.ABSOLUTE), ax2, ay2)

def type_text(text: str) -> None:
    if not text:
        return
    inputs = []
    for ch in text:
        b = ch.encode("utf-16le")
        for i in range(0, len(b), 2):
            cu = b[i] | (b[i + 1] << 8)
            for flags in (KeyEvent.UNICODE, KeyEvent.UNICODE | KeyEvent.KEYUP):
                inp = INPUT(type=INPUT_KEYBOARD)
                inp.ki = KEYBDINPUT(0, cu, int(flags), 0, 0)
                inputs.append(inp)
    _send_input(inputs)

def scroll(dx: float = 0.0, dy: float = 0.0) -> None:
    inputs = []
    for delta, flag in ((dy, MouseEvent.WHEEL), (dx, MouseEvent.HWHEEL)):
        if delta:
            ticks = max(1, abs(int(delta)) // 100)
            direction = 1 if delta > 0 else -1
            for _ in range(ticks):
                inp = INPUT(type=INPUT_MOUSE)
                inp.mi = MOUSEINPUT(0, 0, WHEEL_DELTA * direction, int(flag), 0, 0)
                inputs.append(inp)
    if inputs:
        _send_input(inputs)

def _capture_desktop_bgra(sw: int, sh: int, *, include_cursor: bool = True) -> bytes:
    sdc = user32.GetDC(0)
    if not sdc:
        raise ctypes.WinError(ctypes.get_last_error())

    mdc = gdi32.CreateCompatibleDC(sdc)
    if not mdc:
        user32.ReleaseDC(0, sdc)
        raise ctypes.WinError(ctypes.get_last_error())

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = sw
    bmi.bmiHeader.biHeight = -sh
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32

    bits = ctypes.c_void_p()
    hbm = gdi32.CreateDIBSection(sdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    if not hbm:
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(0, sdc)
        raise ctypes.WinError(ctypes.get_last_error())

    gdi32.SelectObject(mdc, hbm)
    if not gdi32.BitBlt(mdc, 0, 0, sw, sh, sdc, 0, 0, SRCCOPY):
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(0, sdc)
        raise ctypes.WinError(ctypes.get_last_error())

    if include_cursor:
        ci = CURSORINFO(cbSize=ctypes.sizeof(CURSORINFO))
        if user32.GetCursorInfo(ctypes.byref(ci)) and ci.flags & CURSOR_SHOWING:
            ii = ICONINFO()
            if user32.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
                x = ci.ptScreenPos.x - ii.xHotspot
                y = ci.ptScreenPos.y - ii.yHotspot
                user32.DrawIconEx(mdc, x, y, ci.hCursor, 0, 0, 0, 0, DI_NORMAL)
                if ii.hbmMask:
                    gdi32.DeleteObject(ii.hbmMask)
                if ii.hbmColor:
                    gdi32.DeleteObject(ii.hbmColor)

    out = ctypes.string_at(bits, sw * sh * 4)
    user32.ReleaseDC(0, sdc)
    gdi32.DeleteDC(mdc)
    gdi32.DeleteObject(hbm)
    return out

@cache
def _nn_maps(sw: int, sh: int, dw: int, dh: int) -> tuple[list[int], list[int]]:
    xm = [((x * sw) // dw) * 4 for x in range(dw)]
    ym = [(y * sh) // dh for y in range(dh)]
    return xm, ym

def _downsample_nn_bgra(src: bytes, sw: int, sh: int, dw: int, dh: int) -> bytes:
    if (sw, sh) == (dw, dh):
        return src
    xm, ym = _nn_maps(sw, sh, dw, dh)
    src_mv = memoryview(src)
    dst = bytearray(dw * dh * 4)
    dst_mv = memoryview(dst)
    row_bytes = sw * 4

    for y, sy in enumerate(ym):
        srow_offset = sy * row_bytes
        drow_offset = y * dw * 4
        for x, sx4 in enumerate(xm):
            di = drow_offset + x * 4
            si = srow_offset + sx4
            dst_mv[di:di+4] = src_mv[si:si+4]

    return bytes(dst)

def _encode_png_rgb(bgra: bytes, width: int, height: int) -> bytes:
    raw = bytearray((width * 3 + 1) * height)
    stride_src = width * 4
    stride_dst = width * 3 + 1
    for y in range(height):
        raw[y * stride_dst] = 0
        row = bgra[y * stride_src : (y + 1) * stride_src]
        di = y * stride_dst + 1
        raw[di : di + width * 3 : 3] = row[2::4]
        raw[di + 1 : di + width * 3 : 3] = row[1::4]
        raw[di + 2 : di + width * 3 : 3] = row[0::4]
    comp = zlib.compress(bytes(raw))
    ihdr = struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", comp) + chunk(b"IEND", b"")

def _frame_change_ratio(a: bytes, b: bytes, *, step: int = 16) -> float:
    if len(a) != len(b) or not a:
        return 1.0
    mv_a = memoryview(a)
    mv_b = memoryview(b)
    changed = 0
    total = 0
    for i in range(0, len(a) - 3, step):
        total += 1
        if mv_a[i] != mv_b[i] or mv_a[i+1] != mv_b[i+1] or mv_a[i+2] != mv_b[i+2]:
            changed += 1
    return changed / total if total else 1.0

def wait_for_screen_settle(conv: CoordConverter) -> None:
    if not SETTLE_ENABLED:
        return
    deadline = time.time() + SETTLE_MAX_S
    stable = 0
    prev = None
    while time.time() < deadline:
        full = _capture_desktop_bgra(conv.sw, conv.sh, include_cursor=True)
        sm = _downsample_nn_bgra(full, conv.sw, conv.sh, SETTLE_SAMPLE_W, SETTLE_SAMPLE_H)
        if prev is not None:
            ratio = _frame_change_ratio(prev, sm)
            if ratio <= SETTLE_CHANGE_RATIO_THRESHOLD:
                stable += 1
                if stable >= SETTLE_REQUIRED_STABLE:
                    return
            else:
                stable = 0
        prev = sm
        time.sleep(SETTLE_CHECK_INTERVAL_S)

def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

_wndproc_cb: WNDPROC = WNDPROC(_wndproc)

def _text_width_px(hdc: w.HDC, text: str) -> int:
    if not text:
        return 0
    sz = w.SIZE()
    ok = gdi32.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(sz))
    return int(sz.cx) if ok else 0

def _wrap_line(hdc: w.HDC, text: str, max_width_px: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines = []
    current = []
    for word in words:
        test = " ".join(current + [word])
        if current and _text_width_px(hdc, test) > max_width_px:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines

def _draw_text_outlined(hdc: w.HDC, text: str, rect: w.RECT, flags: int) -> None:
    if not text:
        return
    gdi32.SetTextColor(hdc, HUD_OUTLINE_COLOR)
    for ox in range(-HUD_OUTLINE_PX, HUD_OUTLINE_PX + 1):
        for oy in range(-HUD_OUTLINE_PX, HUD_OUTLINE_PX + 1):
            if ox == 0 and oy == 0:
                continue
            r = w.RECT(rect.left + ox, rect.top + oy, rect.right + ox, rect.bottom + oy)
            user32.DrawTextW(hdc, text, len(text), ctypes.byref(r), flags)
    gdi32.SetTextColor(hdc, HUD_TEXT_COLOR)
    user32.DrawTextW(hdc, text, len(text), ctypes.byref(rect), flags)

def _fill_rect_bgra(bits_ptr: ctypes.c_void_p, w_px: int, h_px: int, rect: tuple[int, int, int, int], bgr: tuple[int, int, int], alpha: int) -> None:
    if not bits_ptr:
        return
    x0, y0, x1, y1 = rect
    x0 = max(0, min(w_px, x0))
    x1 = max(0, min(w_px, x1))
    y0 = max(0, min(h_px, y0))
    y1 = max(0, min(h_px, y1))
    if x1 <= x0 or y1 <= y0:
        return

    b, g, r = bgr
    stride = w_px * 4
    base = ctypes.cast(bits_ptr, ctypes.POINTER(ctypes.c_ubyte))
    for y in range(y0, y1):
        row = y * stride + x0 * 4
        for x in range(x0, x1):
            i = row + (x - x0) * 4
            base[i + 0] = b
            base[i + 1] = g
            base[i + 2] = r
            base[i + 3] = alpha

@dataclass(slots=True)
class OverlayManager:
    w: int
    h: int
    hwnd: w.HWND | None = None
    hdc: w.HDC | None = None
    hbitmap: w.HBITMAP | None = None
    bits: ctypes.c_void_p | None = None
    _fonts: list[w.HFONT] | None = None
    _story: str = ""

    def __enter__(self) -> "OverlayManager":
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "AIAgentOverlayWindow"

        wc = WNDCLASS()
        wc.lpfnWndProc = ctypes.cast(_wndproc_cb, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = cls_name

        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:
                raise ctypes.WinError(err)

        ex = (
            WinStyle.EX_LAYERED
            | WinStyle.EX_TOPMOST
            | WinStyle.EX_NOACTIVATE
            | WinStyle.EX_TOOLWINDOW
            | WinStyle.EX_TRANSPARENT
        )

        try:
            self.hwnd = user32.CreateWindowExW(
                int(ex), cls_name, "AI Overlay", int(WinStyle.POPUP),
                0, 0, self.w, self.h, 0, 0, hinst, None
            )
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())

            self.hdc = gdi32.CreateCompatibleDC(0)
            if not self.hdc:
                raise ctypes.WinError(ctypes.get_last_error())

            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = self.w
            bmi.bmiHeader.biHeight = -self.h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32

            bits = ctypes.c_void_p()
            self.hbitmap = gdi32.CreateDIBSection(0, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not self.hbitmap:
                raise ctypes.WinError(ctypes.get_last_error())

            self.bits = bits
            gdi32.SelectObject(self.hdc, self.hbitmap)

            self._fonts = []
            for size in (HUD_FONT_SIZE_PRIORITY, HUD_FONT_SIZE_DETAIL, HUD_FONT_SIZE_FADE):
                font = gdi32.CreateFontW(size, 0, 0, 0, HUD_FONT_WEIGHT, 0, 0, 0, 1, 0, 0, 0, 0, "Consolas")
                if not font:
                    raise ctypes.WinError(ctypes.get_last_error())
                self._fonts.append(font)

            gdi32.SetBkMode(self.hdc, TRANSPARENT)
            gdi32.SetTextColor(self.hdc, HUD_TEXT_COLOR)

            self.render()
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.reassert_topmost()
        except Exception:
            self.__exit__(None, None, None)
            raise

        return self

    def __exit__(self, *exc) -> None:
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
        if self._fonts:
            for font in self._fonts:
                if font:
                    gdi32.DeleteObject(font)
        if self.hbitmap:
            gdi32.DeleteObject(self.hbitmap)
        if self.hdc:
            gdi32.DeleteDC(self.hdc)
        user32.UnregisterClassW("AIAgentOverlayWindow", kernel32.GetModuleHandleW(None))

    def reassert_topmost(self) -> None:
        if not self.hwnd:
            return
        for _ in range(OVERLAY_REASSERT_PULSES):
            if not user32.SetWindowPos(
                self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
            ):
                break
            time.sleep(OVERLAY_REASSERT_PAUSE_S)

    def set_story(self, story: str) -> None:
        self._story = story or ""

    def render(self) -> None:
        if not self.bits or not self.hwnd or not self.hdc or not self._fonts:
            return

        ctypes.memset(self.bits, 0, self.w * self.h * 4)

        if self._story:
            max_width = min(HUD_MAX_WIDTH, max(200, self.w - 2 * HUD_MARGIN))
            lines = self._story.split("\n")
            
            all_wrapped = []
            for line in lines[:6]:
                gdi32.SelectObject(self.hdc, self._fonts[0])
                all_wrapped.extend(_wrap_line(self.hdc, line, max_width))
            for line in lines[6:14]:
                gdi32.SelectObject(self.hdc, self._fonts[1])
                all_wrapped.extend(_wrap_line(self.hdc, line, max_width))
            for line in lines[14:]:
                gdi32.SelectObject(self.hdc, self._fonts[2])
                all_wrapped.extend(_wrap_line(self.hdc, line, max_width))

            font_sizes = [HUD_FONT_SIZE_PRIORITY, HUD_FONT_SIZE_DETAIL, HUD_FONT_SIZE_FADE]
            
            if HUD_BG_ENABLED and all_wrapped:
                est_height = len(all_wrapped) * (abs(HUD_FONT_SIZE_DETAIL) + HUD_LINE_SPACING)
                bg_rect = (HUD_MARGIN - 6, HUD_MARGIN - 6, HUD_MARGIN + max_width + 12, HUD_MARGIN + est_height + 12)
                _fill_rect_bgra(self.bits, self.w, self.h, bg_rect, HUD_BG_COLOR_BGR, HUD_BG_ALPHA)

            y = HUD_MARGIN
            for i, line in enumerate(all_wrapped):
                if i < 6:
                    font_idx = 0
                elif i < 14:
                    font_idx = 1
                else:
                    font_idx = 2
                gdi32.SelectObject(self.hdc, self._fonts[font_idx])
                line_height = abs(font_sizes[font_idx]) + HUD_LINE_SPACING
                rect = w.RECT(HUD_MARGIN, y, HUD_MARGIN + max_width, y + line_height)
                _draw_text_outlined(self.hdc, line, rect, DT_LEFT | DT_NOPREFIX)
                y += line_height

        bf = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
        sz = w.SIZE(self.w, self.h)
        ps = w.POINT(0, 0)
        pd = w.POINT(0, 0)

        if not user32.UpdateLayeredWindow(
            self.hwnd, 0, ctypes.byref(pd), ctypes.byref(sz),
            self.hdc, ctypes.byref(ps), 0, ctypes.byref(bf), ULW_ALPHA
        ):
            raise ctypes.WinError(ctypes.get_last_error())

        self.reassert_topmost()

@dataclass(slots=True)
class ActionCommand:
    tool: str
    memory: list[str]
    x: float | None = None
    y: float | None = None
    text: str = ""
    dx: float = 0.0
    dy: float = 0.0
    x1: float | None = None
    y1: float | None = None
    x2: float | None = None
    y2: float | None = None

class ActionExecutor:
    def __init__(self, conv: CoordConverter):
        self.conv = conv

    def execute(self, cmd: ActionCommand) -> float:
        match cmd.tool:
            case "click":
                sx, sy = self.conv.norm_to_screen(cmd.x, cmd.y)
                mouse_click(sx, sy, self.conv)
                if cmd.x <= 120 and cmd.y >= 900:
                    return max(DELAY_AFTER_CLICK_S, DELAY_START_MENU_OPEN_S)
                return DELAY_AFTER_CLICK_S
            case "move":
                sx, sy = self.conv.norm_to_screen(cmd.x, cmd.y)
                mouse_move(sx, sy, self.conv)
                return DELAY_MOVE_HOVER_S
            case "drag":
                sx1, sy1 = self.conv.norm_to_screen(cmd.x1, cmd.y1)
                sx2, sy2 = self.conv.norm_to_screen(cmd.x2, cmd.y2)
                mouse_drag(sx1, sy1, sx2, sy2, self.conv)
                return DELAY_AFTER_DRAG_S
            case "type":
                type_text(cmd.text)
                return DELAY_AFTER_TYPE_S
            case "scroll":
                scroll(cmd.dx, cmd.dy)
                return DELAY_SCROLL_S
            case _:
                return 0.0

SYSTEM_PROMPT = """You are a Windows automation agent. You receive screenshots with memory overlay text.

MEMORY RULES:
- Array of exactly 10-16 strings
- Each string max 90 characters
- Present tense only, causal facts
- Include goal, current state, possible actions
- Last line must note memory may be incorrect

OUTPUT: Use the execute_action tool with complete memory array.

COORDINATES: Top-left (0,0), bottom-right (1000,1000).

If goal complete: use tool "done"."""

TOOLS_SCHEMA = [{
    "type": "function",
    "function": {
        "name": "execute_action",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "tool": {
                    "type": "string",
                    "enum": ["click", "move", "drag", "type", "scroll", "done"]
                },
                "memory": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 90},
                    "minItems": 10,
                    "maxItems": 16
                },
                "x": {"type": "number", "minimum": 0, "maximum": 1000},
                "y": {"type": "number", "minimum": 0, "maximum": 1000},
                "x1": {"type": "number", "minimum": 0, "maximum": 1000},
                "y1": {"type": "number", "minimum": 0, "maximum": 1000},
                "x2": {"type": "number", "minimum": 0, "maximum": 1000},
                "y2": {"type": "number", "minimum": 0, "maximum": 1000},
                "text": {"type": "string", "maxLength": 2000},
                "dx": {"type": "number", "minimum": -10000, "maximum": 10000},
                "dy": {"type": "number", "minimum": -10000, "maximum": 10000}
            },
            "required": ["tool", "memory"]
        }
    }
}]

def _build_payload(curr_png: bytes, goal: str) -> dict[str, Any]:
    return {
        "model": MODEL_NAME,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": f"GOAL: {goal}\n\nAnalyze screenshot and execute next action."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(curr_png).decode()}}
            ]}
        ],
        "tools": TOOLS_SCHEMA,
        "tool_choice": {"type": "function", "function": {"name": "execute_action"}},
        "temperature": 1.5,
        "max_tokens": 800,
        "top_p": 0.8,
        "frequency_penalty": 1.1,
        "conversation_id": CONVERSATION_ID
    }

def call_vlm(curr_png: bytes, goal: str) -> dict[str, Any]:
    payload = _build_payload(curr_png, goal)
    req = urllib.request.Request(API_URL, json.dumps(payload).encode("utf-8"),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
        raise RuntimeError(f"VLM API call failed: {e}") from e

    message = data["choices"][0]["message"]
    tool_calls = message.get("tool_calls")
    if tool_calls:
        return json.loads(tool_calls[0]["function"]["arguments"])
    
    raise ValueError("No tool call in response")

def capture_screenshot(conv: CoordConverter) -> bytes:
    time.sleep(0.05)
    desk = _capture_desktop_bgra(conv.sw, conv.sh, include_cursor=True)
    return _downsample_nn_bgra(desk, conv.sw, conv.sh, conv.mw, conv.mh)

def _create_initial_hud(goal: str) -> str:
    return "\n".join([
        f"GOAL: {goal}",
        "Start button exists at bottom-left corner of taskbar.",
        "Taskbar spans bottom edge of screen horizontally.",
        "Desktop contains icons and background wallpaper.",
        "Clicking elements triggers actions or opens applications.",
        "Cursor position determines interaction target.",
        "Visual feedback indicates clickable regions.",
        "System responds to mouse and keyboard input.",
        "Memory persists only through this overlay text.",
        "Last memory may be degraded; analyze current situation."
    ])

def run_agent(goal: str, debug_dir: Path | None = None) -> None:
    sw, sh = get_screen_size()
    conv = CoordConverter(sw, sh, SCREEN_W, SCREEN_H)

    with OverlayManager(sw, sh) as ov:
        story = _create_initial_hud(goal)
        ov.set_story(story)
        ov.render()
        time.sleep(0.15)

        ex = ActionExecutor(conv)
        step = 0

        while True:
            step += 1

            bgra = capture_screenshot(conv)
            png_data = _encode_png_rgb(bgra, SCREEN_W, SCREEN_H)

            if debug_dir:
                (debug_dir / f"step{step:03d}.png").write_bytes(png_data)

            result = call_vlm(png_data, goal)
            
            cmd = ActionCommand(
                tool=result["tool"],
                memory=result["memory"],
                x=result.get("x"),
                y=result.get("y"),
                text=result.get("text", ""),
                dx=result.get("dx", 0.0),
                dy=result.get("dy", 0.0),
                x1=result.get("x1"),
                y1=result.get("y1"),
                x2=result.get("x2"),
                y2=result.get("y2")
            )

            story = "\n".join(cmd.memory)

            if cmd.tool == "done":
                ov.set_story(story)
                ov.render()
                break

            delay = ex.execute(cmd)
            time.sleep(delay)
            wait_for_screen_settle(conv)

            ov.set_story(story)
            ov.render()
            time.sleep(0.15)

def main() -> None:
    print(f"Default task: {DEFAULT_TASK}")
    choice = input("ENTER=default, 'n'=custom: ").strip().lower()
    goal = input("Task: ").strip() if choice == "n" else DEFAULT_TASK

    time.sleep(3)
    if not goal:
        return

    debug_dir = Path("dump") / f"run_{time.strftime('%Y%m%d_%H%M%S')}"
    debug_dir.mkdir(parents=True, exist_ok=True)

    run_agent(goal, debug_dir)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
