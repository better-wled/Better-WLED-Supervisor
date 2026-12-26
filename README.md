# Better WLED

A Home Assistant app that shows one WLED interface for all your controllers, and builds and updates
their firmware. Pick a controller from the list in WLED's own toolbar; the rest is WLED as you know it.

## Install

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fbetter-wled%2FBetter-WLED-Supervisor)

Or add it yourself:

1. In Home Assistant, go to **Settings > Apps**, open the app store, and choose **Repositories** from
   the menu. Add this address:

   ```text
   https://github.com/better-wled/Better-WLED-Supervisor
   ```

2. Open **Better WLED** in the store, install and start it, and turn on **Show in sidebar**.

Home Assistant builds the app on your device, so the first install can take a few minutes. It needs a
64-bit system (aarch64 or amd64).

Controllers in Home Assistant's WLED integration appear by themselves. Add others under the app's
Configuration tab.

## Firmware

**+ New Device**, at the end of the list of controllers, builds WLED on your own Home Assistant machine:

- **New device:** enter your Wi-Fi once, add a device, choose its board, and build. Then plug
  it into your computer and choose **Install over USB**. It connects to your Wi-Fi by itself.
- **Updates:** when WLED releases a new version, the app offers it. **Update** builds it with your
  settings and sends it to the controller over the network. Controllers you already have can be added
  too.
- **Two versions:** WLED's own, and Better WLED's for what this app adds to the firmware. Each has its own
  updates, so Better WLED can improve while a controller stays on its WLED version.
- **Signed updates:** like SSH keys. Controllers only accept firmware over the network that is signed by
  a key they trust: this Home Assistant's, and one extra key if you like. Keys can be imported and
  exported.
- **Small firmware:** WLED's web pages are left out, because this app shows them. That saves about 105 KB
  on the controller, which keeps one small page for WiFi setup.
- **Your settings:** name, network address, WiFi, static IP, hotspot password, usermods and any other
  WLED build option. LEDs and pins are not built in; set them in WLED itself.
- **Configuration in Home Assistant:** controllers get their LEDs, presets and other settings from Home
  Assistant when they start, before they use any pin. Without it, they use their own copy after a minute.

What you need:

- A fixed IP address for Home Assistant, and port 8098 on it open to your controllers.
- 500 MB of free memory while building, better more. A build is stopped before Home Assistant runs short.
- About 5 GB of free space. The compilers are downloaded on the first build.
- For USB: Chrome or Edge on a computer, and Home Assistant opened with https. Otherwise, download the
  file from the app and install it with [web.esphome.io](https://web.esphome.io).

Your Wi-Fi details stay on your Home Assistant machine. They are part of the app's backups, and of
the firmware files it builds, so do not share those files.

## How it works

- `better_wled/ui/<version>/` holds WLED's own pages, exactly as that firmware release serves them.
  The app uses the copy that matches a controller's firmware. If there is none, it shows the pages
  stored on the controller.
- Settings, lights and live updates go to the selected controller through its existing API.
- When the app builds firmware, it takes WLED's pages out of the source for its own use and puts small
  stand-ins in their place (`better_wled/pages.py`).
- Only Home Assistant can connect to the app, so it uses Home Assistant's login. The exception is port
  8098, which hands out signed configurations to controllers and nothing else (`better_wled/sync.py`,
  `better_wled/trust/better_sync.cpp`). Controllers themselves can still be reached by anyone on your network, as before.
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

## Licence

Better WLED is licensed under the [EUPL 1.2 or later](LICENSE), the same licence as WLED. The pages in
`better_wled/ui` are part of [WLED](https://github.com/wled/WLED), copyright Christian Schwinne and
WLED contributors ([licence](better_wled/ui/LICENSE)). The chip in `better_wled/icon.png` comes from
WLED's logo; the arms and the banner were added. `better_wled/usb` is
[ESP Web Tools](https://github.com/esphome/esp-web-tools) 10.5.2, under the
[Apache License 2.0](better_wled/usb/LICENSE). `better_wled/trust/micro-ecc` is
[micro-ecc](https://github.com/kmackay/micro-ecc) 1.1, under the
[BSD 2-Clause License](better_wled/trust/micro-ecc/LICENSE.txt).

This is an independent project, not made or supported by the WLED team.
