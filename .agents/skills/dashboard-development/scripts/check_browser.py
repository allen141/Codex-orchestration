"""Check private Playwright handoff metadata without executing its contents."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import sys


def inspect(handoff, modules=None):
    verification = json.loads(handoff.read_text())["verification"]
    args = shlex.split(verification["browser_command"])
    image = next((s for s in args if s.startswith("mcr.microsoft.com/playwright:")), "")
    match = re.fullmatch(r"mcr\.microsoft\.com/playwright:v(\d+\.\d+\.\d+)-[a-z0-9.-]+", image)
    if not match:
        raise ValueError("Expected a versioned Playwright image in the recorded command")
    if modules is None:
        mounts = [a.split(":")[0] for a in args if re.fullmatch(r"/[^:]+:/node_modules(:ro)?", a)]
        if len(mounts) != 1:
            raise ValueError("Supply --modules with the approved node_modules directory")
        modules = Path(mounts[0])
    script = Path(verification["browser_script"])
    if not modules.is_absolute() or not script.is_absolute():
        raise ValueError("Use absolute paths for modules and browser script")
    print("Recorded image", image)
    for package in ("playwright", "playwright-core"):
        version = json.loads((modules / package / "package.json").read_text())["version"]
        if version != match.group(1):
            raise ValueError(f"{package} {version} differs from image {match.group(1)}")
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    if digest != verification["browser_script_sha256"]:
        raise ValueError("Browser script changed since the handoff")
    print("Package versions and script digest match. Image availability and runtime remain untested.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--modules", type=Path)
    options = parser.parse_args()
    try:
        inspect(options.handoff, options.modules)
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f"Check the recorded browser setup: {error}")
