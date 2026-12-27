"""A stand-in for a WLED controller: enough of its API to load the real interface."""

import copy
import json
import re

import secrets

from aiohttp import WSMsgType, web
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

import trust

SEGMENT = {
    "id": 0, "start": 0, "stop": 30, "len": 30, "grp": 1, "spc": 0, "of": 0, "on": True,
    "frz": False, "bri": 255, "cct": 127, "set": 0, "col": [[255, 160, 0], [0, 0, 0], [0, 0, 0]],
    "fx": 0, "sx": 128, "ix": 128, "pal": 0, "c1": 128, "c2": 128, "c3": 16, "sel": True,
    "rev": False, "mi": False, "o1": False, "o2": False, "o3": False, "si": 0, "m12": 0, "bm": 0,
}
STATE = {
    "on": True, "bri": 128, "transition": 7, "bs": 0, "ps": -1, "pl": -1, "ledmap": 0,
    "nl": {"on": False, "dur": 60, "mode": 1, "tbri": 0, "rem": -1},
    "udpn": {"send": False, "recv": True, "sgrp": 1, "rgrp": 1}, "lor": 0, "mainseg": 0,
    "seg": [SEGMENT],
}


def firmware_in(body: bytes) -> bytes:
    return body.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 2 if body.endswith(b"--") else 1)[0]


class FakeWLED:
    def __init__(self, name: str, version: str = "16.1.0") -> None:
        self.state = copy.deepcopy(STATE)
        self.info = {
            "ver": version, "vid": 2612240, "cn": "Test", "release": "ESP32", "name": name,
            "leds": {"count": 30, "pwr": 0, "fps": 0, "maxpwr": 0, "maxseg": 32, "bootps": 0,
                     "seglc": [1], "lc": 1, "rgbw": False, "wv": 0, "cct": 0},
            "str": False, "udpport": 21324, "simplifiedui": False, "live": False, "liveseg": -1,
            "lm": "", "lip": "", "ws": 0, "fxcount": 2, "palcount": 2, "cpalcount": 0,
            "maps": [{"id": 0}], "wifi": {"bssid": "", "rssi": -50, "signal": 100, "channel": 1},
            "fs": {"u": 8, "t": 983, "pmt": 1}, "ndc": 0, "arch": "esp32", "core": "", "clock": 240,
            "flash": 4, "lwip": 0, "freeheap": 200000, "uptime": 100, "time": "", "u": {},
            "opt": 79, "brand": "WLED", "product": "FOSS", "mac": "aabbccddeeff", "ip": "",
        }
        self.files = {
            "cfg.json": b'{"id": {"name": "%s"}}' % name.encode(),
            "presets.json": json.dumps(
                {"0": {}, "1": {"n": f"Preset of {name}", "on": True}}
            ).encode(),
        }
        self.pin = ""
        self.security = {"SU"}
        self.scripts = {}  # what /settings/s.js fills in, by page
        self.wifi_works = True  # whether it finds a WiFi it is told to use
        self.gone = False
        self.locked = False
        self.update_locked = False
        self.other_network = False
        self.log = None  # what /better/log answers: the first line, and the others
        self.volts = None  # its answers while it measures; none: it cannot
        self.keys = []  # the public keys its firmware trusts; none: regular WLED
        self.challenge = ""
        self.device = self.revision = ""  # as built in, and of the configuration it has
        self.started = "none"
        self.requests: list[tuple[str, dict, bytes]] = []
        self.sockets: set[web.WebSocketResponse] = set()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        path = request.path
        if self.gone:
            request.transport.abort()
            return web.Response()
        if path == "/ws":
            return await self.live(request)
        body = await request.read()
        self.requests.append((f"{request.method} {request.path_qs}", dict(request.headers), body))
        headers = {"Access-Control-Allow-Origin": "*"}
        if path.startswith("/json"):
            if request.method == "POST" and path == "/json/cfg":
                if self.locked:
                    return web.json_response({"error": 1}, status=401)
                self.configure(await request.json())
                return web.json_response({"success": True})
            if request.method == "POST":
                self.update(await request.json())
            what = path.removeprefix("/json").strip("/")
            preset = {"m": 0, "p": {"0": [[0, 255, 0, 0], [255, 0, 0, 255]], "1": ["r"]}}
            answers = {
                "info": self.info, "state": self.state, "eff": ["Solid", "Blink"],
                "effects": ["Solid", "Blink"], "pal": ["Default", "Random"],
                "palettes": ["Default", "Random"], "fxdata": ["", "!,!;!,!;!;01"], "palx": preset,
                "nodes": {"nodes": []}, "pins": {"pins": []},
            }
            answers["cfg"] = self.config
            if what == "cfg" and self.raw_config:
                return web.Response(body=self.raw_config, content_type="application/json")
            both = {"state": self.state, "info": self.info}
            return web.json_response(answers.get(what, both), headers=headers)
        if path[1:] in self.files:
            return web.Response(body=self.files[path[1:]], content_type="application/json")
        if path == "/skin.css":
            return web.Response(text="", content_type="text/css")
        if path == "/settings/s.js":
            if self.locked and request.query["p"] != "0":
                return web.Response(status=401, text="alert('PIN incorrect.');")
            values = self.scripts.get(request.query["p"], "")
            if request.query["p"] in ("6", "10") and self.pin:
                values += 'd.Sf.PIN.value="0000";'
            if request.query["p"] == "6":
                values += "".join(f"d.Sf.{name}.checked=1;" for name in sorted(self.security))
            return web.Response(
                text="function GetV(){var d=document;%s}//top.location" % values, content_type="application/javascript"
            )
        if path == "/settings/lock":
            self.locked = bool(self.pin)
            return self.message("Settings locked")
        if path.startswith("/settings") and request.method == "POST":
            if self.locked:
                self.locked = body.decode() != f"PIN={self.pin}"
                return self.message("PIN accepted")
            if path == "/settings/sec":
                form = await request.post()
                self.security = {name for name in ("NO", "OW", "AO", "SU") if name in form}
                if form.get("PIN") != "0000":
                    self.pin = form.get("PIN", self.pin)
                return self.message("Settings saved.", "RP")
            self.files.setdefault("cfg.json", json.dumps(self.config).encode())
            return self.message("Settings saved.", "RP")
        if path == "/reset":
            return self.message("Rebooting now...", "RP")
        if path == "/update" and self.locked:
            page = self.message("Please enter settings PIN code")
            page.set_status(401)
            return page
        if path == "/update" and self.update_locked:
            page = self.message("Access Denied<br>Please unlock OTA in security settings!")
            page.set_status(401)
            return page
        if path == "/update" and request.method == "POST" and self.other_network:
            page = self.message("Access Denied<br>Client is not on local subnet.")
            page.set_status(401)
            return page
        if path == "/better/trust" and self.keys:
            self.challenge = secrets.token_hex(16)
            known = {"device": self.device, "home": "192.0.2.1", "config": self.started, "revision": self.revision}
            return web.json_response({"keys": [trust.key_id(key) for key in self.keys], "challenge": self.challenge,
                                      **(known if self.syncs else {})})
        if path == "/better/log" and self.log is not None:
            about, lines = self.log
            return web.Response(text=json.dumps({**about, "next": len(lines)}) + "\n" + "".join(
                f"{line}\n" for line in lines[int(request.query.get("after", 0)):]))
        if path == "/better/voltage" and self.keys:
            if self.volts is None:
                return web.Response(status=501)
            self.volts = self.volts if request.method == "POST" else self.volts[1:]
            return web.json_response({"below": self.volts[0]})
        if path == "/better/revision" and self.keys:
            revision = request.query["revision"]
            if not self.signed(request, revision.encode(), trust.REVISION):
                return web.Response(status=403)
            self.revision, self.started = revision, "home"
            return web.Response(status=204)
        if path == "/update" and request.method == "POST" and self.keys and not self.signed(request, firmware_in(body)):
            page = self.message("Update failed! The signature is not trusted.")
            page.set_status(500)
            return page
        if path == "/update" and request.method == "POST":
            self.keys = [
                key for key in self.known_keys if trust.der(key) in body
            ]
            # Restarts with the new version. Tests mark regular firmware with "OFFICIAL <version>".
            official = re.search(rb"OFFICIAL ([\d.]+)", body)
            self.info.update(
                ver=official[1].decode() if official else "16.1.0", uptime=1,
                repo="wled/WLED" if official else "better-wled/Better-WLED",
            )
            self.info.pop("better", None)
            if built := re.search(rb"BUILT ([\d.]+) BETTER ([\d.]+)", body):
                self.info.update(ver=built[1].decode(), better=built[2].decode())
            return self.message("Update successful! Rebooting...", "RP")
        if self.locked and (path == "/upload" or path == "/edit" and "func" in request.query):
            return web.Response(status=401, text="Please unlock settings using PIN code!")
        if path == "/upload":
            name, content = re.search(
                rb'filename="/?([^"%]+)".*?\r\n\r\n(.*)\r\n--', body, re.S
            ).groups()
            self.files[name.decode()] = content
            if name == b"cfg.json":
                self.info["uptime"] = 1
            return web.Response(text="File Uploaded!")
        if path == "/edit" and "func" in request.query:
            names = [*self.files, "wsec.json"]
            return web.json_response([{"name": n, "type": "file", "size": 10} for n in names])
        if path == "/" or path == "/update":
            return web.Response(
                text=f"<html><head><title>own page</title></head><body>own {path}"
                "<form action='./update'></form></body></html>", content_type="text/html",
            )
        return web.Response(status=404, text="not found")

    config = {"rev": [1, 0], "id": {"sui": True}, "um": {}, "nw": {"ins": [{"ssid": "Home"}]},
              "hw": {"led": {"ins": [{"pin": [16], "len": 60}]}}}
    raw_config = b""  # instead of config, for bytes that are not text
    syncs = True  # its firmware gets the configuration from Home Assistant
    known_keys = ()  # what tests look for in a firmware file

    def signed(self, request: web.Request, content: bytes, purpose: bytes = trust.UPDATE) -> bool:
        challenge, self.challenge = self.challenge, ""
        signature = request.query.get("signature", "")
        if not challenge or len(signature) != 128:
            return False
        message = purpose + self.info["mac"].encode() + challenge.encode() + content
        der = encode_dss_signature(int(signature[:64], 16), int(signature[64:], 16))
        for key in self.keys:
            try:
                key.verify(der, message, ec.ECDSA(hashes.SHA256()))
                return True
            except InvalidSignature:
                pass
        return False

    def message(self, text: str, then: str = "") -> web.Response:
        """WLED's msg.htm."""
        return web.Response(content_type="text/html", text=(
            '<html><head><title>WLED Message</title><script>function RS(){window.location="../settings"}'
            f'function RP(){{top.location.href="../"}}</script></head><body><h2>{text}</h2>'
            f"<script>setTimeout({then or 'Boolean'},1000)</script></body></html>"
        ))

    def configure(self, change: dict) -> None:
        """WLED keeps what is not sent, but for these two."""
        def merge(now: dict, new: dict) -> dict:
            return {**now, **{k: merge(now.get(k) or {}, v) if isinstance(v, dict) else v for k, v in new.items()}}

        self.config = merge(self.config, change)
        self.gone = not self.wifi_works and "ins" in change.get("nw", {})
        if "nw" in self.config:
            self.config["nw"]["linked_remote"] = (change.get("nw") or {}).get("linked_remote", [])
        if "light" in self.config:
            self.config["light"]["gc"] = (change.get("light") or {}).get("gc", {"bri": 1.0, "col": 2.2, "val": 2.2})

    def update(self, change: dict) -> None:
        if "pin" in change and self.pin:
            self.locked = change["pin"] != self.pin
        self.state.update({key: change[key] for key in ("on", "bri") if key in change})
        if change.get("rb"):
            self.info["uptime"] = 0

    async def live(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.sockets.add(socket)
        await socket.send_json({"state": self.state, "info": self.info})
        async for message in socket:
            if message.type is WSMsgType.TEXT:
                self.update(message.json())
                await socket.send_json({"state": self.state, "info": self.info})
            else:
                await socket.send_bytes(message.data)
        self.sockets.discard(socket)
        return socket

    def app(self) -> web.Application:
        app = web.Application(client_max_size=4 * 1024**2)
        app.router.add_route("*", "/{path:.*}", self.handle)
        return app
