# Better WLED

A Home Assistant app that shows one WLED interface for all your controllers. Pick a controller from
the dropdown; the rest is WLED as you know it.

## Install

This repository is private, so install it as a local app:

1. Install the **Samba share** or **Advanced SSH & Web Terminal** app in Home Assistant.
2. Copy the `better_wled` folder into the `addons` folder.
3. In Settings > Apps, open the app store, choose **Check for updates** from the menu, and install
   **Better WLED** from the local apps.
4. Start it and turn on **Show in sidebar**.

Controllers in Home Assistant's WLED integration appear by themselves. Add others under the app's
Configuration tab. To update the app, copy the folder again and choose **Update** or **Rebuild**.

## How it works

- `better_wled/ui/<version>/` holds WLED's own pages, exactly as that firmware release serves them.
  The app uses the copy that matches a controller's firmware. If there is none, it shows the pages
  stored on the controller.
- Settings, lights and live updates go to the selected controller through its existing API.
- The firmware update page always comes from the controller.
- Only Home Assistant can connect to the app, so it uses Home Assistant's login. Controllers
  themselves can still be reached by anyone on your network, as before.
- Presets and palettes are cached separately for each controller. Interface preferences, such as
  the theme, are shared.

`.github/workflows/update-ui.yml` checks daily for a new WLED release, adds its pages and raises the
app's version.

## Development

```bash
pip install "aiohttp>=3.13,<4"
```

```bash
python tests/test_app.py
```

```bash
python scripts/build_ui.py v16.1.0
```

The last command needs Node.js 20 or later.

The pages in `better_wled/ui` are part of [WLED](https://github.com/wled/WLED), licensed under the
[EUPL 1.2](better_wled/ui/LICENSE).
