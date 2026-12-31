# How Better WLED works

[Back to the README](../README.md)

- `better_wled/ui/<version>/` holds WLED's own pages, exactly as that firmware release serves them.
  The app uses the copy that matches a controller's firmware. If there is none, it shows the pages
  stored on the controller.
- Settings, lights and live updates go to the selected controller through its existing API.
- `.github/workflows/firmware.yml` builds the ready-made firmware with the app's own code
  (`scripts/build_firmware.py`) and publishes it as a release. It has an empty block for a device's own values,
  which the app fills in (`better_wled/image.py`, `better_wled/trust/better_settings.h`).
- Over USB, the browser reads the device's configuration from its storage (`better_wled/usb/storage.js`).
- When firmware is built, the code takes WLED's pages out of the source for its own use and puts small
  stand-ins in their place (`better_wled/pages.py`).
- Only Home Assistant can connect to the app, so it uses Home Assistant's login. The exception is port
  8098, which hands out signed configurations to controllers and nothing else (`better_wled/sync.py`,
  `better_wled/trust/better_sync.cpp`). Controllers themselves can still be reached by anyone on your network, as before.
- Controllers with Better WLED get fewer settings (`better_wled/settings.js`). Fields are hidden, never removed,
  because WLED reads a missing field as off.
- Presets and palettes are cached separately for each controller. Interface preferences, such as
  the theme, are shared.

`.github/workflows/update-ui.yml` checks daily for a new WLED release, adds its pages and raises the
app's version.

`BETTER_VERSION` in `better_wled/firmware.py` is the version of the firmware part. When a change affects the
firmware, set it to the app's new version; a test fails if that was forgotten.

## Development

```bash
pip install "aiohttp>=3.13,<4" "cryptography>=46,<51" "bcrypt>=5,<6"
```

```bash
python tests/test_app.py
```

```bash
python tests/test_firmware.py
```

```bash
python tests/test_trust.py
```

```bash
python tests/test_sync.py
```

```bash
python scripts/build_ui.py v16.1.0
```

The last command needs Node.js 20 or later.
