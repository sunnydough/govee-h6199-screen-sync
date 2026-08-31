from __future__ import annotations

import argparse
import io
import json
import os
import queue
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


APP_NAME = "H6199 Studio"
APP_VERSION = "1.4.6"
DEFAULT_PORT = 8765
DEVICE_NAME_LIMIT = 40


def add_local_paths() -> None:
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "vendor", here.parent / "h6199_screen_sync"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))


add_local_paths()

from PIL import ImageDraw, ImageFont

from h6199_screen_sync import (
    BleBridge,
    CaptureConfig,
    CaptureWorker,
    DIRECT_SEGMENTS,
    FALLBACK_SEGMENTS,
    SEGMENT_COUNT,
    default_zone_calibration,
    enable_dpi_awareness,
    enumerate_monitors,
    fallback_group_color,
    self_test as protocol_self_test,
    zone_labels,
)


def data_root() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "H6199ScreenSync"


def settings_file() -> Path:
    return data_root() / "web-settings.json"


def static_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "web"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent / "web"


def default_settings() -> dict[str, Any]:
    return {
        "stripName": "H6199 strip",
        "bulbName": "H6001 bulb",
        "qualityPreset": "fidelity",
        "monitor": 0,
        "mapping": list(range(SEGMENT_COUNT)),
        "fps": 10,
        "paletteSize": 15,
        "smoothing": 0.12,
        "edgeDepth": 0.12,
        "cornerDepth": 0.32,
        "zoneReach": 0.48,
        "cornerReach": 0.60,
        "zoneOverlap": 0.04,
        "captureWidth": 640,
        "sampleMode": "ambient",
        "linearLight": True,
        "trimFraction": 0.01,
        "edgeWeight": 0.74,
        "ignoreBlackBelow": 4,
        "highlightBoost": 0.78,
        "shadowWeight": 0.12,
        "autoBlackBars": True,
        "blackBarThreshold": 12,
        "adaptiveSmoothing": True,
        "adaptiveStrength": 0.82,
        "sceneCutThreshold": 0.18,
        "blackCutoff": 3,
        "quantStep": 2,
        "saturation": 1.0,
        "outputBrightness": 0.95,
        "gamma": 0.90,
        "redGain": 1.0,
        "greenGain": 1.0,
        "blueGain": 1.0,
        "zoneCalibration": default_zone_calibration(),
        "deviceBrightness": 65,
        "solidColor": "#FFD400",
        "preferredAddress": "",
        "autoConnect": True,
        "bulbPreferredAddress": "",
        "bulbAutoConnect": True,
        "bulbBrightness": 100,
        "bulbColor": "#FFD400",
    }


class StudioState:
    def __init__(self) -> None:
        enable_dpi_awareness()
        self.lock = threading.RLock()
        self.events: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self.monitors = enumerate_monitors()
        self.settings = self._load_settings()
        self.token = secrets.token_urlsafe(24)
        self.devices: list[tuple[str, str]] = []
        self.bulb_devices: list[tuple[str, str]] = []
        self.connected = False
        self.connecting = False
        self.connected_address = ""
        self.power_on = False
        self.bulb_connected = False
        self.bulb_connecting = False
        self.bulb_connected_address = ""
        self.bulb_power_on = False
        self.bulb_brightness = self.settings["bulbBrightness"]
        self.bulb_brightness_raw = 0
        self.bulb_brightness_known = False
        self.bulb_status = "Ready — scan for the H6001 bulb"
        self.status = "Ready — scan for your Govee lights"
        self.mode = "idle"
        self.delivery_status = "idle"
        self.delivery_message = "Ready to send a color"
        self.delivery_color = self.settings["solidColor"]
        self.capture_fps = 0.0
        self.capture_backend = "Starting"
        self.capture_state = "idle"
        self.capture_error = ""
        self.preview_jpeg: bytes | None = None
        self.live_screen_colors = ["#000000"] * SEGMENT_COUNT
        self.live_physical_requested = ["#000000"] * SEGMENT_COUNT
        self.live_physical_actual = ["#000000"] * SEGMENT_COUNT
        self.live_fallback_color = "#000000"
        self.activity: deque[dict[str, str]] = deque(maxlen=30)
        self.stopping = threading.Event()
        self.bridge = BleBridge(self.events)
        self.capture = CaptureWorker(self.events, self.bridge)
        self._configure_capture()
        self.event_thread = threading.Thread(target=self._event_loop, daemon=True, name="studio-events")
        self.event_thread.start()
        self.log("Local controller service started")
        threading.Timer(0.7, self.scan).start()

    def _load_settings(self) -> dict[str, Any]:
        settings = default_settings()
        path = settings_file()
        if path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    if "qualityPreset" not in saved:
                        saved["qualityPreset"] = "custom"
                    if "highlightBoost" not in saved and str(saved.get("sampleMode", "")).lower() in {"trimmed", "perceptual"}:
                        saved["sampleMode"] = "ambient"
                        saved["trimFraction"] = min(0.01, float(saved.get("trimFraction", 0.01)))
                    settings.update(saved)
            except (OSError, ValueError, TypeError):
                pass
        return self._validated_settings(settings)

    @staticmethod
    def _validated_zone_calibration(raw: Any) -> list[dict[str, float]]:
        defaults = default_zone_calibration()
        if not isinstance(raw, list):
            return defaults
        validated: list[dict[str, float]] = []
        limits = {
            "offset": (-0.5, 0.5),
            "width": (0.5, 1.6),
            "reach": (0.5, 1.6),
            "level": (0.5, 1.5),
            "red": (0.5, 1.5),
            "green": (0.5, 1.5),
            "blue": (0.5, 1.5),
        }
        for index in range(SEGMENT_COUNT):
            source = raw[index] if index < len(raw) and isinstance(raw[index], dict) else {}
            item: dict[str, float] = {}
            for key, (minimum, maximum) in limits.items():
                try:
                    value = float(source.get(key, defaults[index][key]))
                except (TypeError, ValueError):
                    value = defaults[index][key]
                item[key] = max(minimum, min(maximum, value))
            validated.append(item)
        return validated

    @staticmethod
    def _validated_device_name(raw: Any, fallback: str) -> str:
        compact = " ".join(str(raw or "").split())
        return compact[:DEVICE_NAME_LIMIT] or fallback

    def _validated_settings(self, incoming: dict[str, Any]) -> dict[str, Any]:
        base = default_settings()
        base.update(incoming)
        monitor = max(0, min(len(self.monitors) - 1, int(base.get("monitor", 0))))
        mapping_raw = base.get("mapping", list(range(SEGMENT_COUNT)))
        mapping = []
        for segment in range(SEGMENT_COUNT):
            try:
                value = int(mapping_raw[segment])
            except (IndexError, TypeError, ValueError):
                value = segment
            mapping.append(max(0, min(SEGMENT_COUNT - 1, value)))
        fallback_mapping = [mapping[index] for index in FALLBACK_SEGMENTS]
        if len(set(fallback_mapping)) == 1:
            center = fallback_mapping[0]
            for segment, offset in zip(FALLBACK_SEGMENTS, (-2, -1, 1, 2)):
                mapping[segment] = (center + offset) % SEGMENT_COUNT
        color = str(base.get("solidColor", "#FFD400")).upper()
        if len(color) != 7 or not color.startswith("#"):
            color = "#FFD400"
        try:
            int(color[1:], 16)
        except ValueError:
            color = "#FFD400"
        bulb_color = str(base.get("bulbColor", "#FFD400")).upper()
        if len(bulb_color) != 7 or not bulb_color.startswith("#"):
            bulb_color = "#FFD400"
        try:
            int(bulb_color[1:], 16)
        except ValueError:
            bulb_color = "#FFD400"
        sample_mode = str(base.get("sampleMode", "ambient")).lower()
        if sample_mode == "trimmed":
            sample_mode = "perceptual"
        if sample_mode not in {"ambient", "mean", "perceptual", "dominant"}:
            sample_mode = "ambient"
        quality_preset = str(base.get("qualityPreset", "custom")).lower()
        if quality_preset not in {"fidelity", "latency", "balanced", "stable", "custom"}:
            quality_preset = "custom"
        return {
            "stripName": self._validated_device_name(base.get("stripName"), "H6199 strip"),
            "bulbName": self._validated_device_name(base.get("bulbName"), "H6001 bulb"),
            "qualityPreset": quality_preset,
            "monitor": monitor,
            "mapping": mapping,
            "fps": max(2, min(15, int(base.get("fps", 8)))),
            "paletteSize": max(2, min(15, int(base.get("paletteSize", 15)))),
            "smoothing": max(0.0, min(0.92, float(base.get("smoothing", 0.60)))),
            "edgeDepth": max(0.04, min(0.30, float(base.get("edgeDepth", 0.12)))),
            "cornerDepth": max(0.12, min(0.60, float(base.get("cornerDepth", 0.32)))),
            "zoneReach": max(0.05, min(0.85, float(base.get("zoneReach", 0.48)))),
            "cornerReach": max(0.05, min(0.90, float(base.get("cornerReach", 0.58)))),
            "zoneOverlap": max(0.0, min(0.25, float(base.get("zoneOverlap", 0.08)))),
            "captureWidth": max(240, min(1280, int(base.get("captureWidth", 640)))),
            "sampleMode": sample_mode,
            "linearLight": bool(base.get("linearLight", True)),
            "trimFraction": max(0.0, min(0.40, float(base.get("trimFraction", 0.06)))),
            "edgeWeight": max(0.0, min(1.0, float(base.get("edgeWeight", 0.74)))),
            "ignoreBlackBelow": max(0, min(64, int(base.get("ignoreBlackBelow", 4)))),
            "highlightBoost": max(0.0, min(1.0, float(base.get("highlightBoost", 0.78)))),
            "shadowWeight": max(0.04, min(0.80, float(base.get("shadowWeight", 0.12)))),
            "autoBlackBars": bool(base.get("autoBlackBars", True)),
            "blackBarThreshold": max(2, min(40, int(base.get("blackBarThreshold", 12)))),
            "adaptiveSmoothing": bool(base.get("adaptiveSmoothing", True)),
            "adaptiveStrength": max(0.0, min(1.0, float(base.get("adaptiveStrength", 0.82)))),
            "sceneCutThreshold": max(0.04, min(0.45, float(base.get("sceneCutThreshold", 0.18)))),
            "blackCutoff": max(0, min(64, int(base.get("blackCutoff", 3)))),
            "quantStep": max(1, min(32, int(base.get("quantStep", 2)))),
            "saturation": max(0.5, min(1.8, float(base.get("saturation", 1.15)))),
            "outputBrightness": max(0.15, min(1.0, float(base.get("outputBrightness", 0.85)))),
            "gamma": max(0.35, min(2.5, float(base.get("gamma", 1.0)))),
            "redGain": max(0.5, min(1.5, float(base.get("redGain", 1.0)))),
            "greenGain": max(0.5, min(1.5, float(base.get("greenGain", 1.0)))),
            "blueGain": max(0.5, min(1.5, float(base.get("blueGain", 1.0)))),
            "zoneCalibration": self._validated_zone_calibration(base.get("zoneCalibration")),
            "deviceBrightness": max(1, min(100, int(base.get("deviceBrightness", 65)))),
            "solidColor": color,
            "preferredAddress": str(base.get("preferredAddress", "")),
            "autoConnect": bool(base.get("autoConnect", True)),
            "bulbPreferredAddress": str(base.get("bulbPreferredAddress", "")),
            "bulbAutoConnect": bool(base.get("bulbAutoConnect", True)),
            "bulbBrightness": max(1, min(100, int(base.get("bulbBrightness", 100)))),
            "bulbColor": bulb_color,
        }

    def save_settings(self) -> None:
        path = settings_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
        except OSError as exc:
            self.set_status(f"Could not save settings: {exc}")

    def _configure_capture(self) -> None:
        settings = self.settings
        monitor = self.monitors[settings["monitor"]]
        self.capture.update_config(
            CaptureConfig(
                monitor=monitor,
                mapping=list(settings["mapping"]),
                fps=settings["fps"],
                palette_size=settings["paletteSize"],
                smoothing=settings["smoothing"],
                edge_depth=settings["edgeDepth"],
                corner_depth=settings["cornerDepth"],
                zone_reach=settings["zoneReach"],
                corner_reach=settings["cornerReach"],
                zone_overlap=settings["zoneOverlap"],
                saturation=settings["saturation"],
                output_brightness=settings["outputBrightness"],
                black_cutoff=settings["blackCutoff"],
                quant_step=settings["quantStep"],
                capture_width=settings["captureWidth"],
                sample_mode=settings["sampleMode"],
                linear_light=settings["linearLight"],
                trim_fraction=settings["trimFraction"],
                edge_weight=settings["edgeWeight"],
                ignore_black_below=settings["ignoreBlackBelow"],
                highlight_boost=settings["highlightBoost"],
                shadow_weight=settings["shadowWeight"],
                auto_black_bars=settings["autoBlackBars"],
                black_bar_threshold=settings["blackBarThreshold"],
                adaptive_smoothing=settings["adaptiveSmoothing"],
                adaptive_strength=settings["adaptiveStrength"],
                scene_cut_threshold=settings["sceneCutThreshold"],
                gamma=settings["gamma"],
                red_gain=settings["redGain"],
                green_gain=settings["greenGain"],
                blue_gain=settings["blueGain"],
                preview_interval=0.30 if settings["qualityPreset"] == "latency" else 0.18,
                zone_calibration=list(settings["zoneCalibration"]),
            )
        )

    def update_settings(self, patch: dict[str, Any]) -> None:
        with self.lock:
            merged = dict(self.settings)
            merged.update(patch)
            self.settings = self._validated_settings(merged)
            self._configure_capture()
            self.save_settings()
        self.log("Capture settings updated")

    def rename_device(self, device: str, name: str) -> None:
        if device == "strip":
            key, fallback = "stripName", "H6199 strip"
        elif device == "bulb":
            key, fallback = "bulbName", "H6001 bulb"
        else:
            raise ValueError("Unknown device type")
        display_name = self._validated_device_name(name, fallback)
        with self.lock:
            self.settings[key] = display_name
            self.save_settings()
        self.log(f"{fallback} display name set to {display_name}")

    def log(self, message: str) -> None:
        with self.lock:
            self.activity.appendleft({"time": time.strftime("%H:%M:%S"), "message": message})

    def set_status(self, message: str) -> None:
        with self.lock:
            self.status = message
        self.log(message)

    def set_delivery(self, status: str, message: str, color: str | None = None) -> None:
        with self.lock:
            self.delivery_status = status
            self.delivery_message = message
            if color:
                self.delivery_color = color

    def _maybe_auto_connect_bulb(self) -> None:
        """Start the accessory link after any automatic H6199 connection settles."""
        with self.lock:
            if (
                not self.bulb_devices
                or not self.settings["bulbAutoConnect"]
                or self.bulb_connected
                or self.bulb_connecting
                or self.connecting
            ):
                return
            preferred = self.settings["bulbPreferredAddress"]
            available = {address for _name, address in self.bulb_devices}
            address = preferred if preferred in available else self.bulb_devices[0][1]
        self.connect_bulb(address, automatic=True)

    def _event_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                event = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            kind = event[0]
            if kind == "status":
                self.set_status(str(event[1]))
            elif kind == "error":
                with self.lock:
                    self.connecting = False
                self.set_status(str(event[1]))
                self._maybe_auto_connect_bulb()
            elif kind == "bulb_error":
                with self.lock:
                    self.bulb_connecting = False
                    self.bulb_status = str(event[1])
                self.set_status(str(event[1]))
            elif kind == "devices":
                with self.lock:
                    self.devices = list(event[1])
                self.log(f"Found {len(self.devices)} compatible H6199 controller(s)")
                if self.devices and self.settings["autoConnect"] and not self.connected and not self.connecting:
                    preferred = self.settings["preferredAddress"]
                    available = {address for _name, address in self.devices}
                    address = preferred if preferred in available else self.devices[0][1]
                    self.connect(address, automatic=True)
            elif kind == "bulb_devices":
                with self.lock:
                    self.bulb_devices = list(event[1])
                self.log(f"Found {len(self.bulb_devices)} compatible H6001 bulb(s)")
                self._maybe_auto_connect_bulb()
            elif kind == "connected":
                with self.lock:
                    self.connected = bool(event[1])
                    self.connecting = False
                    self.connected_address = str(event[2]) if self.connected else ""
                    if not self.connected:
                        self.power_on = False
                    else:
                        self.settings["preferredAddress"] = self.connected_address
                        self.settings["autoConnect"] = True
                        self.save_settings()
                self.log("Bluetooth connected" if self.connected else "Bluetooth disconnected")
                self._maybe_auto_connect_bulb()
            elif kind == "bulb_connected":
                with self.lock:
                    self.bulb_connected = bool(event[1])
                    self.bulb_connecting = False
                    self.bulb_connected_address = str(event[2]) if self.bulb_connected else ""
                    if not self.bulb_connected:
                        self.bulb_power_on = False
                    else:
                        self.settings["bulbPreferredAddress"] = self.bulb_connected_address
                        self.settings["bulbAutoConnect"] = True
                        self.save_settings()
                self.log("H6001 bulb connected" if self.bulb_connected else "H6001 bulb disconnected")
            elif kind == "bulb_status":
                with self.lock:
                    self.bulb_status = str(event[1])
                self.set_status(str(event[1]))
            elif kind == "bulb_power_state":
                with self.lock:
                    self.bulb_power_on = bool(event[1])
            elif kind == "bulb_brightness_state":
                with self.lock:
                    self.bulb_brightness = int(event[1])
                    self.bulb_brightness_raw = int(event[2])
                    self.bulb_brightness_known = True
            elif kind == "capture_fps":
                with self.lock:
                    self.capture_fps = float(event[1])
            elif kind == "capture_backend":
                with self.lock:
                    self.capture_backend = str(event[1])
            elif kind == "capture_state":
                capture_state = str(event[1])
                error = str(event[2]) if len(event) > 2 else ""
                with self.lock:
                    changed = capture_state != self.capture_state or error != self.capture_error
                    self.capture_state = capture_state
                    self.capture_error = error
                    if capture_state != "running":
                        self.capture_fps = 0.0
                    mode = self.mode
                if changed:
                    if capture_state == "recovering":
                        self.set_status("Screen capture interrupted — retrying automatically")
                    elif capture_state == "running":
                        self.set_status("Screen sync running" if mode == "screen" else "Screen preview running")
                    elif capture_state == "starting":
                        self.set_status("Starting screen capture…")
                    elif capture_state == "idle" and mode == "idle":
                        self.set_status("Screen capture stopped")
            elif kind == "preview":
                self._render_preview(event[1], event[2], event[3], event[4])

    @staticmethod
    def _font(size: int, bold: bool = False) -> Any:
        name = "seguisb.ttf" if bold else "segoeui.ttf"
        try:
            return ImageFont.truetype(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name), size)
        except OSError:
            return ImageFont.load_default()

    @staticmethod
    def _rgb_hex(rgb: Any) -> str:
        return "#" + "".join(f"{max(0, min(255, int(value))):02X}" for value in rgb)

    def _render_preview(self, image: Any, zones: Any, colors: Any, mapped: Any) -> None:
        canvas = image.convert("RGB")
        draw = ImageDraw.Draw(canvas, "RGBA")
        for index, (zone, color) in enumerate(zip(zones, colors)):
            rgb = tuple(int(value) for value in color)
            outline = rgb if max(rgb) >= 24 else (58, 58, 58)
            fill_alpha = 58 if max(rgb) >= 12 else 8
            draw.polygon(zone, fill=(*rgb, fill_alpha), outline=(*outline, 255), width=3)
            label = str(index + 1)
            font = self._font(15, True)
            box = draw.textbbox((0, 0), label, font=font)
            center_x = sum(point[0] for point in zone) / len(zone)
            center_y = sum(point[1] for point in zone) / len(zone)
            tx = center_x - (box[2] - box[0]) / 2
            ty = center_y - (box[3] - box[1]) / 2
            badge = rgb if max(rgb) >= 18 else (8, 8, 8)
            text_color = (18, 18, 18, 255) if sum(badge) >= 430 else (255, 255, 255, 255)
            draw.rounded_rectangle((tx - 5, ty - 3, tx + (box[2] - box[0]) + 5, ty + (box[3] - box[1]) + 4), radius=6, fill=(*badge, 235), outline=(*outline, 255))
            draw.text((tx, ty), label, font=font, fill=text_color)
        stream = io.BytesIO()
        canvas.save(stream, format="JPEG", quality=82, optimize=True)
        fallback = fallback_group_color(mapped)
        actual = list(mapped)
        for segment in FALLBACK_SEGMENTS:
            actual[segment] = fallback
        with self.lock:
            self.preview_jpeg = stream.getvalue()
            self.live_screen_colors = [self._rgb_hex(color) for color in colors]
            self.live_physical_requested = [self._rgb_hex(color) for color in mapped]
            self.live_physical_actual = [self._rgb_hex(color) for color in actual]
            self.live_fallback_color = self._rgb_hex(fallback)

    def scan(self) -> None:
        self.set_status("Scanning for H6199 and H6001 over Bluetooth…")
        self.bridge.scan()

    def connect_bulb(self, address: str, automatic: bool = False) -> None:
        address = address.strip()
        if not address:
            raise ValueError("Scan for the H6001 bulb before connecting")
        with self.lock:
            if self.bulb_connected and self.bulb_connected_address == address:
                return
            self.bulb_connecting = True
            self.settings["bulbPreferredAddress"] = address
            self.settings["bulbAutoConnect"] = True
            self.save_settings()
        message = "Connecting to H6001 automatically..." if automatic else "Connecting to H6001 bulb..."
        with self.lock:
            self.bulb_status = message
        self.set_status(message)
        self.bridge.connect_bulb(address)

    def disconnect_bulb(self) -> None:
        with self.lock:
            self.bulb_connecting = False
            self.bulb_connected = False
            self.bulb_connected_address = ""
            self.bulb_power_on = False
            self.bulb_status = "Disconnecting from H6001 bulb..."
        self.set_status("Disconnecting from H6001 bulb...")
        self.bridge.disconnect_bulb()

    def require_bulb_connection(self) -> None:
        with self.lock:
            if self.bulb_connecting:
                raise RuntimeError("H6001 bulb is still connecting. Try again in a moment.")
            if not self.bulb_connected:
                raise RuntimeError("H6001 bulb is offline. Scan and connect before sending commands.")

    def bulb_power(self, enabled: bool) -> None:
        self.require_bulb_connection()
        self.bridge.bulb_power(enabled).result(timeout=3)
        with self.lock:
            self.bulb_power_on = enabled
            self.bulb_status = "Bulb power on" if enabled else "Bulb power off"
        self.set_status("H6001 bulb powered on" if enabled else "H6001 bulb powered off")

    def set_bulb_brightness(self, value: int) -> None:
        self.require_bulb_connection()
        value = max(1, min(100, int(value)))
        self.bridge.bulb_set_brightness(value).result(timeout=3)
        with self.lock:
            self.settings["bulbBrightness"] = value
            self.bulb_brightness = value
            self.bulb_status = f"Brightness set to {value}%"
            self.save_settings()
        self.set_status(f"H6001 bulb brightness set to {value}%")

    def set_bulb_color(self, color: str) -> None:
        self.require_bulb_connection()
        rgb = self.parse_color(color)
        normalized = "#" + color.lstrip("#").upper()
        self.bridge.bulb_set_color(rgb).result(timeout=3)
        with self.lock:
            self.settings["bulbColor"] = normalized
            self.bulb_power_on = True
            self.bulb_status = f"Holding {normalized}"
            self.save_settings()
        self.set_status(f"H6001 bulb set to {normalized}")

    def connect(self, address: str, automatic: bool = False) -> None:
        address = address.strip()
        if not address:
            raise ValueError("Scan for the H6199 before connecting")
        with self.lock:
            if self.connected and self.connected_address == address:
                return
            self.connecting = True
            self.settings["preferredAddress"] = address
            self.settings["autoConnect"] = True
            self.save_settings()
        self.set_status("Connecting automatically..." if automatic else "Connecting to H6199...")
        self.bridge.connect(address)

    def disconnect(self) -> None:
        self.capture.stop()
        try:
            self.bridge.stop_color_output().result(timeout=2)
        except Exception:
            pass
        with self.lock:
            self.mode = "idle"
            self.connecting = False
            self.connected = False
            self.connected_address = ""
            self.power_on = False
        self.set_status("Disconnecting from H6199...")
        self.bridge.disconnect()

    def require_connection(self) -> None:
        with self.lock:
            if self.connecting:
                raise RuntimeError("H6199 is still connecting. Try again in a moment.")
            if not self.connected:
                raise RuntimeError("H6199 is offline. Scan and connect before sending light commands.")

    def preview(self) -> None:
        self.bridge.stop_color_output().result(timeout=2)
        self._configure_capture()
        with self.lock:
            self.mode = "preview"
        self.capture.start(output=False)
        self.set_delivery("idle", "Preview only — no light output")
        self.set_status("Screen preview running")

    def start_screen_sync(self) -> None:
        self.require_connection()
        self._configure_capture()
        self.bridge.enable_streaming().result(timeout=2)
        self.bridge.power(True).result(timeout=3)
        time.sleep(0.05)
        self.bridge.disable_gradient().result(timeout=3)
        time.sleep(0.05)
        self.bridge.set_brightness(self.settings["deviceBrightness"]).result(timeout=3)
        with self.lock:
            self.mode = "screen"
            self.power_on = True
        self.capture.start(output=True)
        self.set_delivery("idle", "Screen Sync owns the color output")
        self.set_status("Screen sync running")

    def stop_capture(self) -> None:
        self.capture.stop()
        self.bridge.stop_color_output().result(timeout=2)
        with self.lock:
            self.mode = "idle"
            self.capture_fps = 0.0
        self.set_delivery("idle", "Color output is idle")
        self.set_status("Screen capture stopped")

    @staticmethod
    def parse_color(value: str) -> tuple[int, int, int]:
        value = value.lstrip("#")
        if len(value) != 6:
            raise ValueError("Color must be a six-digit hex value")
        return tuple(int(value[index : index + 2], 16) for index in (0, 2, 4))  # type: ignore[return-value]

    def set_solid(self, color: str) -> None:
        self.require_connection()
        rgb = self.parse_color(color)
        self.capture.stop()
        normalized = "#" + color.lstrip("#").upper()
        self.set_delivery("sending", f"Sending {normalized} to all 15 segments", normalized)
        try:
            self.bridge.set_solid_color(rgb, self.settings["deviceBrightness"]).result(timeout=4)
            color_mode = self.bridge.get_color_mode().result(timeout=3)
            if color_mode != 0x15:
                raise RuntimeError(
                    f"controller stayed in color mode 0x{color_mode:02X}; expected static mode 0x15"
                )
        except Exception as exc:
            message = f"Color delivery failed: {exc}"
            self.set_delivery("error", message, normalized)
            self.set_status(message)
            raise RuntimeError(message) from exc
        with self.lock:
            self.settings["solidColor"] = normalized
            self.save_settings()
        with self.lock:
            self.mode = "solid"
            self.capture_fps = 0.0
            self.power_on = True
        self.set_delivery("holding", f"Static mode 0x15 read back · {normalized}", normalized)
        self.set_status(f"Static mode 0x15 active: {normalized}")

    def test_segment(self, segment: int) -> None:
        self.require_connection()
        self.capture.stop()
        self.bridge.test_segment(max(0, min(SEGMENT_COUNT - 1, segment))).result(timeout=4)
        with self.lock:
            self.mode = "calibrate"
            self.power_on = True
        if segment in FALLBACK_SEGMENTS:
            self.set_status("Fallback-only area for S12-S15 is red")
        else:
            self.set_status(f"Segment S{segment + 1:02d} is red")

    def power(self, enabled: bool) -> None:
        self.require_connection()
        if not enabled:
            self.capture.stop()
            self.bridge.stop_color_output().result(timeout=2)
            with self.lock:
                self.mode = "idle"
            self.set_delivery("idle", "Lights are powered off")
        self.bridge.power(enabled).result(timeout=3)
        with self.lock:
            self.power_on = enabled
        self.set_status("Power-on command acknowledged" if enabled else "Power-off command acknowledged")

    def set_brightness(self, value: int) -> None:
        self.require_connection()
        self.update_settings({"deviceBrightness": value})
        self.bridge.set_brightness(self.settings["deviceBrightness"]).result(timeout=3)
        self.set_status(f"Brightness command acknowledged at {self.settings['deviceBrightness']}%")

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            monitor = self.monitors[self.settings["monitor"]]
            return {
                "app": APP_NAME,
                "version": APP_VERSION,
                "token": self.token,
                "connected": self.connected,
                "connecting": self.connecting,
                "connectedAddress": self.connected_address,
                "powerOn": self.power_on,
                "delivery": {
                    "status": self.delivery_status,
                    "message": self.delivery_message,
                    "color": self.delivery_color,
                },
                "solidHoldActive": self.mode == "solid" and self.delivery_status == "holding",
                "transport": self.bridge.transport_snapshot(),
                "status": self.status,
                "mode": self.mode,
                "captureFps": round(self.capture_fps, 1),
                "captureBackend": self.capture_backend,
                "captureState": self.capture_state,
                "captureError": self.capture_error,
                "previewAvailable": self.preview_jpeg is not None,
                "devices": [{"name": name, "address": address} for name, address in self.devices],
                "bulb": {
                    "devices": [
                        {"name": name, "address": address} for name, address in self.bulb_devices
                    ],
                    "connected": self.bulb_connected,
                    "connecting": self.bulb_connecting,
                    "connectedAddress": self.bulb_connected_address,
                    "powerOn": self.bulb_power_on,
                    "brightness": self.bulb_brightness,
                    "brightnessRaw": self.bulb_brightness_raw,
                    "brightnessKnown": self.bulb_brightness_known,
                    "status": self.bulb_status,
                    "transport": self.bridge.bulb_transport_snapshot(),
                },
                "monitors": [
                    {"index": index, "label": item.label, "width": item.width, "height": item.height}
                    for index, item in enumerate(self.monitors)
                ],
                "zoneLabels": zone_labels(
                    monitor.width,
                    monitor.height,
                    zone_calibration=self.settings["zoneCalibration"],
                ),
                "segmentControl": {
                    "direct": list(DIRECT_SEGMENTS),
                    "fallback": list(FALLBACK_SEGMENTS),
                    "fallbackLabel": "S12-S15 share one whole-strip fallback color",
                },
                "liveColors": {
                    "screenZones": list(self.live_screen_colors),
                    "physicalRequested": list(self.live_physical_requested),
                    "physicalActual": list(self.live_physical_actual),
                    "fallbackActual": self.live_fallback_color,
                },
                "settings": dict(self.settings),
                "activity": list(self.activity)[:8],
            }

    def shutdown(self) -> None:
        self.stopping.set()
        self.capture.shutdown()
        self.bridge.shutdown()
        self.event_thread.join(timeout=2)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], state: StudioState) -> None:
        self.state = state
        super().__init__(address, StudioHandler)


class StudioHandler(BaseHTTPRequestHandler):
    server: StudioServer

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(encoded)

    def _static(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        root = static_root()
        if path == "/":
            self._static(root / "index.html", "text/html; charset=utf-8")
        elif path == "/app.css":
            self._static(root / "app.css", "text/css; charset=utf-8")
        elif path == "/app.js":
            self._static(root / "app.js", "application/javascript; charset=utf-8")
        elif path == "/app-icon.png":
            self._static(root / "app-icon.png", "image/png")
        elif path == "/app-icon.svg":
            self._static(root / "app-icon.svg", "image/svg+xml")
        elif path == "/api/health":
            self._json({"app": APP_NAME, "version": APP_VERSION})
        elif path == "/api/state":
            self._json(self.server.state.snapshot())
        elif path == "/api/preview.jpg":
            with self.server.state.lock:
                data = self.server.state.preview_jpeg
            if not data:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > 1_000_000:
            raise ValueError("Request is too large")
        if length == 0:
            return {}
        parsed = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Expected a JSON object")
        return parsed

    def _authorized(self) -> bool:
        return secrets.compare_digest(self.headers.get("X-H6199-Token", ""), self.server.state.token)

    def do_POST(self) -> None:
        if not self._authorized():
            self._json({"ok": False, "error": "Unauthorized local request"}, HTTPStatus.FORBIDDEN)
            return
        try:
            body = self._body()
            state = self.server.state
            if self.path == "/api/scan":
                state.scan()
            elif self.path == "/api/connect":
                state.connect(str(body.get("address", "")))
            elif self.path == "/api/disconnect":
                state.disconnect()
            elif self.path == "/api/bulb/connect":
                state.connect_bulb(str(body.get("address", "")))
            elif self.path == "/api/bulb/disconnect":
                state.disconnect_bulb()
            elif self.path == "/api/bulb/power":
                state.bulb_power(bool(body.get("on", False)))
            elif self.path == "/api/bulb/brightness":
                state.set_bulb_brightness(int(body.get("value", 100)))
            elif self.path == "/api/bulb/color":
                state.set_bulb_color(str(body.get("color", "")))
            elif self.path == "/api/preview/start":
                state.preview()
            elif self.path == "/api/screen/start":
                state.start_screen_sync()
            elif self.path == "/api/capture/stop":
                state.stop_capture()
            elif self.path == "/api/solid":
                state.set_solid(str(body.get("color", "")))
            elif self.path == "/api/settings":
                state.update_settings(body)
            elif self.path == "/api/device/name":
                state.rename_device(str(body.get("device", "")), str(body.get("name", "")))
            elif self.path == "/api/brightness":
                state.set_brightness(int(body.get("value", 65)))
            elif self.path == "/api/test-segment":
                state.test_segment(int(body.get("segment", 0)))
            elif self.path == "/api/power":
                state.power(bool(body.get("on", False)))
            elif self.path == "/api/shutdown":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            else:
                self._json({"ok": False, "error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
                return
            self._json({"ok": True, "state": state.snapshot()})
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)


def existing_service_url() -> str | None:
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 6):
        url = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=0.25) as response:
                payload = json.loads(response.read().decode("utf-8"))
                if payload.get("app") == APP_NAME:
                    return url
        except (OSError, ValueError, urllib.error.URLError):
            continue
    return None


def bind_server(state: StudioState) -> tuple[StudioServer, str]:
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 6):
        try:
            server = StudioServer(("127.0.0.1", port), state)
            return server, f"http://127.0.0.1:{port}"
        except OSError:
            continue
    raise RuntimeError("Could not open a local H6199 Studio port")


def run_self_test() -> None:
    protocol_self_test()
    for filename in ("index.html", "app.css", "app.js", "app-icon.png", "app-icon.svg"):
        path = static_root() / filename
        assert path.is_file() and path.stat().st_size > 500, f"Missing frontend asset: {filename}"
    settings = default_settings()
    assert settings["stripName"] == "H6199 strip"
    assert settings["bulbName"] == "H6001 bulb"
    assert StudioState._validated_device_name("  Living   Room  ", "Fallback") == "Living Room"
    assert StudioState._validated_device_name("", "Fallback") == "Fallback"
    assert settings["mapping"] == list(range(SEGMENT_COUNT))
    assert settings["captureWidth"] == 640
    assert settings["paletteSize"] == SEGMENT_COUNT
    assert settings["linearLight"] is True
    assert settings["sampleMode"] == "ambient"
    assert settings["highlightBoost"] == 0.78
    assert settings["shadowWeight"] == 0.12
    assert settings["gamma"] == 0.90
    assert settings["autoBlackBars"] is True
    assert settings["adaptiveSmoothing"] is True
    assert settings["quantStep"] == 2
    assert settings["bulbBrightness"] == 100
    assert settings["bulbColor"] == "#FFD400"
    assert len(settings["zoneCalibration"]) == SEGMENT_COUNT
    validator = object.__new__(StudioState)
    validator.monitors = [None]
    migrated = validator._validated_settings({"mapping": [14] * SEGMENT_COUNT, "sampleMode": "ambient"})
    assert migrated["mapping"][10:] == [14, 12, 13, 0, 1]
    thin = validator._validated_settings({"zoneReach": 0.01, "cornerReach": 0.01})
    assert thin["zoneReach"] == 0.05 and thin["cornerReach"] == 0.05
    assert validator._validated_settings({"qualityPreset": "latency"})["qualityPreset"] == "latency"
    assert StudioState.parse_color("#FFD400") == (255, 212, 0)
    bulb = validator._validated_settings({"bulbBrightness": 900, "bulbColor": "#0a84ff"})
    assert bulb["bulbBrightness"] == 100 and bulb["bulbColor"] == "#0A84FF"
    print(f"{APP_NAME} {APP_VERSION}: self-test passed")


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args, _unknown = parser.parse_known_args()
    if args.self_test:
        run_self_test()
        return 0

    existing = existing_service_url()
    if existing:
        if not args.no_browser:
            webbrowser.open(existing)
        return 0

    state = StudioState()
    server, url = bind_server(state)
    if not args.no_browser:
        threading.Timer(0.45, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
        state.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
