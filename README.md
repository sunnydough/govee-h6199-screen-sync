# H6199 Studio

[![MIT License](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)
[![Windows](https://img.shields.io/badge/platform-Windows-111111.svg)](#requirements)

H6199 Studio is an open-source Windows ambient screen-lighting controller for the Govee DreamView T1 / Envisual H6199, with independent controls for the Bluetooth-only Govee H6001 bulb. It captures the selected display locally, samples 15 configurable edge zones, and sends the resulting colors directly to the H6199 over Bluetooth Low Energy. The original camera is not required.

> [!IMPORTANT]
> This project is unofficial and is not affiliated with or endorsed by Govee. Hardware and firmware revisions may behave differently.

## Interface

![H6199 Studio two-column interface with H6199 strip controls, H6001 bulb controls, collapsed advanced strip maps, and activity history](docs/images/h6199-studio-ui.png)

## Features

- Local-only browser interface served on `127.0.0.1`
- Direct Windows screen capture with MSS and a Pillow fallback
- Fifteen configurable trapezoidal screen zones with guided physical mapping
- Linear-light sampling, adaptive smoothing, black-bar detection, and color calibration
- A dedicated H6199 strip workspace with connection, power, brightness, and light mode in one device card
- A hardware-safe segmented strip selector with twelve saturated hues and a white center
- A parallel H6001 bulb workspace with power, verified percentage brightness, and segmented RGB controls
- Consistent H6199 strip / H6001 bulb naming with optional local display names for either device
- Bluetooth acknowledgement tracking, keepalives, and reconnect handling
- Dark responsive interface with a collapsible live screen map
- Settings stored locally under `%APPDATA%\H6199ScreenSync`

The tested controller exposes S01-S11 as independently usable BLE outputs. S12-S15 are retained as screen-source zones and combined into a shared fallback color for the remaining illuminated area. See [architecture.md](architecture.md) for the protocol findings and limitations.

The strip's primary color selector intentionally uses discrete, full-saturation sections. Low-saturation mixtures from the center of a continuous HSV wheel were not rendered predictably by the tested H6199, while saturated colors were repeatable. Exact RGB values can still be entered through the hex field for experimentation.

## H6001 Bluetooth bulb

The optional H6001 bulb is controlled through its own Bluetooth connection and does not receive the strip's screen-sync stream. A shared scan discovers both device types, after which the app can remember and automatically reconnect each preferred device independently.

The bulb workspace supports:

- Independent power control
- Brightness from 1–100% with device readback beside the slider
- Segmented RGB color selection with advanced native-picker and exact-hex entry
- One-click matching to the color currently selected for the H6199 strip
- Separate connection and transport-health status

The tested H6001 hardware revision uses a literal `0..100` brightness byte and manual RGB mode `0x0D`. Older H6001 firmware documented by other projects may use a `0..255` scale or mode `0x02`, so other revisions may require a protocol adjustment. Bulb control remains local: it does not require a Govee account, API key, or cloud connection.

## Requirements

- Windows 10 or Windows 11
- Python 3.12 recommended
- A Bluetooth adapter supported by Windows
- Govee H6199 controller powered on and available to pair
- Optional Govee H6001 bulb for the accessory controls

Close Govee Home on nearby phones while connecting because either device may accept only one active BLE connection.

## Run from source

### Automated Windows launcher

Double-click `start-h6199.cmd`. On the first run it creates `.venv`, activates it for the launcher, installs `requirements.txt`, starts the loopback service in the background, waits until it is healthy, and opens the interface. It automatically prefers Firefox and then Chrome.

You can select a browser explicitly from PowerShell or Command Prompt:

```powershell
.\start-h6199.cmd -Browser Firefox
.\start-h6199.cmd -Browser Chrome
```

Use `-ForceInstall` to reinstall dependencies or `-SetupOnly` to prepare the virtual environment without starting the service. Subsequent launches skip `pip install` unless `requirements.txt` changed.

### Manual setup

```powershell
git clone https://github.com/sunnydough/govee-h6199-screen-sync.git
cd govee-h6199-screen-sync
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python h6199_service.py
```

The manual command opens the interface in the default browser. Relaunching it while an instance is already running reopens the existing interface.

## Verify

```powershell
python h6199_service.py --self-test
python test_frontend_contract.py
```

The self-tests do not require either light to be connected. Visible BLE behavior must still be verified on physical hardware because a successful transport write does not guarantee that firmware applied a command optically.

## Build the Windows application

```powershell
python -m pip install -r requirements-dev.txt
.\build.ps1
```

The PyInstaller onedir package is written to `dist\H6199Studio`. Build output and executable binaries are deliberately excluded from Git history; packaged versions belong in [GitHub Releases](https://github.com/sunnydough/govee-h6199-screen-sync/releases).

## Privacy

- The HTTP service binds only to loopback.
- Screen pixels and sampled lighting colors are not sent to a cloud service.
- Preview frames remain in memory and are not saved by the application.
- Preferred Bluetooth addresses for the H6199 and H6001 are stored only in the local settings file.
- Custom device display names are stored in that same local settings file and never change Bluetooth identity.

## Documentation

- [Architecture and BLE protocol notes](architecture.md)
- [Acknowledgements and third-party notices](THIRD_PARTY_NOTICES.md)
- [Contributing](CONTRIBUTING.md)

## License

H6199 Studio is released under the [MIT License](LICENSE). Dependencies and referenced projects retain their own licenses and copyrights.
