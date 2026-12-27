"""One WLED interface for every controller, inside Home Assistant.

/                 opens the controller used last
/devices          the controllers in the dropdown, as JSON
/firmware/        building and installing firmware (firmware.py)
/d/<id>/...       WLED for one controller: pages come from ui/<firmware version>/ or an own build,
                  and everything else (JSON API, settings, WebSocket) from the controller
/better.js        added to WLED's main page: the list of controllers and firmware offers
/settings.js      added to WLED's settings pages for controllers with Better WLED
"""

import asyncio
import collections
import contextlib
import functools
import hashlib
import html
import json
import logging
import os
import pathlib
import re
import time
from urllib.parse import parse_qs, quote

import aiohttp
from aiohttp import WSMsgType, web
from yarl import URL

import firmware
import home

log = logging.getLogger("better_wled")

HERE = pathlib.Path(__file__).parent
OPTIONS = pathlib.Path(os.environ.get("OPTIONS_FILE", "/data/options.json"))
# Home Assistant checks who may open the app; only its Ingress proxy may talk to us.
ALLOWED_CLIENTS = {"172.30.32.2", "127.0.0.1"}
CONTROLLER_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError)

# The same addresses the firmware uses. /update is left out: regular WLED shows its own, and Better WLED's
# firmware is updated by this app.
PAGES = {
    "": "index.htm",
    "edit": "edit.htm",
    "cpal.htm": "cpal.htm",
    "pixelforge.htm": "pixelforge.htm",
    "liveview": "liveview.htm",
    "liveview2D": "liveview2D.htm",
    "settings": "settings.htm",
    **{
        f"settings/{page}": f"settings_{page}.htm"
        for page in ("wifi", "leds", "2D", "ui", "dmx", "sync", "time", "um", "sec", "pins")
    },
    **{
        prefix + file: file
        for prefix in ("", "settings/")
        for file in ("style.css", "common.js")
    },
    "iro.js": "iro.js",
    "omggif.js": "omggif.js",
}
CONTENT_TYPES = {".htm": "text/html", ".css": "text/css", ".js": "application/javascript"}

# WLED assumes it owns the whole address and window. Correct the places where that breaks.
REWRITES = [
    # After saving, messages reload the top window, which would be all of Home Assistant.
    (re.compile(r"\btop\.location"), "window.location"),
    (re.compile(r"""(["'])\.\./"""), r"\1{base}/"),
    (re.compile(r"""(["'](?:POST|GET)["'],\s*["'])/(upload|edit)(?=["'])"""), r"\1{base}/\2"),
    (re.compile(r"""\b((?:src|href|action)=["']?)/(edit\?|settings)"""), r"\1{base}/\2"),
    (re.compile(r"""(location\.href=["'])/dmxmap"""), r"\1{base}/dmxmap"),
]
# All controllers share one browser storage here (and Home Assistant's). Keep each one's cached
# presets and palettes apart; the look of the interface stays shared.
STORAGE_SHIM = """<script>(()=>{const s=window.localStorage,shared=["wledUiCfg","pcm","better-wled/selected"],
k=n=>shared.includes(n)?n:"better-wled/%s/"+n;
Object.defineProperty(window,"localStorage",{configurable:true,value:{getItem:n=>s.getItem(k(n)),
setItem:(n,v)=>s.setItem(k(n),v),removeItem:n=>s.removeItem(k(n))}})})()</script>"""


BETTER_JS = (HERE / "better.js").read_text()
BETTER_VERSION = hashlib.sha256(BETTER_JS.encode()).hexdigest()[:8]
SETTINGS_JS = (HERE / "settings.js").read_text()
SETTINGS_VERSION = hashlib.sha256(SETTINGS_JS.encode()).hexdigest()[:8]
# Controllers with Better WLED are switched with the list in the toolbar, so WLED's own list of them goes.
WITHOUT_NODES = "<style>#buttonNodes,#nodes,#info button[onclick^=toggleNodes]{display:none!important}" \
                "#namelabel{pointer-events:none}</style>"


def better_script(root: str, device_id: str = "") -> str:
    return (
        f'<script src="{root}/better.js?{BETTER_VERSION}" data-root="{root}" '
        f'data-id="{device_id}"></script>'
    )


def for_better_wled(root: str, device_id: str, file: str) -> str:
    """Added to the pages of controllers with Better WLED only: the shared look, and fewer settings."""
    added = f'<script src="{root}/firmware/look.js"></script>'
    if file == "index.htm":
        added += WITHOUT_NODES
    elif file.startswith("settings"):
        page = file.removeprefix("settings_").removesuffix(".htm")
        added += (f'<script src="{root}/settings.js?{SETTINGS_VERSION}" data-root="{root}" data-id="{device_id}" '
                  f'data-page="{page}"></script>')
    return added


def rewrite(text: str, base: str, device_id: str, is_html: bool, main: bool = False, ours: str = "") -> str:
    for pattern, replacement in REWRITES:
        text = pattern.sub(replacement.replace("{base}", base), text)
    if is_html:
        added = STORAGE_SHIM % device_id
        if ours:  # the name of the file
            added += for_better_wled(base.removesuffix(f"/d/{device_id}"), device_id, ours)
        if main:
            added += better_script(base.removesuffix(f"/d/{device_id}"), device_id)
        text = re.sub(r"<head[^>]*>", lambda m: m[0] + added, text, count=1, flags=re.I)
    return text


@functools.lru_cache(maxsize=1024)
def bundled(folder: pathlib.Path, file: str, base: str, device_id: str, ours: bool) -> tuple[str, str]:
    """A page of the bundled interface, and its ETag."""
    text = rewrite((folder / file).read_text(), base, device_id, file.endswith(".htm"),
                   file == "index.htm", file if ours else "")
    if file == "settings.htm" and not ours:  # its name is the only setting here
        root = base.removesuffix(f"/d/{device_id}")
        text = re.sub(r"<head[^>]*>", lambda m: m[0] + f'<script src="{root}/settings.js?{SETTINGS_VERSION}" '
                      f'data-root="{root}" data-id="{device_id}" data-page="regular"></script>', text, count=1, flags=re.I)
    return text, hashlib.sha256(text.encode()).hexdigest()[:16]


class Device:
    def __init__(self, name: str, host: str) -> None:
        self.name = name
        self.own_name = name  # without the one that was given in the dropdown
        self.host = host
        self.id = re.sub(r"[^A-Za-z0-9]+", "-", host).strip("-")
        self._version = ""
        self.mac = ""
        self.home = False  # in Home Assistant's WLED integration
        self.hidden = False  # taken out of the dropdown
        self.ours = False  # Better WLED's firmware, which has no pages of its own
        self._checked = float("-inf")
        self._lock = asyncio.Lock()

    async def version(self, session: aiohttp.ClientSession) -> str:
        """Firmware version, remembered briefly because one page load asks several times."""
        async with self._lock:
            if time.monotonic() - self._checked > 10:
                async with session.get(
                    f"http://{self.host}/json/info", timeout=aiohttp.ClientTimeout(total=8)
                ) as response:
                    response.raise_for_status()
                    info = firmware.sync.loads(await response.read())
                    self._version = str(info["ver"])
                    self.ours = str(info.get("repo", "")).lower() == firmware.OWN_BUILD
                self._checked = time.monotonic()
            return self._version


async def answering(app: web.Application, host: str) -> str:
    """The MAC address of the controller at an address, remembered for a minute. Empty if none answers."""
    checked, mac = app["answered"].get(host, (float("-inf"), ""))
    if time.monotonic() - checked > 60:
        try:
            async with app["http"].get(f"http://{host}/json/info", timeout=aiohttp.ClientTimeout(total=4)) as response:
                response.raise_for_status()
                mac = home.clean_mac(firmware.sync.loads(await response.read())["mac"])
        except (*CONTROLLER_ERRORS, KeyError, TypeError):
            mac = ""
        app["answered"][host] = time.monotonic(), mac
    return mac


async def settle(app: web.Application, entries: list[dict], ours: set[str]) -> list[dict]:
    """Decide between entries that contradict each other: two controllers at one address, or one at two.

    Home Assistant keeps controllers it once saw at an address, also when the router has given that to another.
    """
    macs, hosts = collections.defaultdict(set), collections.defaultdict(set)
    for entry in entries:
        if entry["mac"]:
            macs[entry["host"]].add(entry["mac"])
            hosts[entry["mac"]].add(entry["host"])
    doubtful = {host for host, there in macs.items() if len(there) > 1 or any(len(hosts[mac]) > 1 for mac in there)}
    there = dict(zip(doubtful, await asyncio.gather(*(answering(app, host) for host in doubtful)), strict=True))
    right = [e for e in entries if not e["mac"] or (there.get(e["host"]) or e["mac"]) == e["mac"]]
    return sorted(right, key=lambda e: bool(e["mac"]) and (
        2 if len(macs[e["host"]]) > 1 and e["mac"] not in ours else 1) - (there.get(e["host"]) == e["mac"]) * 2)


async def refresh_devices(app: web.Application) -> None:
    """All controllers: from the app's options, from Home Assistant, and those this app added itself."""
    options = json.loads(OPTIONS.read_text()) if OPTIONS.exists() else {}
    listed = [{"name": entry["name"], "host": entry["host"], "mac": ""} for entry in options.get("devices", [])]
    try:
        app["discovered"][:], app["nearby"][:] = await home.discover()
    except (*CONTROLLER_ERRORS, KeyError, TypeError) as err:
        log.warning("Could not get controllers from Home Assistant: %r", err)
    data = app["firmware"].data if "firmware" in app else {"added": [], "hidden": [], "devices": {}}
    names = {device["mac"]: device["name"] for device in data["devices"].values() if device["mac"]}
    added = [{**entry, "name": names.get(entry["mac"], entry["name"])} for entry in data["added"]]
    # Until Home Assistant has the new address of a controller, this app's is the right one.
    fresh, settled = [e for e in added if e["pending"]], [e for e in added if not e["pending"]]
    entries = []
    for entry in listed + fresh + app["discovered"] + settled:
        if firmware.HOST.fullmatch(entry["host"]):
            entries.append(entry)
        else:
            log.warning("Ignoring %s: %r is not a host name or IP address", entry["name"], entry["host"])
    devices, macs, taken = {}, set(), {}
    ours = {entry["mac"] for entry in added} | set(names)
    for entry in await settle(app, entries, ours):
        name, host, mac = entry["name"], entry["host"], entry["mac"]
        device = Device(name, host)
        if mac and (mac in macs or taken.setdefault(device.id, mac) != mac):
            continue
        if device.id not in devices:  # the options come first, so their name wins
            devices[device.id] = app["devices"].get(device.id, device)
            devices[device.id].name = name
        device = devices[device.id]
        device.mac = mac or device.mac
        macs.add(device.mac)
    for device in devices.values():
        device.home = any(device.host == e["host"] or device.mac and device.mac == e["mac"] and not e.get("shared") for e in app["discovered"])
        device.hidden = device.host in data["hidden"] or device.mac in data["hidden"]
        device.own_name = device.name
        device.name = firmware.label(data.get("labels", []), device.mac, device.host) or device.name
    app["devices"].clear()
    app["devices"].update(devices)


def changes_configuration(request: web.Request, path: str, body: bytes = b"") -> bool:
    """Whether a request may change what a controller keeps: settings, presets or other files."""
    if request.method == "GET":
        return path == "edit" and request.query.get("func") == "delete"
    if path.startswith("json"):
        return path.rstrip("/") == "json/cfg" or changes_presets(body)
    return path.startswith("settings") or path in ("upload", "edit")


def changes_presets(message: bytes | str) -> bool:
    return any(word in message for word in ((b"psave", b"pdel") if isinstance(message, bytes) else ("psave", "pdel")))


def base_path(request: web.Request) -> str:
    """Path under which the browser sees this app."""
    path = request.headers.get("X-Ingress-Path", "")
    return path if re.fullmatch(r"[\w/.-]*", path) else ""


def problem(request: web.Request, status: int, title: str, detail: str) -> web.Response:
    return web.Response(
        status=status,
        content_type="text/html",
        text=(HERE / "problem.html").read_text()
        .replace("{script}", better_script(base_path(request), request.match_info.get("id", "")))
        .replace("{root}", base_path(request))
        .replace("{title}", html.escape(title))
        .replace("{detail}", html.escape(detail)),
    )


async def show_index(request: web.Request) -> web.Response:
    if not request.app["firmware"].data["welcomed"]:
        raise web.HTTPSeeOther(f"{base_path(request)}/firmware/#welcome")
    return web.Response(
        text=(HERE / "index.html").read_text(),
        content_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


async def show_script(request: web.Request) -> web.Response:
    return web.Response(
        text=SETTINGS_JS if request.path.endswith("settings.js") else BETTER_JS,
        content_type="application/javascript",
        headers={"Cache-Control": "max-age=31536000, immutable"},
    )


async def list_devices(request: web.Request) -> web.Response:
    await refresh_devices(request.app)
    devices = sorted(request.app["devices"].values(), key=lambda device: device.name.lower())
    started = request.app["firmware"].sync.status  # how, such as without its GPIOs
    return web.json_response([
        {"id": device.id, "name": device.name, "ours": device.ours, "started": started.get(device.mac, {}).get("config", ""),
         "ring": request.app["firmware"].ring.button(device.mac)}
        for device in devices if not device.hidden
    ])


STATE = {"json", "json/si", "json/state", "json/info"}
# Not to be done twice, in case the first time did arrive: switch over, brighter, save a preset.
RELATIVE = re.compile(rb'"t"|"[^"]*~[^"]*"|"rb"|"psave"|"pdel"|"playlist"')


async def handle_device(request: web.Request) -> web.StreamResponse:
    """A page or answer of a controller: over the WiFi or, when it does not answer there, over ESP-NOW Ring."""
    device, ring = request.app["devices"].get(request.match_info["id"]), request.app["firmware"].ring
    if device is None or not ring.on:
        return await over_wifi(request)
    if device.mac in ring.lost:
        return await over_ring(request, device)
    path = request.match_info["path"]
    if ring.uses(device.mac) and request.method in ("GET", "POST"):  # chosen, while it is on the WiFi
        if path == "ws":
            return web.Response(status=503, text="Not over ESP-NOW")
        if path in STATE and not changes_presets(await request.read()):
            return await over_ring(request, device)
        return await over_wifi(request)
    if not ring.ways(device.mac) or request.headers.get("Upgrade") or not (path in STATE or path in PAGES and request.method == "GET"):
        return await over_wifi(request)
    twice = request.method == "GET" or not RELATIVE.search(await request.read())
    try:
        async with asyncio.timeout(3 if path in STATE and twice else None):
            response = await over_wifi(request)
    except TimeoutError:
        response = None
    if response and not (response.status == 502 and twice):
        return response
    ring.lose(device.mac)
    return await over_ring(request, device)


async def over_ring(request: web.Request, device: Device) -> web.StreamResponse:
    ring, path = request.app["firmware"].ring, request.match_info["path"]
    ways = ring.ways(device.mac)
    if not ways:
        return problem(request, 502, f"{device.name} is not responding", "It is not on the WiFi, and no other controller hears it by ESP-NOW.")
    headers = {"X-Better-Ring": quote(ways[0]["name"]), "Cache-Control": "no-store"}
    info = ring.info(device.mac)
    if path in STATE and device.mac in ring.updating:
        return web.json_response({"error": 3}, status=503, headers=headers)
    if path in STATE:
        command = await request.read() if request.method == "POST" else b""
        try:
            if any(word in command for word in (b'"psave"', b'"pdel"')):
                return web.json_response({"error": 1}, status=503, headers=headers)  # presets are saved over the WiFi
            command = firmware.sync.loads(command) if command else {}
            if path == "json/info":
                return web.json_response(info, headers=headers)
            for unused in ("v", "time"):
                command.pop(unused, None)
            state = await ring.ask(device.mac, command)
        except firmware.ring.NoWay as err:
            log.warning("%s: %s", device.name, err)
            return web.json_response({"error": 1}, status=502, headers=headers)
        except (AttributeError, ValueError):
            return web.json_response({"error": 9}, status=400, headers=headers)
        return web.json_response(state if path == "json/state" else {"state": state, "info": info}, headers=headers)
    if request.method == "GET":
        version = str(info.get("ver") or device._version)
        folder = firmware.ui_folder(version)
        if folder and path in PAGES and (path in ("", "settings", "liveview") or not path.endswith("edit") and not PAGES[path].endswith(".htm")):
            file = PAGES[path]
            text, _ = bundled(folder, file, f"{base_path(request)}/d/{device.id}", device.id, True)
            return web.Response(text=text, content_type=CONTENT_TYPES[pathlib.Path(file).suffix], headers=headers)
        if path in firmware.LOOK_FILES and (file := firmware.look_file(path)).exists():
            return web.FileResponse(file, headers={"Cache-Control": "no-cache"})
        kept = f"{path}?page={request.query['page']}" if request.query.get("page", "").isdecimal() else path
        if (content := ring.stored(device.mac, kept)) is not None:
            return web.Response(body=content, content_type="application/json", headers=headers)
        if path == "presets.json" and (content := request.app["firmware"].sync.saved_file(device.mac, path)) is not None:
            return web.Response(body=content, content_type="application/json", headers=headers)
        if path.startswith("settings") or path in PAGES:
            return problem(request, 503, "This needs the WiFi", f"{device.name} is not on the WiFi now. Until it is, ESP-NOW Ring only controls its lights.")
    return web.Response(status=503, text="Not over ESP-NOW", headers=headers)


async def over_wifi(request: web.Request) -> web.StreamResponse:
    app = request.app
    device = app["devices"].get(request.match_info["id"])
    if device is None:
        return problem(request, 404, "Unknown controller", "It is no longer in the list.")
    path = request.match_info["path"]
    base = f"{base_path(request)}/d/{device.id}"
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return await proxy_websocket(request, device, path)
    try:
        # /edit is a page without a query, and WLED's file API with one.
        if path in PAGES and not (path == "edit" and request.query):
            version = await device.version(app["http"])
            if path == "settings/sec" and device.ours and request.method == "GET":
                raise web.HTTPSeeOther(f"{base}/settings")  # all of it is done by this app
            folder = firmware.ui_folder(version)
            if folder and (folder / PAGES[path]).is_file():
                if request.method == "GET":
                    return await serve_page(request, device, folder, path, base)
                form = parse_qs((await request.read()).decode(errors="replace"))
                if form.keys() == {"PIN"}:
                    # WLED answers a PIN with its own copy of the page; load ours instead.
                    await proxy(request, device, path, base)
                    await app["firmware"].remember_pin(device.host, form["PIN"][0])
                    raise web.HTTPSeeOther(f"{base}/{path}")
            elif path == "" and device.ours:
                return problem(
                    request, 501, f"{device.name} runs WLED {version}",
                    "This app does not have the interface for that version yet. Update the app in "
                    "Home Assistant, or build firmware for this controller here.",
                )
        if path in firmware.LOOK_FILES and request.method == "GET":
            await device.version(app["http"])
            if device.ours and (file := firmware.look_file(path)).exists():
                return web.FileResponse(file, headers={"Cache-Control": "no-cache"})
        if path == "update" and request.method == "GET":
            await device.version(app["http"])
            if device.ours:
                raise web.HTTPSeeOther(f"{base_path(request)}/firmware/")
        return await proxy(request, device, path, base)
    except CONTROLLER_ERRORS as err:
        log.warning("%s (%s): %s", device.name, device.host, str(err) or "timed out")
        return problem(
            request, 502, f"{device.name} is not responding", f"No answer from {device.host}."
        )


async def serve_page(
    request: web.Request, device: Device, folder: pathlib.Path, path: str, base: str
) -> web.Response:
    file, status = PAGES[path], 200
    if path == "edit" or (path.startswith("settings/") and file.endswith(".htm")):
        # Only the controller knows whether its settings PIN has been entered.
        async with request.app["http"].get(f"http://{device.host}/settings/s.js?p=10") as response:
            if response.status == 401:
                if path == "edit":
                    return problem(request, 401, "Settings are locked", "Enter the PIN in Config first.")
                file, status = "pin.htm", 401
    text, etag = bundled(folder, file, base, device.id, device.ours)
    response = web.Response(
        status=status, text=text, content_type=CONTENT_TYPES[pathlib.Path(file).suffix]
    )
    if status == 200:
        response.headers["Cache-Control"] = "no-cache"
        response.etag = etag
        if any(tag.value == etag for tag in request.if_none_match or ()):
            return web.Response(status=304, headers=response.headers)
    response.enable_compression()
    return response


async def proxy(request: web.Request, device: Device, path: str, base: str) -> web.Response:
    # request.query_string is decoded; WLED needs exactly what the browser sent.
    query = request.rel_url.raw_query_string
    url = URL(f"http://{device.host}/{quote(path)}" + (f"?{query}" if query else ""), encoded=True)
    # Only what WLED needs. Home Assistant's cookies must not leave, and WLED would refuse
    # changes that carry Home Assistant's Origin (Ingress has already authenticated the user).
    headers = {
        name: request.headers[name]
        for name in ("Content-Type", "Accept", "If-None-Match", "Range")
        if name in request.headers
    }
    # Read first: WLED's web server cannot receive a body of unknown length.
    sent = await request.read()
    async with request.app["http"].request(
        request.method,
        url,
        data=sent or None,
        headers=headers,
        allow_redirects=False,
    ) as upstream:
        body = await upstream.read()
        if changes_configuration(request, path, sent):
            request.app["firmware"].sync.changed(device.host)
        kept = {
            name: upstream.headers[name]
            for name in (
                "Content-Type", "Content-Disposition", "Cache-Control", "ETag", "Retry-After",
            )
            if name in upstream.headers
        }
        if location := upstream.headers.get("Location"):
            kept["Location"] = base + location if location.startswith("/") else location
        content_type = upstream.content_type
        # Pages the controller makes itself, such as "Settings saved", and its own interface
        # when this app has none for its version. s.js holds settings: pass those on untouched.
        if content_type == "text/html" or (path in PAGES and path.endswith(".js")):
            text = body.decode("utf-8", errors="replace")
            body = rewrite(
                text, base, device.id, content_type == "text/html", main=path == ""
            ).encode()
        return web.Response(status=upstream.status, body=body, headers=kept)


async def proxy_websocket(request: web.Request, device: Device, path: str) -> web.WebSocketResponse:
    browser = web.WebSocketResponse(max_msg_size=0, heartbeat=30)
    await browser.prepare(request)

    ring, waiting = request.app["firmware"].ring, []  # commands without an answer yet, and since when

    async def rescue() -> None:
        """A connection to a controller that lost its WiFi stays open for minutes, and swallows all commands."""
        while not (waiting and time.monotonic() - waiting[0][0] > 2.5 and ring.ways(device.mac)):
            await asyncio.sleep(0.25)
        ring.lose(device.mac)
        for _, command in waiting[-3:]:
            if not RELATIVE.search(command.encode()):
                with contextlib.suppress(firmware.ring.NoWay, ValueError, AttributeError):
                    command = firmware.sync.loads(command.encode())
                    command.pop("v", None)
                    state = await ring.ask(device.mac, command)
                    await browser.send_json({"state": state, "info": ring.info(device.mac)})

    async def forward(source, target) -> None:
        async for message in source:
            if source is not browser:
                waiting.clear()
            elif message.type is WSMsgType.TEXT and '"v":true' in message.data:
                waiting.append((time.monotonic(), message.data))
            if message.type is WSMsgType.TEXT:
                await target.send_str(message.data)
                if source is browser and changes_presets(message.data):
                    request.app["firmware"].sync.changed(device.host)
            elif message.type is WSMsgType.BINARY:
                await target.send_bytes(message.data)

    try:
        async with request.app["ws"].ws_connect(
            f"http://{device.host}/{path}", max_msg_size=0
        ) as controller:
            tasks = [
                asyncio.create_task(forward(browser, controller)),
                asyncio.create_task(forward(controller, browser)),
                *([asyncio.create_task(rescue())] if ring.on and device.mac in ring.members() else []),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except CONTROLLER_ERRORS as err:
        log.info("Live connection to %s failed: %r", device.name, err)
    await browser.close()
    return browser


@web.middleware
async def only_ingress(request: web.Request, handler) -> web.StreamResponse:
    if request.remote not in ALLOWED_CLIENTS:
        raise web.HTTPForbidden
    return await handler(request)


async def sessions(app: web.Application):
    # Controllers handle few connections. Live connections are counted separately, so that open
    # browser tabs cannot use them all up.
    async with (
        aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit_per_host=3, force_close=True),
            timeout=aiohttp.ClientTimeout(total=120, sock_connect=8),
        ) as app["http"],
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(sock_connect=8)) as app["ws"],
    ):
        await refresh_devices(app)
        log.info("Controllers: %s", ", ".join(d.name for d in app["devices"].values()) or "none")
        yield


def create_app() -> web.Application:
    app = web.Application(middlewares=[only_ingress], client_max_size=16 * 1024**2)
    app["devices"], app["discovered"], app["nearby"], app["answered"] = {}, [], [], {}
    app.cleanup_ctx.append(sessions)
    app.router.add_get("/", show_index)
    app.router.add_get("/devices", list_devices)
    app.router.add_get("/better.js", show_script)
    app.router.add_get("/settings.js", show_script)
    firmware.setup(app, refresh_devices)
    app.router.add_route("*", "/d/{id}/{path:.*}", handle_device)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    web.run_app(create_app(), port=int(os.environ.get("PORT", "8099")), access_log=None)
