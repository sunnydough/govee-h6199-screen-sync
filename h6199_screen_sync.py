from __future__ import annotations

import asyncio
import colorsys
import ctypes
import math
import os
import queue
import sys
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence


APP_NAME = "H6199 Screen Sync"
APP_VERSION = "0.1.0"
SEGMENT_COUNT = 15
LOW_SEGMENTS = tuple(range(8))
DIRECT_SEGMENTS = tuple(range(11))
FALLBACK_SEGMENTS = tuple(range(11, SEGMENT_COUNT))
FALLBACK_QUANT_STEP = 24
FALLBACK_REFRESH_INTERVAL = 1.0
FALLBACK_FAST_REFRESH_INTERVAL = 0.25
FALLBACK_FAST_DELTA = 72
CAPTURE_RETRY_INITIAL = 0.35
CAPTURE_RETRY_MAX = 5.0
MSS_RETRY_INTERVAL = 2.0
SERVICE_UUID = "00010203-0405-0607-0809-0a0b0c0d1910"
WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
RESPONSE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"


def _add_local_vendor_path() -> None:
    here = Path(__file__).resolve().parent
    candidates = (here / "vendor", here.parent / "vendor")
    for candidate in candidates:
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))


_add_local_vendor_path()

try:
    from PIL import Image, ImageDraw, ImageGrab
except ImportError as exc:  # pragma: no cover - packaging guard
    raise SystemExit("Pillow is required. Install it with: py -m pip install pillow") from exc

try:
    from mss import MSS
except ImportError:
    MSS = None  # type: ignore[assignment]

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    BleakClient = None  # type: ignore[assignment]
    BleakScanner = None  # type: ignore[assignment]


RGB = tuple[int, int, int]


@dataclass(frozen=True)
class Monitor:
    name: str
    left: int
    top: int
    right: int
    bottom: int
    primary: bool = False

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom

    @property
    def label(self) -> str:
        suffix = " (primary)" if self.primary else ""
        return f"{self.name}: {self.width}x{self.height}{suffix}"


@dataclass
class CaptureConfig:
    monitor: Monitor
    mapping: list[int]
    fps: int = 10
    palette_size: int = 15
    smoothing: float = 0.12
    edge_depth: float = 0.12
    corner_depth: float = 0.32
    zone_reach: float = 0.48
    corner_reach: float = 0.60
    zone_overlap: float = 0.04
    saturation: float = 1.0
    output_brightness: float = 0.95
    black_cutoff: int = 3
    quant_step: int = 2
    capture_width: int = 640
    sample_mode: str = "ambient"
    linear_light: bool = True
    trim_fraction: float = 0.01
    edge_weight: float = 0.74
    ignore_black_below: int = 4
    highlight_boost: float = 0.78
    shadow_weight: float = 0.12
    auto_black_bars: bool = True
    black_bar_threshold: int = 12
    adaptive_smoothing: bool = True
    adaptive_strength: float = 0.82
    scene_cut_threshold: float = 0.18
    gamma: float = 0.90
    red_gain: float = 1.0
    green_gain: float = 1.0
    blue_gain: float = 1.0
    preview_interval: float = 0.18
    zone_calibration: list[dict[str, float]] | None = None


class ScreenCaptureError(RuntimeError):
    """Raised when neither the preferred nor fallback screen backend can acquire a frame."""


class ScreenGrabber:
    """Own a recoverable screen-capture session without leaking backend policy into the worker."""

    def __init__(
        self,
        mss_factory: Callable[[], Any] | None = MSS,
        image_grab: Callable[..., Any] = ImageGrab.grab,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._mss_factory = mss_factory
        self._image_grab = image_grab
        self._clock = clock
        self._capturer: Any = None
        self._retry_mss_at = 0.0
        self.backend = "Starting"

    def close(self) -> None:
        capturer, self._capturer = self._capturer, None
        if capturer is not None:
            try:
                capturer.close()
            except Exception:
                pass

    def reset(self) -> None:
        self.close()
        self._retry_mss_at = 0.0
        self.backend = "Starting"

    def _open_mss(self, now: float) -> None:
        if self._capturer is not None or self._mss_factory is None or now < self._retry_mss_at:
            return
        try:
            self._capturer = self._mss_factory()
        except Exception:
            self._capturer = None
            self._retry_mss_at = now + MSS_RETRY_INTERVAL

    @staticmethod
    def _mss_image(capturer: Any, monitor: Monitor) -> Any:
        screenshot = capturer.grab(
            {
                "left": monitor.left,
                "top": monitor.top,
                "width": monitor.width,
                "height": monitor.height,
            }
        )
        return Image.frombytes("RGB", screenshot.size, screenshot.bgra, "raw", "BGRX")

    def grab(self, monitor: Monitor) -> Any:
        now = self._clock()
        self._open_mss(now)
        mss_error: Exception | None = None
        if self._capturer is not None:
            try:
                frame = self._mss_image(self._capturer, monitor)
                self.backend = "MSS"
                return frame
            except Exception as exc:
                mss_error = exc
                self.close()
                self._retry_mss_at = now + MSS_RETRY_INTERVAL

        try:
            frame = self._image_grab(bbox=monitor.bbox, all_screens=True)
            self.backend = "Pillow fallback"
            return frame
        except Exception as fallback_error:
            details = f"Pillow: {fallback_error}"
            if mss_error is not None:
                details = f"MSS: {mss_error}; {details}"
            raise ScreenCaptureError(details) from fallback_error


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def enumerate_monitors() -> list[Monitor]:
    if os.name != "nt":
        return [Monitor("Display 1", 0, 0, 1920, 1080, True)]

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_ulong),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", ctypes.c_ulong),
            ("szDevice", ctypes.c_wchar * 32),
        ]

    monitors: list[Monitor] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(RECT),
        ctypes.c_longlong,
    )

    def callback(hmonitor: int, _hdc: int, _rect: Any, _data: int) -> int:
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if ctypes.windll.user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            rect = info.rcMonitor
            monitors.append(
                Monitor(
                    name=info.szDevice or f"Display {len(monitors) + 1}",
                    left=rect.left,
                    top=rect.top,
                    right=rect.right,
                    bottom=rect.bottom,
                    primary=bool(info.dwFlags & 1),
                )
            )
        return 1

    callback_fn = callback_type(callback)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, callback_fn, 0)
    monitors.sort(key=lambda item: (not item.primary, item.left, item.top))
    return monitors or [Monitor("Display 1", 0, 0, 1920, 1080, True)]


def xor_checksum(payload: Sequence[int]) -> int:
    value = 0
    for byte in payload:
        value ^= int(byte)
    return value


def build_packet(data: Sequence[int]) -> bytes:
    if len(data) > 19:
        raise ValueError("A Govee frame can contain at most 19 payload bytes")
    frame = bytearray(20)
    frame[: len(data)] = bytes(data)
    frame[19] = xor_checksum(frame[:19])
    return bytes(frame)


def segment_masks(segments: Iterable[int]) -> tuple[int, int]:
    left = 0
    right = 0
    for segment in segments:
        if not 0 <= segment < SEGMENT_COUNT:
            raise ValueError(f"Segment index must be 0-{SEGMENT_COUNT - 1}")
        if segment < 8:
            left |= 1 << segment
        else:
            right |= 1 << (segment - 8)
    return left, right


def h6199_wire_rgb(rgb: RGB) -> RGB:
    """Clamp logical RGB for the H6199's standard R-G-B wire order."""
    red, green, blue = (max(0, min(255, int(value))) for value in rgb)
    return red, green, blue


def segment_color_packet(rgb: RGB, segments: Iterable[int]) -> bytes:
    wire_red, wire_green, wire_blue = h6199_wire_rgb(rgb)
    left, right = segment_masks(segments)
    if left == 0 and right == 0:
        raise ValueError("At least one segment is required")
    return build_packet(
        [0x33, 0x05, 0x15, 0x01, wire_red, wire_green, wire_blue]
        + ([0x00] * 5)
        + [left, right]
    )


def group_segments_by_color(
    colors: Sequence[RGB], segments: Iterable[int]
) -> list[tuple[RGB, list[int]]]:
    groups: dict[RGB, list[int]] = defaultdict(list)
    for segment in segments:
        groups[colors[segment]].append(segment)
    return list(groups.items())


def avoid_full_lower_mask(
    writes: Iterable[tuple[RGB, list[int]]]
) -> list[tuple[RGB, list[int]]]:
    """Split ordinary writes whose lower mask would otherwise be 0xFF.

    On the affected firmware, a full lower mask can disturb the fallback-only
    area. Keep one lower bit out of the first write and apply it separately.
    """
    safe_writes: list[tuple[RGB, list[int]]] = []
    low_set = set(LOW_SEGMENTS)
    for color, segments in writes:
        if low_set.issubset(segments):
            safe_writes.append((color, [segment for segment in segments if segment != 7]))
            safe_writes.append((color, [7]))
        else:
            safe_writes.append((color, segments))
    return safe_writes


def fallback_group_color(colors: Sequence[RGB]) -> RGB:
    """Average fallback-only S12-S15 sources in linear light and quantize."""
    fallback = [colors[segment] for segment in FALLBACK_SEGMENTS]
    averaged = [
        _linear_to_srgb_byte(
            sum(SRGB_TO_LINEAR_FLOAT_LUT[color[channel]] for color in fallback) / len(fallback)
        )
        for channel in range(3)
    ]
    quantized = [
        max(0, min(255, round(value / FALLBACK_QUANT_STEP) * FALLBACK_QUANT_STEP))
        for value in averaged
    ]
    return quantized[0], quantized[1], quantized[2]


def should_update_fallback(previous: RGB | None, target: RGB, elapsed: float) -> bool:
    """Rate-limit fallback fills while allowing large scene changes through quickly."""
    if previous is None:
        return True
    delta = max(abs(target[channel] - previous[channel]) for channel in range(3))
    if delta < FALLBACK_QUANT_STEP:
        return False
    interval = (
        FALLBACK_FAST_REFRESH_INTERVAL
        if delta >= FALLBACK_FAST_DELTA
        else FALLBACK_REFRESH_INTERVAL
    )
    return elapsed >= interval


def map_screen_colors(colors: Sequence[RGB], mapping: Sequence[int]) -> list[RGB]:
    """Map screen zones, spreading a degenerate fallback assignment locally."""
    mapped = [colors[mapping[index]] for index in range(SEGMENT_COUNT)]
    fallback_sources = [mapping[index] for index in FALLBACK_SEGMENTS]
    if len(set(fallback_sources)) == 1:
        center = fallback_sources[0]
        fallback_sources = [
            (center + offset) % SEGMENT_COUNT
            for offset in (-2, -1, 1, 2)
        ]
        for segment, source in zip(FALLBACK_SEGMENTS, fallback_sources):
            mapped[segment] = colors[source]
    return mapped


def segment_write_plan(
    colors: Sequence[RGB],
    changed: Iterable[int],
    update_fallback: bool = False,
) -> list[tuple[RGB, list[int]]]:
    """Plan writes for eleven direct segments plus fallback-only S12-S15.

    This controller revision ignores individual S12-S15 mask bits. Their
    physical LEDs still respond to a whole-strip fill, so those four requested
    source colors are represented by one average before S01-S11 are restored.
    """
    changed_segments = list(dict.fromkeys(changed))
    if update_fallback:
        plan: list[tuple[RGB, list[int]]] = [
            (fallback_group_color(colors), list(range(SEGMENT_COUNT)))
        ]
        # The all-segment write paints S01-S11 as collateral; restore every
        # directly addressable segment with masks that do not use lower FF.
        plan.extend(
            avoid_full_lower_mask(group_segments_by_color(colors, DIRECT_SEGMENTS))
        )
        return plan

    direct_changed = [
        segment for segment in changed_segments if segment in DIRECT_SEGMENTS
    ]
    return avoid_full_lower_mask(group_segments_by_color(colors, direct_changed))


def static_color_packet(rgb: RGB) -> bytes:
    """Select H6199 static mode and set one color across every segment."""
    wire_red, wire_green, wire_blue = h6199_wire_rgb(rgb)
    return build_packet(
        [0x33, 0x05, 0x15, 0x01, wire_red, wire_green, wire_blue]
        + ([0x00] * 5)
        + [0xFF, 0x7F]
    )


def brightness_packet(percent: int) -> bytes:
    percent = max(0, min(100, int(percent)))
    raw = 0 if percent == 0 else round(20 + (234 * percent / 100))
    return build_packet([0x33, 0x04, raw])


def h6001_brightness_packet(percent: int) -> bytes:
    """Build the H6001 brightness command using this revision's 0-100 scale."""
    percent = max(0, min(100, int(percent)))
    return build_packet([0x33, 0x04, percent])


def h6001_color_packet(rgb: RGB) -> bytes:
    """Build the H6001 manual RGB command (observed color mode 0x0D)."""
    red, green, blue = (max(0, min(255, int(value))) for value in rgb)
    return build_packet([0x33, 0x05, 0x0D, red, green, blue])


POWER_ON_PACKET = build_packet([0x33, 0x01, 0x01])
POWER_OFF_PACKET = build_packet([0x33, 0x01, 0x00])
KEEPALIVE_PACKET = build_packet([0xAA, 0x01])
GET_BRIGHTNESS_PACKET = build_packet([0xAA, 0x04])
GET_COLOR_MODE_PACKET = build_packet([0xAA, 0x05])
GRADIENT_OFF_PACKET = build_packet([0x33, 0x14, 0x00])


def perimeter_zones(
    width: int,
    height: int,
    count: int = SEGMENT_COUNT,
    edge_depth: float = 0.12,
    corner_depth: float = 0.32,
) -> list[tuple[int, int, int, int]]:
    """Return clockwise sampling rectangles with deeper corner coverage."""
    if width <= 0 or height <= 0 or count <= 0:
        raise ValueError("Width, height, and count must be positive")
    edge_depth = max(0.03, min(0.35, edge_depth))
    corner_depth = max(edge_depth, min(0.60, corner_depth))
    perimeter = 2.0 * (width + height)
    along = max(4, int(perimeter / count * 0.76))
    depth_x = max(3, int(width * edge_depth))
    depth_y = max(3, int(height * edge_depth))
    corner_depth_x = max(depth_x, int(width * corner_depth))
    corner_depth_y = max(depth_y, int(height * corner_depth))
    zones: list[tuple[int, int, int, int]] = []

    def near_corner(position: float, side_length: int) -> bool:
        ratio = position / max(1, side_length)
        return ratio <= 0.25 or ratio >= 0.75

    for index in range(count):
        distance = (index + 0.5) * perimeter / count
        if distance < width:  # top, left -> right
            center = distance
            x1 = int(center - along / 2)
            x2 = int(center + along / 2)
            y1, y2 = 0, corner_depth_y if near_corner(center, width) else depth_y
        elif distance < width + height:  # right, top -> bottom
            center = distance - width
            sample_depth = corner_depth_x if near_corner(center, height) else depth_x
            x1, x2 = width - sample_depth, width
            y1 = int(center - along / 2)
            y2 = int(center + along / 2)
        elif distance < 2 * width + height:  # bottom, right -> left
            center = width - (distance - width - height)
            x1 = int(center - along / 2)
            x2 = int(center + along / 2)
            sample_depth = corner_depth_y if near_corner(center, width) else depth_y
            y1, y2 = height - sample_depth, height
        else:  # left, bottom -> top
            center = height - (distance - 2 * width - height)
            x1, x2 = 0, corner_depth_x if near_corner(center, height) else depth_x
            y1 = int(center - along / 2)
            y2 = int(center + along / 2)

        zones.append(
            (
                max(0, min(width - 1, x1)),
                max(0, min(height - 1, y1)),
                max(1, min(width, x2)),
                max(1, min(height, y2)),
            )
        )
    return zones


Point = tuple[int, int]
Polygon = list[Point]


def default_zone_calibration(count: int = SEGMENT_COUNT) -> list[dict[str, float]]:
    return [
        {
            "offset": 0.0,
            "width": 1.0,
            "reach": 1.0,
            "level": 1.0,
            "red": 1.0,
            "green": 1.0,
            "blue": 1.0,
        }
        for _ in range(count)
    ]


def perimeter_zone_polygons(
    width: int,
    height: int,
    count: int = SEGMENT_COUNT,
    reach: float = 0.48,
    corner_reach: float = 0.58,
    overlap: float = 0.08,
    zone_calibration: Sequence[dict[str, float]] | None = None,
) -> list[tuple[Polygon, Polygon]]:
    """Return full and edge-focus polygons for feathered perimeter wedges."""
    if width <= 0 or height <= 0 or count <= 0:
        raise ValueError("Width, height, and count must be positive")
    # A thin edge band is useful on ultrawide displays where deeper wedges
    # dilute edge colors with unrelated picture content.  Five percent still
    # leaves several source rows/columns at the minimum supported capture size.
    reach = max(0.05, min(0.85, reach))
    corner_reach = max(reach, min(0.90, corner_reach))
    overlap = max(0.0, min(0.25, overlap))
    perimeter = 2.0 * (width + height)
    step = perimeter / count
    center_x, center_y = width / 2.0, height / 2.0
    corners = (0.0, float(width), float(width + height), float(2 * width + height), perimeter)

    def perimeter_point(distance: float) -> tuple[float, float]:
        distance %= perimeter
        if distance < width:
            return distance, 0.0
        if distance < width + height:
            return float(width), distance - width
        if distance < 2 * width + height:
            return width - (distance - width - height), float(height)
        return 0.0, height - (distance - 2 * width - height)

    def arc_points(start: float, end: float) -> list[tuple[float, float]]:
        distances = [start]
        for cycle in (-1, 0, 1):
            offset = cycle * perimeter
            distances.extend(corner + offset for corner in corners[:-1] if start < corner + offset < end)
        distances.append(end)
        return [perimeter_point(distance) for distance in sorted(set(distances))]

    def polygon_for(start: float, end: float, depth: float) -> Polygon:
        outer = arc_points(start, end)
        inner = [
            (x + (center_x - x) * depth, y + (center_y - y) * depth)
            for x, y in outer
        ]
        points = outer + list(reversed(inner))
        return [
            (max(0, min(width - 1, round(x))), max(0, min(height - 1, round(y))))
            for x, y in points
        ]

    polygons: list[tuple[Polygon, Polygon]] = []
    calibration = list(zone_calibration or default_zone_calibration(count))
    for index in range(count):
        adjustment = calibration[index] if index < len(calibration) else {}
        offset = max(-0.5, min(0.5, float(adjustment.get("offset", 0.0))))
        width_scale = max(0.5, min(1.6, float(adjustment.get("width", 1.0))))
        reach_scale = max(0.5, min(1.6, float(adjustment.get("reach", 1.0))))
        center = (index + 0.5 + offset) * step
        span = step * width_scale
        expansion = span * overlap / 2.0
        start, end = center - span / 2.0 - expansion, center + span / 2.0 + expansion
        is_corner = any(
            start <= corner + cycle * perimeter <= end
            for corner in corners[:-1]
            for cycle in (-1, 0, 1)
        )
        depth = (corner_reach if is_corner else reach) * reach_scale
        depth = max(0.03, min(0.95, depth))
        polygons.append(
            (
                polygon_for(start, end, depth),
                polygon_for(start, end, max(0.02, depth * 0.42)),
            )
        )
    return polygons


SRGB_TO_LINEAR_FLOAT_LUT = tuple(
    (
        value / 255.0 / 12.92
        if value / 255.0 <= 0.04045
        else ((value / 255.0 + 0.055) / 1.055) ** 2.4
    )
    for value in range(256)
)

Lab = tuple[float, float, float]


def _linear_to_srgb_byte(value: float) -> int:
    value = max(0.0, min(1.0, value))
    encoded = value * 12.92 if value <= 0.0031308 else 1.055 * value ** (1.0 / 2.4) - 0.055
    return max(0, min(255, round(encoded * 255.0)))


def srgb_to_oklab(rgb: RGB) -> Lab:
    red, green, blue = (SRGB_TO_LINEAR_FLOAT_LUT[channel] for channel in rgb)
    long = 0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue
    medium = 0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue
    short = 0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue
    long_root = math.copysign(abs(long) ** (1.0 / 3.0), long)
    medium_root = math.copysign(abs(medium) ** (1.0 / 3.0), medium)
    short_root = math.copysign(abs(short) ** (1.0 / 3.0), short)
    return (
        0.2104542553 * long_root + 0.7936177850 * medium_root - 0.0040720468 * short_root,
        1.9779984951 * long_root - 2.4285922050 * medium_root + 0.4505937099 * short_root,
        0.0259040371 * long_root + 0.7827717662 * medium_root - 0.8086757660 * short_root,
    )


def _oklab_to_linear_rgb(lab: Lab) -> tuple[float, float, float]:
    lightness, axis_a, axis_b = lab
    long_root = lightness + 0.3963377774 * axis_a + 0.2158037573 * axis_b
    medium_root = lightness - 0.1055613458 * axis_a - 0.0638541728 * axis_b
    short_root = lightness - 0.0894841775 * axis_a - 1.2914855480 * axis_b
    long, medium, short = long_root**3, medium_root**3, short_root**3
    return (
        4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
        -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
        -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short,
    )


def oklab_to_srgb(lab: Lab) -> RGB:
    """Convert Oklab to sRGB, reducing chroma when the LED gamut is exceeded."""
    lightness, axis_a, axis_b = lab
    linear = _oklab_to_linear_rgb(lab)
    if min(linear) < -1e-6 or max(linear) > 1.0 + 1e-6:
        low, high = 0.0, 1.0
        for _ in range(10):
            scale = (low + high) / 2.0
            candidate = _oklab_to_linear_rgb((lightness, axis_a * scale, axis_b * scale))
            if min(candidate) >= 0.0 and max(candidate) <= 1.0:
                low, linear = scale, candidate
            else:
                high = scale
    return tuple(_linear_to_srgb_byte(channel) for channel in linear)  # type: ignore[return-value]


def delta_e_ok(first: Lab, second: Lab) -> float:
    return math.sqrt(sum((left - right) ** 2 for left, right in zip(first, second)))


def _image_data(image: Any) -> Any:
    getter = getattr(image, "get_flattened_data", None)
    return getter() if getter is not None else image.getdata()


@dataclass(frozen=True)
class ZoneSampleMask:
    full: Any
    edge: Any
    weight: Any
    bbox: tuple[int, int, int, int]
    weight_total: int


def polygon_masks(
    size: tuple[int, int],
    zones: Sequence[tuple[Polygon, Polygon]],
    edge_weight: float = 0.68,
) -> list[ZoneSampleMask]:
    """Build cached Gaussian edge-weight masks for all sampling polygons."""
    priority = max(0.0, min(1.0, float(edge_weight)))
    width, height = size
    masks: list[ZoneSampleMask] = []
    for polygon, edge_focus in zones:
        full_mask = Image.new("L", size, 0)
        edge_mask = Image.new("L", size, 0)
        ImageDraw.Draw(full_mask).polygon(polygon, fill=255)
        ImageDraw.Draw(edge_mask).polygon(edge_focus, fill=255)
        bbox = full_mask.getbbox() or (0, 0, 1, 1)
        left, top, right, bottom = bbox
        binary = list(_image_data(full_mask.crop(bbox)))
        local_width = right - left
        depths = [
            min(left + index % local_width, top + index // local_width,
                width - 1 - (left + index % local_width), height - 1 - (top + index // local_width))
            if value else 0
            for index, value in enumerate(binary)
        ]
        maximum_depth = max(1, max(depths, default=1))
        sigma = max(1.0, maximum_depth * 0.42)
        weights = [
            round(255.0 * ((1.0 - priority) + priority * math.exp(-0.5 * (depth / sigma) ** 2)))
            if included else 0
            for included, depth in zip(binary, depths)
        ]
        weight_mask = Image.new("L", size, 0)
        weight_crop = Image.new("L", (right - left, bottom - top), 0)
        weight_crop.putdata(weights)
        weight_mask.paste(weight_crop, (left, top))
        masks.append(ZoneSampleMask(full_mask, edge_mask, weight_mask, bbox, sum(weights)))
    return masks


def _empty_color_data() -> dict[str, Any]:
    return {
        "weight": 0.0,
        "encoded": [0.0, 0.0, 0.0],
        "linear": [0.0, 0.0, 0.0],
        "bins": {},
    }


def _collect_color_data(
    source: Any,
    mask: ZoneSampleMask,
    ignore_black_below: int,
) -> dict[str, Any]:
    left, top, right, bottom = mask.bbox
    crop_width, crop_height = right - left, bottom - top
    pixels = source.load()
    weights = mask.weight.load()
    threshold = max(0, min(64, int(ignore_black_below)))
    stride = max(1, math.ceil(math.sqrt((crop_width * crop_height) / 2600.0)))
    phase = stride // 2
    samples: list[tuple[RGB, int]] = []
    total_weight = 0
    visible_weight = 0
    for y in range(phase, crop_height, stride):
        for x in range(phase, crop_width, stride):
            absolute_x, absolute_y = left + x, top + y
            weight = int(weights[absolute_x, absolute_y])
            if not weight:
                continue
            pixel = pixels[absolute_x, absolute_y]
            rgb = int(pixel[0]), int(pixel[1]), int(pixel[2])
            samples.append((rgb, weight))
            total_weight += weight
            if not threshold or max(rgb) > threshold:
                visible_weight += weight
    use_visible = threshold and visible_weight >= max(765, total_weight * 0.02)
    data = _empty_color_data()
    encoded_sums = data["encoded"]
    linear_sums = data["linear"]
    bins = data["bins"]
    linear_lut = SRGB_TO_LINEAR_FLOAT_LUT
    for rgb, weight in samples:
        if use_visible and max(rgb) <= threshold:
            continue
        red, green, blue = rgb
        data["weight"] += weight
        bucket_key = (red >> 3) << 10 | (green >> 3) << 5 | (blue >> 3)
        bucket = bins.get(bucket_key)
        if bucket is None:
            bucket = [0.0] * 7
            bins[bucket_key] = bucket
        bucket[0] += weight
        for channel, value in enumerate((red, green, blue)):
            encoded = value * weight
            linear = linear_lut[value] * weight
            encoded_sums[channel] += encoded
            linear_sums[channel] += linear
            bucket[channel + 1] += encoded
            bucket[channel + 4] += linear
    return data


def _data_mean_rgb(data: dict[str, Any], linear_light: bool) -> RGB:
    total = data["weight"]
    if total <= 0:
        return 0, 0, 0
    if linear_light:
        return tuple(_linear_to_srgb_byte(value / total) for value in data["linear"])  # type: ignore[return-value]
    return tuple(max(0, min(255, round(value / total))) for value in data["encoded"])  # type: ignore[return-value]


def _ambient_color(
    data: dict[str, Any],
    linear_light: bool,
    highlight_boost: float,
    shadow_weight: float,
) -> RGB:
    """Blend an energy mean with a salience mean so valid highlights survive dark scenes."""
    total = float(data["weight"])
    if total <= 0:
        return 0, 0, 0
    boost = max(0.0, min(1.0, float(highlight_boost)))
    shadow = max(0.04, min(0.80, float(shadow_weight)))
    if linear_light:
        energy = [value / total for value in data["linear"]]
    else:
        energy = [value / (255.0 * total) for value in data["encoded"]]
    salient_sum = [0.0, 0.0, 0.0]
    salient_weight = 0.0
    for bucket in data["bins"].values():
        weight = float(bucket[0])
        if weight <= 0:
            continue
        if linear_light:
            channels = [bucket[channel + 4] / weight for channel in range(3)]
        else:
            channels = [bucket[channel + 1] / (255.0 * weight) for channel in range(3)]
        peak = max(channels)
        chroma = peak - min(channels)
        salience = shadow + (1.0 - shadow) * peak**0.42 * (1.0 + 0.18 * chroma)
        adjusted_weight = weight * min(1.20, salience)
        salient_weight += adjusted_weight
        for channel in range(3):
            salient_sum[channel] += channels[channel] * adjusted_weight
    salient = [
        value / salient_weight if salient_weight > 0 else energy[channel]
        for channel, value in enumerate(salient_sum)
    ]
    mixed = [
        energy[channel] * (1.0 - boost) + salient[channel] * boost
        for channel in range(3)
    ]
    if linear_light:
        return tuple(_linear_to_srgb_byte(value) for value in mixed)  # type: ignore[return-value]
    return tuple(max(0, min(255, round(value * 255.0))) for value in mixed)  # type: ignore[return-value]


def _color_points(data: dict[str, Any], linear_light: bool) -> list[tuple[Lab, float]]:
    points: list[tuple[Lab, float]] = []
    for bucket in data["bins"].values():
        weight = bucket[0]
        if weight <= 0:
            continue
        if linear_light:
            rgb = tuple(_linear_to_srgb_byte(bucket[channel + 4] / weight) for channel in range(3))
        else:
            rgb = tuple(max(0, min(255, round(bucket[channel + 1] / weight))) for channel in range(3))
        points.append((srgb_to_oklab(rgb), weight))  # type: ignore[arg-type]
    return points


def _weighted_lab_centroid(points: Sequence[tuple[Lab, float]]) -> Lab:
    total = sum(weight for _lab, weight in points)
    if total <= 0:
        return 0.0, 0.0, 0.0
    return tuple(
        sum(lab[channel] * weight for lab, weight in points) / total
        for channel in range(3)
    )  # type: ignore[return-value]


def _perceptual_color(points: Sequence[tuple[Lab, float]], trim_fraction: float) -> RGB:
    if not points:
        return 0, 0, 0
    centroid = _weighted_lab_centroid(points)
    trim = max(0.0, min(0.40, float(trim_fraction)))
    keep_weight = sum(weight for _lab, weight in points) * (1.0 - trim)
    retained: list[tuple[Lab, float]] = []
    remaining = keep_weight
    for lab, weight in sorted(points, key=lambda item: delta_e_ok(item[0], centroid)):
        if remaining <= 0:
            break
        take = min(weight, remaining)
        retained.append((lab, take))
        remaining -= take
    return oklab_to_srgb(_weighted_lab_centroid(retained or points))


def _dominant_color(points: Sequence[tuple[Lab, float]], trim_fraction: float) -> RGB:
    if not points:
        return 0, 0, 0
    robust_center = srgb_to_oklab(_perceptual_color(points, trim_fraction))
    ordered = sorted(points, key=lambda item: item[1], reverse=True)
    centers = [ordered[0][0]]
    while len(centers) < min(3, len(ordered)):
        centers.append(max(ordered, key=lambda item: min(delta_e_ok(item[0], center) for center in centers) * math.sqrt(item[1]))[0])
    clusters: list[list[tuple[Lab, float]]] = []
    for _ in range(5):
        clusters = [[] for _center in centers]
        for point in points:
            nearest = min(range(len(centers)), key=lambda index: delta_e_ok(point[0], centers[index]))
            clusters[nearest].append(point)
        updated = [_weighted_lab_centroid(cluster) if cluster else centers[index] for index, cluster in enumerate(clusters)]
        if max(delta_e_ok(left, right) for left, right in zip(centers, updated)) < 0.002:
            centers = updated
            break
        centers = updated
    total = sum(weight for _lab, weight in points)
    scored = []
    for center, cluster in zip(centers, clusters):
        mass = sum(weight for _lab, weight in cluster) / max(1.0, total)
        chroma = math.hypot(center[1], center[2])
        stability = max(0.55, 1.0 - delta_e_ok(center, robust_center) * 0.65)
        scored.append((mass * (0.82 + min(0.35, chroma) * 1.15) * stability, center))
    return oklab_to_srgb(max(scored, key=lambda item: item[0])[1])


def sample_polygon_colors(
    image: Any,
    masks: Sequence[ZoneSampleMask],
    *,
    mode: str = "mean",
    linear_light: bool = False,
    trim_fraction: float = 0.0,
    edge_weight: float = 0.68,
    ignore_black_below: int = 0,
    highlight_boost: float = 0.78,
    shadow_weight: float = 0.12,
) -> list[RGB]:
    """Sample complete pixel colors using float precision and perceptual modes."""
    del edge_weight  # Weighting is baked into the cached Gaussian masks.
    source = image if image.mode == "RGB" else image.convert("RGB")
    normalized_mode = "perceptual" if mode == "trimmed" else mode
    colors: list[RGB] = []
    for mask in masks:
        black_reject = 0 if normalized_mode == "ambient" else ignore_black_below
        data = _collect_color_data(source, mask, black_reject)
        if normalized_mode == "ambient":
            colors.append(_ambient_color(data, linear_light, highlight_boost, shadow_weight))
            continue
        if normalized_mode == "mean":
            colors.append(_data_mean_rgb(data, linear_light))
            continue
        points = _color_points(data, linear_light)
        if normalized_mode == "dominant":
            colors.append(_dominant_color(points, trim_fraction))
        else:
            colors.append(_perceptual_color(points, trim_fraction))
    return colors


def weighted_polygon_color(image: Any, polygon: Polygon, edge_focus: Polygon) -> RGB:
    """Compatibility wrapper for a single mean-sampled wedge."""
    masks = polygon_masks(image.size, [(polygon, edge_focus)])
    return sample_polygon_colors(image, masks)[0]


def detect_content_bounds(image: Any, threshold: int = 12) -> tuple[int, int, int, int]:
    """Detect stable-looking letterbox or pillarbox bars around visible content."""
    source = image if image.mode == "RGB" else image.convert("RGB")
    width, height = source.size
    pixels = source.load()
    threshold = max(2, min(40, int(threshold)))

    def row_is_bar(row: int) -> bool:
        stride = max(1, width // 320)
        sampled = [pixels[column, row] for column in range(0, width, stride)]
        return bool(sampled) and sum(max(pixel) <= threshold for pixel in sampled) / len(sampled) >= 0.92

    def column_is_bar(column: int) -> bool:
        stride = max(1, height // 180)
        sampled = [pixels[column, row] for row in range(0, height, stride)]
        return bool(sampled) and sum(max(pixel) <= threshold for pixel in sampled) / len(sampled) >= 0.92

    def scan(start: int, stop: int, direction: int, predicate: Any, minimum: int) -> int:
        cursor = start
        traversed = 0
        while cursor != stop and predicate(cursor):
            cursor += direction
            traversed += 1
        if traversed < minimum or cursor == stop:
            return start
        return cursor

    maximum_y = max(2, round(height * 0.24))
    maximum_x = max(2, round(width * 0.24))
    minimum_y = max(2, round(height * 0.008))
    minimum_x = max(2, round(width * 0.008))
    top = scan(0, maximum_y, 1, row_is_bar, minimum_y)
    bottom_edge = scan(height - 1, height - 1 - maximum_y, -1, row_is_bar, minimum_y)
    left = scan(0, maximum_x, 1, column_is_bar, minimum_x)
    right_edge = scan(width - 1, width - 1 - maximum_x, -1, column_is_bar, minimum_x)
    bottom = bottom_edge + 1 if bottom_edge != height - 1 else height
    right = right_edge + 1 if right_edge != width - 1 else width
    if (top > 0) != (bottom < height):
        top, bottom = 0, height
    if (left > 0) != (right < width):
        left, right = 0, width
    if right - left < width * 0.52 or bottom - top < height * 0.52:
        return 0, 0, width, height
    return left, top, right, bottom


def smooth_oklab_colors(
    previous: Sequence[Lab] | None,
    colors: Sequence[RGB],
    retain: float,
    adaptive: bool = True,
    strength: float = 0.82,
    scene_cut_threshold: float = 0.18,
) -> tuple[list[Lab], list[RGB], bool]:
    """Smooth in perceptual space with fast attacks and scene-cut release."""
    current = [srgb_to_oklab(color) for color in colors]
    if previous is None or len(previous) != len(current):
        return current, list(colors), False
    retain = max(0.0, min(0.95, float(retain)))
    strength = max(0.0, min(1.0, float(strength)))
    threshold = max(0.04, min(0.45, float(scene_cut_threshold)))
    deltas = [delta_e_ok(left, right) for left, right in zip(previous, current)]
    scene_cut = (
        sum(delta >= threshold for delta in deltas) >= max(3, math.ceil(len(deltas) * 0.45))
        or sum(deltas) / max(1, len(deltas)) >= threshold * 0.82
    )
    result: list[Lab] = []
    for prior, target, delta in zip(previous, current, deltas):
        local_retain = 0.0 if scene_cut else retain
        if adaptive and not scene_cut:
            local_retain *= 1.0 - strength * min(1.0, delta / threshold)
            if target[0] > prior[0]:
                local_retain *= 0.55
        result.append(tuple(
            prior[channel] * local_retain + target[channel] * (1.0 - local_retain)
            for channel in range(3)
        ))
    return result, [oklab_to_srgb(color) for color in result], scene_cut


def zone_labels(
    width: int,
    height: int,
    count: int = SEGMENT_COUNT,
    zone_calibration: Sequence[dict[str, float]] | None = None,
) -> list[str]:
    perimeter = 2.0 * (width + height)
    step = perimeter / count
    calibration = list(zone_calibration or default_zone_calibration(count))
    labels: list[str] = []
    for index in range(count):
        adjustment = calibration[index] if index < len(calibration) else {}
        offset = max(-0.5, min(0.5, float(adjustment.get("offset", 0.0))))
        distance = ((index + 0.5 + offset) * step) % perimeter
        if distance < width:
            label = f"Top {round(distance / width * 100):02d}%"
        elif distance < width + height:
            position = distance - width
            label = f"Right {round(position / height * 100):02d}%"
        elif distance < 2 * width + height:
            position = width - (distance - width - height)
            label = f"Bottom {round(position / width * 100):02d}%"
        else:
            position = height - (distance - 2 * width - height)
            label = f"Left {round(position / height * 100):02d}%"
        labels.append(f"Z{index + 1:02d} - {label}")
    return labels


def color_distance_sq(first: RGB, second: RGB) -> int:
    return sum((first[channel] - second[channel]) ** 2 for channel in range(3))


def cluster_colors(colors: Sequence[RGB], limit: int) -> list[RGB]:
    """Small deterministic k-means pass for the 15 perimeter colors."""
    if not colors:
        return []
    unique = list(dict.fromkeys(colors))
    limit = max(1, min(int(limit), len(unique)))
    if len(unique) <= limit:
        return list(colors)

    centers: list[RGB] = [max(unique, key=lambda rgb: sum(rgb))]
    while len(centers) < limit:
        candidate = max(
            unique,
            key=lambda rgb: min(color_distance_sq(rgb, center) for center in centers),
        )
        if candidate in centers:
            break
        centers.append(candidate)

    for _ in range(6):
        buckets: list[list[RGB]] = [[] for _ in centers]
        for color in colors:
            nearest = min(
                range(len(centers)),
                key=lambda item: color_distance_sq(color, centers[item]),
            )
            buckets[nearest].append(color)
        next_centers: list[RGB] = []
        for index, bucket in enumerate(buckets):
            if not bucket:
                next_centers.append(centers[index])
                continue
            next_centers.append(
                tuple(round(sum(color[channel] for color in bucket) / len(bucket)) for channel in range(3))  # type: ignore[arg-type]
            )
        if next_centers == centers:
            break
        centers = next_centers

    return [
        min(centers, key=lambda center: color_distance_sq(color, center))
        for color in colors
    ]


def correct_color(
    rgb: RGB,
    saturation: float,
    brightness: float,
    black_cutoff: int,
    quant_step: int,
    gamma: float = 1.0,
    red_gain: float = 1.0,
    green_gain: float = 1.0,
    blue_gain: float = 1.0,
) -> RGB:
    if max(rgb) <= black_cutoff:
        return 0, 0, 0
    red, green, blue = (value / 255.0 for value in rgb)
    hue, sat, value = colorsys.rgb_to_hsv(red, green, blue)
    sat = max(0.0, min(1.0, sat * saturation))
    value = max(0.0, min(1.0, value * brightness))
    output = colorsys.hsv_to_rgb(hue, sat, value)
    gamma = max(0.35, min(2.5, float(gamma)))
    gains = (red_gain, green_gain, blue_gain)
    output = tuple(
        max(0.0, min(1.0, channel * max(0.25, min(2.0, gain)))) ** gamma
        for channel, gain in zip(output, gains)
    )
    step = max(1, int(quant_step))
    return tuple(
        max(0, min(255, round(round(channel * 255 / step) * step)))
        for channel in output
    )  # type: ignore[return-value]


def apply_zone_calibration(
    rgb: RGB,
    adjustment: dict[str, float] | None,
    quant_step: int = 1,
) -> RGB:
    adjustment = adjustment or {}
    level = max(0.25, min(2.0, float(adjustment.get("level", 1.0))))
    gains = (
        max(0.25, min(2.0, float(adjustment.get("red", 1.0)))),
        max(0.25, min(2.0, float(adjustment.get("green", 1.0)))),
        max(0.25, min(2.0, float(adjustment.get("blue", 1.0)))),
    )
    step = max(1, int(quant_step))
    return tuple(
        max(0, min(255, round(round(channel * level * gain / step) * step)))
        for channel, gain in zip(rgb, gains)
    )  # type: ignore[return-value]


class BleBridge:
    def __init__(self, events: queue.Queue[tuple[Any, ...]]) -> None:
        self.events = events
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread = threading.Thread(target=self._thread_main, daemon=True, name="h6199-ble")
        self.ready = threading.Event()
        self.stop_requested = threading.Event()
        self.client: Any = None
        self.bulb_client: Any = None
        self.known_devices: dict[str, Any] = {}
        self.connected_address: str | None = None
        self.bulb_connected_address: str | None = None
        self._write_lock: asyncio.Lock | None = None
        self._bulb_write_lock: asyncio.Lock | None = None
        self._color_event: asyncio.Event | None = None
        self._notification_queue: asyncio.Queue[bytes] | None = None
        self._streaming_enabled = threading.Event()
        self._solid_hold_enabled = threading.Event()
        self._latest_colors: list[RGB] | None = None
        self._last_sent: list[RGB] | None = None
        self._fallback_color_sent: RGB | None = None
        self._fallback_sent_at = 0.0
        self._held_solid: tuple[RGB, int | None] | None = None
        self._background_tasks: list[asyncio.Task[Any]] = []
        self.write_count = 0
        self.ack_count = 0
        self.last_ack = b""
        self.last_ack_at = 0.0
        self.bulb_write_count = 0
        self.bulb_last_write_at = 0.0
        self.thread.start()
        self.ready.wait(timeout=5)

    def _thread_main(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._write_lock = asyncio.Lock()
        self._bulb_write_lock = asyncio.Lock()
        self._color_event = asyncio.Event()
        self._notification_queue = asyncio.Queue()
        self._background_tasks = [
            self.loop.create_task(self._color_loop()),
            self.loop.create_task(self._solid_hold_loop()),
        ]
        self.ready.set()
        try:
            self.loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            if pending:
                self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.close()

    def _schedule(self, coroutine: Any, error_kind: str = "error") -> Any:
        if not self.loop:
            coroutine.close()
            raise RuntimeError("Bluetooth worker did not start")
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)

        def report_failure(completed: Any) -> None:
            try:
                completed.result()
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # pragma: no cover - hardware path
                self.events.put((error_kind, str(exc)))

        future.add_done_callback(report_failure)
        return future

    def scan(self) -> None:
        self._schedule(self._scan())

    async def _scan(self) -> None:
        if BleakScanner is None:
            raise RuntimeError("Bluetooth support is missing from this build")
        self.events.put(("status", "Scanning for H6199 over Bluetooth..."))
        try:
            discovered = await BleakScanner.discover(timeout=6.0, return_adv=True)
        except Exception as exc:
            raise RuntimeError(
                "No working Bluetooth radio was found. Enable onboard Bluetooth or attach a Bluetooth 4.0+ USB adapter. "
                f"Windows reported: {exc}"
            ) from exc

        devices: list[tuple[str, str]] = []
        bulb_devices: list[tuple[str, str]] = []
        self.known_devices.clear()
        entries = discovered.values() if isinstance(discovered, dict) else discovered
        for entry in entries:
            if isinstance(entry, tuple) and len(entry) == 2:
                device, advertisement = entry
                name = getattr(advertisement, "local_name", None) or getattr(device, "name", None)
            else:
                device = entry
                name = getattr(device, "name", None)
            name = name or "Unnamed BLE device"
            address = str(getattr(device, "address", ""))
            normalized_name = name.upper()
            if "H6199" not in normalized_name and "H6001" not in normalized_name:
                continue
            if not address:
                continue
            self.known_devices[address] = device
            if "H6199" in normalized_name:
                devices.append((name, address))
            elif "H6001" in normalized_name:
                bulb_devices.append((name, address))

        devices.sort(key=lambda item: item[0])
        bulb_devices.sort(key=lambda item: item[0])
        self.events.put(("devices", devices))
        self.events.put(("bulb_devices", bulb_devices))
        if devices or bulb_devices:
            parts = []
            if devices:
                parts.append(f"{len(devices)} H6199 controller(s)")
            if bulb_devices:
                parts.append(f"{len(bulb_devices)} H6001 bulb(s)")
            self.events.put(("status", f"Found {' and '.join(parts)}"))
        else:
            self.events.put(
                (
                    "status",
                    "No compatible H6199 or H6001 found. Keep devices powered, close Govee Home, and remain within Bluetooth range.",
                )
            )

    def connect(self, address: str) -> None:
        self._schedule(self._connect(address))

    async def _connect(self, address: str) -> None:
        if BleakClient is None:
            raise RuntimeError("Bluetooth support is missing from this build")
        if self.client:
            await self._disconnect()
        target = self.known_devices.get(address, address)
        self.events.put(("status", f"Connecting to {address}..."))
        winrt_options: dict[str, str] = {}
        details = getattr(target, "details", None)
        args = getattr(details, "adv", None) or getattr(details, "scan", None)
        address_type = getattr(getattr(args, "bluetooth_address_type", None), "name", "").lower()
        if address_type in {"public", "random"}:
            winrt_options["address_type"] = address_type
        self.client = BleakClient(
            target,
            disconnected_callback=self._on_disconnect,
            winrt=winrt_options,
        )
        try:
            await self.client.connect(timeout=12.0)
            characteristic = self.client.services.get_characteristic(WRITE_UUID)
            if characteristic is None:
                raise RuntimeError("Connected, but the H6199 write characteristic was not found")
            response_characteristic = self.client.services.get_characteristic(RESPONSE_UUID)
            if response_characteristic is None:
                raise RuntimeError("Connected, but the H6199 response characteristic was not found")
            await self.client.start_notify(RESPONSE_UUID, self._on_notification)
            await self._write(KEEPALIVE_PACKET)
        except Exception:
            client = self.client
            self.client = None
            if client:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            raise
        self.connected_address = address
        self._last_sent = None
        self._fallback_color_sent = None
        self._fallback_sent_at = 0.0
        self._background_tasks.append(asyncio.create_task(self._keepalive_loop()))
        self.events.put(("connected", True, address))
        self.events.put(("status", "H6199 connected over Bluetooth"))

    def _on_disconnect(self, _client: Any) -> None:
        self._streaming_enabled.clear()
        self._solid_hold_enabled.clear()
        self._held_solid = None
        self.connected_address = None
        self._last_sent = None
        self._fallback_color_sent = None
        self.events.put(("connected", False, ""))
        self.events.put(("status", "H6199 disconnected"))

    def connect_bulb(self, address: str) -> None:
        self._schedule(self._connect_bulb(address), "bulb_error")

    async def _connect_bulb(self, address: str) -> None:
        if BleakClient is None:
            raise RuntimeError("Bluetooth support is missing from this build")
        if self.bulb_client:
            await self._disconnect_bulb()
        target = self.known_devices.get(address, address)
        self.events.put(("bulb_status", f"Connecting to H6001 at {address}..."))
        winrt_options: dict[str, str] = {}
        details = getattr(target, "details", None)
        args = getattr(details, "adv", None) or getattr(details, "scan", None)
        address_type = getattr(getattr(args, "bluetooth_address_type", None), "name", "").lower()
        if address_type in {"public", "random"}:
            winrt_options["address_type"] = address_type
        self.bulb_client = BleakClient(
            target,
            disconnected_callback=self._on_bulb_disconnect,
            winrt=winrt_options,
        )
        try:
            await self.bulb_client.connect(timeout=12.0)
            characteristic = self.bulb_client.services.get_characteristic(WRITE_UUID)
            if characteristic is None:
                raise RuntimeError("Connected, but the H6001 control characteristic was not found")
            response_characteristic = self.bulb_client.services.get_characteristic(RESPONSE_UUID)
            if response_characteristic is not None:
                await self.bulb_client.start_notify(RESPONSE_UUID, self._on_bulb_notification)
            await self._write_bulb(KEEPALIVE_PACKET)
            await asyncio.sleep(0.05)
            await self._write_bulb(GET_BRIGHTNESS_PACKET)
        except Exception:
            client = self.bulb_client
            self.bulb_client = None
            if client:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            raise
        self.bulb_connected_address = address
        self._background_tasks.append(asyncio.create_task(self._bulb_keepalive_loop(self.bulb_client)))
        self.events.put(("bulb_connected", True, address))
        self.events.put(("bulb_status", "H6001 bulb connected over Bluetooth"))

    def _on_bulb_disconnect(self, _client: Any) -> None:
        self.bulb_connected_address = None
        self.events.put(("bulb_connected", False, ""))
        self.events.put(("bulb_status", "H6001 bulb disconnected"))

    def _on_bulb_notification(self, _sender: Any, data: bytearray) -> None:
        payload = bytes(data)
        if len(payload) >= 3 and payload[:2] == bytes((0xAA, 0x01)):
            self.events.put(("bulb_power_state", bool(payload[2])))
        elif len(payload) >= 3 and payload[:2] == bytes((0xAA, 0x04)):
            raw = max(0, min(100, int(payload[2])))
            self.events.put(("bulb_brightness_state", raw, raw))

    def disconnect_bulb(self) -> None:
        self._schedule(self._disconnect_bulb(), "bulb_error")

    async def _disconnect_bulb(self) -> None:
        client = self.bulb_client
        self.bulb_client = None
        self.bulb_connected_address = None
        if client:
            try:
                await client.disconnect()
            finally:
                self.events.put(("bulb_connected", False, ""))

    async def _write_bulb(self, packet: bytes, response: bool = False) -> None:
        if not self.bulb_client or not getattr(self.bulb_client, "is_connected", False):
            raise RuntimeError("H6001 bulb disconnected before the Bluetooth write completed")
        assert self._bulb_write_lock is not None
        async with self._bulb_write_lock:
            await self.bulb_client.write_gatt_char(WRITE_UUID, packet, response=response)
            self.bulb_write_count += 1
            self.bulb_last_write_at = time.time()

    async def _bulb_keepalive_loop(self, client: Any) -> None:
        while self.bulb_client is client and getattr(client, "is_connected", False):
            await asyncio.sleep(3.5)
            if self.bulb_client is not client:
                return
            try:
                await self._write_bulb(KEEPALIVE_PACKET)
            except Exception as exc:  # pragma: no cover - hardware path
                self.events.put(("bulb_status", f"H6001 keepalive failed: {exc}"))
                return

    def bulb_power(self, enabled: bool) -> Any:
        return self._schedule(
            self._write_bulb(POWER_ON_PACKET if enabled else POWER_OFF_PACKET),
            "bulb_error",
        )

    def bulb_set_brightness(self, percent: int) -> Any:
        return self._schedule(self._set_bulb_brightness(percent), "bulb_error")

    async def _set_bulb_brightness(self, percent: int) -> None:
        packet = h6001_brightness_packet(percent)
        await self._write_bulb(packet)
        await asyncio.sleep(0.25)
        await self._write_bulb(GET_BRIGHTNESS_PACKET)

    def bulb_set_color(self, rgb: RGB) -> Any:
        return self._schedule(self._set_bulb_color(rgb), "bulb_error")

    async def _set_bulb_color(self, rgb: RGB) -> None:
        await self._write_bulb(POWER_ON_PACKET)
        await asyncio.sleep(0.05)
        await self._write_bulb(h6001_color_packet(rgb))

    def bulb_transport_snapshot(self) -> dict[str, Any]:
        return {
            "writes": self.bulb_write_count,
            "lastWriteAt": self.bulb_last_write_at,
            "healthy": bool(
                self.bulb_client
                and getattr(self.bulb_client, "is_connected", False)
                and self.bulb_last_write_at > 0
                and (time.time() - self.bulb_last_write_at) < 30.0
            ),
        }

    def _on_notification(self, _sender: Any, data: bytearray) -> None:
        if self.loop and self._notification_queue:
            payload = bytes(data)
            self.loop.call_soon_threadsafe(self._notification_queue.put_nowait, payload)

    def disconnect(self) -> None:
        self._schedule(self._disconnect())

    async def _disconnect(self) -> None:
        client = self.client
        self.client = None
        self.connected_address = None
        self._last_sent = None
        self._fallback_color_sent = None
        if client:
            try:
                await client.disconnect()
            finally:
                self.events.put(("connected", False, ""))

    async def _write(self, packet: bytes) -> bytes:
        if not self.client or not getattr(self.client, "is_connected", False):
            raise RuntimeError("H6199 disconnected before the Bluetooth write completed")
        assert self._write_lock is not None
        assert self._notification_queue is not None
        async with self._write_lock:
            while not self._notification_queue.empty():
                try:
                    self._notification_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            await self.client.write_gatt_char(WRITE_UUID, packet, response=True)
            self.write_count += 1
            expected = packet[:2]
            deadline = asyncio.get_running_loop().time() + 1.2
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise RuntimeError(f"H6199 did not acknowledge command {expected.hex()}")
                response = await asyncio.wait_for(self._notification_queue.get(), timeout=remaining)
                if response[:2] != expected:
                    continue
                self.ack_count += 1
                self.last_ack = response
                self.last_ack_at = time.time()
                return response

    async def _write_without_notification(self, packet: bytes) -> None:
        """Write a command that completes at GATT level but emits no app notification."""
        if not self.client or not getattr(self.client, "is_connected", False):
            raise RuntimeError("H6199 disconnected before the Bluetooth write completed")
        assert self._write_lock is not None
        assert self._notification_queue is not None
        async with self._write_lock:
            while not self._notification_queue.empty():
                try:
                    self._notification_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            await self.client.write_gatt_char(WRITE_UUID, packet, response=True)
            self.write_count += 1

    def transport_snapshot(self) -> dict[str, Any]:
        return {
            "writes": self.write_count,
            "acknowledgements": self.ack_count,
            "lastAck": self.last_ack.hex(),
            "lastAckAt": self.last_ack_at,
            "healthy": self.ack_count > 0 and (time.time() - self.last_ack_at) < 4.5,
        }

    async def _keepalive_loop(self) -> None:
        while self.client and getattr(self.client, "is_connected", False):
            await asyncio.sleep(1.8)
            try:
                await self._write(KEEPALIVE_PACKET)
            except Exception as exc:  # pragma: no cover - hardware path
                self.events.put(("status", f"Bluetooth keepalive failed: {exc}"))
                return

    def submit_colors(self, colors: Sequence[RGB]) -> None:
        if len(colors) != SEGMENT_COUNT or not self.loop or not self._streaming_enabled.is_set():
            return
        copied = [tuple(color) for color in colors]
        self.loop.call_soon_threadsafe(self._accept_colors, copied)

    def _accept_colors(self, colors: list[RGB]) -> None:
        self._latest_colors = colors
        assert self._color_event is not None
        self._color_event.set()

    async def _color_loop(self) -> None:
        assert self._color_event is not None
        while True:
            await self._color_event.wait()
            self._color_event.clear()
            colors = self._latest_colors
            if (
                colors is None
                or not self._streaming_enabled.is_set()
                or not self.client
                or not getattr(self.client, "is_connected", False)
            ):
                continue
            changed = [
                index
                for index, color in enumerate(colors)
                if self._last_sent is None or color != self._last_sent[index]
            ]
            fallback_target = fallback_group_color(colors)
            now = time.monotonic()
            update_fallback = should_update_fallback(
                self._fallback_color_sent,
                fallback_target,
                now - self._fallback_sent_at,
            )
            if not changed and not update_fallback:
                continue
            try:
                completed = True
                wrote_color = False
                for color, segments in segment_write_plan(colors, changed, update_fallback):
                    if not self._streaming_enabled.is_set():
                        completed = False
                        break
                    await self._write(segment_color_packet(color, segments))
                    wrote_color = True
                    await asyncio.sleep(0)
                # This controller applies the final queued color frame when a
                # subsequent BLE command arrives. A keepalive is a no-flicker
                # commit and avoids abusing brightness as a repaint trigger.
                if completed and wrote_color and self._streaming_enabled.is_set():
                    await self._write(KEEPALIVE_PACKET)
                if self._streaming_enabled.is_set():
                    self._last_sent = list(colors)
                    if completed and update_fallback:
                        self._fallback_color_sent = fallback_target
                        self._fallback_sent_at = time.monotonic()
            except Exception as exc:  # pragma: no cover - hardware path
                self.events.put(("status", f"Color update failed: {exc}"))

    async def _solid_hold_loop(self) -> None:
        refreshes = 0
        while True:
            await asyncio.sleep(1.2)
            held = self._held_solid
            if (
                held is None
                or not self._solid_hold_enabled.is_set()
                or self._streaming_enabled.is_set()
                or not self.client
                or not getattr(self.client, "is_connected", False)
            ):
                continue
            rgb, brightness = held
            try:
                if refreshes % 16 == 0:
                    await self._write_without_notification(GRADIENT_OFF_PACKET)
                    await asyncio.sleep(0.035)
                    if brightness is not None:
                        await self._write(brightness_packet(brightness))
                        await asyncio.sleep(0.035)
                await self._write(static_color_packet(rgb))
                await self._write(KEEPALIVE_PACKET)
                refreshes += 1
            except Exception as exc:  # pragma: no cover - hardware path
                self.events.put(("status", f"Solid color hold failed: {exc}"))
                self._held_solid = None

    def enable_streaming(self) -> Any:
        self._solid_hold_enabled.clear()
        self._streaming_enabled.set()
        return self._schedule(self._prepare_streaming())

    async def _prepare_streaming(self) -> None:
        self._held_solid = None
        self._latest_colors = None
        self._last_sent = None
        self._fallback_color_sent = None
        self._fallback_sent_at = 0.0
        if self._color_event:
            self._color_event.clear()
        # Newer H6199 firmware keeps video/camera mode active until an explicit
        # static-mode command is sent. Segment packets alone are acknowledged
        # but can be visually ignored by the active video mode.
        await self._write(static_color_packet((0, 0, 0)))

    def stop_color_output(self) -> Any:
        self._streaming_enabled.clear()
        self._solid_hold_enabled.clear()
        return self._schedule(self._stop_color_output())

    async def _stop_color_output(self) -> None:
        self._held_solid = None
        self._latest_colors = None
        self._last_sent = None
        self._fallback_color_sent = None
        self._fallback_sent_at = 0.0
        if self._color_event:
            self._color_event.clear()

    def power(self, enabled: bool) -> Any:
        return self._schedule(self._write(POWER_ON_PACKET if enabled else POWER_OFF_PACKET))

    def disable_gradient(self) -> Any:
        return self._schedule(self._write_without_notification(GRADIENT_OFF_PACKET))

    def set_brightness(self, percent: int) -> Any:
        return self._schedule(self._set_brightness(percent))

    def get_color_mode(self) -> Any:
        return self._schedule(self._get_color_mode())

    async def _get_color_mode(self) -> int:
        response = await self._write(GET_COLOR_MODE_PACKET)
        if len(response) < 3:
            raise RuntimeError("H6199 returned an incomplete color-mode response")
        return int(response[2])

    async def _set_brightness(self, percent: int) -> None:
        await self._write(brightness_packet(percent))
        if self._held_solid is not None:
            self._held_solid = (self._held_solid[0], percent)

    def test_segment(self, segment: int) -> Any:
        self._streaming_enabled.clear()
        self._solid_hold_enabled.clear()
        return self._schedule(self._test_segment(segment))

    async def _test_segment(self, segment: int) -> None:
        self._held_solid = None
        self._latest_colors = None
        if self._color_event:
            self._color_event.clear()
        await self._write(POWER_ON_PACKET)
        await asyncio.sleep(0.06)
        await self._write_without_notification(GRADIENT_OFF_PACKET)
        await asyncio.sleep(0.06)
        await self._write(static_color_packet((0, 0, 0)))
        await asyncio.sleep(0.08)
        if segment in FALLBACK_SEGMENTS:
            # S12-S15 are source zones for the fallback-only physical area.
            # Identify that area with a whole-strip fill, then restore all
            # eleven directly addressable segments to black.
            await self._write(static_color_packet((255, 24, 0)))
            await asyncio.sleep(0.05)
            black = [(0, 0, 0)] * SEGMENT_COUNT
            for color, segments in avoid_full_lower_mask(
                group_segments_by_color(black, DIRECT_SEGMENTS)
            ):
                await self._write(segment_color_packet(color, segments))
                await asyncio.sleep(0.02)
        else:
            await self._write(segment_color_packet((255, 24, 0), [segment]))
        await self._write(KEEPALIVE_PACKET)
        self._last_sent = None
        self._fallback_color_sent = None

    def all_off(self) -> None:
        self._streaming_enabled.clear()
        self._solid_hold_enabled.clear()
        self._schedule(self._write(segment_color_packet((0, 0, 0), range(SEGMENT_COUNT))))
        self._held_solid = None
        self._last_sent = None
        self._fallback_color_sent = None

    def set_solid_color(self, rgb: RGB, brightness: int | None = None) -> Any:
        self._streaming_enabled.clear()
        self._solid_hold_enabled.clear()
        return self._schedule(self._set_solid_color(rgb, brightness))

    async def _set_solid_color(self, rgb: RGB, brightness: int | None) -> None:
        self._held_solid = None
        self._latest_colors = None
        if self._color_event:
            self._color_event.clear()
        await self._write(POWER_ON_PACKET)
        await asyncio.sleep(0.07)
        await self._write_without_notification(GRADIENT_OFF_PACKET)
        await asyncio.sleep(0.07)
        if brightness is not None:
            await self._write(brightness_packet(brightness))
            await asyncio.sleep(0.07)
        all_segments = static_color_packet(rgb)
        await self._write(all_segments)
        await asyncio.sleep(0.07)
        await self._write(KEEPALIVE_PACKET)
        self._last_sent = [rgb] * SEGMENT_COUNT
        self._held_solid = (rgb, brightness)
        self._solid_hold_enabled.set()

    def shutdown(self) -> None:
        if not self.loop:
            return
        try:
            async def disconnect_all() -> None:
                await self._disconnect()
                await self._disconnect_bulb()

            future = asyncio.run_coroutine_threadsafe(disconnect_all(), self.loop)
            future.result(timeout=3)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)


class CaptureWorker:
    def __init__(
        self,
        events: queue.Queue[tuple[Any, ...]],
        bridge: BleBridge,
        grabber_factory: Callable[[], ScreenGrabber] = ScreenGrabber,
    ) -> None:
        self.events = events
        self.bridge = bridge
        self._grabber_factory = grabber_factory
        self.thread = threading.Thread(target=self._run, daemon=True, name="h6199-capture")
        self.stop_requested = threading.Event()
        self.active = threading.Event()
        self.reset_requested = threading.Event()
        self.output_enabled = threading.Event()
        self.output_enabled.set()
        self.config_lock = threading.Lock()
        self.config: CaptureConfig | None = None
        self.smoothed: list[Lab] | None = None
        self._geometry_cache_key: tuple[Any, ...] | None = None
        self._geometry_cache: tuple[
            list[tuple[Polygon, Polygon]],
            list[ZoneSampleMask],
        ] | None = None
        self._content_bounds: tuple[int, int, int, int] | None = None
        self._content_candidate: tuple[int, int, int, int] | None = None
        self._content_candidate_frames = 0
        self._content_frame_size: tuple[int, int] | None = None
        self.thread.start()

    def update_config(self, config: CaptureConfig) -> None:
        with self.config_lock:
            self.config = config

    def start(self, output: bool = True) -> None:
        self.smoothed = None
        self._content_bounds = None
        self._content_candidate = None
        self._content_candidate_frames = 0
        self._content_frame_size = None
        if output:
            self.output_enabled.set()
        else:
            self.output_enabled.clear()
        self.reset_requested.set()
        self.events.put(("capture_state", "starting", ""))
        self.active.set()

    def stop(self) -> None:
        self.active.clear()
        self.events.put(("capture_state", "idle", ""))

    def _config_snapshot(self) -> CaptureConfig | None:
        with self.config_lock:
            return self.config

    def _sampling_geometry(
        self,
        config: CaptureConfig,
        width: int,
        height: int,
    ) -> tuple[list[tuple[Polygon, Polygon]], list[ZoneSampleMask]]:
        calibration = config.zone_calibration or default_zone_calibration()
        calibration_key = tuple(
            tuple(sorted((str(key), round(float(value), 5)) for key, value in item.items()))
            for item in calibration
        )
        key = (
            width,
            height,
            round(config.zone_reach, 5),
            round(config.corner_reach, 5),
            round(config.zone_overlap, 5),
            round(config.edge_weight, 5),
            calibration_key,
        )
        if key != self._geometry_cache_key or self._geometry_cache is None:
            zones = perimeter_zone_polygons(
                width,
                height,
                reach=config.zone_reach,
                corner_reach=config.corner_reach,
                overlap=config.zone_overlap,
                zone_calibration=calibration,
            )
            self._geometry_cache_key = key
            self._geometry_cache = (
                zones,
                polygon_masks((width, height), zones, config.edge_weight),
            )
        return self._geometry_cache

    def _stable_content_bounds(
        self,
        sample: Any,
        config: CaptureConfig,
    ) -> tuple[int, int, int, int]:
        full = (0, 0, sample.width, sample.height)
        proposed = detect_content_bounds(sample, config.black_bar_threshold) if config.auto_black_bars else full
        if self._content_bounds is None or self._content_frame_size != sample.size:
            self._content_bounds = full
            self._content_candidate = None
            self._content_candidate_frames = 0
            self._content_frame_size = sample.size
        if proposed != self._content_candidate:
            self._content_candidate = proposed
            self._content_candidate_frames = 1
        else:
            self._content_candidate_frames += 1
        required = 5 if proposed == full else 3
        if self._content_candidate_frames >= required:
            self._content_bounds = proposed
        return self._content_bounds

    def _run(self) -> None:
        last_preview = 0.0
        frames = 0
        fps_started = time.perf_counter()
        recovery_delay = CAPTURE_RETRY_INITIAL
        recovering = False
        capture_running = False
        last_backend = ""
        grabber = self._grabber_factory()
        try:
            while not self.stop_requested.is_set():
                if not self.active.wait(timeout=0.15):
                    frames = 0
                    fps_started = time.perf_counter()
                    continue
                if self.reset_requested.is_set():
                    self.reset_requested.clear()
                    grabber.reset()
                    recovery_delay = CAPTURE_RETRY_INITIAL
                    recovering = False
                    capture_running = False
                    frames = 0
                    fps_started = time.perf_counter()
                started = time.perf_counter()
                config = self._config_snapshot()
                if config is None:
                    time.sleep(0.1)
                    continue
                try:
                    captured = grabber.grab(config.monitor)
                    if grabber.backend != last_backend:
                        last_backend = grabber.backend
                        self.events.put(("capture_backend", last_backend))
                    if not capture_running:
                        self.events.put(("capture_state", "running", ""))
                        capture_running = True
                        recovering = False
                    recovery_delay = CAPTURE_RETRY_INITIAL
                    sample_width = max(240, min(1280, int(config.capture_width)))
                    sample_height = max(60, round(sample_width * captured.height / captured.width))
                    sample = captured.resize((sample_width, sample_height), Image.Resampling.BOX)
                    content_bounds = self._stable_content_bounds(sample, config)
                    content = sample.crop(content_bounds)
                    zone_pairs, masks = self._sampling_geometry(config, content.width, content.height)
                    raw_colors = sample_polygon_colors(
                        content,
                        masks,
                        mode=config.sample_mode,
                        linear_light=config.linear_light,
                        trim_fraction=config.trim_fraction,
                        edge_weight=config.edge_weight,
                        ignore_black_below=config.ignore_black_below,
                        highlight_boost=config.highlight_boost,
                        shadow_weight=config.shadow_weight,
                    )

                    self.smoothed, smoothed_rgb, _scene_cut = smooth_oklab_colors(
                        self.smoothed,
                        raw_colors,
                        config.smoothing,
                        config.adaptive_smoothing,
                        config.adaptive_strength,
                        config.scene_cut_threshold,
                    )

                    corrected = [
                        correct_color(
                            color,
                            config.saturation,
                            config.output_brightness,
                            config.black_cutoff,
                            1,
                            config.gamma,
                            config.red_gain,
                            config.green_gain,
                            config.blue_gain,
                        )
                        for color in smoothed_rgb
                    ]
                    clustered = cluster_colors(corrected, config.palette_size)
                    calibration = config.zone_calibration or default_zone_calibration()
                    calibrated = [
                        apply_zone_calibration(
                            color,
                            calibration[index] if index < len(calibration) else None,
                            config.quant_step,
                        )
                        for index, color in enumerate(clustered)
                    ]
                    mapped = map_screen_colors(calibrated, config.mapping)
                    if self.output_enabled.is_set():
                        self.bridge.submit_colors(mapped)

                    now = time.perf_counter()
                    if now - last_preview >= max(0.12, float(config.preview_interval)):
                        preview_width = min(960, max(640, sample_width))
                        preview_height = max(120, round(preview_width * sample_height / sample_width))
                        preview = sample.resize((preview_width, preview_height), Image.Resampling.BILINEAR)
                        scale_x = preview.width / sample_width
                        scale_y = preview.height / sample_height
                        offset_x, offset_y = content_bounds[:2]
                        preview_zones = [
                            [
                                (round((x + offset_x) * scale_x), round((y + offset_y) * scale_y))
                                for x, y in polygon
                            ]
                            for polygon, _edge_focus in zone_pairs
                        ]
                        self.events.put(("preview", preview, preview_zones, calibrated, mapped))
                        last_preview = now

                    frames += 1
                    if now - fps_started >= 1.0:
                        self.events.put(("capture_fps", frames / (now - fps_started)))
                        frames = 0
                        fps_started = now
                except Exception as exc:
                    grabber.reset()
                    capture_running = False
                    frames = 0
                    fps_started = time.perf_counter()
                    self.events.put(("capture_fps", 0.0))
                    if not recovering:
                        self.events.put(("capture_state", "recovering", str(exc)))
                        recovering = True
                    self.stop_requested.wait(recovery_delay)
                    recovery_delay = min(CAPTURE_RETRY_MAX, recovery_delay * 2.0)
                    continue

                interval = 1.0 / max(1, config.fps)
                remaining = interval - (time.perf_counter() - started)
                if remaining > 0:
                    self.stop_requested.wait(remaining)
        finally:
            grabber.close()

    def shutdown(self) -> None:
        self.stop_requested.set()
        self.active.set()
        self.thread.join(timeout=3)


def self_test() -> None:
    assert len(KEEPALIVE_PACKET) == 20
    assert KEEPALIVE_PACKET.hex() == "aa010000000000000000000000000000000000ab"
    assert GRADIENT_OFF_PACKET.hex() == "3314000000000000000000000000000000000027"
    assert h6001_brightness_packet(100).hex() == "3304640000000000000000000000000000000053"
    assert h6001_brightness_packet(50)[2] == 50
    assert h6001_color_packet((0, 128, 255))[2:6] == bytes((0x0D, 0, 128, 255))
    assert h6001_color_packet((255, 64, 1)).hex() == "33050dff40010000000000000000000000000085"
    assert h6199_wire_rgb((255, 129, 66)) == (255, 129, 66)
    red_all = segment_color_packet((255, 0, 0), range(SEGMENT_COUNT))
    assert red_all[:7] == bytes((0x33, 0x05, 0x15, 0x01, 0xFF, 0x00, 0x00))
    orange_all = segment_color_packet((255, 129, 66), range(SEGMENT_COUNT))
    assert orange_all[4:7] == bytes((255, 129, 66))
    assert red_all[12:14] == bytes((0xFF, 0x7F))
    assert xor_checksum(red_all) == 0
    red_one = segment_color_packet((255, 0, 0), [0])
    assert red_one[12:14] == bytes((0x01, 0x00))
    red_last = segment_color_packet((255, 0, 0), [14])
    assert red_last[12:14] == bytes((0x00, 0x40))
    normal_colors = [(255, 0, 0)] * SEGMENT_COUNT
    normal_plan = segment_write_plan(normal_colors, [0, 10])
    assert normal_plan == [((255, 0, 0), [0, 10])]
    fallback_colors = [(0, 0, 0)] * SEGMENT_COUNT
    fallback_colors[11:] = [(120, 72, 24)] * len(FALLBACK_SEGMENTS)
    fallback_plan = segment_write_plan(fallback_colors, FALLBACK_SEGMENTS, True)
    fallback_packet = segment_color_packet(*fallback_plan[0])
    assert fallback_plan[0][0] == (120, 72, 24)
    assert fallback_packet[12:14] == bytes((0xFF, 0x7F))
    restore_plan = fallback_plan[1:]
    assert {
        segment for _color, segments in restore_plan for segment in segments
    } == set(DIRECT_SEGMENTS)
    assert all(segment_masks(segments)[0] != 0xFF for _color, segments in restore_plan)
    assert segment_write_plan(fallback_colors, FALLBACK_SEGMENTS, False) == []
    assert should_update_fallback(None, (24, 24, 24), 0.0)
    assert not should_update_fallback((0, 0, 0), (24, 0, 0), 0.99)
    assert should_update_fallback((0, 0, 0), (24, 0, 0), 1.0)
    assert not should_update_fallback((0, 0, 0), (72, 0, 0), 0.24)
    assert should_update_fallback((0, 0, 0), (72, 0, 0), 0.25)
    all_low_plan = segment_write_plan([(12, 34, 56)] * SEGMENT_COUNT, LOW_SEGMENTS)
    assert [segment_masks(segments)[0] for _color, segments in all_low_plan] == [0x7F, 0x80]
    zones = perimeter_zones(320, 134)
    assert len(zones) == SEGMENT_COUNT
    assert all(0 <= x1 < x2 <= 320 and 0 <= y1 < y2 <= 134 for x1, y1, x2, y2 in zones)
    assert zones[0][3] > zones[2][3], "Top-corner zones should sample deeper than center zones"
    polygons = perimeter_zone_polygons(320, 134)
    assert len(polygons) == SEGMENT_COUNT
    assert all(len(polygon) >= 4 for polygon, _edge_focus in polygons)
    assert all(
        0 <= x < 320 and 0 <= y < 134
        for polygon, edge_focus in polygons
        for x, y in polygon + edge_focus
    )
    thin_polygons = perimeter_zone_polygons(320, 134, reach=0.05, corner_reach=0.05, overlap=0.0)
    thin_masks = polygon_masks((320, 134), thin_polygons, 1.0)
    assert len(thin_masks) == SEGMENT_COUNT
    assert all(mask.weight_total > 0 and mask.full.getbbox() for mask in thin_masks)
    assert max(y for x, y in thin_polygons[0][0]) <= 8, "A 5% top wedge must remain a thin edge band"
    calibration = default_zone_calibration()
    calibration[0]["offset"] = 0.25
    shifted = perimeter_zone_polygons(320, 134, zone_calibration=calibration)
    assert shifted[0] != polygons[0]
    assert zone_labels(320, 134, zone_calibration=calibration)[0] != zone_labels(320, 134)[0]
    sample = Image.new("RGB", (2, 1))
    sample.putdata([(0, 0, 0), (255, 255, 255)])
    full = Image.new("L", sample.size, 255)
    mask_pair = [ZoneSampleMask(full, full, full, (0, 0, 2, 1), 510)]
    assert sample_polygon_colors(sample, mask_pair, linear_light=False)[0] == (128, 128, 128)
    linear_mean = sample_polygon_colors(sample, mask_pair, linear_light=True)[0]
    assert all(186 <= channel <= 189 for channel in linear_mean)
    sparse = Image.new("RGB", (100, 1), (0, 0, 0))
    sparse.putdata([(255, 255, 255)] * 6 + [(0, 0, 0)] * 94)
    sparse_mask = Image.new("L", sparse.size, 255)
    sparse_pair = [ZoneSampleMask(sparse_mask, sparse_mask, sparse_mask, (0, 0, 100, 1), 25500)]
    sparse_mean = sample_polygon_colors(sparse, sparse_pair, mode="mean", linear_light=True)[0]
    sparse_ambient = sample_polygon_colors(sparse, sparse_pair, mode="ambient", linear_light=True)[0]
    assert sparse_ambient[0] >= sparse_mean[0] + 30
    assert 95 <= sparse_ambient[0] <= 145
    for primary in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (64, 128, 192)):
        round_trip = oklab_to_srgb(srgb_to_oklab(primary))
        assert max(abs(left - right) for left, right in zip(primary, round_trip)) <= 1
    gaussian = polygon_masks(
        (100, 50),
        [([(0, 0), (99, 0), (99, 25), (0, 25)], [(0, 0), (99, 0), (99, 10), (0, 10)])],
        0.90,
    )[0]
    assert gaussian.weight.getpixel((50, 0)) > gaussian.weight.getpixel((50, 24))
    letterbox = Image.new("RGB", (100, 60), (0, 0, 0))
    ImageDraw.Draw(letterbox).rectangle((0, 10, 99, 49), fill=(90, 100, 110))
    assert detect_content_bounds(letterbox, 12) == (0, 10, 100, 50)
    one_sided = Image.new("RGB", (100, 60), (90, 100, 110))
    ImageDraw.Draw(one_sided).rectangle((0, 0, 99, 9), fill=(0, 0, 0))
    assert detect_content_bounds(one_sided, 12) == (0, 0, 100, 60)
    prior = [srgb_to_oklab((0, 0, 0))] * 4
    _labs, smoothed_colors, cut = smooth_oklab_colors(prior, [(255, 255, 255)] * 4, 0.8, True, 0.8, 0.18)
    assert cut and smoothed_colors == [(255, 255, 255)] * 4
    assert apply_zone_calibration((100, 100, 100), {"level": 1.2, "red": 0.5}, 1) == (60, 120, 120)
    source = [(255, 0, 0), (250, 5, 0), (0, 255, 0), (0, 250, 5), (0, 0, 255)]
    assert len(set(cluster_colors(source, 3))) <= 3
    fallback_map = [0] * SEGMENT_COUNT
    fallback = map_screen_colors([(index * 10, 0, 0) for index in range(SEGMENT_COUNT)], fallback_map)
    assert [color[0] for color in fallback[11:]] == [130, 140, 10, 20]

    class _FakeCapture:
        def __init__(self, fails: bool) -> None:
            self.fails = fails

        def grab(self, _region: Any) -> Any:
            if self.fails:
                raise RuntimeError("simulated MSS loss")
            return type("Shot", (), {"size": (1, 1), "bgra": bytes((3, 2, 1, 255))})()

        def close(self) -> None:
            pass

    capture_attempts = [0]
    capture_clock = [0.0]

    def fake_capture_factory() -> Any:
        capture_attempts[0] += 1
        return _FakeCapture(capture_attempts[0] == 1)

    fallback_calls = [0]

    def fake_image_grab(**_kwargs: Any) -> Any:
        fallback_calls[0] += 1
        return Image.new("RGB", (2, 2), (9, 8, 7))

    grabber = ScreenGrabber(fake_capture_factory, fake_image_grab, lambda: capture_clock[0])
    assert grabber.grab(Monitor("test", 0, 0, 2, 2)).getpixel((0, 0)) == (9, 8, 7)
    assert grabber.backend == "Pillow fallback" and fallback_calls[0] == 1
    capture_clock[0] = MSS_RETRY_INTERVAL + 0.1
    assert grabber.grab(Monitor("test", 0, 0, 1, 1)).getpixel((0, 0)) == (1, 2, 3)
    assert grabber.backend == "MSS" and capture_attempts[0] == 2
    grabber.close()

    class _RecoveringGrabber:
        backend = "MSS"

        def __init__(self) -> None:
            self.calls = 0

        def grab(self, _monitor: Monitor) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise ScreenCaptureError("simulated display transition")
            return Image.new("RGB", (64, 32), (12, 24, 36))

        def reset(self) -> None:
            pass

        def close(self) -> None:
            pass

    class _NoopBridge:
        def submit_colors(self, _colors: Sequence[RGB]) -> None:
            pass

    recovery_events: queue.Queue[tuple[Any, ...]] = queue.Queue()
    recovery_worker = CaptureWorker(
        recovery_events,
        _NoopBridge(),  # type: ignore[arg-type]
        _RecoveringGrabber,  # type: ignore[arg-type]
    )
    recovery_worker.update_config(
        CaptureConfig(Monitor("test", 0, 0, 64, 32), list(range(SEGMENT_COUNT)), fps=5, capture_width=240)
    )
    recovery_worker.start(output=False)
    observed_states: list[str] = []
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and "running" not in observed_states:
        try:
            event = recovery_events.get(timeout=0.1)
        except queue.Empty:
            continue
        if event[0] == "capture_state":
            observed_states.append(str(event[1]))
    recovery_worker.shutdown()
    assert "recovering" in observed_states and "running" in observed_states


if __name__ == "__main__":
    self_test()
    print(f"{APP_NAME} {APP_VERSION}: self-test passed")
