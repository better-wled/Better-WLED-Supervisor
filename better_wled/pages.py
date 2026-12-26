"""WLED's web pages: taken out of a WLED checkout for this app, and left out of the firmware.

WLED's build turns its pages into C arrays. Unpacking those gives exactly what the firmware serves.
"""

import gzip
import pathlib
import re

HERE = pathlib.Path(__file__).parent
FILES = {
    "PAGE_index": "index.htm",
    "PAGE_edit": "edit.htm",
    "PAGE_cpal": "cpal.htm",
    "PAGE_pixelforge": "pixelforge.htm",
    "PAGE_liveview": "liveview.htm",
    "PAGE_liveviewws2D": "liveview2D.htm",
    "PAGE_settings": "settings.htm",
    "PAGE_settings_wifi": "settings_wifi.htm",
    "PAGE_settings_leds": "settings_leds.htm",
    "PAGE_settings_2D": "settings_2D.htm",
    "PAGE_settings_ui": "settings_ui.htm",
    "PAGE_settings_dmx": "settings_dmx.htm",
    "PAGE_settings_sync": "settings_sync.htm",
    "PAGE_settings_time": "settings_time.htm",
    "PAGE_settings_um": "settings_um.htm",
    "PAGE_settings_sec": "settings_sec.htm",
    "PAGE_settings_pininfo": "settings_pins.htm",
    "PAGE_settings_pin": "pin.htm",
    "PAGE_settingsCss": "style.css",
    "JS_common": "common.js",
    "JS_iro": "iro.js",
    "JS_omggif": "omggif.js",
}


class Changed(Exception):
    """WLED's page layout is no longer what this app knows."""


def extract(checkout: pathlib.Path, target: pathlib.Path) -> None:
    source = "".join(
        path.read_text()
        for pattern in ("html_*.h", "js_*.h")
        for path in sorted((checkout / "wled00").glob(pattern))
    )
    arrays = dict(re.findall(r"const uint8_t (\w+)\[\] PROGMEM = \{(.*?)\};", source, re.S))
    if missing := FILES.keys() - arrays.keys():
        raise Changed(f"WLED's page layout has changed; not found: {', '.join(sorted(missing))}")
    target.mkdir(parents=True, exist_ok=True)
    for name, file in FILES.items():
        data = bytes(int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]+", arrays[name]))
        (target / file).write_bytes(gzip.decompress(data))


# What the firmware has instead. Its Wi-Fi page, PIN page, messages, style.css and common.js stay, so a
# controller that cannot connect can still be set up. Pages of optional features that this app does not
# have (DMX map, PixArt, PixelMagic) stay too; they are only built in when asked for.
RESCUE = (HERE / "rescue.htm").read_text()


def redirect(to: str) -> str:
    return (
        f'<!DOCTYPE html><html><head><meta http-equiv="refresh" content="0;url={to}"></head>'
        f'<body><a href="{to}">Continue</a></body></html>'
    )


REPLACED = {
    "index.htm": RESCUE,
    "welcome.htm": redirect("/settings/wifi"),
    "404.htm": "<!DOCTYPE html><html><body>Not found</body></html>",
    "iro.js": ";",
    "pixelforge/omggif.js": ";",
    **dict.fromkeys(
        ("settings.htm", "settings_leds.htm", "settings_2D.htm", "settings_ui.htm", "settings_dmx.htm",
         "settings_sync.htm", "settings_time.htm", "settings_um.htm", "settings_sec.htm",
         "settings_pininfo.htm", "edit.htm", "update.htm", "liveview.htm", "liveviewws2D.htm",
         "cpal/cpal.htm", "pixelforge/pixelforge.htm"),
        redirect("/"),
    ),
}


def strip(checkout: pathlib.Path) -> None:
    """Replace the pages before WLED's build packs them."""
    data = checkout / "wled00/data"
    if missing := [name for name in REPLACED if not (data / name).is_file()]:
        raise Changed(f"WLED's page layout has changed; not found: {', '.join(missing)}")
    for name, content in REPLACED.items():
        (data / name).write_text(content)
