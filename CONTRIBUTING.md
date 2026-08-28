# Contributing

Bug reports, hardware observations, documentation improvements, and pull requests are welcome.

When reporting controller behavior, include the H6199 firmware and hardware versions when known, but remove Bluetooth addresses, account information, and unrelated screen captures. Do not upload proprietary firmware, Govee application binaries, Bluetooth logs containing personal device identifiers, or copyrighted video frames.

Before opening a pull request, run:

```powershell
python h6199_service.py --self-test
python test_frontend_contract.py
```

Keep protocol claims scoped to what was physically observed. A BLE acknowledgement proves transport acceptance but does not necessarily prove visible LED output.

By submitting a contribution, you agree that it may be distributed under the repository's MIT License.
