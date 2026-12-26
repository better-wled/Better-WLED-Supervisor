#!/usr/bin/env python3
"""Build WLED's own web pages for a release into better_wled/ui/<version>/.

build_ui.py <tag>              e.g. v16.1.0; needs git, Node.js 20+ and network access
build_ui.py <tag> <checkout>   use an existing WLED checkout of that tag
"""

import pathlib
import re
import subprocess
import sys
import tempfile

APP = pathlib.Path(__file__).parent.parent / "better_wled"
sys.path.insert(0, str(APP))
from pages import FILES, Changed, extract  # noqa: E402

UI = APP / "ui"


def build(checkout: pathlib.Path) -> None:
    subprocess.run(["npm", "ci"], cwd=checkout, check=True)
    subprocess.run(["npm", "run", "build"], cwd=checkout, check=True)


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
    try:
        main()
    except Changed as err:
        sys.exit(str(err))
