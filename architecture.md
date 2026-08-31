# H6199 Studio 1.4.6 architecture and BLE protocol notes

This document records how H6199 Studio is structured, how screen colors reach the LEDs, and how its H6199 and H6001 Bluetooth paths work. It is intentionally more detailed than the user-facing README so the project can be maintained or rebuilt without repeating the hardware investigation.

## 1. System overview

H6199 Studio is a local Windows application for a Govee Envisual TV LED Backlight with Camera (H6199), with an optional independent control surface for a Govee H6001 Bluetooth bulb. The camera is not required by this application. Windows captures the selected monitor, the service converts screen colors into 15 mapped RGB values, and the service sends those values directly to the H6199 over Bluetooth Low Energy. The H6001 does not receive the high-rate screen stream; it has separate power, brightness, and solid RGB controls so it does not add traffic to the latency-sensitive H6199 path.

```text
Windows display
    │  persistent MSS capture (Pillow fallback)
    ▼
CaptureWorker
    │  active-content wedges → float linear RGB → Oklab sampling + adaptive smoothing
    ▼
StudioState
    │  mapping + direct/fallback write plan
    ▼
BleBridge (Bleak / WinRT)
    │  20-byte H6199 frames + notification acknowledgements
    ▼
Govee H6199 controller ── LED strip wrapped around the monitor

Browser accessory controls
    │  independent power / brightness / RGB commands
    ▼
BleBridge (second Bleak client) ── Govee H6001 bulb
```

The browser is only the control surface. It talks to a loopback HTTP service at `127.0.0.1`; it does not communicate with the controller directly and no screen pixels or lighting data are sent to a cloud service.

## 2. Source layout

- `h6199_service.py` owns the local HTTP server, settings, connection state, capture lifecycle, and browser API.
- `web/index.html` defines the UI structure.
- `web/app.css` contains the dark responsive UI, zone-map visuals, animations, tooltips, and calibration states.
- `web/app.js` owns browser state, polling, controls, preview refresh, mapping, and guided calibration.
- `h6199_screen_sync.py` contains the reusable capture engine, BLE bridge, packet builders, segment planning, and polygon sampler.
- `test_frontend_contract.py` checks that the JavaScript and advanced controls agree with the HTML structure.
- `H6199Studio.spec` and `build.ps1` define the reproducible PyInstaller onedir build.

Hardware diagnostic scripts used during reverse engineering are intentionally not shipped in the public application because they can generate raw experimental BLE traffic. The verified behavior they established is documented below.

At runtime, `StudioState` creates one `CaptureWorker` thread and one `BleBridge` thread. The BLE bridge has its own asyncio event loop so Bluetooth operations do not block the HTTP server or browser polling.

## 3. Service and browser lifecycle

1. `H6199Studio.exe` starts the loopback service and opens the default browser. If a service is already listening, launching the executable simply reopens the existing page.
2. `StudioState` enumerates Windows monitors, loads `%APPDATA%\\H6199ScreenSync\\web-settings.json`, creates the capture worker and BLE bridge, then starts an automatic BLE scan.
3. The browser calls `GET /api/state` with `cache: no-store`. The state response includes separate H6199 and H6001 connection/power state, capture backend/FPS, monitor metadata, settings, delivery status, activity, and transport health.
4. Mutating requests use `POST` and include the per-process `X-H6199-Token` returned in state. Important routes are:
   - `/api/scan`, `/api/connect`, `/api/disconnect`
   - `/api/bulb/connect`, `/api/bulb/disconnect`, `/api/bulb/power`, `/api/bulb/brightness`, `/api/bulb/color`
   - `/api/device/name` for locally persisted H6199 and H6001 display names
   - `/api/power`, `/api/brightness`, `/api/solid`
   - `/api/preview/start`, `/api/screen/start`, `/api/capture/stop`
   - `/api/settings`, `/api/test-segment`, `/api/shutdown`
   - `/api/preview.jpg` serves the most recent annotated preview image.
5. In Preview mode the capture worker samples the screen but does not submit colors to Bluetooth. In Screen mode it submits colors and also refreshes the annotated preview image. The idle zone map remains available even when capture is stopped. The screen-map disclosure starts collapsed and suspends preview-image requests while closed without stopping capture or BLE output; guided calibration temporarily opens it.

## 4. Screen-sync pipeline

### Capture and geometry

The selected monitor is captured through one persistent `ScreenGrabber` MSS session owned by the capture thread. The BGRA frame is converted directly through Pillow's raw `BGRX` decoder, avoiding MSS's slower channel-copy helper. If MSS initialization or acquisition fails, `ScreenGrabber` falls back to Pillow `ImageGrab.grab` and retries MSS after two seconds. If both backends fail during a display sleep, lock, or topology transition, `CaptureWorker` stays active and retries with bounded exponential backoff from 350 ms to five seconds. Starting, Running, Recovering, and Idle are explicit service states; a manual Start also resets the backend. The configurable reduced capture width is 320, 480, 640, or 960 pixels.

The sampler uses 15 perimeter-following trapezoidal wedges rather than unrelated rectangles:

- Each wedge follows a clockwise portion of the display perimeter.
- Neighboring wedges have a small configurable overlap (Fidelity default 4%) to soften seams.
- `Zone reach` controls how far a wedge extends toward the center (default 48%, adjustable down to 5%).
- `Corner reach` gives wedges that touch a physical corner additional diagonal coverage (Fidelity default 60%).
- A cached Gaussian mask weights pixels by distance from the active picture edge. `Edge priority` controls the falloff, so the physical edge can dominate without a hard boundary between inner and outer samples.
- Every zone has persistent arc offset, arc width, reach scale, output level, and RGB gains. Geometry changes rebuild cached masks and are visible in the annotated preview.

For each zone, the weighted RGB is then processed as follows:

1. The capture is reduced with a box filter, and polygon masks are cached until geometry changes.
2. Automatic black-bar detection checks the outer 24% of each side and requires a dark boundary to remain stable across frames. When confirmed, the same wedges are rebuilt around the active content rectangle. Near-black pixel rejection remains a separate safeguard and still lets a truly black zone resolve to black.
3. The sampler keeps sRGB transfer values as floating-point linear light until final conversion. A capped spatial grid keeps the color pass within the frame budget while preserving the selected capture detail.
4. `Ambient hybrid` combines the physical energy mean with a salience-weighted linear mean. Black retains configurable influence, but legitimate bright or saturated pixels receive enough weight to survive dark scenes. Fidelity's measured defaults are 78% highlight response and 12% shadow influence; fully black zones still return black. `Accurate average` remains conservative. `Perceptual robust` and `Vivid dominant` are optional stronger modes; their black rejection now activates at 2% visible coverage and their outlier trim is no longer part of Fidelity.
5. Temporal filtering also runs in Oklab. Small changes retain the configured smoothing, brighter attacks respond faster, increasing perceptual distance reduces smoothing, and a broad scene cut clears smoothing for the whole frame.
6. Saturation, software level, gamma, global RGB gains, and black cutoff correct the sampled color. Fidelity uses gamma 0.90 as a mild dark-tone visibility lift after sampling. Palette clustering is optional; a size of 15 preserves all zone colors.
7. Per-zone level/RGB correction is applied, then the final RGB is quantized. Fidelity uses a two-value step instead of the former 12-value step.
8. The physical-to-screen mapping reorders the 15 colors for the way the strip is wrapped around the monitor.

The preview renderer draws the same polygon geometry used for sampling. Zone badges use their real output colors, `/api/state` exposes screen-zone, requested-physical, and actual fallback colors, and the idle map/mapping rows display those values as live swatches.

### Mapping and guided calibration

The default mapping is one screen zone per segment, but duplicate assignments are valid and expected for a doubled or wrapped strip. The physical mapping grid can test a segment and assign a zone manually.

Guided mapping automates that loop:

1. It lights S01–S11 individually in orange-red.
2. The user clicks the matching marker on the live map.
3. The assignment is saved immediately and the next segment is tested.
4. S12–S15 are tested as one final fallback area because their individual selector bits do not produce light on this unit. Clicking its center assigns a symmetric four-zone arc so the shared fallback color represents an area instead of one pixel location.
5. If Screen Sync was running before calibration, it is restarted after the final assignment.

## 5. BLE connection architecture

### H6199 controller

The application uses `bleak` with the Windows WinRT backend. The actual H6199 GATT identifiers found on the controller are:

```text
Service:   00010203-0405-0607-0809-0a0b0c0d1910
Write:     00010203-0405-0607-0809-0a0b0c0d2b11
Response:  00010203-0405-0607-0809-0a0b0c0d2b10
```

On connect, `BleBridge`:

1. Connects using the discovered device object (or address fallback).
2. Selects the write and response characteristics.
3. Subscribes to notifications on the response characteristic.
4. Sends the keepalive frame as a connection test.
5. Runs a keepalive task approximately every 1.8 seconds while connected.

All writes use `response=True`. Before each write, the bridge drains stale notifications and writes the frame under an asyncio lock. Most commands then wait up to 1.2 seconds for a notification whose first two bytes match the command; matching responses increment the acknowledgement counter and update the UI's BLE ACK health indicator. The verified `33 14 00` gradient command is the exception: it completes successfully at GATT level but emits no application notification, so the bridge does not wait for one. An acknowledgement proves transport acceptance, not necessarily visible LED output; the firmware can acknowledge a command while remaining in a mode that ignores its visual effect.

### H6001 bulb

The H6001 advertises as `Govee_H6001_*` and exposes the same write and notification characteristic UUIDs. `BleBridge` owns a second Bleak client and a separate asyncio write lock, so bulb commands cannot replace or corrupt H6199 connection state. H6001 writes use the standard 20-byte Govee frame with `response=False`:

| Purpose | Payload prefix / fields |
| --- | --- |
| Power | `33 01 01` or `33 01 00` |
| Brightness | `33 04 percent`, using the literal `0..100` percentage |
| Manual RGB | `33 05 0D R G B` |
| State query / keepalive | `AA 01` |

The bulb subscribes to notifications before its initial state queries. An `AA 01` notification updates the UI's power indicator. Each brightness write is followed by an `AA 04` query that reads back the applied percentage and reports it beside the slider. Direct hardware tracing established that this H6001 revision expects a literal `0..100` byte and reports color mode `0x0D`; the older `0..255` brightness scale and `0x02` color mode are acknowledged but ignored once their values fall outside this revision's accepted form. The power query repeats every 3.5 seconds because the tested H6001 otherwise closes an idle connection after roughly eight seconds. The app records successful GATT writes as bulb transport health; unlike the H6199 path, it does not claim an application-level acknowledgement for write-only H6001 commands.

## 6. H6199 frame format

The working frames are exactly 20 bytes long. Up to 19 bytes are data and byte 19 is an XOR checksum over bytes 0–18:

```text
frame[0:19] = payload padded with zeroes
frame[19]   = frame[0] XOR frame[1] XOR ... XOR frame[18]
```

The packet builder verifies the payload limit and calculates the checksum for every command.

### Commands used

| Purpose | Payload prefix / fields | Notes |
| --- | --- | --- |
| Keepalive | `AA 01` | Sent after connect and periodically during a session. |
| Read color mode | `AA 05` | The response's third byte reports the active mode; used to verify static mode. |
| Power | `33 01 01` or `33 01 00` | On/off command. |
| Brightness | `33 04 raw` | `raw = 0` at 0%; otherwise `round(20 + 234 * percent / 100)`. |
| Disable gradient | `33 14 00` | Clears gradient behavior before static output; verified directly on this H6199. |
| Static color | `33 05 15 01 R G B 00 00 00 00 00 FF 7F` | Verified whole-strip static fill in standard RGB order on this hardware. |
| Tested selector color | Same `0x15` prefix with changed final bytes | Live tests found selectors S01-S11 usable after a following commit write; S12-S15 did not illuminate. The final bytes are treated as firmware-specific selectors, not a universally verified 15-bit mask. |
| Documented legacy segments | `33 05 0B R G B LL RR` | Correct layout from the public notes. It is acknowledged but visually ignored by this controller revision; the source page says its packets were tested on H6127. |

H6199 `0x15` color packets use the same standard RGB order as the UI and capture pipeline. Direct isolation testing showed that the previously used `33 A3 00` preamble—not the RGB field order—caused misleading physical colors. The working sequence uses `33 14 00`, sends RGB unchanged, and follows the color frame with `AA 01` so the queued selector is committed immediately.

The segment mask is split into two bytes:

```text
LL bit 0..7  → S01..S08
RR bit 0..6  → S09..S15
```

For example, S01 uses `01 00` and S11 uses `00 04`. On the tested controller, S12 (`00 08`) through S15 (`00 40`) are acknowledged but produce no independent visible output. `FF 7F` remains the verified whole-strip fill form.

## 7. What the hardware experiments established

The investigation was deliberately incremental and used visible, reversible tests rather than assuming every acknowledged packet was correct.

### Discovery and first connection

1. A BLE scan with Bleak found the physical device by its H6199/Govee advertisement name.
2. GATT services and characteristics were enumerated on the device. The custom service, write characteristic, and response characteristic above were verified against the live controller.
3. A direct keepalive write proved that the USB Bluetooth adapter and WinRT BLE path could reach the controller.
4. Notification logging and acknowledged writes showed that the response characteristic returned command-correlated responses. This led to the bridge's queue-drain, prefix-match, and timeout logic.

### Packet construction

The 20-byte framing and XOR checksum were implemented first, then checked with self-tests and known frames. Power, brightness, gradient-off, and all-segment color commands were sent one at a time with pauses so the physical result could be distinguished from a transport acknowledgement.

### Mode behavior

Early segment packets based on the older `0x0B` form were acknowledged but did not reliably change the visible LEDs. The controller was still behaving as if its camera/video mode were active. A/B testing showed that:

- Sending the `0x15` static-mode packet visibly applied color.
- Reading `AA 05` after the static command confirmed the controller's active mode.
- Sending gradient-off and a short power-on/static sequence before color output made the result repeatable.
- Solid color is held with periodic refreshes because the controller can drift back toward its prior mode.

This is why Screen Sync begins by sending an all-black `0x15` static-mode frame before the first per-segment stream update, and why Solid mode reports delivery separately from the BLE ACK.

### Selector behavior, commit writes, and the fallback area

Single-segment and paired-mask experiments isolated the usable address space:

- The corrected documented `0x0B` layout was swept across all 15 bits. Every write was acknowledged, but none changed the visible LEDs on this firmware.
- Experimental `0x15` selectors were then swept with an explicit following write. S01-S11 illuminated independently; repeated color-coded tests confirmed S11 as red at the monitor's top-left.
- S12-S15 remained dark in repeated tests despite acknowledgements. The same physical LED span illuminates under a whole-strip fill, so this is an addressing limitation rather than evidence of failed LEDs.
- A selector may remain visually queued until the next BLE write. A brightness change exposed this behavior first; a harmless `AA 01` keepalive produced the same commit without brightness flicker.

The implementation therefore uses:

- `DIRECT_SEGMENTS = S01..S11` for normal selector updates.
- `FALLBACK_SEGMENTS = S12..S15` as four screen-source zones averaged into one whole-strip fallback color.
- The fallback color is a linear-light average quantized in steps of 24 RGB units. Degenerate mappings are expanded symmetrically around a four-zone arc.
- Small fallback changes refresh at most once per second. A change of at least 72 RGB units may refresh after 250 ms.
- A fallback refresh sends an all-strip fill followed by selector writes restoring S01-S11.
- Every completed streamed color batch ends with `AA 01`, committing the final selector without changing brightness.

The UI labels S12-S15 as fallback source zones rather than pretending that four independent physical outputs exist.

The Solid Color selector deliberately uses twelve full-saturation hue sectors plus a white center. Live use showed that low-saturation mixtures from the interior of a continuous HSV wheel were not rendered predictably by this strip/controller combination, while saturated edge colors were stable. The hex field remains available for deliberate raw RGB testing, but the primary selector only offers the repeatable palette.

### Segment masks versus physical RGBIC pixels

The public notes describe a 15-bit segment mask, not an LED-indexed or IC-indexed color stream. The referenced `H6199.md` page lists "15 segments" and its `0x0B` packet contains one RGB value plus two mask bytes; it does not contain an individual LED number or a sequence of per-LED RGB values. That page also cautions that part of its material was tested on an H6127, so it is useful protocol evidence but not proof of every H6199 firmware behavior.

This does **not** establish that the LEDs are physically incapable of finer RGBIC control. Built-in scenes and the original camera path may use controller-internal effects or an undocumented multipart/video transport. It establishes only the externally verified boundary of this application: the documented BLE command exposes segment masks, and live tests on this controller have not identified a reliable per-LED write command. Claims in the UI and documentation therefore refer to independently controllable BLE outputs, not to the strip's underlying number of LED driver ICs.

## 8. Solid color versus Screen Sync

Solid mode is intentionally conservative:

1. Stop streaming and any previous solid hold.
2. Power on.
3. Disable gradient mode.
4. Apply optional brightness.
5. Send one `0x15` all-segment static frame in standard RGB order.
6. Commit it with `AA 01`, then refresh and commit periodically while solid hold is active.

Screen Sync instead keeps a latest-color frame in the BLE bridge, so slow GATT writes coalesce to the newest screen state rather than creating a stale queue. Direct segments are updated only when their RGB changed. The fallback area uses the adaptive threshold/timer described above, and each completed batch is committed with one keepalive. This limits BLE traffic, removes the brightness-latch flicker, and prevents the final color write from remaining queued.

## 9. Persistence and packaging

The web service stores monitor selection, mapping, quality profile, capture resolution, sampling mode, highlight response, shadow influence, linear-light precision, Gaussian edge weighting, black-bar detection, adaptive smoothing, FPS, palette size, wedge geometry, black handling, quantization, gamma/RGB correction, all 15 zone-calibration records, H6199 brightness/color/address/display name, and H6001 brightness/color/address/display name in:

```text
%APPDATA%\\H6199ScreenSync\\web-settings.json
```

The Windows package is built with PyInstaller using the service as the entry point and the `web` directory as bundled data. The onedir output includes the executable, Python runtime, WinRT/Bleak dependencies, and a copy of the source/web files for reference. The executable listens locally and opens the browser; it does not install a cloud component or require the Govee camera to be connected.

## 10. Verification checklist

The project has been checked at several layers:

- Python tests validate packet lengths, XOR checksums, selector bytes, fallback write planning/timing, calibrated zone geometry, float linear-light averaging, Oklab round trips, Gaussian edge falloff, black-bar detection, scene-cut response, per-zone correction, backend recovery, and the worker's Recovering-to-Running transition.
- JavaScript syntax is checked with the bundled Node runtime.
- On the actual 3440×1440 primary monitor, the complete measured MSS path averaged 76.4 ms at Fidelity's 640-pixel sample and 69.1 ms at Low Latency's 480-pixel sample. The 480-pixel path fits inside the 83.3 ms budget for 12 FPS; Fidelity remains at 10 FPS with more timing headroom.
- A frontend contract test verifies that every statically referenced DOM control exists and that the advanced panel contains its required controls.
- A packaged executable self-test completes successfully.
- The live service has been verified to reconnect to the H6199 and run Screen Sync while reporting capture FPS and the configured wedge parameters.
- The live service has been verified to discover and hold simultaneous connections to the physical H6199 and H6001. The H6001 state-query keepalive remained healthy and a power-on command completed without dropping either link.
- Final visible LED placement still requires physical confirmation because BLE acknowledgements do not prove optical application; the S01-S11 boundary recorded here was established visually.

## 11. External reference and limits

The initial packet shape and H6199 identifiers were cross-checked against [egold555/Govee-Reverse-Engineering `H6199.md`](https://github.com/egold555/Govee-Reverse-Engineering/blob/master/Products/H6199.md) and the H6199-specific notes at [Obi2000/Govee-H6199-Reverse-Engineering](https://github.com/Obi2000/Govee-H6199-Reverse-Engineering). H6001 power, brightness, manual RGB, and characteristic behavior were cross-checked against [egold555's H6001 notes](https://github.com/egold555/Govee-Reverse-Engineering/blob/master/Products/H6001.md) and [chvolkmann/govee_btled](https://github.com/chvolkmann/govee_btled). The final behavior documented here is based on live tests against these specific physical devices, not only on public notes. Other firmware revisions may behave differently.
