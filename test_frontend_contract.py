from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class IdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.duplicate_ids: set[str] = set()

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name == "id" and value:
                if value in self.ids:
                    self.duplicate_ids.add(value)
                self.ids.add(value)


def main() -> int:
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    javascript = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "app.css").read_text(encoding="utf-8")
    parser = IdCollector()
    parser.feed(html)
    assert not parser.duplicate_ids, f"Duplicate HTML IDs: {sorted(parser.duplicate_ids)}"
    referenced = set(re.findall(r'\$\("#([A-Za-z0-9_-]+)"\)', javascript))
    missing = sorted(referenced - parser.ids)
    assert not missing, f"JavaScript references missing HTML IDs: {missing}"
    required = {
        "advancedSettings",
        "captureWidthSelect",
        "sampleModeSelect",
        "linearLightToggle",
        "autoBlackBarsToggle",
        "blackBarThresholdRange",
        "highlightBoostRange",
        "shadowWeightRange",
        "adaptiveSmoothingToggle",
        "adaptiveStrengthRange",
        "sceneCutRange",
        "quantRange",
        "zoneCalibrationSelect",
        "applyAdvancedButton",
        "screenMapDetails",
        "segmentMapDetails",
        "liveMapBody",
        "bulbDeviceSelect",
        "bulbConnectButton",
        "bulbPowerButton",
        "bulbBrightness",
        "bulbBrightnessHint",
        "bulbColorInput",
        "bulbHexInput",
        "bulbColorWheel",
        "bulbWheelCursor",
        "bulbColorSwatch",
        "bulbColorValue",
        "bulbCustomColorDetails",
        "stripColumnName",
        "stripDisplayName",
        "bulbColumnName",
        "bulbDisplayName",
        "stripRenameButton",
        "bulbRenameButton",
        "deviceNameDialog",
        "deviceNameForm",
        "deviceNameInput",
        "deviceNameSaveButton",
        "bulbApplyButton",
        "bulbMatchButton",
    }
    assert required <= parser.ids, f"Advanced controls missing: {sorted(required - parser.ids)}"
    assert 'data-preset="latency"' in html, "Low Latency profile button is missing"
    assert "latency: {" in javascript, "Low Latency profile values are missing"
    assert re.search(r'id="reachRange"[^>]*min="5"', html), "Zone reach must allow a 5% edge band"
    assert re.search(r'id="cornerReachRange"[^>]*min="5"', html), "Corner reach must allow a 5% edge band"
    for detail_id in ("screenMapDetails", "segmentMapDetails", "bulbCustomColorDetails"):
        detail_tag = re.search(rf'<details\s+id="{detail_id}"[^>]*>', html)
        assert detail_tag, f"{detail_id} disclosure is missing"
        assert not re.search(r"\sopen(?:\s|=|>)", detail_tag.group(0)), f"{detail_id} must be collapsed by default"
    assert "ui.liveMapVisible && state.previewAvailable" in javascript, "Hidden maps must suspend preview refreshes"
    assert 'post("/api/bulb/connect"' in javascript, "H6001 connection control is missing"
    assert 'post("/api/bulb/color"' in javascript, "H6001 color control is missing"
    assert re.search(r'id="bulbMatchButton"[^>]*data-requires-bulb', html), "Bulb match must require a live bulb"
    assert 'await post("/api/bulb/color",{color:targetColor})' in javascript, "Bulb match must apply the strip color immediately"
    assert "Bulb reports ${bulb.brightness}%" in javascript, "H6001 brightness readback is missing"
    assert 'class="device-group-heading strip-group-heading"' in html, "H6199 controls need a group heading"
    assert 'class="device-group-heading bulb-group-heading"' in html, "H6001 controls need a group heading"
    assert 'const STRIP_WHEEL_COLORS = Object.freeze([' in javascript, "Segmented strip palette is missing"
    assert javascript.count("function wheelPointer(") == 1, "Strip wheel must have one pointer handler"
    assert javascript.count("function bulbWheelPointer(") == 1, "Bulb wheel must have one pointer handler"
    assert 'return segmentedWheelColor(hue)' in javascript, "Device wheels must snap to safe colors"
    assert 'return "#FFFFFF"' in javascript, "Device wheels must expose a white center"
    assert 'aria-label="Segmented strip color selector' in html, "Segmented wheel needs an accessible label"
    assert 'aria-label="Segmented bulb color selector' in html, "Bulb wheel needs an accessible label"
    assert '"strip-heading bulb-heading"' in css, "Strip and bulb headings must share the desktop row"
    assert '.lower-grid { display: contents; }' in css, "Advanced strip tools and activity must participate in the device grid"
    assert 'class="card mode-card"' not in html, "Strip mode must not remain a separate card"
    assert re.search(
        r'<section class="card connection-card">.*?<section class="strip-mode-section"',
        html,
        re.DOTALL,
    ), "Strip light mode must be nested inside the H6199 device card"
    assert 'post("/api/device/name",{device,name})' in javascript, "Device rename API binding is missing"
    assert 'maxlength="40"' in html, "Device display names must expose the backend length limit"
    print(f"Frontend contract passed: {len(parser.ids)} IDs, {len(referenced)} static references")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
