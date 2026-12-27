"""What this app asks Home Assistant: which controllers it knows, and to add one to its WLED integration."""

import collections
import os
import re

import aiohttp

HA_WEBSOCKET = os.environ.get("HA_WEBSOCKET", "ws://supervisor/core/websocket")
HA_API = os.environ.get("HA_API", "http://supervisor/core/api")
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN")
REASONS = {
    "cannot_connect": "Home Assistant could not reach the controller.",
    "invalid_response": "Home Assistant did not understand the controller's answer.",
    "unsupported_version": "Home Assistant does not support this WLED version. Update the controller first.",
}


def clean_mac(text: object) -> str:
    mac = re.sub(r"[^0-9a-f]", "", str(text).lower())
    return mac if len(mac) == 12 else ""


def host_in(url: object) -> str:
    return str(url or "").partition("://")[2].strip("/")


async def discover() -> tuple[list[dict], list[dict]]:
    """The controllers in Home Assistant's WLED integration, and those it found but that nobody added yet."""
    if not SUPERVISOR_TOKEN:
        return [], []
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session,
        session.ws_connect(HA_WEBSOCKET, max_msg_size=0) as ws,
    ):
        await ws.receive_json()
        await ws.send_json({"type": "auth", "access_token": SUPERVISOR_TOKEN})
        if (await ws.receive_json())["type"] != "auth_ok":
            raise ValueError("Home Assistant refused the connection")
        await ws.send_json({"id": 1, "type": "config/device_registry/list"})
        devices = await ws.receive_json()
        if not devices.get("success"):
            raise ValueError(f"Home Assistant did not list its devices: {devices.get('error')}")
        await ws.send_json({"id": 2, "type": "config_entries/flow/progress"})
        flows = await ws.receive_json()
    known = [entry for entry in devices["result"] if any(i[0] == "wled" for i in entry["identifiers"])]
    together = collections.Counter(one for entry in known for one in entry.get("config_entries") or [])
    added = []
    for entry in known:
        host = host_in(entry.get("configuration_url"))
        mac = next((clean_mac(i[1]) for i in entry["identifiers"] if i[0] == "wled"), None)
        if host and mac is not None:
            # An entry is for one controller. Others in it were once at its address, and are not really added.
            entries = entry.get("config_entries") or []
            added.append({"name": entry.get("name_by_user") or entry.get("name") or host, "host": host, "mac": mac,
                          "shared": bool(entries) and all(together[one] > 1 for one in entries)})
    nearby = []
    for flow in flows.get("result") or []:  # nice to have, so an error here is no problem
        about = flow.get("context") or {}
        host, mac = host_in(about.get("configuration_url")), clean_mac(about.get("unique_id"))
        if flow.get("handler") == "wled" and host and mac:
            name = (about.get("title_placeholders") or {}).get("name") or host
            nearby.append({"name": str(name), "host": host, "mac": mac})
    return added, nearby


async def add(session: aiohttp.ClientSession, host: str) -> str:
    """Add a controller to the WLED integration, or correct its address there. Returns why not, if so."""
    if not SUPERVISOR_TOKEN:
        raise ValueError("not running in Home Assistant")
    flows = f"{HA_API}/config/config_entries/flow"
    options = {"headers": {"Authorization": f"Bearer {SUPERVISOR_TOKEN}"}, "timeout": aiohttp.ClientTimeout(total=60)}
    async with session.post(flows, json={"handler": "wled"}, **options) as response:
        response.raise_for_status()
        flow = await response.json()
    if flow["type"] != "form":
        raise ValueError(f"unexpected answer: {flow['type']}")
    async with session.post(f"{flows}/{flow['flow_id']}", json={"host": host}, **options) as response:
        response.raise_for_status()
        result = await response.json()
    if result["type"] == "create_entry" or result.get("reason") == "already_configured":
        return ""
    if result["type"] == "form":  # it waits for another address
        async with session.delete(f"{flows}/{flow['flow_id']}", **options):
            pass
    reason = (result.get("errors") or {}).get("base") or result.get("reason") or "unknown"
    return REASONS.get(reason, f"Home Assistant did not add it ({reason}).")
