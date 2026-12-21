"""Offline recovery exercise using only the synthetic fixture format in this directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import closing


STORES = ("native.sqlite", "projection.sqlite", "dashboard.sqlite")
STATE_FILES = (*STORES, "configuration.json")
SOURCE = "synthetic-recovery-source"
GENERATION = 7
SESSIONS = (("fixture-active", "worker", "active"),
            ("fixture-complete", "interactive", "completed"))
MAX_AGE = 300  # Exercise threshold in seconds, not a production SLO.
IMAGES = {
    "rollback": b"synthetic rollback image artifact, revision 1\n",
    "candidate": b"synthetic direct-read image artifact, revision 2\n",
}


class Rejected(Exception):
    """A fixture gate did not pass."""


def require(condition, gate):
    if not condition:
        raise Rejected(gate)


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def image_identity(role):
    return digest(IMAGES[role])


def encode(value):
    return (json.dumps(value, sort_keys=True) + "\n").encode()


def decode(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate JSON field")
            result[key] = value
        return result
    try:
        return json.loads(data, object_pairs_hook=unique)
    except RecursionError:
        raise Rejected("invalid or unavailable fixture evidence") from None


def config(role="rollback"):
    return {"source": SOURCE, "image": image_identity(role),
            "private": True, "updater_enabled": False, "promotion_hold": True}


def inventory(directory, names):
    require(directory.is_dir() and not directory.is_symlink(), "missing or linked directory")
    require({entry.name for entry in directory.iterdir()} == set(names),
            "unexpected or missing fixture files")


def file_stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_file(path):
    # Refuse links, special files and oversized input before reading. The fixture
    # format is intentionally small and contains no externally supplied paths.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                "unsafe fixture file")
        require(0 < before.st_size <= 1024 * 1024, "invalid fixture size")
        data = stream.read(1024 * 1024 + 1)
        after = os.fstat(stream.fileno())
    require(file_stamp(before) == file_stamp(after) and len(data) == before.st_size,
            "fixture changed during read")
    require(file_stamp(after) == file_stamp(path.lstat()), "fixture replaced during read")
    return data


def snapshot(directory, names):
    inventory(directory, names)
    first = {name: file_stamp((directory / name).lstat()) for name in names}
    contents = {name: read_file(directory / name) for name in names}
    inventory(directory, names)
    require(first == {name: file_stamp((directory / name).lstat()) for name in names},
            "fixture changed during snapshot")
    return contents


def write_new(directory, contents):
    # mkdir is exclusive, even if a destination already exists and is empty.
    directory.mkdir(mode=0o700)
    for name, data in contents.items():
        with (directory / name).open("xb") as stream:
            stream.write(data)


def check_age(observed, now, gate):
    require(type(observed) is int and 0 <= now - observed <= MAX_AGE, gate)


def check_freshness(observed_at, captured_at=None):
    # Capture and observation timestamps identify the snapshot. The time of
    # validation must advance with every check, including subprocess startup.
    now = int(time.time())
    if captured_at is not None:
        check_age(captured_at, now, "stale or future backup")
    check_age(observed_at, now, "stale or future source observation")
    require(captured_at is None or observed_at <= captured_at,
            "source observation follows backup capture")


def check_state(contents, role="rollback", captured_at=None):
    require(set(contents) == set(STATE_FILES), "incomplete state inventory")
    require(contents["configuration.json"] == encode(config(role)),
            "configuration, source identity or hold mismatch")
    # Inspect copies with immutable SQLite connections. No source connection,
    # journal recovery, checkpoint or sidecar creation can touch the input.
    with tempfile.TemporaryDirectory(prefix="recovery-inspect-") as scratch:
        directory = Path(scratch)
        reference = None
        for name in STORES:
            path = directory / name
            require(contents[name][:16] == b"SQLite format 3\x00"
                    and contents[name][18:20] == b"\x01\x01",
                    "unsafe or invalid SQLite snapshot format")
            path.write_bytes(contents[name])
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                        "SQLite integrity failure")
                require(not db.execute("PRAGMA foreign_key_check").fetchall(),
                        "SQLite foreign key failure")
                metadata = db.execute("SELECT source, generation, observed_at FROM snapshot").fetchall()
                records = db.execute("SELECT session, role, status FROM sessions ORDER BY session").fetchall()
                require(len(metadata) == 1 and metadata[0][:2] == (SOURCE, GENERATION),
                        "source or snapshot generation mismatch")
                require(records == sorted(SESSIONS), "incomplete or inaccurate session records")
                observed_at = metadata[0][2]
                check_freshness(observed_at, captured_at)
                current = (metadata, records)
                require(reference is None or current == reference, "inconsistent store snapshots")
                reference = current
    check_freshness(observed_at, captured_at)
    return observed_at


def check_images(root):
    actual = snapshot(root / "images", IMAGES)
    for role in IMAGES:
        require(digest(actual[role]) == image_identity(role), role + " image identity mismatch")
    return actual


def manifest(contents, captured_at):
    return {"format": "synthetic-recovery-v1", "source": SOURCE,
            "captured_at": captured_at,
            "files": {name: {"size": len(data), "digest": digest(data)}
                      for name, data in contents.items()}}


def preflight(root):
    """Read and verify a complete, coherent fixture and its backup."""
    inventory(root, ("original", "backup", "images"))
    images = check_images(root)
    original = snapshot(root / "original", STATE_FILES)
    backup_snapshot = snapshot(root / "backup", (*STATE_FILES, "manifest.json"))
    package = {name: backup_snapshot[name] for name in STATE_FILES}
    receipt = decode(backup_snapshot["manifest.json"])
    require(isinstance(receipt, dict), "invalid backup receipt")
    captured_at = receipt.get("captured_at")
    check_age(captured_at, int(time.time()), "stale or future backup")
    require(receipt == manifest(package, captured_at), "backup manifest mismatch")
    check_state(original)
    observed_at = check_state(package, captured_at=captured_at)
    require(original == package, "backup differs from source snapshot")
    # Re-read after verification to detect changes spanning the entire check.
    require(original == snapshot(root / "original", STATE_FILES), "source changed during preflight")
    require(backup_snapshot == snapshot(root / "backup", (*STATE_FILES, "manifest.json")),
            "backup changed during preflight")
    require(check_images(root) == images, "image evidence changed")
    check_freshness(observed_at, captured_at)
    return original, package, images, backup_snapshot, captured_at, observed_at


def create_fixture(root, now):
    """Create the synthetic original, mock images and offline backup in a new directory."""
    root.mkdir(mode=0o700)
    original = root / "original"
    original.mkdir(mode=0o700)
    (original / "configuration.json").write_bytes(encode(config()))
    for name in STORES:
        with closing(sqlite3.connect(str(original / name))) as db:
            with db:
                db.execute("CREATE TABLE snapshot(source TEXT, generation INTEGER, observed_at INTEGER)")
                db.execute("CREATE TABLE sessions(session TEXT PRIMARY KEY, role TEXT, status TEXT)")
                db.execute("INSERT INTO snapshot VALUES (?, ?, ?)", (SOURCE, GENERATION, now - 5))
                db.executemany("INSERT INTO sessions VALUES (?, ?, ?)", SESSIONS)
    contents = snapshot(original, STATE_FILES)
    write_new(root / "images", IMAGES)
    write_new(root / "backup", {**contents, "manifest.json": encode(manifest(contents, now))})


def restore(contents, destination, captured_at):
    """Restore a verified snapshot to a new directory and compare it byte for byte."""
    check_state(contents, captured_at=captured_at)
    write_new(destination, contents)
    restored = snapshot(destination, STATE_FILES)
    require(restored == contents, "restored bytes differ")
    check_state(restored, captured_at=captured_at)


def probe(directory, image, role, captured_at):
    """Simulated startup: check image, records, configuration and freshness."""
    require(digest(read_file(image)) == image_identity(role), "restart image mismatch")
    check_state(snapshot(directory, STATE_FILES), role, captured_at)


def restart(directory, image, role, captured_at):
    # Each restart uses a fresh, short-lived Python process. No server, Docker,
    # sockets, deployment scripts, production paths or network are involved.
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), "_probe",
         str(directory), str(image), role, str(captured_at)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    return result.returncode, result.stdout


def rehearse(root):
    original, backup, images, original_package, captured_at, observed_at = preflight(root)
    with tempfile.TemporaryDirectory(prefix="recovery-rehearsal-") as scratch:
        work = Path(scratch)
        updated = work / "updated"
        recovered = work / "recovered"
        restore(backup, updated, captured_at)
        require(restart(updated, root / "images" / "rollback", "rollback", captured_at)
                == (0, b"PASS simulated health and freshness\n"), "baseline restart failed")
        # The direct-read update is simulated only on restored scratch state.
        (updated / "configuration.json").write_bytes(encode(config("candidate")))
        require(restart(updated, root / "images" / "candidate", "candidate", captured_at)
                == (0, b"PASS simulated health and freshness\n"), "candidate control failed")
        with closing(sqlite3.connect(str(updated / STORES[-1]))) as db:
            with db:
                db.execute("DELETE FROM sessions WHERE status = 'completed'")
        require(restart(updated, root / "images" / "candidate", "candidate", captured_at)
                == (1, b"STOP incomplete or inaccurate session records\n"),
                "simulated update failure was not detected")
        restore(backup, recovered, captured_at)
        require(restart(recovered, root / "images" / "rollback", "rollback", captured_at)
                == (0, b"PASS simulated health and freshness\n"), "rollback restart failed")
        require(snapshot(recovered, STATE_FILES) == original, "rollback differs from original")
    require(snapshot(root / "original", STATE_FILES) == original, "original changed")
    require(snapshot(root / "backup", (*STATE_FILES, "manifest.json")) == original_package,
            "backup changed")
    require(check_images(root) == images, "images changed")
    # The final comparison and scratch cleanup can also cross the age limit.
    # The timestamps are from the verified, byte-identical original and backup.
    check_freshness(observed_at, captured_at)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("fixture", "preflight", "rehearse"):
        sub.add_parser(command).add_argument("directory", type=Path)
    sub.add_parser("demo")
    process = sub.add_parser("_probe")
    process.add_argument("directory", type=Path)
    process.add_argument("image", type=Path)
    process.add_argument("role", choices=IMAGES)
    process.add_argument("captured_at", type=int)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        if args.command == "fixture":
            create_fixture(args.directory, int(time.time()))
        elif args.command == "preflight":
            preflight(args.directory)
        elif args.command == "rehearse":
            rehearse(args.directory)
        elif args.command == "demo":
            with tempfile.TemporaryDirectory(prefix="recovery-demo-") as scratch:
                root = Path(scratch) / "fixture"
                create_fixture(root, int(time.time()))
                rehearse(root)
        else:
            probe(args.directory, args.image, args.role, args.captured_at)
            print("PASS simulated health and freshness")
            return 0
    except Rejected as error:
        print("STOP", error)
        return 1
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError):
        # Keep paths, contents and exception messages out of command output.
        print("STOP invalid or unavailable fixture evidence")
        return 1
    print("PASS synthetic", args.command)
    return 0


if __name__ == "__main__":
    sys.exit(main())
