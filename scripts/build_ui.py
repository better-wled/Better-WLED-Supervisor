#!/usr/bin/env python3
"""Build WLED's own web pages for a release into better_wled/ui/<version>/.

build_ui.py <tag>              e.g. v16.1.0; needs git, Node.js 20+ and network access
build_ui.py <tag> <checkout>   use an existing WLED checkout of that tag

WLED's build turns its pages into C arrays. Unpacking those gives exactly what the firmware serves.
"""

import gzip
import pathlib
import re
import subprocess
import sys
import tempfile

UI = pathlib.Path(__file__).parent.parent / "better_wled" / "ui"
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


def build(checkout: pathlib.Path) -> None:
    subprocess.run(["npm", "ci"], cwd=checkout, check=True)
    subprocess.run(["npm", "run", "build"], cwd=checkout, check=True)


def extract(checkout: pathlib.Path, target: pathlib.Path) -> None:
    source = "".join(
        path.read_text()
        for pattern in ("html_*.h", "js_*.h")
        for path in sorted((checkout / "wled00").glob(pattern))
    )
    arrays = dict(re.findall(r"const uint8_t (\w+)\[\] PROGMEM = \{(.*?)\};", source, re.S))
    if missing := FILES.keys() - arrays.keys():
        sys.exit(f"WLED's page layout has changed; not found: {', '.join(sorted(missing))}")
    target.mkdir(parents=True, exist_ok=True)
    for name, file in FILES.items():
        data = bytes(int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]+", arrays[name]))
        (target / file).write_bytes(gzip.decompress(data))


def main() -> None:
    if len(sys.argv) not in (2, 3) or not re.fullmatch(r"v\d[\w.-]*", sys.argv[1]):
        sys.exit(__doc__)
    tag = sys.argv[1]
    target = UI / tag[1:]
    if len(sys.argv) == 3:
        extract(pathlib.Path(sys.argv[2]), target)
    else:
        with tempfile.TemporaryDirectory() as directory:
            checkout = pathlib.Path(directory)
            subprocess.run(
                ["git", "clone", "--quiet", "--depth=1", "--branch", tag,
                 "https://github.com/wled/WLED.git", directory],
                check=True,
            )
            build(checkout)
            extract(checkout, target)
    print(f"Wrote {len(FILES)} files to {target}")


if __name__ == "__main__":
    main()
