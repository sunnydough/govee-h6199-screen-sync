# Acknowledgements and third-party notices

H6199 Studio contains an independent implementation of the H6199 transport and screen-sync pipeline. The initial Bluetooth packet structure and device identifiers were informed by publicly available interoperability research from:

- [egold555/Govee-Reverse-Engineering — H6199](https://github.com/egold555/Govee-Reverse-Engineering/blob/master/Products/H6199.md), including work credited there to Obi2000, BeauJBurroughs, chvolkmann, egold555, and other contributors.
- [Obi2000/Govee-H6199-Reverse-Engineering](https://github.com/Obi2000/Govee-H6199-Reverse-Engineering), which credits BeauJBurroughs, egold555, Freemanium, ddxtanx, and others for the underlying findings.
- [NecroKote/hass-govee-h6199](https://github.com/NecroKote/hass-govee-h6199), used as an additional behavioral reference.
- [NecroKote/pygovee-h6199-ble](https://github.com/NecroKote/pygovee-h6199-ble), used as an additional reference for H6199 BLE communication and licensed under the MIT License by Mikalai Kukhta and contributors.
- [egold555/Govee-Reverse-Engineering — H6001](https://github.com/egold555/Govee-Reverse-Engineering/blob/master/Products/H6001.md), used as an interoperability reference for the bulb's standard Govee command set.
- [chvolkmann/govee_btled](https://github.com/chvolkmann/govee_btled), used as an H6001 reference for the control characteristic and power, brightness, and manual RGB packet fields.

The first two repositories did not display an explicit software license when this notice was prepared. Their factual protocol observations were used as interoperability references; their prose and source code are not redistributed here.

## Runtime dependencies

H6199 Studio depends on third-party packages, including [Bleak](https://github.com/hbldh/bleak), [Pillow](https://github.com/python-pillow/Pillow), and [MSS](https://github.com/BoboTiG/python-mss). Those packages are not relicensed by this project. Source installations obtain them separately through `requirements.txt`; packaged releases must preserve all notices required by the versions they bundle.

## Trademarks

Govee and associated product names are trademarks of their respective owners. Their use identifies compatible hardware and does not imply affiliation, sponsorship, or endorsement.
