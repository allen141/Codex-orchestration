import argparse
import os
import time
from contextlib import closing
from pathlib import Path

from .collector import connect, reconcile


def main():
    parser = argparse.ArgumentParser(description="Collect read-only dashboard evidence")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--home", type=Path, action="append", default=[])
    parser.add_argument("--docker-home", type=Path, action="append", default=[])
    parser.add_argument("--github", type=Path, action="append", default=[])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    output = args.database.resolve()
    for path in [args.state, args.artifacts, *args.home, *args.docker_home, *args.github]:
        if path.resolve() == output or path.resolve() in output.parents:
            parser.error("database must be outside all inputs")
    if output.exists() and (output.stat().st_nlink != 1 or args.database.is_symlink()):
        parser.error("database must be a dedicated file")
    os.umask(0o077)
    with closing(connect(output)) as db:
        while True:
            start = time.monotonic()
            errors = reconcile(db, args.state, args.artifacts, args.home, args.docker_home, args.github)
            print(f"Sources with errors: {errors}", flush=True)
            if args.once:
                return int(bool(errors))
            time.sleep(max(0, 20 - (time.monotonic() - start)))


if __name__ == "__main__":
    raise SystemExit(main())
