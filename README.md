# Better WLED

A Home Assistant app that shows one WLED interface for all your controllers. Pick a controller from
the dropdown; the rest is WLED as you know it.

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

## Licence

Better WLED is licensed under the [EUPL 1.2 or later](LICENSE), the same licence as WLED. The pages in
`better_wled/ui` are part of [WLED](https://github.com/wled/WLED), copyright Christian Schwinne and
WLED contributors ([licence](better_wled/ui/LICENSE)).

This is an independent project, not made or supported by the WLED team.
