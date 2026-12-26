"""Run by PlatformIO in each build: makes linking need far less memory, and notes what to flash where.

The chip maker's libraries contain a lot of information that is only for debugging, and the linker loads
all of it. Taking it out, once after they were downloaded, changes nothing in the firmware. What WLED's own
code has stays: WLED uses it to check that all usermods are in the firmware.
"""
import json
import os
import pathlib
import re
import subprocess

Import("env")  # noqa: F821 - PlatformIO provides it

packages = pathlib.Path(env.subst("$PROJECT_PACKAGES_DIR")).resolve()  # noqa: F821
objcopy = re.sub(r"gcc$", "objcopy", env.subst("$CC"))  # noqa: F821
for folder in {pathlib.Path(env.subst(str(path))).resolve() for path in env["LIBPATH"]}:  # noqa: F821
    marker = folder / ".better-lean"
    if packages not in folder.parents or marker.exists():
        continue
    try:
        for library in sorted(folder.glob("*.a")):
            smaller = library.with_suffix(".lean")
            subprocess.run([objcopy, "--strip-debug", str(library), str(smaller)], env=env["ENV"], check=True)  # noqa: F821
            os.replace(smaller, library)
        marker.touch()
    except (OSError, subprocess.CalledProcessError) as err:
        print(f"Could not make the libraries smaller, so linking needs more memory: {err}")

# What goes where on an empty chip, next to the firmware itself.
flash = {
    **env.get("INTEGRATION_EXTRA_DATA", {}),  # noqa: F821
    "flash_images": [{"offset": str(offset), "path": env.subst(str(path))}  # noqa: F821
                     for offset, path in env.get("FLASH_EXTRA_IMAGES", [])],  # noqa: F821
}
build = pathlib.Path(env.subst("$BUILD_DIR"))  # noqa: F821
build.mkdir(parents=True, exist_ok=True)
(build / "better_flash.json").write_text(json.dumps(flash, default=str))
