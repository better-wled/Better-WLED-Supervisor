#!/usr/bin/env python3
"""Build the ready-made firmware for one board, with the app's own code, into <folder>/<board>.zip.

build_firmware.py plan                          print the boards of the latest WLED release as JSON, or [] if
                                                they are published already (needs gh)
build_firmware.py build <tag> <board> <folder>  e.g. v16.1.0 esp32dev out; needs git, Node.js and PlatformIO.
                                                Without usermods, and with AudioReactive where WLED has it too

The result has no Wi-Fi details, keys or anything else that is private: the app adds those (image.py).
"""

import asyncio
import json
import os
import pathlib
import subprocess
import sys
import time
import zipfile

APP = pathlib.Path(__file__).parent.parent / "better_wled"
sys.path.insert(0, str(APP))
import firmware  # noqa: E402


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout.strip()


def plan() -> None:
    tag = gh("api", f"repos/{firmware.WLED_REPO}/releases/latest", "--jq", ".tag_name")
    if not firmware.TAG.fullmatch(tag):
        sys.exit(f"Unexpected version {tag!r}")
    name = f"firmware-{tag}-{firmware.BETTER_VERSION}"
    published = gh("api", "--paginate", f"repos/{firmware.APP_REPO}/releases", "--jq", ".[] | select(.draft | not) | .tag_name")
    ini = gh("api", f"repos/{firmware.WLED_REPO}/contents/platformio.ini?ref={tag}", "-H", "Accept: application/vnd.github.raw")
    boards = [] if name in published.split() else [board["id"] for board in firmware.parse_boards(ini)]
    print(f"tag={tag}\nname={name}\nboards={json.dumps(boards)}")


async def build_all(tag: str, board: str, folder: pathlib.Path) -> None:
    fw = firmware.Firmware({}, None)
    await build(fw, tag, board, folder, "")
    boards = firmware.parse_boards((fw.cache / "source/platformio.ini").read_text())
    if next(b for b in boards if b["id"] == board)["audio"]:
        await build(fw, tag, board, folder, firmware.usermods.READY)


async def build(fw: firmware.Firmware, tag: str, board: str, folder: pathlib.Path, chosen: str) -> None:
    device = firmware.clean_device({"name": board, "board": board, "usermods": chosen}, {})
    name = firmware.ready_name(device)
    job, base = firmware.Job(name, name, "build", state="running"), folder.resolve() / f"{name}.base"
    folder.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    try:
        await fw.build(job, device, tag, base)
    except firmware.Failed as err:
        print("\n".join(job.log))
        sys.exit(f"{name}: {err}")
    with zipfile.ZipFile(folder / f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for part in ("base.json", "firmware.bin", "factory.bin"):
            archive.write(base / part, part)
    print(f"{name}: {(base / 'base.json').read_text()}, {job.files} files, {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["plan"]:
            plan()
        case ["build", tag, board, folder]:
            # Nothing else runs on this machine, unlike on a Home Assistant.
            os.cpu_count = lambda count=os.cpu_count(): 2 * (count or 1)
            firmware.FREE_SPACE = 0
            firmware.DATA.mkdir(parents=True, exist_ok=True)
            asyncio.run(build_all(tag, board, pathlib.Path(folder)))
        case _:
            sys.exit(__doc__)
