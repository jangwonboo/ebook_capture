"""Screen capture and post-processing (no Qt — safe for CLI subprocess)."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

import pyautogui
from PIL import Image

from core.screen_capture import (
    ensure_windows_capture_environment,
    screenshot_region,
)
from core.config import (
    CAPTURE_MANUAL,
    CaptureConfig,
    is_fixed_screen_capture_mode,
    PHASE_CAPTURE,
    PHASE_OCR,
    PHASE_PDF,
    WINDOW_CAPTURE_PRINTWINDOW,
)

ProgressFn = Callable[[str], None]


def _emit(progress: ProgressFn | None, msg: str) -> None:
    if progress:
        progress(msg)
    print(msg, flush=True)


def _resolve_capture_region(cfg: CaptureConfig) -> tuple[int, int, int, int]:
    """Compute capture rect without using a pinned value."""
    if cfg.capture_mode == CAPTURE_MANUAL:
        return cfg.rect.as_tuple()
    from core import windows_util as wu

    return cfg.apply_window_subrect(
        wu.resolve_screen_rect(
            cfg.target_window_title,
            cfg.capture_mode,
            use_client_rect=cfg.use_window_client_rect,
            prefer_foreground=cfg.prefer_foreground_window_match,
            pinned_hwnd=cfg.pinned_target_hwnd,
        )
    )


def _screen_region(cfg: CaptureConfig) -> tuple[int, int, int, int]:
    """Return left, top, width, height for one screenshot."""
    if cfg.pinned_capture_rect is not None:
        return cfg.pinned_capture_rect
    return _resolve_capture_region(cfg)


def _activate_target(cfg: CaptureConfig) -> None:
    if cfg.capture_mode == CAPTURE_MANUAL:
        return
    from core import windows_util as wu

    if cfg.pinned_target_hwnd > 0:
        wu.focus_window_for_keyboard(cfg.pinned_target_hwnd)
        return
    wu.activate_window_title(
        cfg.target_window_title,
        prefer_foreground=cfg.prefer_foreground_window_match,
        pinned_hwnd=0,
    )


def _focus_reader_before_capture(
    cfg: CaptureConfig, progress: ProgressFn | None
) -> None:
    """Give the reader focus before capturing, with or without mouse clicks.

    With ``reader_focus_clicks > 0``: click the page, park the pointer, and wait
    for the hover overlay (page arrows / toolbar) to fade before the screenshot.
    With ``reader_focus_clicks == 0``: foreground the window via the Win32 API
    only — no clicks, so page content (TOC entries, figure/footnote links) can
    never be activated by the focus step.
    """
    if cfg.capture_mode == CAPTURE_MANUAL:
        return
    from core import windows_util as wu

    if cfg.reader_focus_clicks <= 0:
        if cfg.pinned_target_hwnd > 0:
            ok = wu.focus_window_for_keyboard(cfg.pinned_target_hwnd)
        else:
            ok = wu.activate_window_title(
                cfg.target_window_title,
                prefer_foreground=cfg.prefer_foreground_window_match,
                pinned_hwnd=0,
            )
        # A pointer resting over the reader keeps its hover overlay (toolbar,
        # page arrows, progress bar) on screen — park it outside and, if it was
        # hovering the capture rect, let the overlay fade before the shot.
        left, top, w, h = _screen_region(cfg)
        if w > 0 and h > 0:
            px, py = pyautogui.position()
            was_inside = left <= px < left + w and top <= py < top + h
            _move_pointer_outside_capture_rect(left, top, w, h, None)
            if was_inside:
                time.sleep(cfg.focus_click_settle_sec)
        _emit(progress, f"READER_FOCUS clicks=0 foreground_api ok={ok}")
        return

    left, top, w, h = _screen_region(cfg)
    if w <= 0 or h <= 0:
        return
    if cfg.pinned_target_hwnd > 0:
        wu.force_foreground_hwnd(cfg.pinned_target_hwnd)
    fx, fy = wu._reader_focus_clicks(
        left,
        top,
        w,
        h,
        count=cfg.reader_focus_clicks,
        x_ratio=cfg.reader_focus_x_ratio,
        y_ratio=cfg.reader_focus_y_ratio,
    )
    _move_pointer_outside_capture_rect(left, top, w, h, None)
    _emit(
        progress,
        f"READER_FOCUS clicks={cfg.reader_focus_clicks} @({fx},{fy}) "
        f"ratio=({cfg.reader_focus_x_ratio:.2f},{cfg.reader_focus_y_ratio:.2f}) "
        f"settle={cfg.focus_click_settle_sec:.1f}s",
    )
    time.sleep(cfg.focus_click_settle_sec)


def _region_fingerprint(left: int, top: int, width: int, height: int):
    """Small grayscale thumbnail used to tell whether the reader actually moved."""
    from core.screen_capture import screenshot_region

    return screenshot_region(left, top, width, height).convert("L").resize((160, 260))


def _fingerprint_mean_diff(before, after) -> float:
    from PIL import ImageChops

    hist = ImageChops.difference(before, after).histogram()
    total = sum(hist) or 1
    return sum(i * count for i, count in enumerate(hist)) / total


def _page_fingerprint(shot: Any) -> Any:
    """Grayscale thumbnail of a shot for same-page comparison.

    Objects without ``convert`` (test doubles) fall back to their raw bytes,
    which only ever compare exactly.
    """
    if hasattr(shot, "convert"):
        return shot.convert("L").resize((160, 260))
    return shot.tobytes()


def _same_page(cfg: CaptureConfig, prev: Any, cur: Any) -> tuple[bool, float]:
    """Whether two fingerprints show the same page; returns (same, mean_diff).

    ``stop_repeat_tolerance`` absorbs reader overlays (hover arrows, progress
    bar) that change a few pixels without the page having moved.
    """
    if prev is None:
        return False, float("inf")
    if isinstance(prev, (bytes, bytearray)) or isinstance(cur, (bytes, bytearray)):
        return prev == cur, 0.0 if prev == cur else float("inf")
    diff = _fingerprint_mean_diff(prev, cur)
    tol = max(0.0, float(cfg.stop_repeat_tolerance))
    if tol <= 0.0:
        return prev.tobytes() == cur.tobytes(), diff
    return diff <= tol, diff


def _send_page_turn_key(cfg: CaptureConfig, progress: ProgressFn | None) -> None:
    """Activate target window and send next_key (focus clicks happen pre-capture)."""
    from core import windows_util as wu

    if cfg.capture_mode == CAPTURE_MANUAL:
        notches = wu.wheel_notches_for_key(cfg.next_key)
        point = wu.click_point(cfg.next_key, cfg.next_click_x_ratio, cfg.next_click_y_ratio)
        l, t, w, h = cfg.rect.as_tuple()
        if notches:
            pyautogui.scroll(notches, l + w // 2, t + h // 2)
        elif point is not None:
            pyautogui.click(l + int(round(w * point[0])), t + int(round(h * point[1])))
        else:
            pyautogui.press(cfg.next_key)
        return

    left, top, w, h = _screen_region(cfg)
    before = _region_fingerprint(left, top, w, h) if cfg.debug_capture else None
    attempts = 1 + max(0, int(cfg.page_turn_retries))
    for attempt in range(1, attempts + 1):
        ok, detail = wu.send_page_turn_key(
            cfg.next_key,
            pinned_hwnd=cfg.pinned_target_hwnd,
            title=cfg.target_window_title,
            prefer_foreground=cfg.prefer_foreground_window_match,
            capture_rect=(left, top, w, h),
            reader_focus_clicks=0,
            key_delivery=cfg.key_delivery,
            click_x_ratio=cfg.next_click_x_ratio,
            click_y_ratio=cfg.next_click_y_ratio,
        )
        _emit(progress, f"TARGET_KEY_SENT key={cfg.next_key!r} ok={ok} {detail}")
        if ok or attempt == attempts:
            break
        # Foreground was stolen (user clicked elsewhere, RDP reconnect banner,
        # notification): re-activate and try again instead of silently
        # capturing the same page twice.
        _emit(progress, f"TARGET_KEY_RETRY attempt {attempt}/{attempts - 1} re-foregrounding")
        time.sleep(0.5)
        _activate_target(cfg)
    if before is not None:
        time.sleep(cfg.delay_sec)
        moved = _fingerprint_mean_diff(before, _region_fingerprint(left, top, w, h))
        _emit(
            progress,
            f"DEBUG_KEY_EFFECT meandiff={moved:.2f} "
            f"({'page moved' if moved > 3.0 else 'NO VISIBLE CHANGE'})",
        )


def _debug_rect_lines(cfg: CaptureConfig) -> list[str]:
    if cfg.capture_mode == CAPTURE_MANUAL:
        l, t, w, h = cfg.rect.as_tuple()
        return [
            "DEBUG_RECT mode=manual",
            f"DEBUG_RECT crop_screen left={l} top={t} width={w} height={h} "
            f"(right={l + w} bottom={t + h})",
        ]
    from core import windows_util as wu

    if is_fixed_screen_capture_mode(cfg.capture_mode):
        return wu.debug_rect_lines_screen_fixed(
            cfg.capture_mode,
            hwnd=cfg.pinned_target_hwnd,
        )
    return wu.debug_rect_lines_window_capture(
        cfg.target_window_title,
        cfg.capture_mode,
        use_client_rect=cfg.use_window_client_rect,
        prefer_foreground=cfg.prefer_foreground_window_match,
    )


def _ensure_pointer_in_capture_rect(
    left: int,
    top: int,
    width: int,
    height: int,
    progress: ProgressFn | None,
) -> None:
    """If the cursor is outside the capture rectangle, move it inside (center) before screenshot."""
    if width < 1 or height < 1:
        return
    x, y = pyautogui.position()
    inside = left <= x < left + width and top <= y < top + height
    if inside:
        return
    cx = left + width // 2
    cy = top + height // 2
    pyautogui.moveTo(cx, cy, duration=0.1)
    _emit(
        progress,
        f"POINTER_MOVE outside capture area; moved to center ({cx}, {cy})",
    )
    time.sleep(0.05)


def _move_pointer_outside_capture_rect(
    left: int,
    top: int,
    width: int,
    height: int,
    progress: ProgressFn | None,
) -> tuple[int, int] | None:
    """Move cursor outside the screenshot rect temporarily; return original position."""
    if width < 1 or height < 1:
        return None
    original = pyautogui.position()
    ox, oy = int(original[0]), int(original[1])

    mid_x = left + max(1, width // 2)
    mid_y = top + max(1, height // 2)
    screen_w, screen_h = pyautogui.size()
    # Sideways first: an off-screen coordinate is clamped back onto the screen, and
    # the clamped point often lands on the reader's own top bar, which pops up its
    # hover toolbar and pollutes every capture.
    candidates = [
        (left + width + 24, mid_y),
        (left - 24, mid_y),
        (mid_x, top + height + 24),
        (mid_x, top - 24),
    ]
    for target_x, target_y in candidates:
        if not (0 <= target_x < screen_w and 0 <= target_y < screen_h):
            continue
        try:
            pyautogui.moveTo(target_x, target_y, duration=0)
        except Exception:
            continue
        now_x, now_y = pyautogui.position()
        if left <= now_x < left + width and top <= now_y < top + height:
            continue
        break
    else:
        _emit(progress, "POINTER_HIDE skipped; could not move cursor outside capture area")
        return None
    _emit(
        progress,
        f"POINTER_HIDE moved outside capture area to ({target_x}, {target_y})",
    )
    time.sleep(0.03)
    return ox, oy


def _restore_pointer(
    original: tuple[int, int] | None,
    progress: ProgressFn | None,
) -> None:
    if original is None:
        return
    try:
        pyautogui.moveTo(original[0], original[1], duration=0)
        _emit(progress, f"POINTER_RESTORE ({original[0]}, {original[1]})")
    except Exception as ex:
        _emit(progress, f"POINTER_RESTORE_FAIL {ex!r}")


def _part_path(path: Path) -> Path:
    return path.with_name(path.name + ".part")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(path)
    part.write_text(text, encoding="utf-8", newline="\n")  # LF only (see assemble_markdown)
    os.replace(part, path)


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def _valid_png(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 0:
        return False
    try:
        with Image.open(path) as img:
            img.verify()
        return True
    except Exception:
        return False


def _valid_text(path: Path) -> bool:
    return path.is_file() and path.stat().st_size >= 0


def _valid_ocr_json(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 0:
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    sections = data.get("sections")
    return isinstance(sections, list)


def _valid_pdf(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _load_state(cfg: CaptureConfig) -> dict[str, Any]:
    path = cfg.state_path()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "title": cfg.title,
        "start_page": cfg.start_page,
        "n_pages": cfg.n_pages,
        "phases": {
            PHASE_CAPTURE: {},
            PHASE_OCR: {},
            PHASE_PDF: {},
        },
        "errors": [],
        "outputs": {},
    }


def _save_state(cfg: CaptureConfig, state: dict[str, Any]) -> None:
    state["title"] = cfg.title
    state["start_page"] = cfg.start_page
    state["n_pages"] = cfg.n_pages
    state["outputs"] = {
        "final_pdf": str(cfg.final_pdf_path()),
        "combined_txt": str(cfg.final_ocr_text_path()),
    }
    _atomic_write_json(cfg.state_path(), state)


def _mark_page(
    cfg: CaptureConfig,
    state: dict[str, Any],
    phase: str,
    page_num: int,
    status: str,
    path: Path | None = None,
    error: str | None = None,
) -> None:
    phases = state.setdefault("phases", {})
    phase_state = phases.setdefault(phase, {})
    record: dict[str, Any] = {"status": status}
    if path is not None:
        record["path"] = str(path)
    if error:
        record["error"] = error
        state.setdefault("errors", []).append(
            {"phase": phase, "page": page_num, "error": error}
        )
    phase_state[str(page_num)] = record
    _save_state(cfg, state)


def _state_done(state: dict[str, Any], phase: str, page_num: int) -> bool:
    try:
        return state["phases"][phase][str(page_num)]["status"] == "done"
    except (KeyError, TypeError):
        return False


def _can_skip_page(
    cfg: CaptureConfig,
    state: dict[str, Any],
    phase: str,
    page_num: int,
    validator: Callable[[], bool],
) -> bool:
    if not cfg.resume or cfg.should_force(phase):
        return False
    if _state_done(state, phase, page_num) and validator():
        return True
    if validator():
        _mark_page(cfg, state, phase, page_num, "done")
        return True
    return False


def _save_image_atomic(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(path)
    image.save(part, format="PNG")
    os.replace(part, path)


def _capture_one_page(
    cfg: CaptureConfig,
    page_num: int,
    page_index: int,
    n_run: int,
    progress: ProgressFn | None,
) -> Image.Image:
    _activate_target(cfg)
    left, top, w, h = _screen_region(cfg)
    if cfg.debug_capture:
        _emit(
            progress,
            f"--- DEBUG_RECT page {page_index + 1}/{n_run} file_page#{page_num} ---",
        )
        for line in _debug_rect_lines(cfg):
            _emit(progress, line)
        _emit(
            progress,
            f"DEBUG_RECT crop_screen_pointer_region left={left} top={top} "
            f"width={w} height={h} (right={left + w} bottom={top + h})",
        )

    shot: Image.Image | None = None
    use_printwindow = (
        cfg.capture_mode != CAPTURE_MANUAL
        and not is_fixed_screen_capture_mode(cfg.capture_mode)
        and cfg.window_capture_backend == WINDOW_CAPTURE_PRINTWINDOW
    )
    if use_printwindow:
        import sys

        if sys.platform == "win32":
            from core import windows_util as wu
            from core import win32_bitmap_capture as wbc

            try:
                hwnd = (
                    cfg.pinned_target_hwnd
                    if cfg.pinned_target_hwnd > 0
                    else wu.resolve_target_hwnd(
                        cfg.target_window_title,
                        prefer_foreground=cfg.prefer_foreground_window_match,
                    )
                )
                raw = wbc.capture_client_printwindow(hwnd)
                if raw is not None:
                    raw_mostly_black = wbc.is_mostly_black(raw)
                    shot = wbc.apply_window_preset_crop(raw, cfg.capture_mode)
                    if cfg.debug_capture:
                        _emit(
                            progress,
                            f"DEBUG_RECT capture_backend=printwindow hwnd=0x{hwnd:x} "
                            f"raw_px={raw.width}x{raw.height} "
                            f"raw_mostly_black={raw_mostly_black} "
                            f"out_px={shot.width}x{shot.height}",
                        )
            except Exception as ex:
                if cfg.debug_capture:
                    _emit(progress, f"DEBUG_RECT printwindow_failed {ex!r}")

    if shot is None:
        if cfg.keep_pointer_outside:
            _park_pointer_outside_capture_rect(left, top, w, h, progress)
        else:
            _ensure_pointer_in_capture_rect(left, top, w, h, progress)
        if cfg.debug_capture:
            cx, cy = pyautogui.position()
            _emit(progress, f"DEBUG_RECT cursor_after_pointer_adjust x={cx} y={cy}")
    restore_pointer = None
    if shot is None:
        if cfg.debug_capture:
            _emit(progress, "DEBUG_RECT capture_backend=screen_region (mss / pyautogui)")
        try:
            if cfg.hide_cursor_during_capture and not cfg.keep_pointer_outside:
                restore_pointer = _move_pointer_outside_capture_rect(
                    left, top, w, h, progress
                )
            shot = _screenshot_until_stable(cfg, left, top, w, h, progress)
        finally:
            _restore_pointer(restore_pointer, progress)
    return shot


def _park_pointer_outside_capture_rect(
    left: int,
    top: int,
    width: int,
    height: int,
    progress: ProgressFn | None,
) -> None:
    """Keep the pointer beside the reader for the whole run (no restore).

    Any pointer motion over a reader hosted in RDP or a browser pops its hover
    toolbar, so unlike ``_ensure_pointer_in_capture_rect`` the pointer is never
    moved back inside the capture rect.
    """
    if width < 1 or height < 1:
        return
    x, y = pyautogui.position()
    inside = left <= x < left + width and top <= y < top + height
    if not inside:
        return
    _move_pointer_outside_capture_rect(left, top, width, height, progress)


def _screenshot_until_stable(
    cfg: CaptureConfig,
    left: int,
    top: int,
    width: int,
    height: int,
    progress: ProgressFn | None,
) -> Image.Image:
    """Screenshot the rect; with ``settle_stable_sec`` > 0, keep re-shooting
    until two consecutive frames are identical (page-turn toolbar / progress
    bar faded) or ``settle_max_sec`` has passed."""
    shot = screenshot_region(left, top, width, height)
    interval = float(cfg.settle_stable_sec)
    if interval <= 0.0:
        return shot
    deadline = time.monotonic() + max(0.0, float(cfg.settle_max_sec))
    prev = shot.tobytes()
    extra = 0
    while True:
        time.sleep(interval)
        extra += 1
        nxt = screenshot_region(left, top, width, height)
        cur = nxt.tobytes()
        if cur == prev:
            if extra > 1:
                _emit(progress, f"SETTLE_STABLE after {extra} extra shot(s)")
            return nxt
        shot, prev = nxt, cur
        if time.monotonic() >= deadline:
            _emit(
                progress,
                f"SETTLE_TIMEOUT frame still changing after {cfg.settle_max_sec:.1f}s; "
                "using last shot",
            )
            return shot


def _apply_capture_scale(cfg: CaptureConfig, progress: ProgressFn | None) -> None:
    """Enlarge the reader window by ``cfg.capture_scale`` on ``cfg.capture_monitor``.

    Aspect ratio kept; clamped to the monitor work area. No-op without a window or
    scale <= 1.0. Environment-agnostic: the window is resized on whatever display
    backs the desktop (physical, RDP virtual, or a console virtual-display monitor).
    """
    from core import windows_util as wu

    scale = float(getattr(cfg, "capture_scale", 1.0) or 1.0)
    hwnd = int(getattr(cfg, "pinned_target_hwnd", 0) or 0)
    if scale <= 1.0 or hwnd <= 0:
        return
    mon = wu.monitor_rect(int(getattr(cfg, "capture_monitor", -1)), use_work_area=True)
    if mon is None:
        _emit(progress, f"CAPTURE_SCALE_SKIP monitor #{cfg.capture_monitor} not found")
        return
    ml, mt, mw, mh = mon
    try:
        _wl, _wt, ww, wh = wu.frame_screen_rect_for_hwnd(hwnd)
    except Exception as exc:  # noqa: BLE001 - defensive: skip scale on rect failure
        _emit(progress, f"CAPTURE_SCALE_SKIP window rect error {exc!r}")
        return
    tw, th = int(round(ww * scale)), int(round(wh * scale))
    cw, ch, factor = wu.clamp_size_keep_aspect(tw, th, mw, mh)
    applied = scale * factor
    wu.fit_window_to_rect(hwnd, ml, mt, cw, ch)
    _emit(
        progress,
        f"CAPTURE_SCALE requested={scale:.2f} applied={applied:.2f} "
        f"monitor=#{cfg.capture_monitor} size={cw}x{ch} from={ww}x{wh}",
    )
    if factor < 0.999:
        _emit(
            progress,
            f"CAPTURE_SCALE_CLAMP requested {scale:.2f}x exceeds monitor "
            f"work area {mw}x{mh}; applied {applied:.2f}x",
        )


def _pin_capture_target(cfg: CaptureConfig, progress: ProgressFn | None) -> None:
    """Lock HWND and capture rect for the whole capture phase."""
    from core import windows_util as wu

    if cfg.capture_mode != CAPTURE_MANUAL:
        hwnd, title = wu.pin_target_window(
            cfg.target_window_title,
            prefer_foreground=cfg.prefer_foreground_window_match,
        )
        cfg.pinned_target_hwnd = hwnd
        _emit(
            progress,
            f"TARGET_WINDOW pinned title={title!r} hwnd=0x{hwnd:x} "
            f"(query={cfg.target_window_title!r})",
        )

    # Start layout: move/resize reader to primary left-third @ (0,0).
    do_fit = bool(cfg.fit_on_start) and cfg.pinned_target_hwnd > 0
    if do_fit:
        target_l, target_t, target_w, target_h = wu.screen_left_third_rect()
        wu.fit_window_to_screen_left_third(cfg.pinned_target_hwnd)
        _emit(
            progress,
            "READER_FIT moved/resized window to left third "
            f"target_frame left={target_l} top={target_t} width={target_w} "
            f"height={target_h}",
        )
        fit_ok, fit_lines = wu.describe_window_screen_left_third_fit(
            cfg.pinned_target_hwnd
        )
        for line in fit_lines:
            _emit(progress, line)
        if not fit_ok:
            _emit(
                progress,
                "READER_FIT_WARN window did not fully reach left third; "
                "capture uses client area — check for maximized/other monitors",
            )

    # Enlarge the reader window by capture_scale (aspect kept, clamped to the
    # target monitor) for higher-resolution pages. Runs after any left-third fit.
    _apply_capture_scale(cfg, progress)

    if is_fixed_screen_capture_mode(cfg.capture_mode) and cfg.pinned_target_hwnd > 0:
        # Pin the client (or frame) rect of the current reader window layout.
        live = cfg.apply_window_subrect(
            wu.capture_rect_screen_left_third(
                cfg.pinned_target_hwnd,
                use_client_rect=cfg.use_window_client_rect,
            )
        )
    else:
        live = _resolve_capture_region(cfg)
    cfg.pinned_capture_rect = live
    left, top, width, height = live
    _emit(
        progress,
        f"CAPTURE_RECT pinned left={left} top={top} width={width} height={height} "
        f"(right={left + width} bottom={top + height}) mode={cfg.capture_mode!r}",
    )

    # One-shot initial focus after layout (separate from per-page page-turn clicks).
    if cfg.start_focus_clicks > 0 and width > 0 and height > 0:
        fx, fy = wu._reader_focus_clicks(
            left,
            top,
            width,
            height,
            count=int(cfg.start_focus_clicks),
            x_ratio=float(cfg.start_focus_x_ratio),
            y_ratio=float(cfg.start_focus_y_ratio),
        )
        _emit(
            progress,
            f"START_FOCUS clicks={cfg.start_focus_clicks} "
            f"@({fx},{fy}) ratio=({cfg.start_focus_x_ratio:.2f},"
            f"{cfg.start_focus_y_ratio:.2f})",
        )
        time.sleep(0.08)
    elif cfg.start_focus_clicks == 0:
        _emit(progress, "START_FOCUS clicks=0 (skipped)")


def _unmark_page(
    cfg: CaptureConfig,
    state: dict[str, Any],
    phase: str,
    page_num: int,
) -> None:
    state.get("phases", {}).get(phase, {}).pop(str(page_num), None)
    _save_state(cfg, state)


def _retry_page_turn(
    cfg: CaptureConfig,
    page_num: int,
    page_index: int,
    n_run: int,
    prev_fp: Any,
    first_diff: float,
    progress: ProgressFn | None,
) -> tuple[Image.Image, Any, bool]:
    """Resend next_key and re-shoot until the frame differs from ``prev_fp``
    (beyond ``stop_repeat_tolerance``) or ``page_turn_retries`` is used up.
    Returns ``(shot, fingerprint, still_same)``."""
    retries = max(0, int(cfg.page_turn_retries))
    shot: Image.Image | None = None
    fp = prev_fp
    diff = first_diff
    for attempt in range(1, retries + 1):
        _emit(
            progress,
            f"PAGE_TURN_RETRY page#{page_num} attempt {attempt}/{retries}: "
            f"frame unchanged after next_key (meandiff={diff:.3f} <= "
            f"{cfg.stop_repeat_tolerance:.3f}); re-foreground and resend",
        )
        _focus_reader_before_capture(cfg, progress)
        _send_page_turn_key(cfg, progress)
        time.sleep(cfg.delay_sec)
        _focus_reader_before_capture(cfg, progress)
        shot = _capture_one_page(cfg, page_num, page_index, n_run, progress)
        fp = _page_fingerprint(shot)
        same, diff = _same_page(cfg, prev_fp, fp)
        if not same:
            _emit(
                progress,
                f"PAGE_TURN_RETRY_OK page#{page_num} moved on attempt {attempt} "
                f"(meandiff={diff:.3f})",
            )
            return shot, fp, False
    assert shot is not None
    _emit(progress, f"PAGE_TURN_RETRY_EXHAUSTED page#{page_num} still unchanged")
    return shot, fp, True


def _run_phase_capture(
    cfg: CaptureConfig,
    state: dict[str, Any],
    n_run: int,
    progress: ProgressFn | None,
) -> int:
    """Capture up to ``n_run`` pages; return the effective page count (may be
    smaller when the book ends early and identical screenshots repeat)."""
    _emit(progress, "Phase I: capture PNG")
    _pin_capture_target(cfg, progress)
    skipped_any = False
    settled = False
    prev_fp: Any = None
    repeats = 0
    for i, page_num in enumerate(cfg.page_numbers(n_run)):
        img_path = cfg.page_png_path(page_num)
        if _can_skip_page(
            cfg,
            state,
            PHASE_CAPTURE,
            page_num,
            lambda path=img_path: _valid_png(path),
        ):
            skipped_any = True
            prev_fp = None
            repeats = 0
            _emit(progress, f"IMAGE_SKIP page#{page_num} {img_path}")
            continue
        if skipped_any:
            _emit(
                progress,
                "CAPTURE_RESUME_WARN skipped earlier pages; ensure the viewer is "
                f"currently positioned at page#{page_num}.",
            )
        if not settled:
            # Readers still paint a spinner / letterboxed page right after being
            # brought to the foreground; the first shot would capture that.
            settled = True
            _emit(progress, f"CAPTURE_SETTLE wait {cfg.delay_sec:.1f}s before first page")
            time.sleep(cfg.delay_sec)
        _focus_reader_before_capture(cfg, progress)
        try:
            shot = _capture_one_page(cfg, page_num, i, n_run, progress)
            fp = _page_fingerprint(shot)
            same, diff = _same_page(cfg, prev_fp, fp)
            if same and cfg.page_turn_retries > 0:
                # The page did not move after next_key. Most often the reader
                # lost keyboard focus (RDP forwards keys only while mstsc is in
                # the foreground). Re-foreground, resend, re-shoot before
                # deciding the book has ended.
                shot, fp, same = _retry_page_turn(
                    cfg, page_num, i, n_run, prev_fp, diff, progress
                )
            if cfg.stop_repeat_pages > 0 and same:
                repeats += 1
                if repeats >= cfg.stop_repeat_pages:
                    # Page turn stopped advancing: the book ended before n_pages.
                    # Drop the already-saved duplicates, keep the first occurrence.
                    dup_start = page_num - repeats + 1
                    for dup in range(dup_start, page_num):
                        dup_path = cfg.page_png_path(dup)
                        try:
                            dup_path.unlink()
                        except OSError:
                            pass
                        _unmark_page(cfg, state, PHASE_CAPTURE, dup)
                    last_page = dup_start - 1
                    state["end_of_book_last_page"] = last_page
                    _save_state(cfg, state)
                    _emit(
                        progress,
                        f"CAPTURE_END_OF_BOOK page#{last_page} repeated "
                        f"{repeats + 1}x; stopping early "
                        f"({last_page - cfg.start_page + 1} pages captured, "
                        f"n_pages={cfg.n_pages})",
                    )
                    return last_page - cfg.start_page + 1
            else:
                repeats = 0
            prev_fp = fp
            _save_image_atomic(shot, img_path)
            if cfg.debug_capture:
                _emit(
                    progress,
                    f"DEBUG_RECT image_saved size_px={shot.width}x{shot.height} path={img_path}",
                )
            _mark_page(cfg, state, PHASE_CAPTURE, page_num, "done", img_path)
            _emit(progress, f"IMAGE_OK {i + 1}/{n_run} page#{page_num} {img_path}")
        except Exception as ex:
            _mark_page(cfg, state, PHASE_CAPTURE, page_num, "failed", img_path, repr(ex))
            raise
        if i < n_run - 1:
            _send_page_turn_key(cfg, progress)
            time.sleep(cfg.delay_sec)
    return n_run


def _collect_combined_ocr_parts(cfg: CaptureConfig) -> list[str]:
    """Build combined OCR text from all page .txt files already in tmp/."""
    import re

    parts: list[tuple[int, str]] = []
    pattern = re.compile(rf"^{re.escape(cfg.title)}_(\d+)\.txt$")
    tmp = cfg.tmp_dir()
    if not tmp.is_dir():
        return []
    for path in tmp.glob(f"{cfg.title}_*.txt"):
        match = pattern.match(path.name)
        if not match:
            continue
        page_num = int(match.group(1))
        text = path.read_text(encoding="utf-8")
        parts.append((page_num, f"=== page {page_num} ===\n{text}"))
    parts.sort(key=lambda item: item[0])
    return [block for _, block in parts]


def _ocr_page_runner(cfg: CaptureConfig, pdf_path: Path | None):
    """Return (engine label, fn(page_num) -> structure, spend-or-None)."""
    from core.config import OCR_ENGINE_ANTHROPIC, OCR_ENGINE_DATALAB

    if cfg.ocr_engine == OCR_ENGINE_DATALAB:
        from core import datalab_ocr

        spend = datalab_ocr.Spend()
        label = f"Datalab {cfg.datalab_mode}"
        # Figures land next to the Markdown file: <output_dir>/assets/<sha1>.jpg
        assets_dir = cfg.output_dir() / datalab_ocr.ASSETS_DIRNAME

        def run(page_num: int) -> dict[str, Any]:
            if pdf_path is not None:
                return datalab_ocr.extract_page_structure_from_pdf_page(
                    pdf_path,
                    cfg.pdf_page_index(page_num),
                    page_num=page_num,
                    mode=cfg.datalab_mode,
                    spend=spend,
                    assets_dir=assets_dir,
                )
            return datalab_ocr.extract_page_structure_from_image(
                cfg.page_png_path(page_num),
                page_num=page_num,
                mode=cfg.datalab_mode,
                spend=spend,
                assets_dir=assets_dir,
                trim=cfg.pdf_trim,
            )

        return label, run, spend

    if cfg.ocr_engine == OCR_ENGINE_ANTHROPIC:
        from core.anthropic_ocr import extract_page_structure_from_image

        def run_anthropic(page_num: int) -> dict[str, Any]:
            if pdf_path is not None:
                raise RuntimeError(
                    "Anthropic OCR currently accepts captured PNG/JPEG pages; "
                    "use the Google engine for --input-pdf."
                )
            return extract_page_structure_from_image(
                cfg.page_png_path(page_num),
                page_num=page_num,
                lang_hint=cfg.ocr_lang,
                prompt=cfg.ocr_text_prompt,
                prompt_file=cfg.resolved_ocr_prompt_file(),
                model=cfg.anthropic_ocr_model,
            )

        return f"Anthropic Claude Vision ({cfg.anthropic_ocr_model})", run_anthropic, None

    from core.google_ocr import (
        extract_page_structure_from_image,
        extract_page_structure_from_pdf_page,
    )

    def run_google(page_num: int) -> dict[str, Any]:
        if pdf_path is not None:
            return extract_page_structure_from_pdf_page(
                pdf_path,
                cfg.pdf_page_index(page_num),
                page_num=page_num,
                lang_hint=cfg.ocr_lang,
                prompt=cfg.ocr_text_prompt,
                prompt_file=cfg.resolved_ocr_prompt_file(),
            )
        return extract_page_structure_from_image(
            cfg.page_png_path(page_num),
            page_num=page_num,
            lang_hint=cfg.ocr_lang,
            prompt=cfg.ocr_text_prompt,
            prompt_file=cfg.resolved_ocr_prompt_file(),
        )

    return "Google Gemini", run_google, None


def _run_phase_ocr(
    cfg: CaptureConfig,
    state: dict[str, Any],
    n_run: int,
    progress: ProgressFn | None,
) -> int:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from core.google_ocr import page_structure_to_text

    pdf_path = cfg.resolved_input_pdf()
    if pdf_path is None or not pdf_path.is_file():
        pdf_path = None
    engine_label, run_page, spend = _ocr_page_runner(cfg, pdf_path)
    source = "PDF" if pdf_path is not None else "PNG"
    _emit(progress, f"Phase II: {source} -> structured OCR JSON + TXT ({engine_label})")

    pending: list[int] = []
    for page_num in cfg.page_numbers(n_run):
        txt_path = cfg.page_txt_path(page_num)
        json_path = cfg.page_ocr_json_path(page_num)
        if pdf_path is None:
            png = cfg.page_png_path(page_num)
            if not _valid_png(png):
                _emit(progress, f"OCR_MISSING_IMAGE page#{page_num} {png}")
                return 3
        if _can_skip_page(
            cfg,
            state,
            PHASE_OCR,
            page_num,
            lambda t=txt_path, j=json_path: _valid_text(t) and _valid_ocr_json(j),
        ):
            _emit(progress, f"OCR_SKIP page#{page_num} {txt_path}")
            continue
        pending.append(page_num)

    state_lock = threading.Lock()
    failures: list[tuple[int, str]] = []

    def finish(page_num: int, structure: dict[str, Any]) -> None:
        txt_path = cfg.page_txt_path(page_num)
        json_path = cfg.page_ocr_json_path(page_num)
        text = page_structure_to_text(structure)
        _atomic_write_text(txt_path, text)
        _atomic_write_json(json_path, structure)
        with state_lock:
            _mark_page(cfg, state, PHASE_OCR, page_num, "done", json_path)
        if text:
            _emit(progress, f"OCR_TEXT_OK page#{page_num} {txt_path}")
            _emit(progress, f"OCR_JSON_OK page#{page_num} {json_path}")
        else:
            _emit(progress, f"OCR_EMPTY page#{page_num} (no visible text) {json_path}")

    def fail(page_num: int, exc: BaseException) -> None:
        json_path = cfg.page_ocr_json_path(page_num)
        with state_lock:
            _mark_page(cfg, state, PHASE_OCR, page_num, "failed", json_path, str(exc))
        failures.append((page_num, str(exc)))
        _emit(progress, f"OCR_PAGE_FAIL page#{page_num} {exc}")

    workers = max(1, int(cfg.ocr_workers))
    if pdf_path is not None:
        for page_num in pending:
            _emit(
                progress,
                f"OCR_PDF_PAGE pdf_page={page_num} pdf_index={cfg.pdf_page_index(page_num)}",
            )
    if workers == 1 or len(pending) <= 1:
        for page_num in pending:
            try:
                finish(page_num, run_page(page_num))
            except (RuntimeError, ValueError) as exc:
                fail(page_num, exc)
                if cfg.ocr_engine != "datalab":
                    break  # Hosted OCR failures are usually global (key, quota)
    else:
        _emit(progress, f"OCR_WORKERS {workers} pages={len(pending)}")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(run_page, p): p for p in pending}
            for fut in as_completed(futures):
                page_num = futures[fut]
                try:
                    finish(page_num, fut.result())
                except (RuntimeError, ValueError) as exc:
                    fail(page_num, exc)

    if spend is not None and spend.pages:
        _emit(progress, f"OCR_COST {cfg.ocr_engine} {spend.summary()}")
    if failures:
        failures.sort()
        shown = ", ".join(str(p) for p, _ in failures[:12])
        more = " ..." if len(failures) > 12 else ""
        _emit(progress, f"OCR_FAIL {len(failures)} page(s): {shown}{more}")
        _emit(progress, f"OCR_FAIL first error: {failures[0][1]}")
        _emit(progress, "OCR_FAIL rerun with --text to resume the missing pages")
        return 3
    _atomic_write_text(
        cfg.final_ocr_text_path(),
        "\n\n".join(_collect_combined_ocr_parts(cfg)),
    )
    _emit(progress, f"OCR_OK {cfg.final_ocr_text_path()}")
    return 0


def _run_phase_pdf(
    cfg: CaptureConfig,
    state: dict[str, Any],
    n_run: int,
    progress: ProgressFn | None,
) -> int:
    from core.image_pdf import build_page_image_pdf, merge_pdfs

    from core.config import pdf_device_aspect

    _emit(progress, "Phase III: image PDF")
    trim = cfg.pdf_trim
    if cfg.pdf_auto_crop:
        from core.auto_crop import outline_to_trim, page_outline_from_images

        pngs = [cfg.page_png_path(p) for p in cfg.page_numbers(n_run)]
        outline = page_outline_from_images(
            [p for p in pngs if _valid_png(p)],
            margin=cfg.pdf_auto_crop_margin,
            progress=progress,
        )
        trim = outline_to_trim(outline, cfg.pdf_trim)
        l, t, r, b = outline.as_tuple()
        _emit(
            progress,
            f"PDF_AUTO_CROP source={outline.source} "
            f"solid_pages={outline.n_solid}/{outline.n_pages} "
            f"outline=({l:.4f},{t:.4f},{r:.4f},{b:.4f}) "
            f"chrome=(top {outline.chrome_top:.4f}, bottom {outline.chrome_bottom:.4f}) "
            f"trim={trim.as_dict()}",
        )
        state["pdf_crop"] = trim.as_dict()
    if trim.is_active():
        _emit(progress, f"PDF_TRIM {trim.as_dict()}")
    page_aspect = pdf_device_aspect(cfg.pdf_device)
    render_key = {
        "crop": trim.as_dict(),
        "page_aspect": page_aspect,
        "page_margin": cfg.pdf_page_margin,
    }
    if state.get("pdf_render_settings") != render_key:
        if state.get("phases", {}).get(PHASE_PDF):
            _emit(progress, "PDF render settings changed; rebuilding page PDFs")
        state.setdefault("phases", {})[PHASE_PDF] = {}
        state["pdf_render_settings"] = render_key
        _save_state(cfg, state)
    if page_aspect > 0.0:
        _emit(progress, f"PDF_DEVICE {cfg.pdf_device} aspect={page_aspect:.4f}")
    if cfg.pdf_page_margin > 0.0:
        _emit(progress, f"PDF_PAGE_MARGIN ratio={cfg.pdf_page_margin:.4f}")
    page_pdfs: list[Path] = []
    try:
        for page_num in cfg.page_numbers(n_run):
            png = cfg.page_png_path(page_num)
            page_pdf = cfg.page_image_pdf_path(page_num)
            if not _valid_png(png):
                _emit(progress, f"PDF_MISSING_IMAGE page#{page_num} {png}")
                return 3
            if _can_skip_page(
                cfg,
                state,
                PHASE_PDF,
                page_num,
                lambda path=page_pdf: _valid_pdf(path),
            ):
                page_pdfs.append(page_pdf)
                _emit(progress, f"PDF_PAGE_SKIP page#{page_num} {page_pdf}")
                continue
            try:
                part = _part_path(page_pdf)
                build_page_image_pdf(
                    png,
                    part,
                    trim=trim,
                    page_aspect=page_aspect,
                    page_margin=cfg.pdf_page_margin,
                )
                os.replace(part, page_pdf)
                if not _valid_pdf(page_pdf):
                    raise RuntimeError(f"Generated invalid PDF page: {page_pdf}")
                page_pdfs.append(page_pdf)
                _mark_page(cfg, state, PHASE_PDF, page_num, "done", page_pdf)
                _emit(progress, f"PDF_PAGE_OK page#{page_num} {page_pdf}")
            except Exception as exc:
                _mark_page(cfg, state, PHASE_PDF, page_num, "failed", page_pdf, str(exc))
                raise
        final_part = _part_path(cfg.final_pdf_path())
        merge_pdfs(page_pdfs, final_part)
        os.replace(final_part, cfg.final_pdf_path())
        _emit(progress, f"PDF_OK {cfg.final_pdf_path()}")
        return 0
    except Exception as exc:
        _emit(progress, f"PDF_FAIL {exc}")
        return 3


def run_capture(
    cfg: CaptureConfig,
    progress: ProgressFn | None = None,
) -> int:
    # Screen-region capture needs physical monitor coordinates. PrintWindow captures
    # the HWND client coordinate space directly; forcing per-monitor DPI awareness
    # can inflate MSTSC client sizes (e.g. 2560x1440 -> 3200x1800 at 125%).
    if cfg.capture_mode == CAPTURE_MANUAL or (
        cfg.window_capture_backend != WINDOW_CAPTURE_PRINTWINDOW
    ):
        ensure_windows_capture_environment()
    cfg.validate()
    maxp = max(1, int(cfg.debug_capture_max_pages))
    n_run = min(maxp, cfg.n_pages) if cfg.debug_capture else cfg.n_pages
    if cfg.debug_capture:
        _emit(
            progress,
            f"DEBUG_CAPTURE enabled: running {n_run} page(s) "
            f"(configured n_pages={cfg.n_pages}, max={maxp})",
        )
    cfg.output_dir().mkdir(parents=True, exist_ok=True)
    cfg.tmp_dir().mkdir(parents=True, exist_ok=True)
    state = _load_state(cfg)
    # A previous run may have detected the end of the book before n_pages.
    # --no-resume restarts the capture from scratch, so a stale (possibly
    # wrong) end-of-book mark must not clamp the new run.
    eob = state.get("end_of_book_last_page")
    if not cfg.resume and eob is not None:
        state.pop("end_of_book_last_page", None)
        _emit(progress, f"CAPTURE_END_OF_BOOK_RESET ignored stale last page#{eob} (no-resume)")
        eob = None
    if isinstance(eob, int) and eob >= cfg.start_page:
        clamped = eob - cfg.start_page + 1
        if clamped < n_run:
            n_run = clamped
            _emit(
                progress,
                f"CAPTURE_END_OF_BOOK_KNOWN last page#{eob}; "
                f"limiting run to {n_run} pages",
            )

    if cfg.run_capture_phase:
        from core.windows_util import keep_display_awake

        with keep_display_awake(cfg.prevent_sleep) as awake:
            _emit(
                progress,
                f"SLEEP_BLOCK {'active' if awake.active else 'off'} "
                "(screensaver / display sleep held off during capture)",
            )
            n_run = _run_phase_capture(cfg, state, n_run, progress)
    else:
        _emit(
            progress,
            "CAPTURE_SKIP phase disabled (all required PNGs present or --skip); "
            "use --force-phase capture or --no-resume to re-capture",
        )
    if cfg.run_ocr_phase:
        rc = _run_phase_ocr(cfg, state, n_run, progress)
        if rc:
            return rc
    if cfg.run_pdf_phase:
        rc = _run_phase_pdf(cfg, state, n_run, progress)
        if rc:
            return rc
    _emit(progress, "DONE")
    return 0
