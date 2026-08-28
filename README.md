# H6199 Studio

[![MIT License](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)
[![Windows](https://img.shields.io/badge/platform-Windows-111111.svg)](#requirements)

H6199 Studio is an open-source Windows ambient screen-lighting controller for the Govee DreamView T1 / Envisual H6199. It captures the selected display locally, samples 15 configurable edge zones, and sends the resulting colors directly to the controller over Bluetooth Low Energy. The original camera is not required.

> [!IMPORTANT]
> This project is unofficial and is not affiliated with or endorsed by Govee. Hardware and firmware revisions may behave differently.

## Interface

![H6199 Studio interface showing device controls, the live screen map, color selection, physical segment mapping, and activity history](docs/images/h6199-studio-ui.png)

## Features

- Local-only browser interface served on `127.0.0.1`
- Direct Windows screen capture with MSS and a Pillow fallback
- Fifteen configurable trapezoidal screen zones with guided physical mapping
- Linear-light sampling, adaptive smoothing, black-bar detection, and color calibration
- Solid color, brightness, power, preview, and screen-sync controls
- Bluetooth acknowledgement tracking, keepalives, and reconnect handling
- Dark responsive interface with a collapsible live screen map
- Settings stored locally under `%APPDATA%\H6199ScreenSync`

The tested controller exposes S01-S11 as independently usable BLE outputs. S12-S15 are retained as screen-source zones and combined into a shared fallback color for the remaining illuminated area. See [architecture.md](architecture.md) for the protocol findings and limitations.

## Requirements

- Windows 10 or Windows 11
- Python 3.12 recommended
- A Bluetooth adapter supported by Windows
- Govee H6199 controller powered on and available to pair

Close Govee Home on nearby phones while connecting because the controller may accept only one active BLE connection.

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

The self-tests do not require the H6199 to be connected. Visible BLE behavior must still be verified on physical hardware because a controller acknowledgement does not guarantee that firmware applied a command optically.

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
- The preferred Bluetooth device address is stored only in the local settings file.

## Documentation

- [Architecture and BLE protocol notes](architecture.md)
- [Acknowledgements and third-party notices](THIRD_PARTY_NOTICES.md)
- [Contributing](CONTRIBUTING.md)

## License

H6199 Studio is released under the [MIT License](LICENSE). Dependencies and referenced projects retain their own licenses and copyrights.
