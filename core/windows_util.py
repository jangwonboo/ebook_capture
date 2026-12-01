"""Enumerate / activate host windows and derive capture rectangles (Windows-focused)."""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

try:
    import pygetwindow as gw  # type: ignore
except ImportError:
    gw = None


def window_support_available() -> bool:
    return gw is not None and sys.platform == "win32"


def list_window_titles() -> list[str]:
    """Visible top-level windows with non-empty titles, sorted."""
    if not window_support_available():
        return []
    titles: list[str] = []
    try:
        for w in gw.getAllWindows():
            try:
                t = (w.title or "").strip()
                if not t:
                    continue
                if getattr(w, "visible", True) is False:
                    continue
                titles.append(t)
            except Exception:
                continue
    except Exception:
        return []
    return sorted(set(titles))


def resolve_target_window(title: str, *, prefer_foreground: bool = True):
    """Resolve one window from a case-insensitive substring title query.

    We do explicit substring filtering over all visible windows rather than relying on
    ``pygetwindow.getWindowsWithTitle`` behavior, so partial title queries are stable.

    If multiple windows match:
    - Prefer the **foreground** window when requested.
    - Else prefer an exact title match (case-insensitive).
    - Else fall back to first enumeration order.
    """
    if not window_support_available() or not title.strip():
        raise RuntimeError("Window capture is not available on this platform")
    assert gw is not None
    key = title.strip().casefold()
    wins = []
    try:
        for w in gw.getAllWindows():
            try:
                w_title = (w.title or "").strip()
                if not w_title:
                    continue
                if getattr(w, "visible", True) is False:
                    continue
                if key in w_title.casefold():
                    wins.append(w)
            except Exception:
                continue
    except Exception as ex:
        raise RuntimeError(f"Window enumeration failed: {ex}") from ex
    if not wins:
        raise RuntimeError(f"Window not found: {title!r}")
    if len(wins) == 1:
        return wins[0]
    if prefer_foreground:
        try:
            active = gw.getActiveWindow()
        except Exception:
            active = None
        if active is not None:
            for w in wins:
                if w == active:
                    return w
    for w in wins:
        if (w.title or "").strip().casefold() == key:
            return w
    return wins[0]


def _hwnd_int(win: object) -> int:
    return int(getattr(win, "_hWnd", 0))


def _win32_modules() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    return ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore[attr-defined]


def foreground_hwnd() -> int:
    """HWND of the current foreground window (0 if unavailable)."""
    if sys.platform != "win32":
        return 0
    user32, _ = _win32_modules()
    return int(user32.GetForegroundWindow())


def is_foreground_hwnd(hwnd: int) -> bool:
    return hwnd > 0 and foreground_hwnd() == hwnd


def _unlock_foreground_for_automation() -> None:
    """Work around Windows SetForegroundWindow restrictions from background tools.

    The synthetic Alt tap is what convinces Windows this process just received
    input. Alt also toggles menu/accelerator mode in the target app: while that
    mode is on, a WinUI reader (Kindle desktop) routes arrow keys to its menu
    instead of the page, so the page-turn key silently does nothing. Only use
    this as a last resort, never on a window that is already in the foreground.
    """
    if sys.platform != "win32":
        return
    user32, _ = _win32_modules()
    ASFW_ANY = 0xFFFFFFFF
    user32.AllowSetForegroundWindow(ASFW_ANY)
    VK_MENU = 0x12
    KEYEVENTF_KEYUP = 0x0002
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.03)


def force_foreground_hwnd(hwnd: int) -> bool:
    """Bring ``hwnd`` to the foreground (Chrome/RDP need more than pygetwindow.activate)."""
    if sys.platform != "win32" or hwnd <= 0:
        return False
    user32, kernel32 = _win32_modules()
    if user32.GetForegroundWindow() == hwnd and not user32.IsIconic(hwnd):
        return True

    SW_RESTORE = 9
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() == hwnd:
        return True

    foreground = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    fg_thread = user32.GetWindowThreadProcessId(foreground, ctypes.byref(pid))
    target_thread = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    current_thread = kernel32.GetCurrentThreadId()

    attached_fg = bool(user32.AttachThreadInput(current_thread, fg_thread, True))
    attached_target = bool(user32.AttachThreadInput(current_thread, target_thread, True))
    try:
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    finally:
        if attached_target:
            user32.AttachThreadInput(current_thread, target_thread, False)
        if attached_fg:
            user32.AttachThreadInput(current_thread, fg_thread, False)
    if user32.GetForegroundWindow() == hwnd:
        return True

    _unlock_foreground_for_automation()
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    return user32.GetForegroundWindow() == hwnd


def foreground_window_title() -> str:
    """Title of the current foreground window (empty if unavailable)."""
    if sys.platform != "win32":
        return ""
    user32, _ = _win32_modules()
    hwnd = int(user32.GetForegroundWindow())
    if hwnd == 0:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def focus_window_for_keyboard(hwnd: int) -> bool:
    """Foreground the window for keyboard input without moving or clicking the mouse."""
    if sys.platform != "win32" or hwnd <= 0:
        return False
    user32, _ = _win32_modules()
    # Already active and holding its own keyboard focus: re-activating from here
    # (SwitchToThisWindow / SetFocus) can knock a WinUI reader out of the state
    # where it accepts page-turn keys.
    if is_foreground_hwnd(hwnd) and has_internal_keyboard_focus(hwnd):
        return True
    if not force_foreground_hwnd(hwnd):
        return False
    if not wait_for_internal_keyboard_focus(hwnd):
        child = find_browser_content_hwnd(hwnd)
        focus_hwnd = child if child else hwnd
        try:
            user32.SetFocus(focus_hwnd)
        except Exception:
            pass
    try:
        user32.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass
    time.sleep(0.12)
    return is_foreground_hwnd(hwnd)


_VK_BY_KEY: dict[str, int] = {
    "right": 0x27,
    "left": 0x25,
    "up": 0x26,
    "down": 0x28,
    "pagedown": 0x22,
    "pageup": 0x21,
    "home": 0x24,
    "end": 0x23,
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
}

_GA_ROOT = 2
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_EXTENDED_VKS = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28})


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("ii", _INPUTUNION),
    ]


def _vk_for_key(key: str) -> int | None:
    return _VK_BY_KEY.get(str(key or "").strip().lower())


_WHEEL_NOTCHES_BY_KEY: dict[str, int] = {
    "wheeldown": -1,
    "wheelup": 1,
}


def wheel_notches_for_key(key: str) -> int:
    """Signed wheel notches for a ``wheeldown`` / ``wheelup`` pseudo key, else 0."""
    return _WHEEL_NOTCHES_BY_KEY.get(str(key or "").strip().lower(), 0)


def click_point_for_key(key: str) -> tuple[float, float] | None:
    """``(x_ratio, y_ratio)`` for a ``click:X,Y`` pseudo key, else None.

    Ratios are relative to the capture rect (0..1). Readers that ignore both
    keys and the wheel but page on an on-screen arrow (Aladin PDF viewer) use
    this, e.g. ``click:0.965,0.527``.
    """
    text = str(key or "").strip().lower()
    if not text.startswith("click:"):
        return None
    try:
        x_text, y_text = text[len("click:"):].split(",")
        x, y = float(x_text), float(y_text)
    except ValueError:
        return None
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None
    return x, y


def is_click_key(key: str) -> bool:
    """True for ``click`` (ratios come from the config) and for ``click:X,Y`` (ratios in the key)."""
    text = str(key or "").strip().lower()
    return text == "click" or click_point_for_key(text) is not None


def click_point(
    key: str, x_ratio: float = 0.97, y_ratio: float = 0.5
) -> tuple[float, float] | None:
    """Where a click page turn clicks, as ratios of the capture rect; None when ``key`` is not one.

    ``click:X,Y`` carries its own point. Plain ``click`` uses ``x_ratio`` / ``y_ratio``
    (``next_click_x_ratio`` / ``next_click_y_ratio`` of the config), clamped to 0..1.
    """
    explicit = click_point_for_key(key)
    if explicit is not None:
        return explicit
    if str(key or "").strip().lower() == "click":
        return max(0.0, min(float(x_ratio), 1.0)), max(0.0, min(float(y_ratio), 1.0))
    return None


def _deliver_click_to_rect(
    capture_rect: tuple[int, int, int, int], point: tuple[float, float]
) -> tuple[bool, str]:
    """One left click at ``point`` (ratios of ``capture_rect``); pointer restored after."""
    import pyautogui

    left, top, width, height = capture_rect
    if width <= 0 or height <= 0:
        return False, "click needs a non-empty capture_rect"
    x = left + int(round(width * point[0]))
    y = top + int(round(height * point[1]))
    prev = pyautogui.position()
    pyautogui.moveTo(x, y)
    time.sleep(0.05)
    pyautogui.click(x, y)
    time.sleep(0.05)
    pyautogui.moveTo(prev.x, prev.y)
    return True, f"via=click at=({x},{y}) ratio=({point[0]:.3f},{point[1]:.3f})"


def _deliver_wheel_to_rect(
    capture_rect: tuple[int, int, int, int], notches: int
) -> tuple[bool, str]:
    """One wheel event over the centre of ``capture_rect``; pointer restored after."""
    import pyautogui

    left, top, width, height = capture_rect
    if width <= 0 or height <= 0:
        return False, "wheel needs a non-empty capture_rect"
    x = left + width // 2
    y = top + height // 2
    prev = pyautogui.position()
    pyautogui.moveTo(x, y)
    time.sleep(0.05)
    pyautogui.scroll(int(notches), x, y)
    time.sleep(0.05)
    pyautogui.moveTo(prev.x, prev.y)
    return True, f"via=wheel notches={notches} at=({x},{y})"


def find_browser_content_hwnd(top_hwnd: int) -> int | None:
    """Largest visible Chrome/Edge renderer child HWND, if any."""
    if sys.platform != "win32" or top_hwnd <= 0:
        return None
    user32, _ = _win32_modules()
    best_hwnd: int | None = None
    best_area = 0
    target_classes = (
        "Chrome_RenderWidgetHostHWND",
        "Chrome_WidgetWin_0",
        "MozillaWindowClass",
    )

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd: int, _lparam: int) -> bool:
        nonlocal best_hwnd, best_area
        if not user32.IsWindowVisible(hwnd):
            return True
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        cls = cls_buf.value
        if not any(token in cls for token in target_classes):
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
        if area > best_area:
            best_area = area
            best_hwnd = int(hwnd)
        return True

    user32.EnumChildWindows(top_hwnd, enum_proc, 0)
    return best_hwnd


def _sendinput_vk(vk: int) -> bool:
    if sys.platform != "win32":
        return False
    user32, _ = _win32_modules()
    INPUT_KEYBOARD = 1
    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_SCANCODE = 0x0008
    extra = ctypes.c_ulong(0)
    extra_ptr = ctypes.pointer(extra)
    inputs = (_INPUT * 2)()
    inputs[0].type = INPUT_KEYBOARD
    inputs[1].type = INPUT_KEYBOARD
    if vk in _EXTENDED_VKS:
        scan = int(user32.MapVirtualKeyW(vk, 0)) & 0xFF
        inputs[0].ii.ki = _KEYBDINPUT(
            0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_EXTENDEDKEY, 0, extra_ptr
        )
        inputs[1].ii.ki = _KEYBDINPUT(
            0,
            scan,
            KEYEVENTF_SCANCODE | KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP,
            0,
            extra_ptr,
        )
    else:
        inputs[0].ii.ki = _KEYBDINPUT(vk, 0, 0, 0, extra_ptr)
        inputs[1].ii.ki = _KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, extra_ptr)
    sent = int(user32.SendInput(2, ctypes.byref(inputs[0]), ctypes.sizeof(_INPUT)))
    return sent == 2


def _root_hwnd(hwnd: int) -> int:
    if sys.platform != "win32" or hwnd <= 0:
        return hwnd
    user32, _ = _win32_modules()
    root = int(user32.GetAncestor(hwnd, _GA_ROOT))
    return root if root else hwnd


def _keyboard_target_hwnd(top_hwnd: int) -> int:
    return find_browser_content_hwnd(top_hwnd) or top_hwnd


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def thread_focus_hwnd(hwnd: int) -> int:
    """HWND holding keyboard focus in the thread that owns ``hwnd`` (0 if none)."""
    if sys.platform != "win32" or hwnd <= 0:
        return 0
    user32, _ = _win32_modules()
    pid = wintypes.DWORD()
    thread_id = int(user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)))
    if thread_id == 0:
        return 0
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    if not user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
        return 0
    return int(info.hwndFocus or 0)


def has_internal_keyboard_focus(hwnd: int) -> bool:
    """True if the target's own window tree already holds keyboard focus.

    WinUI 3 / UWP readers (Kindle desktop) route keys to a hidden
    ``InputSiteWindowClass`` child. Calling ``SetFocus`` on the frame takes focus
    away from it and the keystroke is dropped, so callers must leave focus alone.
    """
    focus = thread_focus_hwnd(hwnd)
    if focus <= 0:
        return False
    return _root_hwnd(focus) == _root_hwnd(hwnd)


def wait_for_internal_keyboard_focus(hwnd: int, timeout_sec: float = 0.4) -> bool:
    """Poll ``has_internal_keyboard_focus``.

    A thread only reports a focus HWND while it owns the foreground queue, and
    that assignment lands a few milliseconds after ``SetForegroundWindow``
    returns, so a single immediate check reads back empty.
    """
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while True:
        if has_internal_keyboard_focus(hwnd):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def _keydown_lparam(vk: int) -> int:
    user32, _ = _win32_modules()
    scan = int(user32.MapVirtualKeyW(vk, 0)) & 0xFF
    lp = 1 | (scan << 16)
    if vk in _EXTENDED_VKS:
        lp |= 1 << 24
    return lp


def _keyup_lparam(vk: int) -> int:
    return _keydown_lparam(vk) | (1 << 30) | (1 << 31)


def _postmessage_vk(hwnd: int, vk: int) -> bool:
    if sys.platform != "win32" or hwnd <= 0:
        return False
    user32, _ = _win32_modules()
    lp_down = _keydown_lparam(vk)
    lp_up = _keyup_lparam(vk)
    ok_down = bool(user32.PostMessageW(hwnd, _WM_KEYDOWN, vk, lp_down))
    time.sleep(0.02)
    ok_up = bool(user32.PostMessageW(hwnd, _WM_KEYUP, vk, lp_up))
    return ok_down and ok_up


def _send_vk_attached(target_hwnd: int, vk: int) -> tuple[bool, str]:
    """Foreground the target, then SendInput — no mouse click.

    ``SetFocus`` is only used when the target's thread has no focus of its own;
    overriding an existing focus breaks apps that host input in a child window.
    Returns ``(ok, focus_note)``.
    """
    if sys.platform != "win32" or target_hwnd <= 0:
        return False, "focus=n/a"
    user32, kernel32 = _win32_modules()
    top = _root_hwnd(target_hwnd)
    if not force_foreground_hwnd(top):
        return False, "focus=foreground_failed"
    if wait_for_internal_keyboard_focus(target_hwnd):
        focus = thread_focus_hwnd(target_hwnd)
        return _sendinput_vk(vk), f"focus=kept@0x{focus:x}"
    target_thread = user32.GetWindowThreadProcessId(target_hwnd, None)
    current_thread = kernel32.GetCurrentThreadId()
    attached = bool(user32.AttachThreadInput(current_thread, target_thread, True))
    try:
        user32.SetFocus(target_hwnd)
        time.sleep(0.05)
        return _sendinput_vk(vk), f"focus=setfocus attached={attached}"
    finally:
        if attached:
            user32.AttachThreadInput(current_thread, target_thread, False)


def double_click_interval_sec(default: float = 0.5) -> float:
    """System double-click time in seconds (``GetDoubleClickTime``)."""
    if sys.platform != "win32":
        return default
    try:
        user32, _ = _win32_modules()
        ms = int(user32.GetDoubleClickTime())
    except Exception:
        return default
    return ms / 1000.0 if ms > 0 else default


def _reader_focus_clicks(
    left: int,
    top: int,
    width: int,
    height: int,
    *,
    count: int = 2,
    gap_sec: float = 0.06,
    x_ratio: float = 0.20,
    y_ratio: float = 0.20,
) -> tuple[int, int]:
    """Repeated single clicks inside the capture rect.

    Clicks land on the same point, so they must be spaced beyond the system
    double-click time. Otherwise Windows synthesizes ``WM_LBUTTONDBLCLK`` and
    readers act on it (Kindle zooms the page image instead of focusing it).
    """
    import pyautogui

    x = left + max(1, int(width * x_ratio))
    y = top + max(1, int(height * y_ratio))
    clicks = max(0, int(count))
    gap = max(float(gap_sec), double_click_interval_sec() + 0.05)
    for idx in range(clicks):
        pyautogui.click(x, y)
        if idx + 1 < clicks:
            time.sleep(gap)
    return x, y


def _deliver_vk_to_window(
    top_hwnd: int,
    vk: int,
    key_name: str,
    *,
    delivery: str = "auto",
) -> tuple[bool, str]:
    """Deliver one key to the reader window."""
    from core.config import (
        KEY_DELIVERY_AUTO,
        KEY_DELIVERY_POSTMESSAGE,
        KEY_DELIVERY_POSTMESSAGE_TOP,
        KEY_DELIVERY_PYAUTOGUI,
        KEY_DELIVERY_SENDINPUT,
        normalize_key_delivery,
    )

    mode = normalize_key_delivery(delivery)
    target = _keyboard_target_hwnd(top_hwnd)
    content_hwnd = target != top_hwnd

    if mode == KEY_DELIVERY_PYAUTOGUI:
        import pyautogui

        pyautogui.press(key_name)
        return True, "via=pyautogui"

    if mode == KEY_DELIVERY_SENDINPUT:
        ok, focus_note = _send_vk_attached(target, vk)
        state = "SendInput" if ok else "SendInput failed"
        return ok, f"via={state} target=0x{target:x} {focus_note}"

    if mode == KEY_DELIVERY_POSTMESSAGE:
        if _postmessage_vk(target, vk):
            return True, f"via=PostMessage target=0x{target:x}"
        return False, f"via=PostMessage failed target=0x{target:x}"

    if mode == KEY_DELIVERY_POSTMESSAGE_TOP:
        if _postmessage_vk(top_hwnd, vk):
            return True, f"via=PostMessage top=0x{top_hwnd:x}"
        return False, f"via=PostMessage top failed 0x{top_hwnd:x}"

    # auto: try paths best suited to browser vs native apps
    if content_hwnd and _postmessage_vk(target, vk):
        return True, f"via=PostMessage target=0x{target:x}"

    ok, focus_note = _send_vk_attached(target, vk)
    if ok:
        return True, f"via=SendInput target=0x{target:x} {focus_note}"

    if _postmessage_vk(target, vk):
        return True, f"via=PostMessage target=0x{target:x}"
    if content_hwnd and _postmessage_vk(top_hwnd, vk):
        return True, f"via=PostMessage top=0x{top_hwnd:x}"

    import pyautogui

    pyautogui.press(key_name)
    return True, "via=pyautogui_fallback"


def send_page_turn_key(
    key: str,
    *,
    pinned_hwnd: int = 0,
    title: str = "",
    prefer_foreground: bool = True,
    capture_rect: tuple[int, int, int, int] | None = None,
    reader_focus_clicks: int = 2,
    key_delivery: str = "auto",
    click_x_ratio: float = 0.97,
    click_y_ratio: float = 0.5,
) -> tuple[bool, str]:
    """Activate window, optional focus clicks, then send ``key``.

    ``key`` may be ``click``: one left click at (``click_x_ratio``,
    ``click_y_ratio``) of ``capture_rect`` (web readers that page on a tap in
    the right page zone, e.g. the Aladin PDF viewer).

    ``key`` may also be ``wheeldown`` / ``wheelup``: one mouse-wheel notch over
    the centre of ``capture_rect`` instead of a keystroke. Browser readers that
    ignore keyboard page turns (Aladin web viewer) still page on the wheel.
    ``click:X,Y`` clicks at those ratios of ``capture_rect`` (an on-screen
    next-page arrow, Aladin PDF viewer).
    """
    if sys.platform != "win32":
        return False, "not Windows"
    wheel_notches = wheel_notches_for_key(key)
    click_point_ = None if wheel_notches else click_point(key, click_x_ratio, click_y_ratio)
    vk = None if (wheel_notches or click_point_) else _vk_for_key(key)
    if vk is None and not wheel_notches and click_point_ is None:
        return False, f"unknown key {key!r}"

    try:
        if pinned_hwnd > 0:
            top_hwnd = pinned_hwnd
        elif title.strip():
            if not activate_window_title(title, prefer_foreground=prefer_foreground):
                return False, f"activate failed title={title!r}"
            top_hwnd = resolve_target_hwnd(title, prefer_foreground=prefer_foreground)
        else:
            return False, "no pinned_hwnd or title"
    except Exception as ex:
        return False, f"activate failed: {ex}"

    # Full re-activation, not just SetForegroundWindow: the capture phase injects
    # mouse moves (cursor parking) between activation and this call, after which
    # WinUI readers such as the Kindle app silently ignore the keystroke.
    root = _root_hwnd(top_hwnd)
    if not focus_window_for_keyboard(root) and not force_foreground_hwnd(root):
        return False, f"foreground failed top=0x{top_hwnd:x}"

    focus_note = ""
    if reader_focus_clicks > 0 and capture_rect is not None:
        left, top, width, height = capture_rect
        if width > 0 and height > 0:
            fx, fy = _reader_focus_clicks(
                left, top, width, height, count=reader_focus_clicks
            )
            focus_note = f"focus_clicks={reader_focus_clicks}@({fx},{fy})"
            time.sleep(0.05)

    time.sleep(0.08)
    key_name = str(key).strip().lower()
    if click_point_ is not None:
        if capture_rect is None:
            return False, "click page turn needs capture_rect"
        ok, via = _deliver_click_to_rect(capture_rect, click_point_)
        parts = [
            f"top=0x{top_hwnd:x}",
            f"foreground={foreground_window_title()!r}",
            "delivery='click'",
        ]
        if focus_note:
            parts.append(focus_note)
        parts.append(via)
        return ok, "; ".join(parts)
    if wheel_notches:
        if capture_rect is None:
            return False, "wheel page turn needs capture_rect"
        ok, via = _deliver_wheel_to_rect(capture_rect, wheel_notches)
        parts = [
            f"top=0x{top_hwnd:x}",
            f"foreground={foreground_window_title()!r}",
            "delivery='wheel'",
        ]
        if focus_note:
            parts.append(focus_note)
        parts.append(via)
        return ok, "; ".join(parts)
    ok, via = _deliver_vk_to_window(
        top_hwnd,
        vk,
        key_name,
        delivery=key_delivery,
    )
    parts = [
        f"top=0x{top_hwnd:x}",
        f"foreground={foreground_window_title()!r}",
        f"delivery={key_delivery!r}",
    ]
    if focus_note:
        parts.append(focus_note)
    parts.extend([via, f"vk=0x{vk:02x}"])
    return ok, "; ".join(parts)


def resolve_target_hwnd(title: str, *, prefer_foreground: bool = True) -> int:
    """HWND of the window chosen by ``resolve_target_window``."""
    w = resolve_target_window(title, prefer_foreground=prefer_foreground)
    h = _hwnd_int(w)
    if h == 0:
        raise RuntimeError("Resolved window has no HWND")
    return h


class _WINDOWINFO(ctypes.Structure):
    """TAG WINDOWINFO — rcClient is already in **screen** coordinates (see GetWindowInfo)."""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcWindow", wintypes.RECT),
        ("rcClient", wintypes.RECT),
        ("dwStyle", wintypes.DWORD),
        ("dwExStyle", wintypes.DWORD),
        ("dwWindowStatus", wintypes.DWORD),
        ("cxWindowBorders", wintypes.UINT),
        ("cyWindowBorders", wintypes.UINT),
        ("atomWindowType", ctypes.c_uint16),
        ("wCreatorVersion", ctypes.c_uint16),
    ]


def _client_area_via_getwindowinfo(hwnd: int) -> tuple[int, int, int, int] | None:
    """Preferred: GetWindowInfo.rcClient matches OS compositor / screen capture space."""
    user32 = ctypes.windll.user32
    wi = _WINDOWINFO()
    wi.cbSize = ctypes.sizeof(_WINDOWINFO)
    if not user32.GetWindowInfo(hwnd, ctypes.byref(wi)):
        return None
    rc = wi.rcClient
    left, top = int(rc.left), int(rc.top)
    width = int(rc.right - rc.left)
    height = int(rc.bottom - rc.top)
    if width < 1 or height < 1:
        return None
    return left, top, width, height


def _client_area_via_getclientrect(hwnd: int) -> tuple[int, int, int, int]:
    """Legacy: GetClientRect + ClientToScreen (can disagree with GetWindowInfo under DPI)."""
    user32 = ctypes.windll.user32
    r = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(r)):
        raise OSError("GetClientRect failed")
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    left, top = int(pt.x), int(pt.y)
    width = int(r.right - r.left)
    height = int(r.bottom - r.top)
    if width < 1 or height < 1:
        raise ValueError("client area has non-positive size")
    return left, top, width, height


def client_area_screen_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Client area in **screen** pixels — aligned with GDI/mss capture when possible."""
    if sys.platform != "win32" or hwnd == 0:
        raise RuntimeError("client_area_screen_rect requires a Windows HWND")
    got = _client_area_via_getwindowinfo(hwnd)
    if got is not None:
        return got
    return _client_area_via_getclientrect(hwnd)


def client_area_wh_for_hwnd(hwnd: int) -> tuple[int, int]:
    """Client width × height in pixels (same basis as ``client_area_screen_rect`` / pointer region)."""
    _l, _t, w, h = client_area_screen_rect(hwnd)
    return w, h


def frame_screen_rect(win: object) -> tuple[int, int, int, int]:
    """Outer window rect from pygetwindow (includes title bar and borders)."""
    return int(win.left), int(win.top), int(win.width), int(win.height)


def print_active_window_rects() -> str:
    """Print ``ACTIVE_WIN`` lines to stdout, then return the title for ``target_window_title``.

    Intended for CLI ``--active-window``: log Remote Desktop (or any) foreground window
    coords, then capture using that title as the substring match.

    Raises:
        RuntimeError: Not Windows / missing dependency / no foreground window / empty title.
    """
    if not window_support_available():
        raise RuntimeError(
            "Active window probe requires Windows with pygetwindow installed."
        )
    assert gw is not None
    aw = gw.getActiveWindow()
    if aw is None:
        raise RuntimeError("No foreground window.")
    title = (aw.title or "").strip()
    if not title:
        raise RuntimeError("Foreground window has an empty title.")
    hwnd = _hwnd_int(aw)
    fl, ft, fw, fh = frame_screen_rect(aw)
    print(f"ACTIVE_WIN title={title!r}", flush=True)
    print(f"ACTIVE_WIN hwnd_dec={hwnd} hwnd_hex=0x{hwnd:x}", flush=True)
    print(
        f"ACTIVE_WIN frame_outer left={fl} top={ft} width={fw} height={fh}",
        flush=True,
    )
    gwi = _client_area_via_getwindowinfo(hwnd)
    if gwi is not None:
        l, t, w, h = gwi
        print(
            f"ACTIVE_WIN client_screen left={l} top={t} width={w} height={h} "
            f"(right={l + w} bottom={t + h})  [capture uses this when use_window_client_rect]",
            flush=True,
        )
    else:
        print("ACTIVE_WIN client_screen GetWindowInfo FAILED", flush=True)
    try:
        cl, ct, cw, ch = _client_area_via_getclientrect(hwnd)
        print(
            f"ACTIVE_WIN client_legacy left={cl} top={ct} width={cw} height={ch}",
            flush=True,
        )
    except Exception as ex:
        print(f"ACTIVE_WIN client_legacy FAILED {ex!r}", flush=True)
    return title


def _base_rect_from_resolved_window(
    win: object,
    *,
    use_client_rect: bool,
) -> tuple[int, int, int, int]:
    """Same basis as capture: client area or outer frame."""
    if use_client_rect and sys.platform == "win32":
        try:
            return client_area_screen_rect(_hwnd_int(win))
        except Exception:
            pass
    return frame_screen_rect(win)


def window_for_hwnd(hwnd: int):
    """Return the pygetwindow object for a known HWND."""
    if not window_support_available() or hwnd <= 0:
        raise RuntimeError("Window capture is not available on this platform")
    assert gw is not None
    for w in gw.getAllWindows():
        try:
            if _hwnd_int(w) == hwnd:
                return w
        except Exception:
            continue
    raise RuntimeError(f"Window HWND not found: 0x{hwnd:x}")


def get_window_metrics_for_hwnd(
    hwnd: int,
    *,
    use_client_rect: bool = True,
) -> tuple[int, int, int, int]:
    """Return left, top, width, height for a pinned HWND."""
    w = window_for_hwnd(hwnd)
    return _base_rect_from_resolved_window(w, use_client_rect=use_client_rect)


def get_window_metrics(
    title: str,
    *,
    use_client_rect: bool = True,
    prefer_foreground: bool = True,
) -> tuple[int, int, int, int]:
    """Return left, top, width, height in screen coordinates.

    ``use_client_rect`` matches what you see inside the window frame (recommended for
    Remote Desktop: captures only the remote desktop surface, not the local title bar).
    """
    if not window_support_available():
        raise RuntimeError("Window capture is not available on this platform")
    w = resolve_target_window(title, prefer_foreground=prefer_foreground)
    return _base_rect_from_resolved_window(w, use_client_rect=use_client_rect)


def debug_rect_lines_window_capture(
    target_window_title: str,
    capture_mode: str,
    *,
    use_client_rect: bool,
    prefer_foreground: bool,
) -> list[str]:
    """Human-readable lines: outer frame, client area, preset base, final crop (screen px)."""
    if not window_support_available():
        return ["DEBUG_RECT window_util unavailable (not Windows / pygetwindow)"]
    w = resolve_target_window(
        target_window_title,
        prefer_foreground=prefer_foreground,
    )
    hwnd = _hwnd_int(w)
    fl, ft, fw, fh = frame_screen_rect(w)
    full_title = (w.title or "").replace("\n", " ")
    gwi = _client_area_via_getwindowinfo(hwnd)
    if gwi is not None:
        gl, gt, gw, gh = gwi
        gwi_msg = (
            f"DEBUG_RECT client_GetWindowInfo left={gl} top={gt} width={gw} height={gh} "
            f"(right={gl + gw} bottom={gt + gh}) [used for capture]"
        )
    else:
        gwi_msg = "DEBUG_RECT client_GetWindowInfo FAILED"
    gcr_result: tuple[int, int, int, int] | None = None
    try:
        gcr_result = _client_area_via_getclientrect(hwnd)
        cl, ct, cw, ch = gcr_result
        gcr_msg = (
            f"DEBUG_RECT client_GetClientRect+ClientToScreen left={cl} top={ct} "
            f"width={cw} height={ch} (right={cl + cw} bottom={ct + ch}) [legacy]"
        )
    except Exception as ex:
        gcr_msg = f"DEBUG_RECT client_GetClientRect failed ({ex!r})"

    delta_msg = ""
    if gwi is not None and gcr_result is not None:
        gl, gt, gw, gh = gwi
        cl, ct, cw, ch = gcr_result
        delta_msg = (
            f"DEBUG_RECT client_delta(GetWindowInfo minus legacy) "
            f"d_left={gl - cl} d_top={gt - ct} d_width={gw - cw} d_height={gh - ch}"
        )

    if gwi is not None:
        client_msg = (
            "DEBUG_RECT client_source=GetWindowInfo.rcClient "
            "(preferred vs GetClientRect for DPI/y-offset issues)"
        )
    else:
        client_msg = "DEBUG_RECT client_source=GetClientRect+ClientToScreen fallback"

    bl, bt, bw, bh = _base_rect_from_resolved_window(
        w,
        use_client_rect=use_client_rect,
    )
    pl, pt, pw, ph = rect_for_capture_mode(bl, bt, bw, bh, capture_mode)
    return [
        f"DEBUG_RECT query_substring={target_window_title!r}",
        f"DEBUG_RECT resolved_title={full_title!r}",
        f"DEBUG_RECT hwnd_dec={hwnd} hwnd_hex=0x{hwnd:x}",
        f"DEBUG_RECT frame_outer left={fl} top={ft} width={fw} height={fh}",
        gwi_msg,
        gcr_msg,
        *([delta_msg] if delta_msg else []),
        client_msg,
        f"DEBUG_RECT preset_base left={bl} top={bt} width={bw} height={bh} "
        f"(use_client_rect={use_client_rect})",
        f"DEBUG_RECT capture_mode={capture_mode}",
        f"DEBUG_RECT crop_screen left={pl} top={pt} width={pw} height={ph}  "
        f"(right={pl + pw} bottom={pt + ph})",
    ]


def activate_window_title(
    title: str,
    *,
    prefer_foreground: bool = True,
    pinned_hwnd: int = 0,
) -> bool:
    """Bring the resolved matching window to the foreground."""
    if not window_support_available() or not title.strip():
        return False
    try:
        hwnd = (
            pinned_hwnd
            if pinned_hwnd > 0
            else resolve_target_hwnd(title, prefer_foreground=prefer_foreground)
        )
        if focus_window_for_keyboard(hwnd):
            return True
        w = window_for_hwnd(hwnd)
        if getattr(w, "isMinimized", False):
            try:
                w.restore()
            except Exception:
                pass
        w.activate()
        time.sleep(0.15)
        return is_foreground_hwnd(hwnd)
    except Exception:
        return False


def rect_for_capture_mode(
    left: int,
    top: int,
    width: int,
    height: int,
    capture_mode: str,
) -> tuple[int, int, int, int]:
    """Apply horizontal third presets; vertical uses full window height."""
    if capture_mode in ("manual", "window_full", "screen_left_third"):
        return left, top, width, height
    if capture_mode == "window_left_third":
        w3 = max(1, width // 3)
        return left, top, w3, height
    if capture_mode == "window_right_third":
        w3 = max(1, width // 3)
        rem = max(1, width - 2 * w3)
        return left + 2 * w3, top, rem, height
    return left, top, width, height


def primary_screen_metrics() -> tuple[int, int, int, int]:
    """Primary monitor size; origin fixed at (0, 0) for screen_left_third."""
    if sys.platform != "win32":
        return 0, 0, 1920, 1080
    user32 = ctypes.windll.user32
    width = int(user32.GetSystemMetrics(0))  # SM_CXSCREEN
    height = int(user32.GetSystemMetrics(1))  # SM_CYSCREEN
    return 0, 0, max(1, width), max(1, height)


def virtual_screen_metrics() -> tuple[int, int, int, int]:
    """Full virtual desktop (all monitors)."""
    if sys.platform != "win32":
        return primary_screen_metrics()
    user32 = ctypes.windll.user32
    left = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    top = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    width = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    height = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    return left, top, max(1, width), max(1, height)


def screen_left_third_rect() -> tuple[int, int, int, int]:
    """Target outer-window layout: (0,0), width = primary/3, height = primary full."""
    _left, _top, sw, sh = primary_screen_metrics()
    return 0, 0, max(1, sw // 3), sh


# --- Monitor enumeration + arbitrary window fit (capture_scale / capture_monitor) ---
# Works on whatever display backs the current desktop: physical panel, an RDP
# virtual display, or a console-side virtual-display-driver monitor. Enlarging
# the reader window on the active monitor is environment-agnostic.

class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", ctypes.c_wchar * 32),
    ]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.RECT),
    ctypes.c_double,
)


def list_monitors() -> list[dict]:
    """Monitors on the current desktop, virtual-desktop coords (physical pixels).

    Each entry: index, left, top, width, height, work=(l,t,w,h), primary, device.
    Returns [] off Windows. In an RDP session this is the RDP virtual display.
    """
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    try:  # physical pixels, consistent with capture
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    out: list[dict] = []

    def _cb(hmon, _hdc, _lprc, _lp):
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            m, w = mi.rcMonitor, mi.rcWork
            out.append(
                {
                    "index": len(out),
                    "left": int(m.left),
                    "top": int(m.top),
                    "width": int(m.right - m.left),
                    "height": int(m.bottom - m.top),
                    "work": (
                        int(w.left),
                        int(w.top),
                        int(w.right - w.left),
                        int(w.bottom - w.top),
                    ),
                    "primary": bool(mi.dwFlags & 1),
                    "device": str(mi.szDevice),
                }
            )
        return 1

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(_cb), 0)
    return out


def monitor_rect(
    index: int, *, use_work_area: bool = True
) -> tuple[int, int, int, int] | None:
    """Rect of monitor ``index`` (<0 = primary). None if index out of range."""
    mons = list_monitors()
    if not mons:
        return None
    if index is None or index < 0:
        chosen = next((m for m in mons if m["primary"]), mons[0])
    elif index < len(mons):
        chosen = mons[index]
    else:
        return None
    if use_work_area:
        return chosen["work"]
    return (chosen["left"], chosen["top"], chosen["width"], chosen["height"])


def clamp_size_keep_aspect(
    w: int, h: int, max_w: int, max_h: int
) -> tuple[int, int, float]:
    """Shrink (w,h) uniformly to fit within (max_w,max_h); return (w,h,factor).

    factor is the applied shrink (1.0 = no clamp). Aspect ratio preserved.
    """
    if w <= 0 or h <= 0:
        return w, h, 1.0
    factor = 1.0
    if max_w > 0 and w > max_w:
        factor = min(factor, max_w / w)
    if max_h > 0 and h > max_h:
        factor = min(factor, max_h / h)
    return max(1, int(round(w * factor))), max(1, int(round(h * factor))), factor


def fit_window_to_rect(
    hwnd: int, left: int, top: int, width: int, height: int
) -> tuple[int, int, int, int]:
    """Move/resize the outer window to an arbitrary screen rect."""
    if sys.platform != "win32" or hwnd <= 0:
        raise RuntimeError("fit_window_to_rect requires a Windows HWND")
    user32 = ctypes.windll.user32
    SWP_SHOWWINDOW = 0x0040
    SWP_NOZORDER = 0x0004
    user32.SetWindowPos(
        int(hwnd), 0, int(left), int(top), int(width), int(height),
        SWP_SHOWWINDOW | SWP_NOZORDER,
    )
    time.sleep(0.2)
    return int(left), int(top), int(width), int(height)


def frame_screen_rect_for_hwnd(hwnd: int) -> tuple[int, int, int, int]:
    """Outer window rect (title bar + borders) in screen pixels."""
    if sys.platform != "win32" or hwnd <= 0:
        raise RuntimeError("frame_screen_rect_for_hwnd requires a Windows HWND")
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError("GetWindowRect failed")
    left, top = int(rect.left), int(rect.top)
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    if width < 1 or height < 1:
        raise ValueError("window frame has non-positive size")
    return left, top, width, height


def fit_window_to_screen_left_third(hwnd: int) -> tuple[int, int, int, int]:
    """Move/resize the reader outer window to the primary left third, full height."""
    if sys.platform != "win32" or hwnd <= 0:
        raise RuntimeError("fit_window_to_screen_left_third requires a Windows HWND")
    user32 = ctypes.windll.user32
    _left, _top, target_w, target_h = screen_left_third_rect()
    SWP_SHOWWINDOW = 0x0040
    user32.SetWindowPos(int(hwnd), 0, 0, 0, target_w, target_h, SWP_SHOWWINDOW)
    time.sleep(0.2)
    return 0, 0, target_w, target_h


def capture_rect_screen_left_third(
    hwnd: int,
    *,
    use_client_rect: bool = True,
) -> tuple[int, int, int, int]:
    """Capture rect after reader window is fitted to the left third."""
    if use_client_rect:
        return client_area_screen_rect(hwnd)
    return frame_screen_rect_for_hwnd(hwnd)


def describe_window_screen_left_third_fit(hwnd: int) -> tuple[bool, list[str]]:
    """Inspect whether the reader window fills the left third after fit."""
    target_l, target_t, target_w, target_h = screen_left_third_rect()
    frame_l, frame_t, frame_w, frame_h = frame_screen_rect_for_hwnd(hwnd)
    client_l, client_t, client_w, client_h = client_area_screen_rect(hwnd)
    tol = 12
    ok = (
        abs(frame_l - target_l) <= tol
        and abs(frame_t - target_t) <= tol
        and frame_w >= target_w - 40
        and frame_h >= target_h - 40
    )
    lines = [
        "DEBUG_RECT mode=screen_left_third_fit",
        f"DEBUG_RECT target_frame left={target_l} top={target_t} width={target_w} "
        f"height={target_h} (right={target_l + target_w} bottom={target_t + target_h})",
        f"DEBUG_RECT actual_frame left={frame_l} top={frame_t} width={frame_w} "
        f"height={frame_h} (right={frame_l + frame_w} bottom={frame_t + frame_h})",
        f"DEBUG_RECT capture_client left={client_l} top={client_t} width={client_w} "
        f"height={client_h} (right={client_l + client_w} bottom={client_t + client_h})",
        f"DEBUG_RECT reader_fit_ok={ok}",
    ]
    return ok, lines


def debug_rect_lines_screen_fixed(capture_mode: str, hwnd: int = 0) -> list[str]:
    """Inspect primary screen metrics and reader fit for screen_left_third."""
    if capture_mode == "screen_left_third" and hwnd > 0:
        _ok, lines = describe_window_screen_left_third_fit(hwnd)
        return lines
    pl, pt, pw, ph = primary_screen_metrics()
    vl, vt, vw, vh = virtual_screen_metrics()
    cl, ct, cw, ch = screen_left_third_rect()
    return [
        "DEBUG_RECT mode=screen_fixed",
        f"DEBUG_RECT capture_mode={capture_mode}",
        f"DEBUG_RECT primary_screen left={pl} top={pt} width={pw} height={ph} "
        f"(right={pl + pw} bottom={pt + ph})",
        f"DEBUG_RECT virtual_screen left={vl} top={vt} width={vw} height={vh} "
        f"(right={vl + vw} bottom={vt + vh})",
        f"DEBUG_RECT target_frame left={cl} top={ct} width={cw} height={ch} "
        f"(right={cl + cw} bottom={ct + ch})",
    ]


def resolve_screen_rect(
    target_window_title: str,
    capture_mode: str,
    *,
    use_client_rect: bool = True,
    prefer_foreground: bool = True,
    pinned_hwnd: int = 0,
) -> tuple[int, int, int, int]:
    """Live window rect adjusted for capture_mode, or reader fit for screen_left_third."""
    if capture_mode == "screen_left_third":
        if pinned_hwnd > 0:
            return capture_rect_screen_left_third(
                pinned_hwnd,
                use_client_rect=use_client_rect,
            )
        return screen_left_third_rect()
    if pinned_hwnd > 0:
        L, T, W, H = get_window_metrics_for_hwnd(
            pinned_hwnd,
            use_client_rect=use_client_rect,
        )
    else:
        L, T, W, H = get_window_metrics(
            target_window_title,
            use_client_rect=use_client_rect,
            prefer_foreground=prefer_foreground,
        )
    return rect_for_capture_mode(L, T, W, H, capture_mode)


def pin_target_window(
    target_window_title: str,
    *,
    prefer_foreground: bool = True,
) -> tuple[int, str]:
    """Activate matching window and return (hwnd, full title) for the whole capture run."""
    if not window_support_available() or not target_window_title.strip():
        raise RuntimeError("Window capture is not available on this platform")
    activate_window_title(
        target_window_title,
        prefer_foreground=prefer_foreground,
    )
    w = resolve_target_window(
        target_window_title,
        prefer_foreground=prefer_foreground,
    )
    hwnd = _hwnd_int(w)
    if hwnd == 0:
        raise RuntimeError("Resolved window has no HWND")
    force_foreground_hwnd(hwnd)
    time.sleep(0.1)
    return hwnd, (w.title or "").strip()


# --- power / screensaver -----------------------------------------------------

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002
_SPI_GETSCREENSAVEACTIVE = 0x0010
_SPI_SETSCREENSAVEACTIVE = 0x0011


class keep_display_awake:
    """Context manager: block the screensaver, display-off and system sleep.

    Uses ``SetThreadExecutionState`` for the calling thread and temporarily
    disables the Windows screensaver while the block runs. Both states are
    restored on exit. No-op off Windows or when the calls fail (``self.active``
    tells which). An RDP session's own idle timer is kept alive by the page-turn
    keys travelling through it.
    """

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.active = False
        self._screensaver_was_active: bool | None = None

    def __enter__(self) -> "keep_display_awake":
        if not self.enabled or sys.platform != "win32":
            return self
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
            prev = kernel32.SetThreadExecutionState(
                _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED
            )
            self.active = prev != 0
            user32 = ctypes.windll.user32
            was_active = ctypes.c_bool()
            if user32.SystemParametersInfoW(
                _SPI_GETSCREENSAVEACTIVE, 0, ctypes.byref(was_active), 0
            ):
                self._screensaver_was_active = bool(was_active.value)
                if self._screensaver_was_active:
                    user32.SystemParametersInfoW(
                        _SPI_SETSCREENSAVEACTIVE, 0, None, 0
                    )
        except Exception:
            self.active = False
        return self

    def __exit__(self, *_exc: object) -> None:
        if not self.active:
            return
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
            if self._screensaver_was_active is not None:
                ctypes.windll.user32.SystemParametersInfoW(
                    _SPI_SETSCREENSAVEACTIVE,
                    int(self._screensaver_was_active),
                    None,
                    0,
                )
        except Exception:
            pass
        self.active = False
