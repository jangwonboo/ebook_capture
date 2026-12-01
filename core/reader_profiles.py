"""Per-reader behavior profiles (Kindle app, Kindle Cloud, Aladin, …).

A profile bundles the capture-behavior fields that differ between e-book
readers — page-turn key, key delivery, start fit/focus, PDF trim ratios,
etc. — so a user can pick one reader and get sane defaults.

Profiles are loaded from ``reader_profiles.jsonc`` at the repo root when
present; otherwise the built-in defaults below are used. A field left ``null``
(or omitted) in a profile means "do not override".
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Mapping

from core.config import (
    CAPTURE_SCREEN_LEFT_THIRD,
    CAPTURE_WINDOW_FULL,
    KEY_DELIVERY_PYAUTOGUI,
    KEY_DELIVERY_SENDINPUT,
    WINDOW_CAPTURE_SCREEN,
    CaptureConfig,
    PACKAGE_ROOT,
    PdfTrim,
    load_json_file,
    normalize_key_delivery,
)

READER_PROFILES_FILENAME = "reader_profiles.jsonc"

# Fields a profile may override on ``CaptureConfig`` (None = keep existing).
_OVERRIDE_FIELDS = (
    "capture_mode",
    "next_key",
    "key_delivery",
    "reader_focus_clicks",
    "reader_focus_x_ratio",
    "reader_focus_y_ratio",
    "focus_click_settle_sec",
    "window_capture_backend",
    "use_window_client_rect",
    "hide_cursor_during_capture",
    "delay_sec",
    "target_window_title",
    "fit_on_start",
    "start_focus_clicks",
    "start_focus_x_ratio",
    "start_focus_y_ratio",
    "pdf_trim",
    "pdf_auto_crop",
    "pdf_auto_crop_margin",
    "keep_pointer_outside",
    "settle_stable_sec",
    "settle_max_sec",
    "page_turn_retries",
    "next_click_x_ratio",
    "next_click_y_ratio",
)


@dataclass
class ReaderProfile:
    """Reader-specific capture behavior. ``None`` fields are not applied."""

    name: str
    label: str = ""
    note: str = ""
    capture_mode: str | None = None
    next_key: str | None = None
    key_delivery: str | None = None
    reader_focus_clicks: int | None = None
    reader_focus_x_ratio: float | None = None
    reader_focus_y_ratio: float | None = None
    focus_click_settle_sec: float | None = None
    window_capture_backend: str | None = None
    use_window_client_rect: bool | None = None
    hide_cursor_during_capture: bool | None = None
    delay_sec: float | None = None
    target_window_title: str | None = None
    # Start layout: resize to primary left-third @ (0,0), then optional focus clicks.
    fit_on_start: bool | None = None
    start_focus_clicks: int | None = None
    start_focus_x_ratio: float | None = None
    start_focus_y_ratio: float | None = None
    # PDF margin trim ratios (of captured image width/height).
    pdf_trim: PdfTrim | None = None
    # Post-capture outline detection → common crop for the PDF.
    pdf_auto_crop: bool | None = None
    pdf_auto_crop_margin: float | None = None
    # Pointer parking / overlay settle / page-turn retry (see CaptureConfig).
    keep_pointer_outside: bool | None = None
    settle_stable_sec: float | None = None
    settle_max_sec: float | None = None
    page_turn_retries: int | None = None
    # next_key="click" target inside the capture rect (ratios).
    next_click_x_ratio: float | None = None
    next_click_y_ratio: float | None = None

    def apply_to(self, cfg: CaptureConfig) -> list[str]:
        """Apply set (non-None) fields onto ``cfg``; return human-readable notes."""
        changed: list[str] = []
        for field_name in _OVERRIDE_FIELDS:
            value = getattr(self, field_name)
            if value is None:
                continue
            if field_name == "key_delivery":
                value = normalize_key_delivery(str(value))
            elif field_name in ("reader_focus_clicks", "start_focus_clicks"):
                value = max(0, min(int(value), 5))
            elif field_name in (
                "delay_sec",
                "focus_click_settle_sec",
                "settle_stable_sec",
                "settle_max_sec",
                "pdf_auto_crop_margin",
            ):
                value = float(value)
            elif field_name == "page_turn_retries":
                value = max(0, min(int(value), 10))
            elif field_name in ("pdf_auto_crop", "keep_pointer_outside"):
                value = bool(value)
            elif field_name in (
                "start_focus_x_ratio",
                "start_focus_y_ratio",
                "reader_focus_x_ratio",
                "reader_focus_y_ratio",
            ):
                value = max(0.0, min(float(value), 1.0))
            elif field_name == "pdf_trim":
                value = deepcopy(value) if isinstance(value, PdfTrim) else PdfTrim.from_mapping(value)
                value.validate()
            setattr(cfg, field_name, value)
            if field_name == "pdf_trim":
                changed.append(f"pdf_trim={value.as_dict()}")
            else:
                changed.append(f"{field_name}={value!r}")
        cfg.reader_profile = self.name
        return changed

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> ReaderProfile:
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("reader profile requires a non-empty 'name'")
        kwargs: dict[str, Any] = {"name": name}
        valid = {f.name for f in fields(cls)}
        for key, raw in data.items():
            if key == "name" or key not in valid:
                continue
            if key == "pdf_trim":
                if raw is None:
                    continue
                kwargs[key] = PdfTrim.from_mapping(raw if isinstance(raw, Mapping) else {})
            else:
                kwargs[key] = raw
        return cls(**kwargs)


def _proven_capture_defaults(pdf_trim: PdfTrim | None = None) -> dict[str, Any]:
    """Defaults proven on Kindle for PC; shared by all built-in profiles.

    Per-page loop (see ``pipeline._run_phase_capture`` / docs/ARCHITECTURE.md §5.3, §12):
    center clicks → park pointer → settle → capture → next_key → delay.
    """
    return {
        "capture_mode": CAPTURE_SCREEN_LEFT_THIRD,
        "window_capture_backend": WINDOW_CAPTURE_SCREEN,
        "use_window_client_rect": True,
        "hide_cursor_during_capture": True,
        "delay_sec": 2.0,
        # Capture-before focus: page center, spaced beyond double-click time.
        "reader_focus_clicks": 2,
        "reader_focus_x_ratio": 0.5,
        "reader_focus_y_ratio": 0.5,
        "focus_click_settle_sec": 1.0,
        # No start resize/focus — user positions the reader beforehand.
        "fit_on_start": False,
        "start_focus_clicks": 0,
        "start_focus_x_ratio": 0.5,
        "start_focus_y_ratio": 0.5,
        "pdf_trim": pdf_trim or PdfTrim(left=0.0, right=0.0, top=0.0, bottom=0.0),
    }


# The Kindle desktop app draws its own top bar (back arrow, settings, window
# buttons) inside the client area, so window capture always includes it. The
# bottom page-number footer ("Page X of Y") is kept (pdf_trim bottom=0).
# Ratio ~63 px on a 1799 px tall left-third capture (chrome ends at y=59).
_KINDLE_APP_TOP_BAR_RATIO = 0.035

# Kindle pages are full of activatable content — TOC entries in the center,
# figure/footnote links that can sit on any text line — so no fixed click
# point is safe. Focus via the Win32 API instead (clicks=0 → pipeline
# foregrounds the pinned window without touching the mouse).
_KINDLE_APP_FOCUS_CLICKS = 0
_KINDLE_APP_FOCUS_Y_RATIO = 0.08

# Aladin desktop: thin app title strip is cropped; the icon toolbar below it is
# white-filled (keeps top margin). Bottom page-nav is cropped. Measured on a
# 1761 px capture: title ~18 px, toolbar+pad ~45 px, bottom nav ~80 px.
_ALADIN_APP_TOP_TITLE_RATIO = 0.010
_ALADIN_APP_TOP_TOOLBAR_FILL_RATIO = 0.026
_ALADIN_APP_BOTTOM_NAV_RATIO = 0.045
# Aladin web viewer in Chrome (2026-11-24, client 1278x2159): tab strip + omnibox
# + bookmarks bar end at row 121 (0.056); viewer footer (running head / progress)
# occupies rows 2086-2098 (0.966-0.972), body text never below 0.94.
_ALADIN_WEB_TOP_BROWSER_UI_RATIO = 0.058
_ALADIN_WEB_BOTTOM_FOOTER_RATIO = 0.040

# Aladin PDF-type books open in a different web viewer (/pdfViewer/). Keys and
# the wheel do nothing there; the on-screen ">" arrow at the right edge turns
# the page, and a click on the page only shows the menu (title bar, bottom
# toolbar, side arrows), which then stays up. All of it lies outside the page,
# so a fixed trim removes it. Measured 2026-11-25 on a 1294x2167 Chrome window
# at 107% zoom (book: 디자인 심리 108); re-measure for another window size.
_ALADIN_PDF_NEXT_ARROW = "click:0.965,0.527"
_ALADIN_PDF_PAGE_TRIM = PdfTrim(left=0.054, right=0.054, top=0.155, bottom=0.098)

# Reader inside an RDP session (mstsc window). The remote reader draws its own
# page-turn toolbar for a moment after each key and on any pointer motion, so
# the pointer stays parked beside the window and each shot is repeated until
# two consecutive frames match. Keys travel through RDP, which only forwards
# input while mstsc is the foreground window — hence retries on a non-moving
# page. Verified 2026-10-10 on a 1438x1761 client area (remote 1440x1880).
_RDP_DELAY_SEC = 1.6
_RDP_SETTLE_STABLE_SEC = 0.4
_RDP_SETTLE_MAX_SEC = 4.0
_RDP_PAGE_TURN_RETRIES = 2


# Built-in profiles. ``target_window_title`` is only set where the title is
# stable across machines (Kindle desktop app). Browser tabs vary, so those are
# left None — pick the window in the GUI or set it in the config.
#
# Only fields that *differ* from ``_proven_capture_defaults`` are set explicitly
# (next_key, key_delivery, title, pdf_trim, notes). Re-verify each profile with
# ``--debug-capture`` when tuning (see docs/ARCHITECTURE.md §12).
_BUILTIN_PROFILES: tuple[ReaderProfile, ...] = (
    ReaderProfile(
        name="kindle_app",
        label="Kindle ebook reader (desktop app)",
        note=(
            "Proven baseline. API foreground (no clicks) → capture → "
            "right/SendInput. PDF trims app top bar (client-area chrome)."
        ),
        next_key="right",
        key_delivery=KEY_DELIVERY_SENDINPUT,
        target_window_title="Kindle",
        **{
            **_proven_capture_defaults(PdfTrim(top=_KINDLE_APP_TOP_BAR_RATIO)),
            "reader_focus_clicks": _KINDLE_APP_FOCUS_CLICKS,
            "reader_focus_y_ratio": _KINDLE_APP_FOCUS_Y_RATIO,
        },
    ),
    ReaderProfile(
        name="kindle_cloud",
        label="Kindle Cloud Reader (read.amazon.com, browser)",
        note=(
            "Same loop as kindle_app; center clicks (not top — top opens Aa/zoom). "
            "Browser → pyautogui. Pick browser tab title in GUI/config. pdf_trim TBD."
        ),
        next_key="right",
        key_delivery=KEY_DELIVERY_PYAUTOGUI,
        **_proven_capture_defaults(),
    ),
    ReaderProfile(
        name="aladin_app",
        label="Aladin ebook reader (desktop app)",
        note=(
            "Window title is the book name — set target_window_title in the "
            "book config or --window-title. PageDown/SendInput. "
            "PDF: crop thin top title strip, white-fill toolbar, crop bottom nav."
        ),
        next_key="pagedown",
        key_delivery=KEY_DELIVERY_SENDINPUT,
        **_proven_capture_defaults(
            PdfTrim(
                top=_ALADIN_APP_TOP_TITLE_RATIO,
                fill_top=_ALADIN_APP_TOP_TOOLBAR_FILL_RATIO,
                bottom=_ALADIN_APP_BOTTOM_NAV_RATIO,
            )
        ),
    ),
    ReaderProfile(
        name="aladin_web",
        label="Aladin web viewer (browser)",
        note=(
            "Keyboard page turns are ignored by the viewer (2026-11-24, Chrome): "
            "one wheel notch over the page turns it. No focus clicks: a click on "
            "the page toggles the menu overlay. Pick browser tab title in GUI/config."
        ),
        next_key="wheeldown",
        key_delivery=KEY_DELIVERY_PYAUTOGUI,
        **{
            **_proven_capture_defaults(
                PdfTrim(
                    left=0.0,
                    right=0.0,
                    top=_ALADIN_WEB_TOP_BROWSER_UI_RATIO,
                    bottom=_ALADIN_WEB_BOTTOM_FOOTER_RATIO,
                )
            ),
            "reader_focus_clicks": 0,
        },
    ),
    ReaderProfile(
        name="aladin_pdf",
        label="Aladin web viewer for PDF books (browser, /pdfViewer/)",
        note=(
            "PDF-type books: keys and the wheel are ignored; a click on the "
            "right-edge arrow turns the page. Show the menu (click the page once) "
            "before starting. pdf_trim keeps only the page; measured on a "
            "1294x2167 window at 107% zoom (2026-11-25)."
        ),
        next_key=_ALADIN_PDF_NEXT_ARROW,
        key_delivery=KEY_DELIVERY_PYAUTOGUI,
        **{
            **_proven_capture_defaults(_ALADIN_PDF_PAGE_TRIM),
            "reader_focus_clicks": 0,
            # If the menu had hidden itself, the first click only shows it.
            "page_turn_retries": 2,
        },
    ),
    ReaderProfile(
        name="aladin_web_pdf",
        label="Aladin web viewer, PDF book (browser)",
        note=(
            "pdfViewer ignores keys and the wheel (2026-11-25, Chrome); a click in "
            "the right page zone turns the page. No focus clicks. Same browser "
            "trim as aladin_web. Pick browser tab title in GUI/config."
        ),
        next_key="click",
        next_click_x_ratio=0.97,
        next_click_y_ratio=0.5,
        key_delivery=KEY_DELIVERY_PYAUTOGUI,
        **{
            **_proven_capture_defaults(
                PdfTrim(
                    left=0.0,
                    right=0.0,
                    top=_ALADIN_WEB_TOP_BROWSER_UI_RATIO,
                    bottom=_ALADIN_WEB_BOTTOM_FOOTER_RATIO,
                )
            ),
            "reader_focus_clicks": 0,
        },
    ),
    ReaderProfile(
        name="rdp_full",
        label="Reader inside a Remote Desktop window (full RDP client area)",
        note=(
            "Captures the whole mstsc client area; the remote reader should be "
            "full-screen inside the session. API foreground only (no clicks), "
            "pointer parked beside the window, shots repeated until the remote "
            "overlay has faded, key resent if the page did not move. PDF crop is "
            "detected from the captured pages (pdf_auto_crop)."
        ),
        capture_mode=CAPTURE_WINDOW_FULL,
        next_key="right",
        key_delivery=KEY_DELIVERY_SENDINPUT,
        target_window_title="Remote Desktop Connection",
        window_capture_backend=WINDOW_CAPTURE_SCREEN,
        use_window_client_rect=True,
        hide_cursor_during_capture=True,
        delay_sec=_RDP_DELAY_SEC,
        reader_focus_clicks=0,
        reader_focus_x_ratio=0.5,
        reader_focus_y_ratio=0.5,
        focus_click_settle_sec=1.0,
        fit_on_start=False,
        start_focus_clicks=0,
        start_focus_x_ratio=0.5,
        start_focus_y_ratio=0.5,
        pdf_trim=PdfTrim(),
        pdf_auto_crop=True,
        pdf_auto_crop_margin=0.0,
        keep_pointer_outside=True,
        settle_stable_sec=_RDP_SETTLE_STABLE_SEC,
        settle_max_sec=_RDP_SETTLE_MAX_SEC,
        page_turn_retries=_RDP_PAGE_TURN_RETRIES,
    ),
)


def bundled_reader_profiles_path() -> Path:
    return PACKAGE_ROOT / READER_PROFILES_FILENAME


def _load_profiles() -> "dict[str, ReaderProfile]":
    profiles: dict[str, ReaderProfile] = {p.name: p for p in _BUILTIN_PROFILES}
    path = bundled_reader_profiles_path()
    if path.is_file():
        try:
            data = load_json_file(path)
            raw_list = data.get("profiles", data) if isinstance(data, Mapping) else data
            if isinstance(raw_list, list):
                for entry in raw_list:
                    if isinstance(entry, Mapping):
                        prof = ReaderProfile.from_mapping(entry)
                        profiles[prof.name] = prof
        except (OSError, ValueError) as exc:  # pragma: no cover - defensive
            raise ValueError(f"invalid {path.name}: {exc}") from exc
    return profiles


def list_reader_profiles() -> list[ReaderProfile]:
    """All profiles (built-ins plus any from ``reader_profiles.jsonc``)."""
    return list(_load_profiles().values())


def reader_profile_names() -> list[str]:
    return [p.name for p in list_reader_profiles()]


def get_reader_profile(name: str) -> ReaderProfile | None:
    if not name:
        return None
    return _load_profiles().get(str(name).strip())


def apply_reader_profile(cfg: CaptureConfig, name: str) -> list[str]:
    """Apply the named profile onto ``cfg`` in place; return change notes.

    Raises ``ValueError`` if the name is unknown.
    """
    profile = get_reader_profile(name)
    if profile is None:
        available = ", ".join(reader_profile_names())
        raise ValueError(f"unknown reader profile {name!r}. Available: {available}")
    return profile.apply_to(cfg)
