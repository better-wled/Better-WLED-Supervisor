"""Prepares WLED's firmware for each device and installs it over USB (from the browser) or over the network.

The firmware for a board is the same for everyone. It is downloaded ready-made, or built here when a
device has its own build options; then the device's own values are put into it (image.py).

/data/firmware.json      Wi-Fi details, the private keys and the devices to build for
/data/ui                 WLED's pages, for versions that did not come with the app
/data/backups            saved settings and firmware, one zip file each
/data/cache/source       WLED at the version being built
/data/cache/platformio   compilers
/data/cache/bases/<..>   firmware for a board, without anything private
/data/cache/images/<id>  finished firmware, which contains the Wi-Fi password
"""

import asyncio
import base64
import collections
import configparser
import contextlib
import dataclasses
import datetime
import hashlib
import io
import ipaddress
import itertools
import json
import logging
import os
import pathlib
import re
import secrets
import shutil
import signal
import threading
import time
import zipfile

import aiohttp
from aiohttp import web

import home
import image
import layouts
import pages
import ring
import sync
import trust
import usermods

log = logging.getLogger("better_wled.firmware")

HERE = pathlib.Path(__file__).parent
DATA = pathlib.Path(os.environ.get("DATA_DIR", "/data"))
WLED_REPO = "wled/WLED"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
DOWNLOADS = "https://github.com"
# WLED keeps the address it was built from in the firmware.
ORIGIN = "https://github.com/better-wled/Better-WLED"
# Where .github/workflows/firmware.yml publishes the ready-made firmware.
APP_REPO = "better-wled/Better-WLED-Supervisor"
KEEP_BASES = 12
OWN_BUILD = ORIGIN.removeprefix("https://github.com/").lower()
# The version of what Better WLED adds to WLED's firmware, apart from WLED's own version. Raise it to
# the app's new version when that part changes: controllers are then offered an update. Changes to the
# app alone leave it as it is. tests/test_firmware.py notices when it was forgotten.
BETTER_VERSION = "1.31.0"
KEEP_BACKUPS = 1  # of each controller
CHECK_EVERY = 3600
FREE_SPACE = 5 * 1024**3
# Home Assistant runs on the same machine and always goes first. In bytes:
START_MEMORY = 500 * 2**20    # free memory needed to start building; a build takes up to 390
LOW_MEMORY = 100 * 2**20      # a build is stopped before less than this is left
COMPILER_MEMORY = 300 * 2**20  # what each further compiler may need
# Less memory for compiling and linking, for the same firmware: free memory sooner, and leave out what
# is only for debugging (also see lean.py). Without these, linking alone takes 370 MB.
FRUGAL = ("-g1 --param ggc-min-expand=25 --param ggc-min-heapsize=16384 "
          "-Wl,--no-keep-memory -Wl,--reduce-memory-overheads")
LOW_SPACE = 500 * 2**20
# Each command of a build gives way to everything else, and is the first to go if memory runs out.
# A machine that does not allow one of these still builds.
GIVE_WAY = """exec 3>&2 2>/dev/null
echo 1000 > /proc/self/oom_score_adj
renice -n 19 $$ >/dev/null
ionice -c 3 -p $$
exec "$@" 2>&3 3>&-"""
BUILD_TIMEOUT = 8 * 3600
CHIPS = {0: "ESP32", 2: "ESP32-S2", 5: "ESP32-C3", 9: "ESP32-S3"}
TAG = re.compile(r"v\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?")
NOT_NOW = 24 * 3600  # how long "Not now" lasts
HOST = re.compile(r"[\w.-]+(:\d+)?")
REACH_WAITS = (0, 2, 3, 5, 5)  # seconds; it just connected, and gets its configuration first
ADD_WAITS = (0, 5, 10)  # seconds; Home Assistant asks more of it than this app does
LOCATE_WAITS = (4, 6, 10, 20, 40, 60)  # seconds; a controller asks for its configuration before it can answer itself
CONNECT_WITHIN = 150  # seconds, after a change of the WiFi
NETWORK_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError, KeyError)

POWERS = (78, 76, 74, 68, 60, 52, 44, 34, 28, 20, 8)  # as in WLED's WiFi settings, in quarters of a dBm
# Left out of the firmware: Home Assistant does these jobs. ESP-NOW is a build option of the app.
WITHOUT = ("MQTT", "ALEXA", "HUESYNC")


class Invalid(Exception):
    """Something the user entered cannot be used."""


class Failed(Exception):
    """A build or update did not work; the text is shown to the user."""


class Lost(Failed):
    """A controller did not come back. Others must not get the same treatment."""


class LowMemory(Failed):
    pass


class PinNeeded(Failed, Invalid):
    """The controller's settings are locked, and its PIN is not known here or wrong."""


def text(data: dict, key: str, label: str, low: int, high: int) -> str:
    value = data.get(key) or ""
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise Invalid(f"{label} contains characters that cannot be used.")
    if value and not low <= len(value.encode()) <= high:
        raise Invalid(f"{label} must be {low} to {high} characters long.")
    return value


def clean_network(data: dict) -> dict:
    """A fixed address, or empty values for DHCP. WLED only uses it together with a gateway."""
    found = {}
    for key, label, default in (
        ("ip", "Static IP", "0.0.0.0"), ("gateway", "Static gateway", "0.0.0.0"),
        ("subnet", "Static subnet mask", "255.255.255.0"), ("dns", "DNS server address", "8.8.8.8"),
    ):
        try:
            found[key] = ipaddress.IPv4Address(str(data.get(key) or default).strip())
        except ValueError:
            raise Invalid(f"{label} is not a valid address.") from None
    if not int(found["ip"]):
        return dict.fromkeys(found, "")
    if not int(found["gateway"]):
        raise Invalid("Enter the gateway for the static IP. It is usually your router's address.")
    try:
        network = ipaddress.IPv4Network(f"{found['ip']}/{found['subnet']}", strict=False)
    except ValueError:
        raise Invalid("Static subnet mask is not a valid mask.") from None
    # IPv4Network also reads masks like 0.0.0.255, the other way round.
    if network.netmask != found["subnet"] or not 1 <= network.prefixlen <= 30:
        raise Invalid("Static subnet mask is not a valid mask.")
    if found["ip"] in (network.network_address, network.broadcast_address):
        raise Invalid("Static IP cannot be the first or last address of its network.")
    if found["gateway"] not in network or found["gateway"] == found["ip"]:
        raise Invalid("Static gateway must be another address in the same network as the static IP.")
    return {key: str(value) for key, value in found.items()}


LOOK_FILES = ("skin.css", "holidays.json")


def look_file(name: str) -> pathlib.Path:
    """How WLED's interface looks, for all controllers with Better WLED."""
    return DATA / "look" / name


def clean_time(data: dict) -> dict:
    """As in WLED's settings, under if.ntp."""
    numbers = {}
    for key, low, high in (("tz", 0, 254), ("offset", -65500, 65500), ("lt", -90, 90), ("ln", -180, 180)):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise Invalid("Check the time zone, offset and location.")
        numbers[key] = int(value) if key in ("tz", "offset") else round(value, 2)
    return {"en": data.get("en") is True, "host": text(data, "host", "Time server", 1, 32), "ampm": data.get("ampm") is True, **numbers}


def clean_power(value: object) -> int:
    if str(value or 0) not in map(str, (0, *POWERS)):
        raise Invalid("Choose one of the listed values for the WiFi power.")
    return int(value or 0)


def clean_wifi(data: dict, old: dict) -> dict:
    """An empty password means: keep the one we have, unless the network changed."""
    ssid = text(data, "ssid", "Network name", 1, 32)
    password = text(data, "password", "Wi-Fi password", 8, 64)
    if not password and ssid == old.get("ssid"):
        password = old.get("password", "")
    if password and not ssid:
        raise Invalid("Enter the network name for this Wi-Fi password.")
    return {"ssid": ssid, "password": password}


def clean_device(data: dict, old: dict) -> dict:
    """Check everything that ends up in source code or a build file."""
    name = text(data, "name", "Name", 1, 32).strip()
    if not name:
        raise Invalid("Enter a name.")
    board = data.get("board") or ""
    layout = data.get("layout") or ""
    if layout:
        if layout not in layouts.LAYOUTS:
            raise Invalid("Choose a board.")
        board = layouts.LAYOUTS[layout]["board"]
    if not isinstance(board, str) or not re.fullmatch(r"\w+", board):
        raise Invalid("Choose a board.")
    hostname = text(data, "hostname", "Network address", 1, 32).lower()
    if hostname and not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", hostname):
        raise Invalid("Network address can only have letters, digits and hyphens.")

    chosen = data.get("usermods") or ""
    if not isinstance(chosen, str) or not re.fullmatch(r"[\w\s,+-]*", chosen):
        raise Invalid("Usermods must be names from WLED's usermods folder.")
    defines = []
    for line in str(data.get("defines") or "").splitlines():
        line = re.sub(r"^-D\s*", "", line.strip())
        if not line:
            continue
        if not re.fullmatch(r"[A-Za-z_]\w*(=[\w.,+-]+)?", line):
            raise Invalid(f"“{line}” is not a build option. Use NAME or NAME=VALUE.")
        defines.append(line)
    if any(re.match(r"(CLIENT_|WLED_RELEASE_NAME|WLED_OTA_PASS|WLED_USE_MY_CONFIG)", d) for d in defines):
        raise Invalid("Wi-Fi, release name and update password cannot be set as build options.")

    ap_password = text(data, "ap_password", "Hotspot password", 8, 63)
    if not ap_password and not data.get("clear_ap_password"):
        ap_password = old.get("ap_password", "")
    mac = data.get("mac") or ""
    return {
        "name": name,
        "board": board,
        "layout": layout,
        "hostname": hostname,
        **clean_network(data),
        "ap_password": ap_password,
        "usermods": usermods.clean(chosen),
        "defines": "\n".join(defines),
        "power": clean_power(data.get("power")),
        "espnow": data.get("espnow") is True,
        "keep_gpio": data.get("keep_gpio") is True,
        "ring": old.get("ring", True),
        "wifi": clean_wifi(data.get("wifi") or {}, old.get("wifi", {})),
        "mac": mac if re.fullmatch(r"[0-9a-f]{12}", str(mac)) else "",
    }


# Defaults of WLED that have no build option, and Better WLED's instead: file, pattern, new text.
DEFAULTS = (
    # Report Better WLED's version next to WLED's.
    ("wled00/json.cpp", r'(\n  root\[(?:F\()?"cn"\)?\] = .*WLED_CODENAME.*\n)(?:  root\["better"\].*\n)?',
     rf'\1  root["better"] = "{BETTER_VERSION}";\n'),
    # Home Assistant and the controllers are often on separate networks (VLANs). WLED still refuses
    # updates from public addresses.
    ("wled00/wled.h", r"(bool otaSameSubnet\s+_INIT\()\w+\)", r"\1false)"),
    # WLED forgets an error once it told a page; note it for the console.
    ("wled00/json.cpp", r'#include "wled.h"\n(?:#include "better_settings.h"\n)?', '#include "wled.h"\n#include "better_settings.h"\n'),
    ("wled00/json.cpp", r'if \(errorFlag\) \{(?:betterLogError\(errorFlag\); )?root\["error"\]',
     'if (errorFlag) {betterLogError(errorFlag); root["error"]'),
    # Check the signature of an update before anything else is done with it.
    ("wled00/ota_update.cpp", r'#include "wled.h"\n(?:#include "better_trust.h"\n)?',
     '#include "wled.h"\n#include "better_trust.h"\n'),
    ("wled00/ota_update.cpp",
     r"(if \(context->replySent \|\| \(context->errorMessage.length\(\)\)\) return;\n)(?:.*betterTrustCheck.*\n)?",
     r"\1  if (const char* refusal = betterTrustCheck(request, index, data, len, isFinal)) "
     "{ context->errorMessage = refusal; return; }\n"),
    ("wled00/wled_server.cpp", r'#include "wled.h"\n(?:#include "better_trust.h"\n)?',
     '#include "wled.h"\n#include "better_trust.h"\n'),
    ("wled00/wled_server.cpp", r"(\n  createEditHandler\(\); // initialize)(.*\n)(?:  betterTrustInit.*\n)?",
     r"\1\2  betterTrustInit(server);\n"),
    # Close the other ways to replace the firmware: the bootloader, going back to the previous
    # firmware (which may not check signatures) and Arduino's own update service.
    ("wled00/wled_server.cpp",
     r"#if (?:false && )?defined\(ARDUINO_ARCH_ESP32\) && !defined\(WLED_DISABLE_OTA\)(\n  // ESP32 bootloader)",
     r"#if false && defined(ARDUINO_ARCH_ESP32) && !defined(WLED_DISABLE_OTA)\1"),
    ("wled00/wled_server.cpp", r'if \((?:false && )?request->hasArg\("revert"\)', 'if (false && request->hasArg("revert")'),
    # The device's own values, and the configuration. This runs before WLED reads its saved settings, so those win.
    ("wled00/wled.cpp",
     r"(\n  multiWiFi\.push_back\(WiFiConfig\(CLIENT_SSID, ?CLIENT_PASS\)\);.*\n)(?:#ifdef BETTER_IP\n(?:  .*\n)+#endif\n)?(?:  better\w+\(\);.*\n)*",
     r"\1  betterDefaults();\n"
     "  betterSync();  // the configuration from Home Assistant, before any pin is used\n"),
    ("wled00/wled.cpp", r"(\n    strcpy_P\(apPass, WLED_AP_PASS\);\n)(?:    betterHotspot\(\);\n)?", r"\1    betterHotspot();\n"),
    ("wled00/wled.cpp", r'#include "wled.h"\n(?:#include "better_\w+.h"\n)*',
     '#include "wled.h"\n#include "better_trust.h"\n#include "better_settings.h"\n'),
    # Laptop mode: decided before WLED does anything, then no pin can be claimed and nothing is saved, or
    # the settings would lose those pins.
    ("wled00/wled.cpp", r"(\n  Serial\.begin\(115200\);\n)(?:  betterLaptopStart\(\);\n)?", r"\1  betterLaptopStart();\n"),
    # One that keeps restarting starts without its pins; this notes that it has been running well.
    ("wled00/wled.cpp", r"(\nvoid WLED::loop\(\)\s*\{\n)(?:  betterSafeLoop\(\);\n)?", r"\1  betterSafeLoop();\n"),
    # ESP-NOW Ring follows the WiFi. On an ESP32, setting that up anew takes ESP-NOW down.
    ("wled00/wled.cpp", r"(\nvoid WLED::initConnection\(\)\s*\{\n)(?:  betterRingStop\(\);\n)?", r"\1  betterRingStop();\n"),
    ("wled00/wled.cpp", r"(?:  betterRingStart\(\);\n)?(?:  betterWifiStarted\(\);\n)?(\}\n\nvoid WLED::initInterfaces\(\))",
     r"  betterRingStart();\n  betterWifiStarted();\n\1"),
    # After a crash the radio stays on, because starting it takes the most power.
    ("wled00/wled.cpp", r"\n(?:  const bool keepRadio = betterKeepRadio\(\);\n  if \(!keepRadio\))?  WiFi\.disconnect\(true\); // close old connections",
     r"\n  const bool keepRadio = betterKeepRadio();\n  if (!keepRadio)  WiFi.disconnect(true); // close old connections"),
    ("wled00/wled.cpp", r"\n(?:  if \(!keepRadio\) \{\n)?  WiFi\.mode\(WIFI_MODE_NULL\);\n(  apActive = false;.*\n)(?:  \}\n)?",
     r"\n  if (!keepRadio) {\n  WiFi.mode(WIFI_MODE_NULL);\n\1  }\n"),
    ("wled00/pin_manager.cpp", r'#include "pin_manager.h"\n(?:#include "better_settings.h"\n)?',
     '#include "pin_manager.h"\n#include "better_settings.h"\n'),
    ("wled00/pin_manager.cpp",
     r"(\nbool PinManager::allocateMultiplePins\(const managed_pin_type ?\* ?mptArray, byte arrayElementCount, PinOwner tag\)\s*\{\n)(?:  if \(betterLaptop\).*\n)?",
     r"\1  if (betterLaptop) return false;\n"),
    ("wled00/pin_manager.cpp",
     r"(\nbool PinManager::allocatePin\(byte gpio, bool output, PinOwner tag\)\s*\{\n)(?:  if \(betterLaptop\).*\n)?",
     r"\1  if (betterLaptop) return false;\n"),
    ("wled00/cfg.cpp", r"(\nvoid serializeConfigToFS\(\)\s*\{\n)(?:  extern bool betterLaptop;.*\n)?",
     r"\1  extern bool betterLaptop; if (betterLaptop) { configNeedsWrite = false; return; }\n"),
    # Without a configuration, WLED would start with an LED output on the board's default pin.
    ("wled00/cfg.cpp", r"\} else if \((?:false && )?fromFS\) \{(\n    //if busses failed to load)",
     r"} else if (false && fromFS) {\1"),
    ("wled00/wled.cpp", r"if \((?:false && )?aOtaEnabled\) ArduinoOTA.begin", "if (false && aOtaEnabled) ArduinoOTA.begin"),
)
TRUST_CODE = {
    f"src/dependencies/micro-ecc/{path.name}" if path.parent.name == "micro-ecc" else path.name:
        path.read_text()
    for path in sorted((HERE / "trust").rglob("*.*"))
}


PAGES_VERSION = hashlib.sha256(json.dumps(pages.REPLACED).encode()).hexdigest()


def ui_folder(version: str) -> pathlib.Path | None:
    """WLED's pages for a version: those that came with the app, or taken from a build here."""
    if re.fullmatch(r"\d[\w.-]*", version):
        for folder in (HERE / "ui", DATA / "ui"):
            if (folder / version / "index.htm").is_file():
                return folder / version
    return None


def write_changed(path: pathlib.Path, text: str) -> None:
    """An untouched file is not compiled again."""
    if not path.exists() or path.read_text() != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def change_defaults(source: pathlib.Path) -> None:
    for name, pattern, new in DEFAULTS:
        path = source / name
        old = path.read_text()
        text, count = re.subn(pattern, new, old)
        if count != 1:
            raise Failed(f"This WLED version has changed {name}. Better WLED needs an update.")
        write_changed(path, text)
    for name, code in TRUST_CODE.items():
        write_changed(source / "wled00" / name, code)


def my_config() -> str:
    """WLED's own file for personal defaults, wled00/my_config.h. The same for every device."""
    defines = {
        # No pin is used until there is a configuration, whatever the board's defaults are.
        "BTNPIN": "-1",
        "BTNTYPE": "BTN_TYPE_NONE",
        "RLYPIN": "-1",
        "IRPIN": "-1",
    }
    # Some boards set these too; the values here win.
    return "#pragma once\n" + "".join(
        f"#undef {name}\n#define {name} {value}\n" for name, value in defines.items()
    )


def customized(device: dict) -> bool:
    """Whether a device needs firmware of its own, which has to be built here."""
    return bool(device["defines"] or device["usermods"] not in ("", usermods.READY) or device.get("espnow"))


def ready_name(device: dict) -> str:
    """The ready-made firmware for a device that is not customized."""
    return ".".join(filter(None, (device["board"], device["usermods"])))


def override_ini(device: dict) -> str:
    """WLED's own file for personal boards, platformio_override.ini."""
    board = device["board"]
    without = [*WITHOUT, *([] if device.get("espnow") else ["ESPNOW"])]
    lines = [f"[env:better_{board}]", f"extends = env:{board}", f"build_flags = ${{env:{board}.build_flags}}",
             *(f"  -D WLED_DISABLE_{feature}" for feature in without),
             # So that better_log.cpp sees what is printed. Each chip has its own names; the others do nothing.
             *(f"  -Wl,--wrap={name}" for name in ("uartWrite", "uartWriteBuf", "uart_write", "uart_write_char")),
             # And better_crash.cpp what happened when it crashed.
             *(f"  -Wl,--wrap={name}" for name in ("esp_panic_handler", "panic_abort"))]
    if device["defines"]:
        lines += [f"  -D {define}" for define in device["defines"].split("\n")]
    lines.append(f"custom_usermods = {device['usermods']}".rstrip())  # only those that were chosen, not the board's own
    return "\n".join(lines) + "\n"


def parse_boards(ini: str) -> list[dict]:
    """The boards of a WLED version, with the release name each one reports."""
    parser = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";",))
    parser.read_string(ini)

    def option(section: str, key: str, depth: int = 0) -> str:
        if depth > 5 or not parser.has_section(section):
            return ""
        if parser.has_option(section, key):
            return parser.get(section, key)
        return option(parser.get(section, "extends", fallback="").strip(), key, depth + 1)

    boards = []
    for section in parser.sections():
        if not section.startswith("env:"):
            continue
        names = re.findall(r'-D\s*WLED_RELEASE_NAME=\\"([^"\\]+)\\"', option(section, "build_flags"))
        board = section.removeprefix("env:")
        if names and board != "usermods" and "debug" not in board:
            chip = re.match(r"ESP32-[SC]\d|ESP32|ESP", names[-1])[0] if names[-1].startswith("ESP") else ""
            boards.append(
                {"id": board, "release": names[-1], "chip": "ESP8266" if chip == "ESP" else chip,
                 "audio": usermods.READY in option(section, "custom_usermods").split()}  # it fits
            )
    return boards


def version_key(version: str) -> tuple:
    """16.1.0-rc1 comes before 16.1.0."""
    numbers, _, suffix = version.removeprefix("v").partition("-")
    return [int(part) for part in re.findall(r"\d+", numbers)], not suffix, suffix


@dataclasses.dataclass
class Job:
    device: str  # what it is about: a device's id, or a controller's MAC address
    name: str
    action: str  # build, update, backup, restore
    backup: str = ""  # the one to restore
    keep: bool = False  # update only Better WLED, and stay on the controller's WLED version
    batch: bool = False  # one of several that stop when a controller does not come back
    auto: bool = False  # firmware made ready before someone asks for it
    state: str = "waiting"  # waiting, running, done, failed, cancelled
    step: str = "Waiting for the job before it"
    log: collections.deque = dataclasses.field(default_factory=lambda: collections.deque(maxlen=400))
    started: float = 0.0
    seconds: int = 0
    files: int = 0  # compiled so far
    lowest: int = 0  # least free memory seen while building, in MB
    id: str = dataclasses.field(default_factory=lambda: secrets.token_hex(4))
    said: int = 0  # lines so far, also those that the log no longer has

    def __setattr__(self, name: str, value) -> None:
        if name == "step" and "said" in self.__dict__ and self.state == "running" and value != self.step:
            self.say(value)
        super().__setattr__(name, value)

    def say(self, text: str, timed: bool = True) -> None:
        """Add a line to the console."""
        seconds = int(time.monotonic() - self.started) if self.started else self.seconds
        self.log.append(f"{seconds // 60}:{seconds % 60:02} {text}" if timed else text)
        self.said += 1

    def news(self, job: str, after: int) -> dict:
        """What the console of a browser does not have yet."""
        missing = self.said - after if job == self.id else self.said
        lines = list(self.log)
        return {"job": self.id, "count": self.said, "lines": lines[max(0, len(lines) - missing):] if missing > 0 else []}

    def public(self) -> dict:
        seconds = int(time.monotonic() - self.started) if self.state == "running" else self.seconds
        return {
            "device": self.device, "name": self.name, "action": self.action,
            "state": self.state, "step": self.step, "seconds": seconds, "files": self.files,
        }


class Upload(io.BytesIO):
    """A file that tells how much of it was read."""

    def __init__(self, data: bytes, tell) -> None:
        super().__init__(data)
        self.size, self.told, self.on_part = len(data), 0, tell

    def read(self, size=-1) -> bytes:
        chunk = super().read(size)
        if (part := self.tell() * 10 // self.size) > self.told:
            self.told = part
            self.on_part(part * 10)
        return chunk


class Firmware:
    def __init__(self, app: web.Application, refresh_devices) -> None:
        self.app = app
        self.refresh_devices = refresh_devices
        self.file = DATA / "firmware.json"
        self.cache = DATA / "cache"
        self.data = {"wifi": {"ssid": "", "password": ""}, "devices": {}, "release": {}, "dismissed": {},
                     "keys": [], "extra_key": "", "pins": {}, "defaults": {"power": 0, "dns": ""}, "common": {},
                     "welcomed": False, "usermods_chosen": False, "wanted": {}, "greeted": [], "labels": [], "advanced": False, "ring": {"on": False, "key": secrets.token_hex(32)},
                     "added": [], "hidden": [], "cleared": [], "unsent": {}, "address": "", "detected": ""}
        if self.file.exists():
            self.data["welcomed"] = True  # from before there was a welcome
            self.data.update(saved := json.loads(self.file.read_text()))
            if "greeted" not in saved:  # the same for controllers
                self.data["greeted"] = list(self.data["devices"])
        # The first key is in use. Earlier ones still work for controllers that do not know it yet.
        if not self.data["keys"]:
            self.data["keys"] = [trust.create()]
            self.save()
        self.sync = sync.Sync(app, self, DATA)
        self.note_lock = threading.Lock()
        self.jobs: list[Job] = self.interrupted()
        self.wake = asyncio.Event()
        self.running: asyncio.Task | None = None
        self.check_error = ""
        self.checked = float("-inf")
        self.ring = ring.Ring(app, self, DATA / "cache/ring")
        self.taken: dict[str, dict] = {}  # configurations read for the new device form, by a random name
        self.integrating = asyncio.Lock()
        self.locating: dict[str, asyncio.Task] = {}  # by device
        self.preparing = ""  # a WLED release whose ready-made firmware is not there yet
        self.check_lock = asyncio.Lock()
        self.tried: dict[str, str] = {}  # by device: the firmware that was made ready by itself

    def save(self) -> None:
        temporary = self.file.with_suffix(".tmp")
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            json.dump(self.data, file, indent=1)
        temporary.replace(self.file)

    # --- WLED releases -------------------------------------------------------------------------

    async def check_release(self, force: bool = False) -> None:
        async with self.check_lock:
            if not force and time.monotonic() - self.checked < CHECK_EVERY:
                return
            self.checked = time.monotonic()
            try:
                timeout = aiohttp.ClientTimeout(total=20)
                async with self.app["ws"].get(
                    f"{API}/repos/{WLED_REPO}/releases/latest", timeout=timeout
                ) as response:
                    response.raise_for_status()
                    tag = (await response.json())["tag_name"]
                if not TAG.fullmatch(tag):
                    raise ValueError(f"unexpected version {tag!r}")
                known = self.data["release"].get("tag")
                self.preparing = tag if known and tag != known and not await self.is_ready(tag) else ""
                outdated = any("audio" not in board for board in self.data["release"].get("boards", []))
                if (tag != known or outdated) and not self.preparing:
                    async with self.app["ws"].get(
                        f"{RAW}/{WLED_REPO}/{tag}/platformio.ini",
                        timeout=timeout,
                    ) as response:
                        response.raise_for_status()
                        boards = parse_boards(await response.text())
                    if not boards:
                        raise ValueError(f"no boards found in WLED {tag}")
                    self.data["release"] = {"tag": tag, "boards": boards}
                    self.save()
                    log.info("Latest WLED release: %s", tag)
                self.keep_audio()
                self.check_error = ""
                if self.preparing:
                    self.checked += 600 - CHECK_EVERY
            except (*NETWORK_ERRORS, configparser.Error) as err:
                log.warning("Could not check for WLED releases: %r", err)
                self.check_error = "Could not check GitHub for new WLED versions."
                self.checked += 300 - CHECK_EVERY  # try again in five minutes

    def keep_audio(self) -> None:
        """Until 1.23.0, all firmware had the board's own usermods. Devices from then keep AudioReactive."""
        if self.data["usermods_chosen"]:
            return
        with_audio = {board["id"] for board in self.data["release"].get("boards", []) if board.get("audio")}
        for device in self.data["devices"].values():
            if device["board"] in with_audio:
                device["usermods"] = usermods.clean(f"{device['usermods']} {usermods.READY}")
        self.data["usermods_chosen"] = True
        self.save()

    async def check_regularly(self) -> None:
        while True:
            await self.check_release()
            try:
                await self.make_ready()
            except Exception as err:  # noqa: BLE001 - it is also made when someone updates
                log.warning("Could not prepare new firmware: %s", sync.brief(err))
            await asyncio.sleep(300)

    async def make_ready(self) -> None:
        """As soon as there is a new version, get the firmware of all installed devices, so that updating is quick."""
        tag, behind = self.data["release"].get("tag", ""), []
        for device_id, device in self.data["devices"].items():
            image = self.image(device_id)
            if tag and image and (image["version"], image.get("better")) != (tag.removeprefix("v"), BETTER_VERSION):
                if self.tried.get(device_id) != (wanted := self.fingerprint(device_id, device, tag)):
                    behind.append((device_id, wanted))
        if not behind or not await self.is_ready(tag):
            return
        for device_id, wanted in behind:
            self.tried[device_id] = wanted
            with contextlib.suppress(Invalid):
                self.queue(device_id, "build", auto=True)

    # --- Devices -------------------------------------------------------------------------------

    async def controllers(self) -> list[dict]:
        """What the controllers in the dropdown say about themselves."""
        async def ask(device) -> dict | None:
            try:
                info = await self.info(device.host)
                device.mac = home.clean_mac(info["mac"])
                return {
                    "id": device.id, "name": device.name, "host": device.host,
                    "mac": str(info["mac"]).lower(), "version": str(info["ver"]),
                    "release": str(info.get("release", "")), "own_name": str(info.get("name", "")),
                    "ours": str(info.get("repo", "")).lower() == OWN_BUILD,
                    "better": str(info.get("better", "")),  # empty before 1.7.0
                }
            except NETWORK_ERRORS:
                return None

        await self.refresh_devices(self.app)
        found = await asyncio.gather(*(ask(d) for d in list(self.app["devices"].values())))
        return [controller for controller in found if controller]

    async def info(self, host: str) -> dict:
        async with self.app["http"].get(
            f"http://{host}/json/info", timeout=aiohttp.ClientTimeout(total=5)
        ) as response:
            response.raise_for_status()
            return sync.loads(await response.read())

    async def pin_state(self, host: str) -> str:
        """Whether a controller has a settings PIN: "none", "locked" or "open"."""
        async with self.app["http"].get(f"http://{host}/settings/s.js?p=6") as response:
            if response.status == 401:
                return "locked"
            return "open" if re.search(r"\.PIN\.value=[\"']0", await response.text(errors="replace")) else "none"

    async def unlock(self, host: str, mac: str, pin: str = "") -> bool:
        """Make sure that a controller's settings are open. WLED locks them again after 15 minutes.

        True if they were locked before.
        """
        if pin and not re.fullmatch(r"\d{4}", pin):
            raise PinNeeded("The PIN has four digits.")
        saved = self.data["pins"].get(mac, "")
        state = await self.pin_state(host)
        if state == "none" or state == "open" and saved and not pin:
            return False
        for attempt in range(2):
            if not (pin or saved):
                break
            async with self.app["http"].post(f"http://{host}/json/state", json={"pin": pin or saved}) as response:
                await response.read()
            if await self.pin_state(host) != "locked":
                if pin and pin != saved:
                    self.data["pins"][mac] = pin
                    self.save()
                return state == "locked"
            if not attempt:
                await asyncio.sleep(3.5)  # after a wrong PIN, WLED refuses even the right one for 3 seconds
        raise PinNeeded("The controller did not accept this PIN." if pin else
                        "The controller's saved PIN is no longer right. Enter the new one." if saved else
                        "This controller is protected with a PIN.")

    async def remember_pin(self, host: str, pin: str) -> None:
        """Someone entered the PIN in WLED's own page."""
        if re.fullmatch(r"\d{4}", pin) and await self.pin_state(host) == "open":
            self.data["pins"][str((await self.info(host))["mac"]).lower()] = pin
            self.save()

    async def unlock_for(self, mac: str, pin: object) -> None:
        """Before a job starts, while someone is there to enter the PIN."""
        controller = next((c for c in await self.controllers() if mac and c["mac"] == mac), None)
        if controller:  # otherwise the job says that it is not responding
            try:
                await self.unlock(controller["host"], mac, str(pin or ""))
            except NETWORK_ERRORS as err:
                raise Invalid("The controller is not responding. Try again.") from err

    def link(self, controllers: list[dict]) -> None:
        """Recognize a device installed over USB by its name once it is on the network."""
        taken = {device["mac"] for device in self.data["devices"].values()}
        changed = False
        for device_id, device in self.data["devices"].items():
            if device["mac"] or not self.image(device_id):
                continue
            matches = [
                c for c in controllers if c["own_name"] == device["name"] and c["mac"] not in taken
            ]
            if len(matches) == 1:
                device["mac"] = matches[0]["mac"]
                taken.add(device["mac"])
                changed = True
        if changed:
            self.save()

    # --- The dropdown --------------------------------------------------------------------------

    def came(self, device_id: str, mac: str, address: str) -> None:
        """A controller asked for its configuration, which tells where it is on the network."""
        task = self.locating.get(device_id)
        if address and (not task or task.done()):
            self.locating[device_id] = asyncio.create_task(self.locate(device_id, mac, address))

    async def locate(self, device_id: str, mac: str, address: str) -> None:
        try:
            for wait in LOCATE_WAITS:
                await asyncio.sleep(wait)
                if await self.is_known(mac):
                    return
                if (device := self.data["devices"].get(device_id)) is None:
                    return
                near = [entry["host"] for entry in self.app["nearby"] if entry["mac"] == mac]
                name = [f"{device['hostname']}.local"] if device.get("hostname") else []
                for host in dict.fromkeys(filter(None, [address, device.get("ip"), *near, *name])):
                    if await self.is_device(host, device_id, mac):
                        if not device["mac"] and self.key(mac) == mac:
                            device["mac"] = mac
                        log.info("%s is at %s", device["name"], host)
                        # New, or with an old address there. Not when someone removed it there or here.
                        there = any(entry["mac"] == mac for entry in self.app["discovered"])
                        removed = mac in self.data["hidden"] or any(
                            entry["mac"] == mac and not entry["pending"] for entry in self.data["added"])
                        self.app["answered"].clear()
                        if mac not in self.data["hidden"]:
                            self.unhide(host)  # that was another one, at the same address
                        self.remember(device["name"], host, mac, pending=there or not removed)
                        await self.integrate()
                        return
            log.warning("%s asked for its configuration, but does not answer at %s",
                        self.data["devices"][device_id]["name"], address)
        except Exception as err:  # noqa: BLE001 - it is tried again when the controller starts again
            log.warning("Could not find out where a controller is: %s", sync.brief(err))

    async def is_known(self, mac: str) -> bool:
        """Whether a controller answers at the address in the list."""
        await self.refresh_devices(self.app)
        for device in list(self.app["devices"].values()):
            if device.mac in ("", mac):
                try:
                    device.mac = home.clean_mac((await self.info(device.host))["mac"])
                    if device.mac == mac:
                        return True
                except NETWORK_ERRORS:
                    pass
        return False

    async def is_device(self, host: str, device_id: str, mac: str) -> bool:
        try:
            info = await self.info(host)
            if home.clean_mac(info["mac"]) != mac or str(info.get("repo", "")).lower() != OWN_BUILD:
                return False
            async with self.sync.lock:
                answer = await self.ask_trust(host)
            self.key_for(answer or {"keys": []})
            return answer.get("device") == device_id
        except (*NETWORK_ERRORS, Failed):
            return False

    def remember(self, name: str, host: str, mac: str, pending: bool) -> None:
        """Add a controller to the list. pending: Home Assistant should get it too."""
        others = [entry for entry in self.data["added"] if entry["mac"] != mac]
        self.data["added"] = [*others, {"name": name, "host": host, "mac": mac, "pending": pending}]
        self.save()

    async def integrate(self) -> str:
        """Add new controllers to Home Assistant's WLED integration. Returns the last problem."""
        async with self.integrating:
            return await self.integrate_pending()

    async def integrate_pending(self) -> str:
        problem = ""
        for entry in [e for e in self.data["added"] if e["pending"]]:
            try:
                reason = await home.add(self.app["ws"], entry["host"])
            except NETWORK_ERRORS as err:  # Home Assistant may be starting; the regular check tries again
                log.warning("Could not add %s to Home Assistant: %s", entry["name"], sync.brief(err))
                problem = "Home Assistant did not answer. Better WLED tries again within 15 minutes."
                continue
            entry["pending"] = bool(reason)  # it may be busy, so the regular check tries again
            self.save()
            log.info("%s: %s", entry["name"], reason or "is in Home Assistant's WLED integration")
            problem = reason or problem
        return problem

    async def found(self, device_id: str, mac: str, address: str) -> str:
        """A new device is on the network: it said so over USB, or it is in the list. Returns what to say about it."""
        listed = any(d.host == address for d in self.app["devices"].values())
        host, mac = address if listed else str(ipaddress.IPv4Address(address)), home.clean_mac(mac)
        device = self.data["devices"][device_id]
        if not mac or self.key(mac) not in (mac, device_id):
            raise Invalid("Unexpected request.")
        device["mac"] = mac
        self.unhide(host, mac)
        self.app["answered"].clear()
        for wait in REACH_WAITS:
            await asyncio.sleep(wait)
            if reached := await self.is_device(host, device_id, mac):
                break
        self.remember(device["name"], host, mac, pending=True)
        if not reached:
            return (f"{device['name']} is online at {host} and in the dropdown, but Home Assistant cannot reach it there. "
                    "Check that your router or firewall lets Home Assistant connect to it. Better WLED keeps trying.")
        for wait in ADD_WAITS:
            await asyncio.sleep(wait)
            if not (problem := await self.integrate()):
                break
        return f"Done. {device['name']} is online at {host} and in the dropdown" + (f". {problem}" if problem else " and Home Assistant.")

    async def recover(self, device_id: str, reset: bool) -> None:
        """Restart a controller that runs without its GPIOs, optionally with the settings for those removed."""
        mac = self.data["devices"][device_id]["mac"]
        controller = next((c for c in await self.controllers() if mac and c["mac"] == mac), None)
        if not controller:
            raise Invalid("The controller is not responding.")
        if reset:
            self.sync.without_pins(device_id)
        try:
            async with self.app["http"].post(f"http://{controller['host']}/json/state", json={"rb": True}) as response:
                response.raise_for_status()
        except NETWORK_ERRORS as err:
            raise Invalid("The controller is not responding. Try again.") from err
        self.sync.status.pop(mac, None)
        self.sync.changed(controller["host"])

    async def measure(self, device_id: str) -> None:
        """How far the voltage of a controller's chip drops while it uses WiFi. Takes up to ten seconds."""
        mac = self.data["devices"][device_id]["mac"]
        controller = next((c for c in await self.controllers() if mac and c["mac"] == mac), None)
        if not controller or not controller["ours"]:
            raise Invalid("The controller is not responding.")
        url, session = f"http://{controller['host']}/better/voltage", self.app["http"]
        try:
            async with session.post(url) as response:
                if response.status in (404, 501):
                    raise Invalid("Only an ESP32 with Better WLED 1.21.0 or later can measure this.")
                response.raise_for_status()
            for _ in range(60):
                await asyncio.sleep(0.25)  # often, so that it also has to send
                async with session.get(url) as response:
                    response.raise_for_status()
                    below = int((await response.json(content_type=None))["below"])
                if below >= 0:
                    self.sync.voltage[mac] = {"below": below / 100, "at": int(time.time())}
                    return
        except (*NETWORK_ERRORS, KeyError, TypeError) as err:
            raise Invalid("The controller stopped answering while it was measured. It may have restarted.") from err
        raise Invalid("The controller did not finish measuring. Try again.")

    async def powered(self, device_id: str) -> str:
        """After its first start on a computer: install the normal firmware over WiFi, on its own power supply.

        Returns what it still waits for.
        """
        mac = self.data["devices"][device_id]["mac"]
        controller = next((c for c in await self.controllers() if mac and c["mac"] == mac), None)
        if not controller:
            return "Waiting for it to connect to your WiFi…"
        async with self.sync.lock:
            answer = await self.ask_trust(controller["host"])
        if (answer or {}).get("config") == "laptop":
            return "It is still in Install Mode. Unplug it from the computer and plug it into its power supply."
        self.queue(device_id, "finish")
        return ""

    def unhide(self, *keys: str) -> None:
        for name in ("hidden", "cleared"):
            self.data[name] = [key for key in self.data[name] if key not in keys]

    async def add_controller(self, address: object) -> str:
        """Someone entered an address. Returns what to say about it."""
        host = re.sub(r"^https?://", "", str(address or "").strip()).strip("/")
        if not HOST.fullmatch(host):
            raise Invalid("Enter an IP address or a host name, such as 192.168.1.50.")
        try:
            info = await self.info(host)
            mac, name = home.clean_mac(info["mac"]), str(info.get("name") or host)
            if not mac or not info["ver"] or "leds" not in info:
                raise ValueError("not WLED")
        except (*NETWORK_ERRORS, TypeError):
            raise Invalid(f"No WLED controller answers at {host}.") from None
        self.unhide(host, mac)
        await self.refresh_devices(self.app)
        existing = next((d for d in self.app["devices"].values() if d.mac == mac or d.host == host), None)
        if existing and existing.home and existing.host == host:
            return f"{existing.name} is in the dropdown."
        self.remember(name, host, mac, pending=True)
        problem = await self.integrate()
        return f"{name} is in the dropdown. {problem}" if problem else f"{name} is in the dropdown and in Home Assistant."

    def show(self, device, visible: bool) -> None:
        """Put a controller in the dropdown, or take it out."""
        data = self.data
        self.unhide(device.host, device.mac)
        if visible:
            return
        only_added = not device.home and any(entry["mac"] == device.mac for entry in data["added"])
        if only_added and self.key(device.mac) == device.mac:
            data["added"] = [entry for entry in data["added"] if entry["mac"] != device.mac]
        else:  # it would come back by itself
            data["hidden"].append(device.mac or device.host)

    def rename(self, name: str, mac: str, host: str) -> None:
        """Name a controller in the dropdown. Without a name, it has its own again."""
        labels = [entry for entry in self.data["labels"] if not label([entry], mac, host)]
        self.data["labels"] = [*labels, {"name": name, "mac": mac, "host": host}] if name else labels

    def dropdown(self, controllers: list[dict]) -> dict:
        online = {controller["id"] for controller in controllers}
        devices = sorted(self.app["devices"].values(), key=lambda device: device.name.lower())
        macs, hosts = {device.mac for device in devices}, {device.host for device in devices}
        devices = [d for d in devices if not (d.hidden and {d.mac, d.host} & set(self.data["cleared"]))]
        return {
            "listed": [{"id": d.id, "name": d.name, "host": d.host, "home": d.home, "hidden": d.hidden,
                        "online": d.id in online} for d in devices],
            "nearby": [e for e in self.app["nearby"] if e["mac"] not in macs and e["host"] not in hosts],
        }

    def wifi(self, device: dict) -> dict:
        return device["wifi"] if device["wifi"]["ssid"] else self.data["wifi"]

    def base_name(self, device: dict, tag: str) -> str:
        """The firmware a device needs, apart from its own values."""
        return hashlib.sha256(f"{tag}\n{BETTER_VERSION}\n{override_ini(device)}".encode()).hexdigest()[:24]

    def settings(self, device_id: str, device: dict) -> bytes:
        try:
            power = device.get("power") or self.data["defaults"]["power"]
            return image.block(
                wifi=self.wifi(device), device={**device, "power": power}, device_id=device_id, home=self.sync.home(),
                keys=[(trust.der(key), trust.key_id(key)) for key in self.trusted()],
                ring=self.ring.settings(device_id, device),
            )
        except image.BadImage as err:
            raise Failed(str(err)) from None

    def fingerprint(self, device_id: str, device: dict, tag: str) -> str:
        """Changes when the firmware would."""
        return hashlib.sha256(self.base_name(device, tag).encode() + self.settings(device_id, device)).hexdigest()

    # --- Configurations for new devices --------------------------------------------------------

    def take(self, files: dict[str, bytes], same: bool) -> dict:
        """Keep a configuration for the device about to be added. The answer fills in the form.

        same: it is this very device's, read over USB. Otherwise its name and address belong to another one.
        """
        try:
            settings = sync.loads(files["cfg.json"], exact=True)
            secrets_ = sync.loads(files["wsec.json"]) if "wsec.json" in files else {}
            if not isinstance(settings["hw"]["led"], dict):
                raise TypeError
        except (KeyError, TypeError, ValueError):
            raise Invalid("The configuration on it is damaged or incomplete.") from None

        def get(data, *path):
            for key in path:
                try:
                    data = data[key]
                except (KeyError, IndexError, TypeError):
                    return None
            return data

        def words(value) -> str:  # like text(), but leaves out what cannot be used
            return value if isinstance(value, str) and value.isprintable() and "\ufffd" not in value else ""

        def address(value) -> str:
            try:
                return ".".join(str(int(part)) for part in value) if len(value) == 4 and any(value) else ""
            except (TypeError, ValueError):
                return ""

        plain_settings = sync.loads(files["cfg.json"])
        net = get(plain_settings, "nw", "ins", 0) or {}
        power = get(plain_settings, "wifi", "txpwr")
        fields = {
            "ssid": words(net.get("ssid")), "dns": address(get(plain_settings, "nw", "dns")),
            "power": power if power in POWERS and power != POWERS[0] else 0,
            "usermods": uses_audio(plain_settings),
        }
        wifi = {"ssid": fields["ssid"], "password": words(get(secrets_, "nw", "ins", 0, "psk"))}
        hotspot = ""
        if same:
            hostname = words(get(plain_settings, "id", "mdns")).lower()
            hotspot = words(get(secrets_, "ap", "psk"))
            fields.update(
                name=words(get(plain_settings, "id", "name")),
                hostname="" if re.fullmatch(r"x|wled-[0-9a-f]{6}", hostname) else hostname,
                ip=address(net.get("ip")), gateway=address(net.get("gw")), subnet=address(net.get("sn")),
            )
        token = secrets.token_hex(8)
        self.taken = dict(list(self.taken.items())[-9:])
        self.taken[token] = {
            "wifi": wifi, "hotspot": hotspot if len(hotspot) >= 8 and hotspot != "wled1234" else "", "settings": settings,
            "files": {name: content for name, content in files.items() if sync.own_file(name)},
        }
        try:
            presets = len(sync.loads(files["presets.json"]).keys() - {"0"})
        except (KeyError, ValueError, AttributeError):
            presets = 0
        return {
            "token": token, "fields": fields, "password": bool(wifi["password"]),
            "outputs": len(sync.outputs(files["cfg.json"])), "presets": presets,
        }

    def give(self, taken: dict, device_id: str, device: dict) -> None:
        """Save a configuration as the new device's own. It gets it when it starts for the first time."""
        settings = {**taken["settings"]}
        settings["id"] = {**settings.get("id", {}), "name": device["name"], "mdns": device["hostname"] or "x"}
        if device["power"] and isinstance(settings.get("wifi"), dict):
            settings["wifi"] = {**settings["wifi"], "txpwr": device["power"]}
        self.sync.store.save(device_id, device["mac"], {**taken["files"], "cfg.json": sync.shared_settings(settings)})

    async def apply(self, old: dict, device: dict, pin: str, pins: dict | None = None) -> bool:
        """Bring changed values to a controller that is running. It restarts with them.

        pins: the settings of a board layout. True if the controller has them now.
        """
        controller = next((c for c in await self.controllers() if device["mac"] and c["mac"] == device["mac"]), None)
        if not controller or not controller["ours"]:
            return False
        change: dict = {}
        if pins:
            async with self.sync.lock:
                answer = await self.ask_trust(controller["host"])
            if (answer or {}).get("config") in sync.WITHOUT_PINS:
                pins = None  # it saves nothing now, so it gets them from here when it starts again
            else:
                change = {key: {**value} for key, value in pins.items()}
        if device["name"] != old["name"]:
            change.setdefault("id", {})["name"] = device["name"]
        if device["hostname"] != old["hostname"]:
            change.setdefault("id", {})["mdns"] = device["hostname"] or "x"
        if (power := device["power"]) != old.get("power", 0):
            change.setdefault("wifi", {})["txpwr"] = power or self.data["defaults"]["power"] or POWERS[0]
        network = ("ip", "gateway", "subnet")
        moved = any(device[key] != old.get(key, "") for key in network)
        if moved or device["wifi"] != old["wifi"]:
            wifi = self.wifi(device)
            change["nw"] = {"ins": [{"ssid": wifi["ssid"], "psk": wifi["password"]}]}
            if moved:
                parts = {key: [int(part) for part in (device[key] or "0.0.0.0").split(".")] for key in network}
                change["nw"]["ins"][0].update(
                    ip=parts["ip"], gw=parts["gateway"], sn=parts["subnet"] if device["ip"] else [255, 255, 255, 0])
        if device["dns"] and device["dns"] != old.get("dns", ""):
            change.setdefault("nw", {})["dns"] = [int(part) for part in device["dns"].split(".")]
        if change:
            host = controller["host"]
            await self.unlock(host, device["mac"], pin)
            await self.configure(host, change)
            await self.restart(host)
        return bool(pins)

    async def configure(self, host: str, change: dict) -> None:
        """Change some of a controller's settings. Its PIN must have been entered."""
        session = self.app["http"]
        async with session.get(f"http://{host}/json/cfg") as response:
            response.raise_for_status()
            now = sync.loads(await response.read(), exact=True)
        # WLED resets these when they are not sent along.
        if gamma := (now.get("light") or {}).get("gc"):
            change = {**change, "light": {"gc": gamma, **change.get("light", {})}}
        if remotes := (now.get("nw") or {}).get("linked_remote"):
            change = {**change, "nw": {"linked_remote": remotes, **change.get("nw", {})}}
        if networks := change.get("nw", {}).get("ins"):
            address = {key: value for key, value in ((now.get("nw") or {}).get("ins") or [{}])[0].items()
                       if key in ("ip", "gw", "sn")}
            change = {**change, "nw": {**change["nw"], "ins": [{**address, **network} for network in networks]}}
        async with session.post(
            f"http://{host}/json/cfg", data=sync.dumps(change), headers={"Content-Type": "application/json"}
        ) as response:
            response.raise_for_status()

    async def restart(self, host: str) -> None:
        await asyncio.sleep(2)  # it writes its settings a moment later
        async with self.app["http"].post(f"http://{host}/json/state", json={"rb": True}) as response:
            response.raise_for_status()
        self.sync.changed(host)

    # --- Global options that controllers do not have yet ------------------------------------------

    def mark(self, kind: str, concerns=lambda device: True) -> None:
        """Remember which controllers need a changed option: wifi, power, dns, home or keys."""
        for device_id, device in self.data["devices"].items():
            if device["mac"] and concerns(device):
                kinds = self.data["unsent"].get(device_id, {}).get("kinds", [])
                self.data["unsent"][device_id] = {"kinds": sorted({*kinds, kind}), "at": time.time()}

    def set_global(self, body: dict) -> None:
        old, before = self.data["wifi"], self.data["defaults"]
        if (wanted := body.get("ring", self.ring.on) is True) != self.ring.on:
            clean_wifi(body, old)  # nothing changes if that is refused
            self.data["ring"]["on"] = wanted
            self.mark("ring", ring.wants)
        dns = clean_network({"ip": "10.0.0.2", "gateway": "10.0.0.1", "dns": body.get("dns")})["dns"]
        defaults = {"power": clean_power(body.get("power")), "dns": dns if body.get("dns") else ""}
        self.data["wifi"], self.data["defaults"] = clean_wifi(body, old), defaults
        if old["ssid"] and self.data["wifi"] != old:
            self.mark("wifi", lambda device: not device["wifi"]["ssid"])
        if defaults["power"] != before["power"]:
            self.mark("power", lambda device: not device.get("power"))
        if defaults["dns"] and before["dns"] and defaults["dns"] != before["dns"]:
            same = [d for d in self.data["devices"].values() if d.get("ip") and d.get("dns") == before["dns"]]
            for device in same:
                device["dns"] = defaults["dns"]
            self.mark("dns", lambda device: device in same)

    async def reflash(self) -> str:
        """Install the changed options on every controller that needs them, one after another."""
        there = {c["mac"] for c in await self.controllers() if c["ours"]}
        ready = [i for i in self.data["unsent"] if i in self.data["devices"] and self.data["devices"][i]["mac"] in there]
        if not ready:
            raise Invalid("None of these controllers is responding.")
        if not self.data["wifi"]["password"] and any("wifi" in self.data["unsent"][i]["kinds"] for i in ready):
            raise Invalid("WLED cannot change to a WiFi without a password over the network. Install these over USB.")
        started, problem = 0, None
        for device_id in sorted(ready, key=lambda i: self.data["devices"][i]["name"].lower()):
            try:
                self.queue(device_id, "update", batch=True)
                started += 1
            except Invalid as err:
                problem = err
        if not started:
            raise problem
        return f"Reflashing {started} controller{'' if started == 1 else 's'}, one after another."

    async def send_options(self, job: Job, host: str, kinds: list[str]) -> None:
        """What a controller saved itself wins over what is in its firmware, so it needs the change as well."""
        device, change = self.data["devices"][job.device], {}
        if "wifi" in kinds and not device["wifi"]["ssid"]:
            wifi = self.data["wifi"]
            if not wifi["password"]:
                raise Failed("WLED cannot change to a WiFi without a password over the network. Install it over USB.")
            change["nw"] = {"ins": [{"ssid": wifi["ssid"], "psk": wifi["password"]}]}
        if "power" in kinds and not device.get("power"):
            change["wifi"] = {"txpwr": self.data["defaults"]["power"] or POWERS[0]}
        if "dns" in kinds and device.get("dns"):
            change.setdefault("nw", {})["dns"] = [int(part) for part in device["dns"].split(".")]
        if not change:
            return
        job.step = "Sending the changed options"
        try:
            before = await self.info(host)
            await self.unlock(host, device["mac"])
            await self.configure(host, change)
        except NETWORK_ERRORS as err:
            raise Failed("The firmware is installed, but the controller did not take the changed options. Try again.") from err
        started = time.monotonic()
        with contextlib.suppress(*NETWORK_ERRORS):  # it may be changing to the other WiFi already
            await self.restart(host)
        job.step = "Waiting for the controller to connect again"
        while time.monotonic() - started < CONNECT_WITHIN:
            await asyncio.sleep(3)
            for now in await self.controllers():  # maybe at another address
                if now["mac"] == device["mac"]:
                    with contextlib.suppress(*NETWORK_ERRORS):
                        if self.is_restarted(await self.info(now["host"]), before, started):
                            return
        raise Lost("The controller did not come back with the changed options. Check the global WiFi name and "
                   "password. If they were wrong, correct them and install this one over USB.")

    @staticmethod
    def is_restarted(after: dict, before: dict, started: float) -> bool:
        """The time since its start only gets smaller by restarting."""
        return after["ver"] != before["ver"] or after.get("uptime", 0) < before.get("uptime", 0) or (
            after.get("uptime", 0) < time.monotonic() - started - 1
        )

    def common(self) -> dict:
        """The settings that are the same on all controllers with Better WLED, once they were chosen."""
        common = self.data["common"]
        return {
            **({"if": {"ntp": common["time"]}} if "time" in common else {}),
            **({"id": {"sui": common["simple"]}} if "simple" in common else {}),
        }

    async def share(self) -> None:
        """Bring them to the controllers that are on. The others get them at the next regular check."""
        for controller in await self.controllers():
            if controller["ours"]:
                self.sync.changed(controller["host"])

    async def set_pin(self, controller: dict, pin: str) -> None:
        """Change or remove the PIN that WLED asks for before it shows or changes settings."""
        if not re.fullmatch(r"(\d{4})?", pin) or pin == "0000":
            raise Invalid("The new PIN must have four digits, and not be 0000.")
        host, session = controller["host"], self.app["http"]
        async with session.get(f"http://{host}/settings/s.js?p=6") as response:
            response.raise_for_status()
            script = await response.text()
        # Saving this page sets everything on it, so send the rest as it is now.
        now = {name: "on" for name in ("NO", "OW", "AO", "SU") if re.search(rf"d\.Sf\.{name}\.checked=1", script)}
        async with session.post(f"http://{host}/settings/sec", data={**now, "PIN": pin}) as response:
            response.raise_for_status()
        self.data["pins"].pop(controller["mac"], None)
        if pin:
            self.data["pins"][controller["mac"]] = pin
        self.save()

    # --- Keys ----------------------------------------------------------------------------------

    def trusted(self) -> list:
        """The public keys that go into the firmware."""
        keys = [trust.load_private(self.data["keys"][0]).public_key()]
        if self.data["extra_key"]:
            keys.append(trust.load_public(self.data["extra_key"]))
        return keys

    def public_keys(self) -> dict:
        own, *extra = self.trusted()
        return {
            "public": trust.public_text(own), "fingerprint": trust.fingerprint(own),
            "extra": self.data["extra_key"],
            "extra_fingerprint": trust.fingerprint(extra[0]) if extra else "",
            "earlier": len(self.data["keys"]) - 1,
        }

    def import_key(self, body: dict) -> None:
        key = trust.load_private(str(body.get("key") or ""), str(body.get("passphrase") or ""))
        new = trust.private_text(key)
        others = [k for k in self.data["keys"] if trust.load_private(k).public_key() != key.public_key()]
        self.data["keys"] = [new, *others]
        if self.data["extra_key"] and trust.load_public(self.data["extra_key"]) == key.public_key():
            self.data["extra_key"] = ""

    def set_extra_key(self, body: dict) -> None:
        text_ = str(body.get("key") or "").strip()
        if not text_:
            self.data["extra_key"] = ""
            return
        key = trust.load_public(text_)
        if key == self.trusted()[0]:
            raise Invalid("This is this Home Assistant's own key. Paste the public key of the other one.")
        self.data["extra_key"] = trust.public_text(key)

    async def ask_trust(self, host: str) -> dict | None:
        """The keys a controller trusts and a fresh challenge; None if it does not check signatures."""
        async with self.app["http"].get(f"http://{host}/better/trust") as response:
            if response.status != 200:
                return None
            answer = await response.json(content_type=None)
            if not re.fullmatch(r"[0-9a-f]{32}", str(answer["challenge"])):
                raise ValueError("unexpected challenge")
            return answer

    def key_for(self, answer: dict):
        for saved in self.data["keys"]:
            key = trust.load_private(saved)
            if trust.key_id(key.public_key()) in answer["keys"]:
                return key
        raise Failed(
            "The controller trusts the key of another Home Assistant. Import that key here, or add "
            "this one there as the extra key and update the controller from there once."
        )

    def image(self, device_id: str) -> dict | None:
        path = self.cache / "images" / device_id / "image.json"
        return json.loads(path.read_text()) if path.exists() else None

    async def state(self) -> dict:
        await self.check_release()
        controllers = await self.controllers()
        self.link(controllers)
        by_mac = {controller["mac"]: controller for controller in controllers}
        release = self.data["release"]
        tag = release.get("tag", "")
        devices = []
        for device_id, device in self.data["devices"].items():
            image = self.image(device_id)
            controller = by_mac.get(device["mac"])
            public = {**device, "id": device_id, "has_ap_password": bool(device["ap_password"])}
            del public["ap_password"]
            public["wifi"] = {"ssid": device["wifi"]["ssid"]}
            public["controller"] = controller
            public["unsent"] = self.data["unsent"].get(device_id, {}).get("kinds", [])
            public["ring"] = self.ring.public(device["mac"])
            public["label"] = label(self.data["labels"], device["mac"], "") if device["mac"] else ""
            public["has_pin"] = device["mac"] in self.data["pins"]
            saved = self.sync.store.index(device_id)
            public["configuration"] = {
                "saved": saved and saved["saved"], "outputs": self.sync.saved_outputs(device_id), "asked": self.sync.asked.get(device_id, 0), **self.sync.status.get(device["mac"], {}), "voltage": self.sync.voltage.get(device["mac"]),
            }
            public["image"] = image and {
                "version": image["version"], "better": image.get("better", ""), "chip": image["chip"],
                "current": bool(tag) and image["fingerprint"] == self.fingerprint(device_id, device, tag),
            }
            public["update"] = bool(
                tag and controller and version_key(controller["version"]) < version_key(tag)
            )
            public["better_update"] = bool(
                controller and controller["ours"] and version_key(controller["better"]) < version_key(BETTER_VERSION)
            )
            devices.append(public)
        linked = {device["mac"] for device in self.data["devices"].values()}
        return {
            "version": tag.removeprefix("v"),
            "better": BETTER_VERSION,
            "boards": release.get("boards", []),
            "layouts": layouts.public(),
            "usermods": usermods.public(),
            "welcome": not self.data["welcomed"],
            "check_error": self.check_error,
            "preparing": self.preparing.removeprefix("v"),
            "defaults": self.data["defaults"], "ring": self.ring.on,
            "wifi": {"ssid": self.data["wifi"]["ssid"], "set": bool(self.data["wifi"]["password"])},
            "devices": sorted(devices, key=lambda device: device["name"].lower()),
            "controllers": [c for c in controllers if c["mac"] not in linked and not self.app["devices"][c["id"]].hidden],
            "dropdown": self.dropdown(controllers),
            "jobs": self.public_jobs(),
            "backups": self.list_backups(),
            "keys": self.public_keys(),
            "home": {"address": self.data["address"], "detected": self.data["detected"], "port": self.sync.port},
        }

    def public_jobs(self) -> list[dict]:
        return [job.public() for job in self.jobs]

    # --- Building ------------------------------------------------------------------------------

    def note(self, job: Job) -> None:
        """Keep on disk what a job is doing, so that it can still be seen after a crash."""
        path = self.cache / "last-job.json"
        temporary = path.with_suffix(".tmp")
        with self.note_lock:  # several threads get here
            try:
                self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
                with temporary.open("w") as file:
                    json.dump({**job.public(), "lowest": job.lowest, "log": list(job.log)}, file)
                    file.flush()
                    os.fsync(file.fileno())
                temporary.replace(path)
            except (OSError, RuntimeError) as err:  # storage is full, or the log grew meanwhile
                log.warning("Could not save the progress: %s", err)

    def interrupted(self) -> list[Job]:
        """The job that was running when the app or the whole machine stopped."""
        try:
            last = json.loads((self.cache / "last-job.json").read_text())
            if last["state"] != "running":
                return []
            job = Job(last["device"], last["name"], last["action"], state="failed", seconds=last["seconds"],
                      files=last["files"], lowest=last["lowest"])
            job.log.extend(last["log"])
            job.said = len(job.log)
        except (OSError, ValueError, KeyError, TypeError):
            return []
        job.step = (f"Home Assistant or this app restarted during: {last['step']}"
                    + (f", after {job.files} files" if job.files else "")
                    + (f". The least free memory seen was {job.lowest} MB" if job.lowest else "") + ".")
        log.warning("%s: %s", job.name, job.step)
        return [job]

    def add_job(self, key: str, name: str, action: str, backup: str = "", keep: bool = False,
                batch: bool = False, auto: bool = False) -> None:
        # One that only makes firmware ready does not get in the way: this one waits for it.
        if any(j.device == key and j.state in ("waiting", "running") and (auto or not j.auto) for j in self.jobs):
            raise Invalid("Something is already being done for this device.")
        self.jobs = [job for job in self.jobs if job.device != key]
        self.jobs.append(Job(key, name, action, backup, keep, batch, auto))
        self.wake.set()

    def key(self, mac: str) -> str:
        """Jobs for a controller belong to its device, if it has one."""
        return next((i for i, d in self.data["devices"].items() if d["mac"] == mac), mac)

    def queue(self, device_id: str, action: str, keep: bool = False, batch: bool = False,
              auto: bool = False) -> None:
        device = self.data["devices"][device_id]
        if not self.wifi(device)["ssid"]:
            raise Invalid("Enter your Wi-Fi details first.")
        address, port = self.sync.home()
        if not port:
            raise Invalid("Controllers cannot reach this app: its port 8098 is turned off. Turn it on in the app's Configuration.")
        if not address:
            raise Invalid("Enter the address of this Home Assistant first. Controllers get their configuration from it.")
        if not self.data["release"].get("tag"):
            raise Invalid("WLED's latest version is not known yet. Check your internet connection.")
        self.add_job(device_id, device["name"], action, keep=keep, batch=batch, auto=auto)

    async def cancel(self, device_id: str) -> None:
        for job in self.jobs:
            if job.device == device_id and job.state in ("waiting", "running"):
                if job.step.startswith(("Sending", "Restoring", "Waiting for the controller")):
                    raise Invalid("The firmware is already being sent. Let it finish.")
                was_running = job.state == "running"
                job.state, job.step = "cancelled", "Cancelled"
                if was_running and self.running:
                    self.running.cancel()

    async def work(self) -> None:
        """Run jobs one after another; compiling needs all the memory there is."""
        while True:
            job = next((job for job in self.jobs if job.state == "waiting"), None)
            if job is None:
                self.wake.clear()
                await self.wake.wait()
                continue
            job.state, job.started = "running", time.monotonic()
            self.running = asyncio.create_task(self.run(job))
            await asyncio.to_thread(self.note, job)
            try:
                await asyncio.wait([self.running])
            finally:
                self.running.cancel()  # only has an effect when the app stops
            job.seconds = int(time.monotonic() - job.started)
            if self.running.cancelled():
                job.state, job.step = "cancelled", "Cancelled"
            elif err := self.running.exception():
                job.state = "failed"
                job.step = str(err) if isinstance(err, Failed) else f"Unexpected error: {type(err).__name__}: {err}"
                log.warning("%s: %s", job.name, job.step, exc_info=None if isinstance(err, Failed) else err)
                if job.batch and isinstance(err, Lost):
                    for other in self.jobs:
                        if other.batch and other.state == "waiting":
                            other.state = "cancelled"
                            other.step = f"Not started, because {job.name} did not come back. This one is unchanged."
            else:
                job.state = "done"
            if job.state != "done":
                job.say(f"{job.state.capitalize()}: {job.step}")
            await asyncio.to_thread(self.note, job)

    async def run(self, job: Job) -> None:
        tag = self.data["release"].get("tag", "")
        if job.action == "backup":
            await self.backup(job, await self.find(job, self.mac(job.device)))
            return
        if job.action == "restore":
            await self.restore(job)
            return
        if job.action == "update" and await self.update_by_ring(job, tag):
            return
        if job.action in ("update", "finish"):
            controller = await self.find(job, self.mac(job.device))
            if job.keep and controller["ours"]:
                tag = f"v{controller['version']}"
                if not TAG.fullmatch(tag):
                    raise Failed(f"WLED {controller['version']} is not a release, so it cannot be built again.")
            board = self.data["devices"][job.device]["board"]
            boards = self.data["release"].get("boards", [])
            chip = next((b["chip"] for b in boards if b["id"] == board), None)
            await self.check_accepts(controller["host"], chip)  # before the long build
        if job.action == "update":  # one that was just installed has nothing to keep
            await self.backup(job, controller)
            job.step = "Saving the configuration in Home Assistant"
            try:
                await self.sync.keep(job.device, controller["host"])
            except NETWORK_ERRORS as err:
                raise Failed(f"The configuration could not be read from the controller ({err or 'timed out'}), "
                             "so nothing was changed. Try again.") from err
        device = dict(self.data["devices"][job.device])
        unsent = dict(self.data["unsent"].get(job.device, {}))
        image = self.image(job.device)
        if not image or image["fingerprint"] != self.fingerprint(job.device, device, tag):
            await self.prepare(job, device, tag)
        if job.action in ("update", "finish"):
            await self.install(job, device)
            await self.finish_reflash(job)
            if unsent:
                done = job.step
                await self.send_options(job, (await self.find(job, device["mac"]))["host"], unsent["kinds"])
                if self.data["unsent"].get(job.device) == unsent:  # not changed again meanwhile
                    del self.data["unsent"][job.device]
                    self.save()
                job.step = done
        else:
            job.step = "Firmware is ready"

    async def update_by_ring(self, job: Job, tag: str) -> bool:
        """Through another controller, by ESP-NOW. False if it goes over the WiFi instead."""
        mac = self.mac(job.device)
        if not self.ring.uses(mac):
            return False
        # Someone may have chosen ESP-NOW while it is on the WiFi as well.
        controller = next((c for c in await self.controllers() if c["mac"] == mac), None)
        better = self.ring.info(mac).get("better", "")
        if better and version_key(str(better)) < version_key(ring.UPDATES):
            if controller:
                job.say(f"Better WLED {better} cannot be updated by ESP-NOW yet, so this goes over the WiFi")
                return False
            raise Failed(f"It has no WiFi, and Better WLED {better} cannot be updated by ESP-NOW yet. Update it once over the WiFi or USB.")
        job.step = "Asking the controller by ESP-NOW"
        self.ring.updating.add(mac)
        try:
            before = await self.ring.about(mac)
            if job.keep:
                tag = f"v{before['ver']}"
                if not TAG.fullmatch(tag):
                    raise Failed(f"WLED {before['ver']} is not a release, so it cannot be built again.")
            device = dict(self.data["devices"][job.device])
            chip = next((b["chip"] for b in self.data["release"].get("boards", []) if b["id"] == device["board"]), None)
            if chip and chip_name(before) != chip:
                raise Failed(f"This firmware is for {chip}, but the controller is {chip_name(before)}.")
            signer = self.key_for(before)
            if controller:
                await self.backup(job, controller)
                job.step = "Saving the configuration in Home Assistant"
                await self.sync.keep(job.device, controller["host"])
            else:
                job.say("It has no WiFi, so its settings are not copied now. The update does not change them")
            image = self.image(job.device)
            if not image or image["fingerprint"] != self.fingerprint(job.device, device, tag):
                await self.prepare(job, device, tag)
                image = self.image(job.device)
            content = (self.cache / "images" / job.device / "firmware.bin").read_bytes()
            way = self.ring.ways(mac)
            job.step = "Sending the firmware by ESP-NOW. Keep both controllers powered"
            if way:
                job.say(f"Through {way[0]['name']}. This takes a few minutes")
            told = 0

            def tell(at: int) -> None:
                nonlocal told
                if (part := at * 100 // len(content)) >= told + 5 or part == 100:
                    told = part
                    job.say(f"Sent {part}% of {len(content) // 1024} KB")

            before = await self.ring.about(mac)  # with a new challenge: building may have taken long
            signature = await asyncio.to_thread(trust.sign, signer, mac, before["challenge"], content)
            boot = self.ring.boots[mac]
            await self.ring.update(mac, content, signature, tell)
            job.step = "Waiting for the controller to restart"
            until = time.monotonic() + 240
            while True:
                await asyncio.sleep(3)
                try:
                    after = await self.ring.about(mac)
                    if self.ring.boots[mac] != boot:
                        break
                except ring.NoWay:
                    pass
                if time.monotonic() > until:
                    raise Lost("The controller has the firmware, but did not come back within 4 minutes. Check that it has power.")
        except ring.Refused as err:
            raise Failed(f"The controller refused the firmware: {err} It keeps its old one.") from None
        except ring.NoWay as err:
            raise Failed(f"{err} The controller keeps its old firmware; try again.") from None
        except NETWORK_ERRORS as err:
            raise Failed(f"Its configuration could not be read ({sync.brief(err)}), so nothing was changed. Try again.") from err
        finally:
            self.ring.updating.discard(mac)
        if after["better"] != image["better"] or after["ver"] != image["version"]:
            raise Failed("The controller restarted, but still runs its previous firmware.")
        done = f"Done by ESP-NOW. Running WLED {after['ver']} with Better WLED {after['better']}"
        if controller:
            self.sync.changed(controller["host"])
        if job.device in self.data["wanted"] or job.device in self.data["unsent"]:
            done += ". It gets the changed options when you install it again over the WiFi"
        job.step = done
        return True

    async def finish_reflash(self, job: Job) -> None:
        """What was changed when reflashing, such as the pins of a board template. Before, it would have restarted halfway."""
        if not (wanted := self.data["wanted"].pop(job.device, None)):
            return
        self.save()
        device, done = self.data["devices"][job.device], job.step
        job.step = "Applying the changed settings"
        pins = layouts.settings(device["layout"]) if device["layout"] and wanted["pins"] else None
        try:
            if not await self.apply({**device, **wanted["old"]}, device, "", pins) and pins:
                self.sync.with_pins(job.device, device, pins)
                await self.recover(job.device, False)
            job.step = done
        except (Invalid, PinNeeded, *NETWORK_ERRORS) as err:
            job.step = f"{done}. The changed settings could not be applied ({sync.brief(err)}). Choose Install again."

    async def command(self, job: Job, *args: str, cwd: pathlib.Path, board: str = "", compilers: int = 1) -> None:
        environment = {
            # Not our whole environment: downloaded build scripts must not get Home Assistant's token.
            **{k: v for k, v in os.environ.items() if k in ("PATH", "LANG") or k.lower().endswith("_proxy")
               or k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")},
            "HOME": str(self.cache),
            "GIT_TERMINAL_PROMPT": "0",
            "PLATFORMIO_CORE_DIR": str(self.cache / "platformio"),
            # One per board: PlatformIO empties the folder when the build options change.
            "PLATFORMIO_BUILD_DIR": str(self.cache / "source/.pio/build" / board),
            "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "no",
            "PLATFORMIO_RUN_JOBS": str(compilers),
            "PLATFORMIO_BUILD_FLAGS": FRUGAL,
            "PLATFORMIO_EXTRA_SCRIPTS": f"post:{HERE / 'lean.py'}",
            "NO_COLOR": "1",
        }
        if args[0] == "pio":  # WLED's build would install and pack the pages again; prepare_pages did
            skip = self.cache / "skip"
            skip.mkdir(exist_ok=True)
            (skip / "npm").write_text("#!/bin/sh\nexit 0\n")
            (skip / "npm").chmod(0o755)
            environment["PATH"] = f"{skip}:{environment['PATH']}"
        process = await asyncio.create_subprocess_exec(
            "sh", "-c", GIVE_WAY, "sh", *args, cwd=cwd, env=environment, start_new_session=True, limit=2**20,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        watching = asyncio.create_task(self.watch(job, process, stopped := []))
        try:
            async with asyncio.timeout(BUILD_TIMEOUT):
                while line := await process.stdout.readline():
                    text_line = re.sub(r"\x1b\[[\d;]*m", "", line.decode(errors="replace")).rstrip()
                    job.files += text_line.startswith("Compiling ")
                    job.say(text_line, timed=False)
                code = await process.wait()
        except TimeoutError:
            raise Failed("The build took more than eight hours and was stopped.") from None
        finally:
            watching.cancel()
            with contextlib.suppress(ProcessLookupError):  # also what it left behind
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
        if stopped:
            raise stopped[0]
        if code:
            raise Failed("The build failed. The log shows why.")

    async def watch(self, job: Job, process, stopped: list) -> None:
        """Stop a command before it takes the memory or storage that Home Assistant needs."""
        for second in itertools.count():
            free = memory()
            job.lowest = min(job.lowest or 2**31, free // 2**20)
            if second % 10 == 0:
                await asyncio.to_thread(self.note, job)
            if free < LOW_MEMORY or starved():
                problem = LowMemory(f"Stopped to protect Home Assistant: only {free // 2**20} MB of memory was still free.")
            elif shutil.disk_usage(self.cache).free < LOW_SPACE:
                problem = Failed("Stopped to protect Home Assistant: its storage is almost full.")
            else:
                await asyncio.sleep(1)
                continue
            stopped.append(problem)
            job.say(str(problem))
            # PlatformIO notes what is finished when it is interrupted, so that can be used again.
            for how, wait in ((signal.SIGINT, 10), (signal.SIGKILL, 0)):
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, how)
                await asyncio.sleep(wait)
            return

    async def compile(self, job: Job, environment: str, source: pathlib.Path, board: str) -> None:
        free = memory()
        # Half of the processor stays free, or Home Assistant would stop responding and be restarted.
        compilers = max(1, min((os.cpu_count() or 1) // 2, (free - START_MEMORY) // COMPILER_MEMORY + 1))
        job.say(f"{free // 2**20} MB of memory free, {compilers} compiler(s) at a time")
        try:
            await self.command(job, "pio", "run", "-e", environment, cwd=source, board=board, compilers=compilers)
        except LowMemory:
            if compilers == 1:
                raise
            job.step = "Building more slowly, because memory ran low"
            await asyncio.sleep(5)
            await self.command(job, "pio", "run", "-e", environment, cwd=source, board=board)

    # --- Firmware for a board ------------------------------------------------------------------

    def ready_url(self, tag: str, file: str) -> str:
        return f"{DOWNLOADS}/{APP_REPO}/releases/download/firmware-{tag}-{BETTER_VERSION}/{file}"

    async def is_ready(self, tag: str) -> bool:
        async with self.app["ws"].get(
            self.ready_url(tag, "boards.json"), timeout=aiohttp.ClientTimeout(total=20)
        ) as response:
            if response.status == 404:
                return False
            response.raise_for_status()
            return True

    async def prepare(self, job: Job, device: dict, tag: str) -> None:
        """Get the firmware for the device's board, and put the device's own values into it."""
        base = self.cache / "bases" / self.base_name(device, tag)
        if not (base / "base.json").exists():
            if customized(device):
                job.say("This device has its own build options, so its firmware is built here.")
                await self.build(job, device, tag, base)
            elif not await self.download(job, device, tag, base):
                job.say(f"There is no ready-made firmware for WLED {tag} on this board, so it is built here.")
                await self.build(job, device, tag, base)
        job.step = "Adding the device's settings"
        os.utime(base)
        await asyncio.to_thread(self.compose, job.device, device, tag, base)

    async def download(self, job: Job, device: dict, tag: str, base: pathlib.Path) -> bool:
        board, name = device["board"], ready_name(device)
        job.step = "Downloading the firmware"
        try:
            async with self.app["ws"].get(
                self.ready_url(tag, f"{name}.zip"), timeout=aiohttp.ClientTimeout(total=300, sock_read=30)
            ) as response:
                if response.status == 404:
                    return False
                response.raise_for_status()
                content = await response.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise Failed(f"The firmware could not be downloaded ({err or 'timed out'}), so nothing was changed. "
                         "Check Home Assistant's internet connection and try again.") from None

        def unpack() -> None:
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    files = {name: archive.read(name) for name in ("firmware.bin", "factory.bin")}
                    about = json.loads(archive.read("base.json"))
                if (about["board"], about["version"], about["better"]) != (board, tag.removeprefix("v"), BETTER_VERSION):
                    raise ValueError("it is for something else")
                if about.get("usermods") != device["usermods"]:
                    raise ValueError("it has other usermods")
                if files["factory.bin"][about["offset"]:] != files["firmware.bin"]:
                    raise ValueError("it is incomplete")
            except (zipfile.BadZipFile, KeyError, TypeError, ValueError) as err:
                raise Failed(f"The downloaded firmware cannot be used ({err}), so nothing was changed.") from None
            self.keep_base(base, files["firmware.bin"], files["factory.bin"], about)

        await asyncio.to_thread(unpack)
        job.say(f"Downloaded ready-made firmware for {name}, {len(content) // 1024} KB")
        return True

    def keep_base(self, base: pathlib.Path, firmware: bytes, factory: bytes, about: dict) -> None:
        temporary = base.with_suffix(".tmp")
        shutil.rmtree(temporary, ignore_errors=True)
        temporary.mkdir(mode=0o700, parents=True)
        (temporary / "firmware.bin").write_bytes(firmware)
        (temporary / "factory.bin").write_bytes(factory)
        (temporary / "base.json").write_text(json.dumps(about))
        shutil.rmtree(base, ignore_errors=True)
        temporary.rename(base)
        for old in sorted(base.parent.iterdir(), key=lambda path: path.stat().st_mtime)[:-KEEP_BASES]:
            shutil.rmtree(old, ignore_errors=True)

    def with_install_mode(self, device_id: str) -> bytes:
        folder = self.cache / "images" / device_id
        factory, own = (folder / "factory.bin").read_bytes(), (folder / "firmware.bin").read_bytes()
        return factory[:-len(own)] + image.install_mode(own)

    def compose(self, device_id: str, device: dict, tag: str, base: pathlib.Path) -> None:
        about = json.loads((base / "base.json").read_text())
        try:
            firmware = image.fill((base / "firmware.bin").read_bytes(), self.settings(device_id, device))
        except image.BadImage as err:
            raise Failed(f"{err} Better WLED needs an update.") from None
        images = self.cache / "images"
        images.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = images / f"{device_id}.tmp"
        shutil.rmtree(temporary, ignore_errors=True)
        temporary.mkdir()
        (temporary / "firmware.bin").write_bytes(firmware)
        (temporary / "factory.bin").write_bytes((base / "factory.bin").read_bytes()[:about["offset"]] + firmware)
        (temporary / "image.json").write_text(json.dumps({
            "version": about["version"], "better": about["better"], "chip": about["chip"],
            "fingerprint": self.fingerprint(device_id, device, tag),
        }))
        shutil.rmtree(images / device_id, ignore_errors=True)
        temporary.rename(images / device_id)

    async def build(self, job: Job, device: dict, tag: str, base: pathlib.Path) -> None:
        if (free := memory()) < START_MEMORY:
            raise Failed(f"Not enough memory: {free // 2**20} MB is free, and building needs at least "
                         f"{START_MEMORY // 2**20} MB. Stop other apps, or build on a stronger Home Assistant.")
        source = self.cache / "source"
        self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = source / ".better-wled-tag"
        if not marker.exists() or marker.read_text() != tag:
            await asyncio.to_thread(shutil.rmtree, source, True)
            if shutil.disk_usage(self.cache).free < FREE_SPACE:
                raise Failed("Not enough storage: building needs about 5 GB of free space.")
            job.step = f"Downloading WLED {tag}"
            await self.command(
                job, "git", "clone", "--quiet", "--depth", "1", "--branch", tag,
                f"https://github.com/{WLED_REPO}.git", str(source), cwd=self.cache,
            )
            await self.command(job, "git", "remote", "set-url", "origin", ORIGIN, cwd=source)
            await self.command(job, "npm", "ci", "--no-audit", "--no-fund", cwd=source)
            marker.write_text(tag)
        await self.prepare_pages(job, source, tag)

        write_changed(source / "wled00/my_config.h", my_config())
        (source / "platformio_override.ini").write_text(override_ini(device))
        if "WLED_USE_MY_CONFIG" not in (source / "platformio.ini").read_text():
            raise Failed(f"WLED {tag} no longer supports built-in settings. Better WLED needs an update.")
        change_defaults(source)
        for name in ("better_keys.h", "better_home.h"):  # before 1.9.0
            (source / "wled00" / name).unlink(missing_ok=True)
        first = not (self.cache / "platformio/platforms").exists()
        job.step = "Building" + (" (the first time also downloads the compilers)" if first else "")
        environment = f"better_{device['board']}"
        await self.compile(job, environment, source, device["board"])
        job.step = "Preparing the files"
        await asyncio.to_thread(
            self.collect, source / ".pio/build" / device["board"] / environment, device["board"], tag, base, device["usermods"]
        )

    async def prepare_pages(self, job: Job, source: pathlib.Path, tag: str) -> None:
        """Keep WLED's pages for this app, and leave them out of the firmware."""
        done = source / ".better-wled-pages"
        if done.exists() and done.read_text() == PAGES_VERSION:
            return
        done.unlink(missing_ok=True)
        await self.command(job, "git", "checkout", "--quiet", "--", "wled00/data", cwd=source)
        version = tag.removeprefix("v")
        try:
            if not ui_folder(version):
                await self.command(job, "npm", "run", "build", "--", "--force", cwd=source)
                temporary = DATA / "ui" / f"{version}.tmp"
                await asyncio.to_thread(pages.extract, source, temporary)
                temporary.rename(DATA / "ui" / version)
            pages.strip(source)
        except pages.Changed as err:
            raise Failed(f"{err}. Better WLED needs an update.") from None
        # Pack the pages now. If the first compile did it, PlatformIO would notice new source files
        # afterwards and throw the finished firmware away.
        await self.command(job, "npm", "run", "build", "--", "--force", cwd=source)
        done.write_text(PAGES_VERSION)

    def collect(self, built: pathlib.Path, board: str, tag: str, base: pathlib.Path, chosen: str = "") -> None:
        """Keep the parts of a finished build, once they are known to be right."""
        firmware = (built / "firmware.bin").read_bytes()
        try:
            image.fill(firmware, bytes(image.LAYOUT.size))
            if image.seal(firmware) != firmware:
                raise image.BadImage("The firmware's checksums are not made the way this app knows.")
        except image.BadImage as err:
            raise Failed(f"{err} Better WLED needs an update.") from None
        extra = json.loads((built / "better_flash.json").read_text())  # from lean.py
        parts = [(int(part["offset"], 0), pathlib.Path(part["path"]).read_bytes())
                 for part in extra.get("flash_images", [])]
        chip = CHIPS.get(firmware[12]) if parts else "ESP8266"
        if firmware[:1] != b"\xe9" or not chip:
            raise Failed("The finished firmware is for an unknown chip.")
        parts.append((int(extra.get("application_offset") or ("0x10000" if parts else "0"), 0), firmware))

        # One file for an empty device: the parts at their places, erased flash (0xff) between them.
        factory = bytearray()
        for offset, content in sorted(parts):
            if offset < len(factory):
                raise Failed("The parts of the firmware overlap.")
            factory += b"\xff" * (offset - len(factory)) + content

        self.keep_base(base, firmware, bytes(factory), {
            "board": board, "version": tag.removeprefix("v"), "better": BETTER_VERSION, "chip": chip,
            "usermods": chosen,
            "offset": len(factory) - len(firmware),
        })

    # --- Controllers over the network ----------------------------------------------------------

    def mac(self, key: str) -> str:
        return self.data["devices"][key]["mac"] if key in self.data["devices"] else key

    async def find(self, job: Job, mac: str) -> dict:
        job.step = "Looking for the controller"
        controller = next((c for c in await self.controllers() if mac and c["mac"] == mac), None)
        if controller is None:
            raise Failed("The controller is not responding.")
        job.say(f"Found {controller['name']} at {controller['host']}")
        return controller

    async def install(self, job: Job, device: dict) -> None:
        controller = await self.find(job, device["mac"])
        image = self.image(job.device)
        firmware = (self.cache / "images" / job.device / "firmware.bin").read_bytes()
        after = await self.send(job, controller["host"], firmware, image["chip"], image["version"])
        if "repo" in after and str(after["repo"]).lower() != OWN_BUILD:
            raise Failed("The controller restarted, but still runs its previous firmware.")
        if after.get("better") != image["better"]:
            raise Failed(f"The controller restarted, but does not run Better WLED {image['better']}.")
        answer = await self.ask_trust(controller["host"])
        if not answer or trust.key_id(self.trusted()[0]) not in answer["keys"]:
            raise Failed("The controller was updated, but does not report this Home Assistant's key.")
        job.say("It has this Home Assistant's key, so it accepts its next updates and configurations")
        done = f"Done. Running WLED {after['ver']} with Better WLED {after['better']}"
        if not controller["ours"]:
            done += await self.drop_pin(job, controller)
        self.sync.changed(controller["host"])
        job.step = done

    async def drop_pin(self, job: Job, controller: dict) -> str:
        """Remove the PIN that came along from the regular WLED. One set in this app later stays at updates."""
        host = controller["host"]
        try:
            if await self.pin_state(host) == "none":
                self.forget_pin(controller["mac"])
                return ""
            job.step = "Removing the old PIN"
            async with self.sync.lock:
                await self.unlock(host, controller["mac"])  # it locked itself when it restarted
                await self.set_pin(controller, "")
                if await self.pin_state(host) == "none":
                    return ". Its old PIN is removed"
        except (*NETWORK_ERRORS, Invalid) as err:
            log.warning("Could not remove the PIN: %r", err)
        return ". Its old PIN could not be removed; you can do that under Edit > Advanced"

    def forget_pin(self, mac: str) -> None:
        if self.data["pins"].pop(mac, None):
            self.save()

    async def check_accepts(self, host: str, chip: str | None) -> dict:
        info = await self.info(host)
        await self.unlock(host, str(info["mac"]).lower())
        if chip and (actual := chip_name(info)) != chip:
            raise Failed(f"This firmware is for {chip}, but the controller is {actual}.")
        async with self.app["http"].get(f"http://{host}/update") as response:
            if response.status != 200:
                raise Failed(f"The controller refuses updates: {plain(await response.text(errors='replace'))}")
        if answer := await self.ask_trust(host):
            self.key_for(answer)
        return info

    async def send(self, job: Job, host: str, firmware: bytes, chip: str, version: str) -> dict:
        """Install firmware and return what the controller says about itself afterwards."""
        before = await self.check_accepts(host, chip)
        job.say(f"It runs WLED {before['ver']} on {chip_name(before)} and accepts updates")
        job.step = "Sending the firmware. Keep the controller powered"
        # Until the firmware has arrived, nothing else may ask for a new challenge.
        async with self.sync.lock:
            await self.deliver(job, host, firmware, before)
        after = await self.restarted(job, host, before)
        if after["ver"] != version:
            raise Failed(f"The controller restarted, but runs WLED {after['ver']}.")
        return after

    async def deliver(self, job: Job, host: str, firmware: bytes, before: dict) -> None:
        query = {}
        if answer := await self.ask_trust(host):
            query["signature"] = await asyncio.to_thread(
                trust.sign, self.key_for(answer), str(before["mac"]).lower(), answer["challenge"], firmware
            )
            job.say("Signed the firmware with this Home Assistant's key")
        form = aiohttp.FormData()
        form.add_field(
            "update", Upload(firmware, lambda part: job.say(f"Sent {part}% of {len(firmware) // 1024} KB")), filename="firmware.bin",
            content_type="application/octet-stream",
        )
        try:
            async with self.app["http"].post(
                f"http://{host}/update", params=query, data=form,
                timeout=aiohttp.ClientTimeout(total=300, sock_connect=8),
            ) as response:
                answer = plain(await response.text(errors="replace"))
                if "local subnet" in answer:
                    raise Failed(
                        "The controller only accepts updates from its own network. Open it at its own "
                        "address from a device on that network, turn off “Only allow update from same "
                        "network/WiFi” under Config > Security & Updates, and try again."
                    )
                if response.status != 200:
                    raise Failed(f"The controller refused the firmware: {answer}")
                job.say("The controller has the firmware and accepted it")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise Failed(f"The connection broke while sending: {err or 'no answer'}. "
                         "The controller keeps its old firmware; try again.") from None

    async def restarted(self, job: Job, host: str, before: dict) -> dict:
        job.step = "Waiting for the controller to restart"
        started, away = time.monotonic(), False
        while time.monotonic() - started < 90:
            await asyncio.sleep(3)
            try:
                after = await self.info(host)
            except NETWORK_ERRORS:
                if not away:
                    job.say("It does not answer, because it is restarting")
                away = True
                continue
            if self.is_restarted(after, before, started):
                job.say(f"It is back after {time.monotonic() - started:.0f} seconds, with WLED {after['ver']}")
                return after
        raise Lost("The controller did not come back within 90 seconds. "
                     "Check that it has power, or unplug it for a moment.")

    # --- Backups -------------------------------------------------------------------------------

    async def backup(self, job: Job, controller: dict) -> None:
        """Save the controller's configuration. An official firmware can be downloaded when going back."""
        host = controller["host"]
        job.step = "Saving settings and presets"
        info = await self.info(host)
        await self.unlock(host, controller["mac"])
        session = self.app["http"]
        files = {}
        async with session.get(f"http://{host}/cfg.json", params={"download": ""}) as response:
            if response.status == 404:
                await self.write_settings(host, info)
        # Old versions know "list", newer ones "func".
        async with session.get(f"http://{host}/edit?func=list&path=/&list=/") as response:
            if response.status == 401:
                raise PinNeeded("This controller is protected with a PIN.")
            response.raise_for_status()
            names = [entry["name"].lstrip("/") for entry in sync.loads(await response.read())
                     if entry.get("type", "file") == "file"]
        for name in {*names, "cfg.json", "presets.json"}:
            if not re.fullmatch(r"[\w. -]+", name) or name == "wsec.json":
                continue
            async with session.get(f"http://{host}/{name}", params={"download": ""}) as response:
                if response.status == 200:
                    files[name] = await response.read()
                    job.say(f"Copied {name}, {len(files[name])} bytes")
        if "cfg.json" not in files:
            raise Failed("The controller did not hand over its settings, so nothing was changed.")
        try:
            sync.loads(files["cfg.json"])
        except ValueError as err:
            raise Failed(f"The controller's settings file is damaged ({err}), so nothing was changed. Save any page "
                         "in its Config, which writes the file again, then try once more.") from None

        now = datetime.datetime.now(datetime.UTC)
        about = {
            "mac": controller["mac"], "name": controller["name"], "version": controller["version"],
            "release": controller["release"], "chip": chip_name(info),
            "created": now.isoformat(timespec="seconds"), "firmware": bool(
                str(info.get("repo", WLED_REPO)).lower() == WLED_REPO.lower()
                and TAG.fullmatch(f"v{controller['version']}") and re.fullmatch(r"[\w.-]+", controller["release"])
            ),
        }

        def write() -> None:
            folder = DATA / "backups"
            folder.mkdir(mode=0o700, exist_ok=True)
            target = folder / f"{controller['mac']}-{now:%Y%m%d%H%M%S}.zip"
            temporary = target.with_suffix(".tmp")
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("backup.json", json.dumps(about, indent=1))
                for name, content in files.items():
                    archive.writestr(f"files/{name}", content)
            temporary.replace(target)
            prune_backups()

        await asyncio.to_thread(write)
        job.step = "Settings and presets saved"

    async def write_settings(self, host: str, info: dict) -> None:
        """WLED has no settings file until something is saved, and runs on what its firmware contains.

        That would be lost with the next firmware, such as LEDs that were built in. Saving the User
        Interface page with its present values makes WLED write down everything it uses now.
        """
        session = self.app["http"]
        async with session.get(f"http://{host}/json/cfg") as response:
            response.raise_for_status()
            simple = sync.loads(await response.read()).get("id", {}).get("sui")
        form = {"DS": info["name"], **({"SU": "on"} if simple else {})}
        async with session.post(f"http://{host}/settings/ui", data=form) as response:
            if response.status != 200:
                raise Failed(f"The controller did not save its settings: {plain(await response.text(errors='replace'))}")
        for _ in range(10):  # it does so a moment later
            await asyncio.sleep(1)
            async with session.get(f"http://{host}/cfg.json", params={"download": ""}) as response:
                if response.status == 200:
                    return

    async def official_firmware(self, about: dict) -> bytes:
        name = f"v{about['version']}/WLED_{about['version']}_{about['release']}.bin"
        try:
            async with self.app["ws"].get(
                f"{DOWNLOADS}/{WLED_REPO}/releases/download/{name}", timeout=aiohttp.ClientTimeout(total=120)
            ) as response:
                response.raise_for_status()
                firmware = await response.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise Failed(f"WLED {about['version']} could not be downloaded ({err or 'timed out'}), so nothing was changed.") from None
        if firmware[:1] != b"\xe9" or about["chip"] != "ESP8266" and CHIPS.get(firmware[12]) != about["chip"]:
            raise Failed(f"The downloaded WLED {about['version']} is not for {about['chip']}, so nothing was changed.")
        return firmware

    def list_backups(self) -> list[dict]:
        found = []
        for path in sorted((DATA / "backups").glob("*.zip"), key=lambda p: p.stem[13:], reverse=True):
            try:
                with zipfile.ZipFile(path) as archive:
                    found.append({**json.loads(archive.read("backup.json")), "id": path.stem})
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as err:
                log.warning("Cannot read backup %s: %r", path.name, err)
        return found

    def backup_path(self, backup_id: str) -> pathlib.Path:
        path = DATA / "backups" / f"{backup_id}.zip"
        if not re.fullmatch(r"[0-9a-f]{12}-\d{14}", backup_id) or not path.exists():
            raise Invalid("This backup no longer exists.")
        return path

    async def restore(self, job: Job) -> None:
        with zipfile.ZipFile(self.backup_path(job.backup)) as archive:
            about = json.loads(archive.read("backup.json"))
            firmware = archive.read("firmware.bin") if "firmware.bin" in archive.namelist() else None
            files = {name.removeprefix("files/"): archive.read(name)
                     for name in archive.namelist() if name.startswith("files/")}
        host = (await self.find(job, about["mac"]))["host"]
        if about["firmware"] and not firmware:
            job.step = f"Downloading WLED {about['version']}"
            firmware = await self.official_firmware(about)
        device_id = self.key(about["mac"])
        if device_id in self.data["devices"] and "cfg.json" in files:
            # First here, or the controller would get the present configuration back when it restarts.
            kept = {name: content for name, content in files.items() if sync.own_file(name)}
            kept["cfg.json"] = sync.shared_settings(sync.loads(files["cfg.json"], exact=True))
            async with self.sync.lock:
                self.sync.restoring.add(device_id)
                await asyncio.to_thread(self.sync.store.save, device_id, about["mac"], kept)
        try:
            await self.restore_to(job, host, about, firmware, files)
        finally:
            self.sync.restoring.discard(device_id)
            self.sync.changed(host)

    async def restore_to(self, job: Job, host: str, about: dict, firmware: bytes | None, files: dict) -> None:
        if firmware:
            await self.send(job, host, firmware, about["chip"], about["version"])
        job.step = "Restoring settings and presets"
        before = await self.info(host)
        await self.unlock(host, about["mac"])  # it locked itself when it restarted
        # The settings go last: WLED restarts by itself when it gets them.
        for name in sorted(files, key=lambda name: name == "cfg.json"):
            form = aiohttp.FormData(quote_fields=False)  # WLED does not decode file names
            form.add_field("data", io.BytesIO(files[name]), filename=name)
            async with self.app["http"].post(f"http://{host}/upload", data=form) as response:
                if response.status != 200:
                    raise Failed(f"The controller refused {name}: {plain(await response.text(errors='replace'))}")
        after = await self.restarted(job, host, before)
        job.step = f"Restored. Running WLED {after['ver']}" + (
            "" if firmware else ". The backup has no firmware, so that did not change"
        )

    # --- The offer in WLED's interface ---------------------------------------------------------

    async def offer(self, device, asked: bool = False) -> dict:
        """Whether to suggest Better WLED's firmware for a controller, and what to say.

        When someone asked for it, the answer is an offer or the reason why there is none.
        """
        await self.check_release(force=asked and not self.data["release"].get("tag"))
        tag = self.data["release"].get("tag")
        info = await self.info(device.host)
        mac, version = str(info["mac"]).lower(), str(info["ver"])
        dismissed = self.data["dismissed"].get(mac)
        key = self.key(mac)
        if not tag:
            return {"reason": "Better WLED could not get WLED's latest version from GitHub. Check Home Assistant's "
                              "internet connection and try again."} if asked else {}
        if any(j.device == key and j.state in ("waiting", "running") and not j.auto for j in self.jobs):
            return {"reason": "Better WLED is already working on this controller. See the Firmware page."} if asked else {}
        if not asked and (new := self.greeting(key, info)):
            return new
        older = version_key(version) < version_key(tag)
        better = str(info.get("better", ""))
        better_older = version_key(better) < version_key(BETTER_VERSION)
        if str(info.get("repo", "")).lower() != OWN_BUILD:
            if version_key(version) > version_key(tag):
                # A beta or a build of their own; do not suggest going back.
                return {"reason": f"{device.name} runs WLED {version}, which is newer than the latest release, "
                                  f"{tag.removeprefix('v')}. Better WLED only builds releases."} if asked else {}
            kind = "install"
        elif older:
            kind = "update"
        elif better_older:
            kind = "better"  # WLED itself stays at its version
        else:
            return {"reason": f"{device.name} is up to date: WLED {version} with Better WLED {better}."} if asked else {}
        if not asked and self.declined(dismissed, kind, [tag, BETTER_VERSION]):
            return {}
        ssid, wifi_needed = self.data["wifi"]["ssid"], not self.data["wifi"]["ssid"]
        if known := self.data["devices"].get(key):
            wifi_needed = not self.wifi(known)["ssid"]
        if wifi_needed:
            try:
                async with self.app["http"].get(f"http://{device.host}/json/cfg") as response:
                    ssid = sync.loads(await response.read())["nw"]["ins"][0]["ssid"]
            except (*NETWORK_ERRORS, IndexError, TypeError):
                ssid = ""
        return {
            "failed": next((j.step for j in self.jobs if j.device == key and j.state == "failed"), ""),
            "kind": kind, "better_now": better, "better": BETTER_VERSION, "better_update": better_older, "mac": mac, "name": device.name, "version": version,
            "latest": tag.removeprefix("v"), "ssid": ssid, "wifi_needed": wifi_needed,
            "board": known["board"] if known else self.board_for(str(info.get("release", ""))),
        }

    def greeting(self, key: str, info: dict) -> dict:
        """For the first time a controller with Better WLED is opened: what to do next."""
        device = self.data["devices"].get(key)
        if not device or key in self.data["greeted"] or str(info.get("repo", "")).lower() != OWN_BUILD:
            return {}
        if self.sync.status.get(device["mac"], {}).get("config") in sync.WITHOUT_PINS:
            return {}  # Install Mode, or something is wrong first
        return {
            "kind": "welcome", "device": key, "name": device["name"], "leds": bool(info["leds"]["count"]),
            "template": layouts.LAYOUTS[device["layout"]]["name"] if device["layout"] else "",
            "usermods": [usermods.USERMODS.get(name, (name,))[0] for name in device["usermods"].split()],
        }

    @staticmethod
    def declined(dismissed, kind: str, versions: list[str]) -> bool:
        """Whether someone chose not to see this offer. A newer version is offered again."""
        if not isinstance(dismissed, dict):  # from before 1.22.0; then "never" also hid all later updates
            return dismissed == "never" and kind == "install"
        if kind == "install" and dismissed["never"]:
            return True
        return dismissed["versions"] == versions and (dismissed["never"] or time.time() - dismissed["at"] < NOT_NOW)

    def board_for(self, release: str) -> str | None:
        boards = self.data["release"].get("boards", [])
        return next((board["id"] for board in boards if board["release"] == release), None)

    async def update_all(self, keep: bool = False, first: str = "") -> str:
        """Update every controller with Better WLED that is behind, one after another. first: is being updated already.

        keep: only Better WLED, so that each stays on its WLED version.
        """
        tag, started, skipped = self.data["release"].get("tag", ""), [], []
        for controller in sorted(await self.controllers(), key=lambda c: c["name"].lower()):
            key = self.key(controller["mac"])
            behind = version_key(controller["better"]) < version_key(BETTER_VERSION) or (
                tag and not keep and version_key(controller["version"]) < version_key(tag))
            if not controller["ours"] or not behind or key == first:
                continue
            try:
                await self.unlock(controller["host"], controller["mac"])
                await self.upgrade(controller["mac"], None, keep, batch=True)
                started.append(controller["name"])
            except (Invalid, PinNeeded, *NETWORK_ERRORS) as err:
                skipped.append(f"{controller['name']} ({sync.brief(err)})")
        for mac in sorted(self.ring.lost):  # by ESP-NOW
            info, key = self.ring.info(mac), self.key(mac)
            behind = info and (version_key(str(info.get("better", ""))) < version_key(BETTER_VERSION) or (
                tag and not keep and version_key(str(info["ver"])) < version_key(tag)))
            if behind and key in self.data["devices"] and key != first and self.ring.uses(mac):
                name = self.data["devices"][key]["name"]
                try:
                    self.queue(key, "update", keep, batch=True)
                    started.append(name)
                except Invalid as err:
                    skipped.append(f"{name} ({err})")
        self.save()
        if not started and not skipped:
            return "" if first else "All controllers are up to date."
        return " ".join(filter(None, [
            started and f"{'Then' if first else 'Updating'} {', '.join(started)}{', one after another' if started[1:] else ''}.",
            skipped and f"Not included: {', '.join(skipped)}."]))

    async def upgrade(self, mac: str, wifi: dict | None, keep: bool = False, batch: bool = False) -> str:
        """Take a controller from the offer to a running update."""
        key = self.key(mac)
        controller = next((c for c in await self.controllers() if c["mac"] == mac), None)
        if controller is None:
            raise Invalid("The controller is not responding.")
        if wifi:
            wifi = clean_wifi(wifi, self.data["wifi"])
            if not wifi["ssid"]:
                raise Invalid("Enter the network name.")
            self.data["wifi"] = wifi
        if key == mac:
            board = self.board_for(controller["release"])
            if not board:
                raise Invalid("Choose the board first.")
            names = {device["name"] for device in self.data["devices"].values()}
            name = controller["name"].encode()[:26].decode(errors="ignore").strip() or "WLED"
            if name in names:
                name = f"{name} {mac[-4:]}"
            try:
                async with self.app["http"].get(f"http://{controller['host']}/json/cfg") as response:
                    chosen = uses_audio(sync.loads(await response.read()))
            except (*NETWORK_ERRORS, TypeError):
                chosen = ""
            fits = next(b for b in self.data["release"]["boards"] if b["id"] == board).get("audio")
            device = clean_device({"name": name, "board": board, "mac": mac, "usermods": chosen if fits else ""}, {})
            if not self.wifi(device)["ssid"]:
                raise Invalid("Enter your Wi-Fi details.")
            key = secrets.token_hex(4)
            self.data["devices"][key] = device
        self.queue(key, "update", keep, batch)
        return key


def uses_audio(settings: dict) -> str:
    """AudioReactive, if a controller with these settings uses it."""
    about = (settings.get("um") or {}).get("AudioReactive") if isinstance(settings.get("um") or {}, dict) else None
    return usermods.READY if isinstance(about, dict) and about.get("enabled") is True else ""


def label(labels: list[dict], mac: str, host: str) -> str:
    """The name a controller got in the dropdown. The address only counts while a MAC address is not known."""
    for entry in labels:
        if entry["mac"] == mac if entry["mac"] and mac else entry["host"] == host:
            return entry["name"]
    return ""


def prune_backups() -> None:
    """Keep only the latest of each controller."""
    by_mac = collections.defaultdict(list)
    for path in sorted((DATA / "backups").glob("*.zip")):
        by_mac[path.stem[:12]].append(path)
    for paths in by_mac.values():
        for old in paths[:-KEEP_BACKUPS]:
            old.unlink()


def chip_name(info: dict) -> str:
    chip = str(info.get("arch", "")).upper()
    # The classic chip is reported as "esp32" or by model, such as "ESP32-D0WDQ6".
    return "ESP32" if re.match(r"ESP32-(D|U|PICO|S0)", chip) else chip


def plain(page: str) -> str:
    page = re.sub(r"<(script|style|title).*?</\1>|<[^>]+>", " ", page, flags=re.S)
    return " ".join(page.split())[:200]


def memory() -> int:
    """What is free on the whole machine, including what caches would give back."""
    for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES")


def starved() -> bool:
    """Whether the machine spends much of its time waiting for memory (swapping)."""
    try:
        text = pathlib.Path("/proc/pressure/memory").read_text()
        return float(re.search(r"full avg10=([\d.]+)", text)[1]) > 25
    except (OSError, TypeError, ValueError):
        return False  # not every machine measures it


# --- Web --------------------------------------------------------------------------------------

async def show_page(request: web.Request) -> web.Response:
    return web.Response(
        text=(HERE / "firmware.html").read_text(),
        content_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


async def show_style(request: web.Request) -> web.Response:
    """WLED's own style, from its newest version here, so that these pages look the same."""
    newest = max((HERE / "ui").glob("*/style.css"), key=lambda path: version_key(path.parent.name))
    return web.FileResponse(newest, headers={"Cache-Control": "no-cache"})


async def get_state(request: web.Request) -> web.Response:
    return web.json_response(await request.app["firmware"].state())


async def get_jobs(request: web.Request) -> web.Response:
    return web.json_response(request.app["firmware"].public_jobs())


async def get_offer(request: web.Request) -> web.Response:
    device = request.app["devices"].get(request.match_info["id"])
    if device is None:
        raise web.HTTPNotFound
    try:
        return web.json_response(await request.app["firmware"].offer(device, "asked" in request.query))
    except NETWORK_ERRORS as err:
        log.warning("Could not check %s for an offer: %r", device.name, err)
        return web.json_response({"reason": f"{device.name} is not responding."} if "asked" in request.query else {})


async def get_backup(request: web.Request) -> web.StreamResponse:
    try:
        path = request.app["firmware"].backup_path(request.match_info["id"])
    except Invalid:
        raise web.HTTPNotFound from None
    return web.FileResponse(path, headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="WLED_backup_{path.name}"',
    })


async def get_log(request: web.Request) -> web.Response:
    for job in request.app["firmware"].jobs:
        if job.device == request.match_info["id"]:
            if "after" in request.query:
                after = request.query["after"]
                return web.json_response(job.news(request.query.get("job", ""), int(after) if after.isdecimal() else 0))
            return web.Response(text="\n".join(job.log))
    raise web.HTTPNotFound


async def change(request: web.Request) -> web.Response:
    """All changes. JSON only, which other websites cannot send."""
    firmware: Firmware = request.app["firmware"]
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType
    action, device_id = request.match_info["action"], request.match_info.get("id")
    devices = firmware.data["devices"]
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise Invalid("Unexpected request.")
        # These are about a controller or a backup; all others about a device in the list.
        if action == "export-key":
            key = trust.load_private(firmware.data["keys"][0])
            return web.json_response(
                {"key": trust.private_text(key, str(body.get("passphrase") or ""))},
                headers={"Cache-Control": "no-store"},
            )
        if action == "take":
            if device_id:  # from a controller on the network
                controller = next((c for c in await firmware.controllers() if c["mac"] == device_id), None)
                if not controller:
                    raise Invalid("The controller is not responding.")
                await firmware.unlock(controller["host"], device_id, str(body.get("pin") or ""))
                same = body.get("same") is True
                async with firmware.app["http"].get(f"http://{controller['host']}/json/cfg") as response:
                    response.raise_for_status()
                    settings = await response.read()
                files = {**await firmware.sync.read(controller["host"]), "cfg.json": settings}
            else:  # read over USB by the browser
                same = True
                files = {str(name): base64.b64decode(content) for name, content in body["files"].items()}
            return web.json_response(firmware.take(files, same), headers={"Cache-Control": "no-store"})
        if action in ("import-key", "extra-key"):
            before = firmware.data["keys"][0], firmware.data["extra_key"]
            firmware.import_key(body) if action == "import-key" else firmware.set_extra_key(body)
            if (firmware.data["keys"][0], firmware.data["extra_key"]) != before:
                firmware.mark("keys")
        elif action == "reflash" and device_id is None:
            return web.json_response({"message": await firmware.reflash()})
        elif action == "update-all" and device_id is None:
            return web.json_response({"message": await firmware.update_all()})
        elif action in ("upgrade", "backup", "dismiss") and re.fullmatch(r"[0-9a-f]{12}", device_id or ""):
            mac = device_id
            if action != "dismiss":
                await firmware.unlock_for(mac, body.get("pin"))
            if action == "upgrade":
                keep, everyone = body.get("keep") is True, body.get("all") is True
                device_id = await firmware.upgrade(mac, body.get("wifi"), keep, batch=everyone)
                if everyone:
                    message = await firmware.update_all(keep, first=device_id)
                    return web.json_response({"id": device_id, "message": message})
            elif action == "backup":
                device_id = firmware.key(mac)
                name = next(
                    (c["name"] for c in await firmware.controllers() if c["mac"] == mac), None
                )
                if name is None:
                    raise Invalid("The controller is not responding.")
                firmware.add_job(device_id, name, "backup")
            else:
                firmware.data["dismissed"][mac] = {
                    "at": time.time(), "never": body.get("never") is True,
                    "versions": [firmware.data["release"].get("tag"), BETTER_VERSION]}
        elif action == "restore" and device_id:
            path = firmware.backup_path(device_id)
            await firmware.unlock_for(path.stem[:12], body.get("pin"))
            backup_id, device_id = device_id, firmware.key(path.stem[:12])
            with zipfile.ZipFile(path) as archive:
                name = json.loads(archive.read("backup.json"))["name"]
            firmware.add_job(device_id, name, "restore", backup_id)
        elif action == "forget" and device_id:
            firmware.backup_path(device_id).unlink()
        elif action == "cancel" and device_id:
            await firmware.cancel(device_id)
        elif action == "clear-removed" and device_id is None:
            firmware.data["cleared"] = list(firmware.data["hidden"])
        elif action == "found" and device_id in devices:
            message = await firmware.found(device_id, body.get("mac"), str(body.get("host")))
            return web.json_response({"message": message})
        elif action in ("restart", "reset_gpio") and device_id in devices:
            await firmware.recover(device_id, reset=action == "reset_gpio")
        elif action == "voltage" and device_id in devices:
            await firmware.measure(device_id)
        elif action == "powered" and device_id in devices:
            try:
                waiting = await firmware.powered(device_id)
            except NETWORK_ERRORS:
                waiting = "Waiting for it to connect to your WiFi…"
            return web.json_response({"message": waiting})
        elif action == "add" and device_id is None:
            message = await firmware.add_controller(body.get("host"))
            await firmware.refresh_devices(firmware.app)
            return web.json_response({"message": message})
        elif action == "rename" and device_id:
            await firmware.refresh_devices(firmware.app)
            listed = firmware.app["devices"]
            if not (device := listed.get(device_id)):
                raise Invalid("This controller is no longer in the list.")
            name = text(body, "name", "Name", 0, 32).strip()
            if any(name == other.name for other in listed.values() if other is not device and not other.hidden):
                raise Invalid("Another controller already has this name.")
            firmware.rename("" if name == device.own_name else name, device.mac, device.host)
        elif action == "route" and device_id:  # WiFi or ESP-NOW
            if not (device := firmware.app["devices"].get(device_id)):
                raise Invalid("This controller is no longer in the list.")
            if (by_ring := body.get("ring") is True) and not firmware.ring.ways(device.mac):
                raise Invalid("No other controller hears it by ESP-NOW now. Both need firmware with ESP-NOW Ring, and one of them good WiFi.")
            firmware.ring.choose(device.mac, by_ring)
        elif action in ("show", "hide", "integrate") and device_id:
            await firmware.refresh_devices(firmware.app)
            if not (device := firmware.app["devices"].get(device_id)):
                raise Invalid("This controller is no longer in the list.")
            if action == "integrate":
                return web.json_response({"message": await firmware.add_controller(device.host)})
            firmware.show(device, action == "show")
        elif action == "espnow" and device_id:
            controller = next((c for c in await firmware.controllers() if c["id"] == device_id and c["ours"]), None)
            if not controller:
                raise Invalid("The controller is not responding.")
            change = {"espnow": body.get("on") is True}
            if link := body.get("link"):
                if not re.fullmatch(r"[0-9a-fA-F]{12}", str(link)):
                    raise Invalid("Unexpected request.")
                change["linked_remote"] = [link]
            await firmware.unlock(controller["host"], controller["mac"], str(body.get("pin") or ""))
            await firmware.configure(controller["host"], {"nw": change})
            await firmware.restart(controller["host"])
        elif device_id is not None and device_id not in devices:
            raise Invalid("This device no longer exists.")
        elif action == "welcomed" and device_id is None:
            firmware.data["welcomed"] = True
        elif action == "wifi" and device_id is None:
            firmware.set_global(body)
        elif action == "time" and device_id is None:
            firmware.data["common"]["time"] = clean_time(body)
            await firmware.share()
        elif action == "ui" and device_id is None:
            look = str(body.get("look"))
            if not isinstance(json.loads(look), dict):
                raise Invalid("Unexpected request.")
            look_file("look.json").parent.mkdir(exist_ok=True)
            look_file("look.json").write_text(look)
            if "advanced" in body:
                firmware.data["advanced"] = body["advanced"] is True
            if "simple" in body:
                firmware.data["common"]["simple"] = body["simple"] is True
                await firmware.share()
        elif action == "home" and device_id is None:
            address = text(body, "address", "Address", 1, 64).strip().lower()
            if not re.fullmatch(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*)?", address):
                raise Invalid("Address must be an IP address or a host name, without http:// or a port.")
            before = firmware.sync.home()
            firmware.data["address"] = address
            if firmware.sync.home() != before:
                firmware.mark("home")
        elif action == "save":
            old = devices.get(device_id, {})
            taken = firmware.taken.get(str(body.get("take") or ""))
            if taken and not old:
                old = {"wifi": taken["wifi"], "ap_password": taken["hotspot"]}
            device = clean_device(body, old)
            joins = body.get("ring") is True and not device["espnow"]
            if "ring" in body and not device["espnow"] and (joins or firmware.ring.on):
                device["ring"] = joins  # while it is off for all, not ticked does not mean never
            common = firmware.data["wifi"]
            if device["wifi"]["ssid"] == common["ssid"] and device["wifi"]["password"] in ("", common["password"]):
                device["wifi"] = {"ssid": "", "password": ""}
            if any(d["mac"] and d["mac"] == device["mac"] for i, d in devices.items() if i != device_id):
                raise Invalid("This device is in the list already. Choose Edit there.")
            if any(d["name"] == device["name"] for i, d in devices.items() if i != device_id):
                raise Invalid("Another device already has this name.")
            if device["ip"] and any(d.get("ip") == device["ip"] for i, d in devices.items() if i != device_id):
                raise Invalid("Another device already has this static IP.")
            pins = layouts.settings(device["layout"]) if device["layout"] and body.get("pins") is True else None
            wanted = None
            if body.get("flash") is True:  # it is updated next, over the network
                before, was = devices.get(device_id, {}), body.get("was") or {}
                wanted = {"pins": bool(pins), "old": {key: value for key, value in before.items() if key not in ("layout", "board")} or {
                    key: str(was[key]) for key in ("name", "hostname") if key in was}}
                pins = None
            if device_id and not wanted and body.get("usb") is not True:
                try:
                    if (pin := body.get("new_pin")) is not None:
                        controller = next((c for c in await firmware.controllers() if c["mac"] == device["mac"] and c["ours"]), None)
                        if not controller:
                            raise Invalid("The controller must be on to change its PIN.")
                        await firmware.unlock(controller["host"], device["mac"], str(body.get("pin") or ""))
                        await firmware.set_pin(controller, str(pin))
                        body["pin"] = ""  # it is open now, and the old one is no longer right
                    if await firmware.apply(devices[device_id], device, str(body.get("pin") or ""), pins):
                        pins = None
                except PinNeeded:
                    raise
                except NETWORK_ERRORS as err:
                    raise Invalid("The controller did not take the changes, so nothing was saved. Try again.") from err
            if device["wifi"]["ssid"] and not common["ssid"]:  # the first one is everyone's
                firmware.data["wifi"], device["wifi"] = device["wifi"], {"ssid": "", "password": ""}
            device_id = device_id or secrets.token_hex(4)
            if taken:
                await asyncio.to_thread(firmware.give, taken, device_id, device)
            if device["mac"] and old.get("name", device["name"]) != device["name"]:  # the dropdown follows
                firmware.rename(device["name"], device["mac"], "")
            devices[device_id] = device
            if joins and not firmware.ring.on:
                firmware.data["ring"]["on"] = True
                firmware.mark("ring", lambda other: other is not device and ring.wants(other))
            if old.get("mac") and ring.wants(old) != ring.wants(device) and firmware.ring.on and not wanted and body.get("usb") is not True:
                firmware.mark("ring", lambda other: other is device)
            if wanted:
                if earlier := firmware.data["wanted"].get(device_id):  # the last try failed
                    wanted = {"pins": wanted["pins"] or earlier["pins"], "old": earlier["old"]}
                firmware.data["wanted"][device_id] = wanted
            if pins:
                firmware.sync.with_pins(device_id, device, pins)
                if firmware.sync.status.get(device["mac"], {}).get("config") in sync.WITHOUT_PINS and body.get("usb") is not True:
                    await firmware.recover(device_id, False)
        elif action == "delete" and device_id:
            await firmware.cancel(device_id)
            firmware.jobs = [
                j for j in firmware.jobs if j.device != device_id or j is firmware_running(firmware)
            ]
            del devices[device_id]
            firmware.data["greeted"] = [other for other in firmware.data["greeted"] if other != device_id]
            firmware.data["wanted"].pop(device_id, None)
            firmware.data["unsent"].pop(device_id, None)
            firmware.sync.store.delete(device_id)
            shutil.rmtree(firmware.cache / "images" / device_id, ignore_errors=True)
        elif action == "greeted" and device_id:
            firmware.data["greeted"] = sorted({*firmware.data["greeted"], device_id})
        elif action in ("build", "update") and device_id:
            if action == "update":
                await firmware.unlock_for(devices[device_id]["mac"], body.get("pin"))
            elif re.fullmatch(r"[0-9a-f]{12}", mac := str(body.get("mac") or "")):  # plugged in; maybe a new board
                if other := next((d for i, d in devices.items() if d["mac"] == mac and i != device_id), None):
                    raise Invalid(f"The device you connected is {other['name']}.")
                devices[device_id]["mac"] = mac
                firmware.unhide(mac)
                # Someone who installs it again wants it in Home Assistant, also if it was once removed there.
                firmware.data["added"] = [e for e in firmware.data["added"] if e["mac"] != mac or e["pending"]]
            firmware.queue(device_id, action, body.get("keep") is True)
        elif action == "check" and device_id is None:
            await firmware.check_release(force=True)
        else:
            raise web.HTTPNotFound
    except PinNeeded as err:
        return web.json_response({"error": str(err), "pin": True}, status=400)
    except (Invalid, trust.BadKey, AttributeError, KeyError, TypeError, ValueError, aiohttp.ClientError, TimeoutError) as err:
        message = (str(err) if isinstance(err, (Invalid, trust.BadKey))
                   else "The controller is not responding. Try again." if isinstance(err, (aiohttp.ClientError, TimeoutError))
                   else "Unexpected request.")
        return web.json_response({"error": message}, status=400)
    firmware.save()
    return web.json_response({"id": device_id})


def firmware_running(firmware: Firmware) -> Job | None:
    return next((job for job in firmware.jobs if job.state == "running"), None)


async def put_look(request: web.Request) -> web.Response:
    """A file from WLED's User Interface page, for all controllers with Better WLED."""
    content = await request.read()
    if len(content) > 1024**2:
        return web.json_response({"error": "The file is too large. It can be up to 1 MB."}, status=400)
    file = look_file(request.match_info["name"])
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(content)
    return web.json_response({})


LOOK_JS = """(() => {
  const own = window.localStorage, address = document.currentScript.src.replace(/look\\.js.*/, "ui");
  let look = %s;
  const save = () => fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ look }) }).catch(() => {});
  Object.defineProperty(window, "localStorage", { configurable: true, value: {
    getItem: (name) => name === "wledUiCfg" ? look : own.getItem(name),
    // WLED writes it at every start, and when someone changes it there, such as to light mode.
    setItem: (name, value) => { if (name !== "wledUiCfg") own.setItem(name, value); else if (value !== look) { look = value; save(); } },
    removeItem: (name) => own.removeItem(name),
  } });
})();"""


# WLED turns its PC Mode, here called Advanced Mode, on at its start if this says so.
ALWAYS_ADVANCED_JS = """
(() => {
  window.betterAdvanced = true;
  localStorage.setItem("pcm", "true");
  document.head.append(Object.assign(document.createElement("style"), { textContent: "#buttonPcm { display: none !important; }" }));
})();"""


async def get_look(request: web.Request) -> web.Response:
    """Runs before WLED's interface, which reads its look from the browser's storage. The one kept here wins."""
    script = ""
    if (file := look_file("look.json")).exists():
        script = LOOK_JS % json.dumps(file.read_text()).replace("<", "\\u003c")
    if request.app["firmware"].data["advanced"]:
        script += ALWAYS_ADVANCED_JS
    return web.Response(text=script, content_type="application/javascript", headers={"Cache-Control": "no-cache"})


async def get_file(request: web.Request) -> web.StreamResponse:
    firmware: Firmware = request.app["firmware"]
    device_id, name = request.match_info["id"], request.match_info["file"]
    device, image = firmware.data["devices"].get(device_id), firmware.image(device_id)
    if not device or not image:
        raise web.HTTPNotFound
    headers = {"Cache-Control": "no-store"}
    safe = re.sub(r"[^A-Za-z0-9]+", "-", device["name"]).strip("-") or "device"
    headers["Content-Disposition"] = f'attachment; filename="WLED_{image["version"]}_{safe}_{name}"'
    if name == "factory.bin" and "install_mode" in request.query:
        return web.Response(body=await asyncio.to_thread(firmware.with_install_mode, device_id), headers=headers)
    return web.FileResponse(firmware.cache / "images" / device_id / name, headers=headers)


def setup(app: web.Application, refresh_devices) -> None:
    async def background(app: web.Application):
        app["firmware"] = firmware = Firmware(app, refresh_devices)
        await asyncio.to_thread(prune_backups)
        await firmware.sync.detect()
        serving = firmware.sync.serve(app)
        await anext(serving)
        tasks = [asyncio.create_task(firmware.work()), asyncio.create_task(firmware.check_regularly()),
                 asyncio.create_task(firmware.ring.watch())]
        yield
        tasks += firmware.locating.values()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if firmware.running:
            await asyncio.gather(firmware.running, return_exceptions=True)
        await anext(serving, None)

    app.cleanup_ctx.append(background)
    app.router.add_get("/firmware/", show_page)
    app.router.add_get("/firmware/state", get_state)
    app.router.add_get("/firmware/style.css", show_style)
    app.router.add_get("/firmware/jobs", get_jobs)
    app.router.add_get("/firmware/log/{id}", get_log)
    app.router.add_get("/firmware/offer/{id}", get_offer)
    app.router.add_get(r"/firmware/backups/{id:[\w-]+}.zip", get_backup)
    app.router.add_get(r"/firmware/files/{id:\w+}/{file:factory\.bin|firmware\.bin}", get_file)
    app.router.add_post(r"/firmware/{action:[\w-]+}", change)
    app.router.add_post(r"/firmware/{action:\w+}/{id:[\w-]+}", change)
    app.router.add_get("/firmware/look.js", get_look)
    app.router.add_post(r"/firmware/look/{name:skin\.css|holidays\.json}", put_look)
    app.router.add_static("/firmware/usb", HERE / "usb")
