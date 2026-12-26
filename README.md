# Better WLED

A Home Assistant app that shows one WLED interface for all your controllers. Pick a controller from
the dropdown; the rest is WLED as you know it.

## Install

You add this repository to the app store once. Home Assistant then installs the app and offers
updates like any other app.

1. Create a [fine-grained token](https://github.com/settings/personal-access-tokens/new) on GitHub:
   - **Expiration:** No expiration
   - **Repository access:** only `Better-WLED-App`
   - **Permissions:** Contents, Read-only
2. In Home Assistant, go to **Settings > Apps**, open the app store, and choose **Repositories** from
   the menu. Add this address with your token in it:

   ```text
   https://x-access-token:YOUR_TOKEN@github.com/georgelev06/Better-WLED-App
   ```

3. Open **Better WLED** in the store, install and start it, and turn on **Show in sidebar**.

Home Assistant builds the app on your device, so the first install can take a few minutes.

**Keep the same token.** Home Assistant recognizes a repository by its full address. With a different
token it counts as a new repository, and the app has to be installed again. Administrators can see
the token in the list of repositories, which is why it should only be able to read this one.

If the repository is ever public, use `https://github.com/georgelev06/Better-WLED-App` with no token.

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
