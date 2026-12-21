"""Offline checks, including CLI exit codes and input preservation."""
import hashlib
import io
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stdout
from unittest.mock import patch

from dashboard.recovery import rehearse as recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "fixture"
        self.now = int(time.time())
        recovery.create_fixture(self.root, self.now)

    def fingerprint(self):
        # Include directory entries, bytes, inode and nanosecond mtime, excluding
        # read-induced access times. Never follow symlinks.
        result = {}
        for path in self.root.rglob("*"):
            info = path.lstat()
            value = ("link", os.readlink(path)) if path.is_symlink() else (
                hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "directory")
            result[str(path.relative_to(self.root))] = (value, info.st_ino, info.st_mode, info.st_mtime_ns)
        return result

    def cli(self, command, expected, message):
        before = self.fingerprint()
        result = subprocess.run(
            [sys.executable, "-B", str(Path(recovery.__file__)), command, str(self.root)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertIn(message, result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertEqual(before, self.fingerprint())
        return result

    def rehash(self, captured_at=None):
        backup = self.root / "backup"
        contents = {name: (backup / name).read_bytes() for name in recovery.STATE_FILES}
        (backup / "manifest.json").write_bytes(recovery.encode(
            recovery.manifest(contents, self.now if captured_at is None else captured_at)))

    def edit_db(self, directory, name, sql, params=()):
        with closing(sqlite3.connect(str(self.root / directory / name))) as db:
            with db:
                db.execute(sql, params)

    def test_preflight_and_rehearsal_preserve_all_inputs(self):
        self.cli("preflight", 0, "PASS synthetic preflight")
        self.cli("rehearse", 0, "PASS synthetic rehearse")

    def test_missing_rollback_image(self):
        (self.root / "images" / "rollback").unlink()
        self.cli("preflight", 1, "unexpected or missing")

    def test_wrong_candidate_image(self):
        (self.root / "images" / "candidate").write_bytes(b"different image")
        self.cli("rehearse", 1, "candidate image identity mismatch")

    def test_wrong_rollback_image(self):
        (self.root / "images" / "rollback").write_bytes(b"different image")
        self.cli("preflight", 1, "rollback image identity mismatch")

    def test_missing_configuration(self):
        (self.root / "backup" / "configuration.json").unlink()
        self.cli("preflight", 1, "unexpected or missing")

    def test_missing_state(self):
        (self.root / "original" / recovery.STORES[0]).unlink()
        self.cli("preflight", 1, "unexpected or missing")

    def test_corrupt_backup(self):
        (self.root / "backup" / recovery.STORES[0]).write_bytes(b"corrupt")
        self.cli("preflight", 1, "backup manifest mismatch")

    def test_invalid_sqlite_even_if_rehashed(self):
        (self.root / "backup" / recovery.STORES[0]).write_bytes(b"incorrect database")
        self.rehash()
        self.cli("preflight", 1, "unsafe or invalid SQLite")

    def test_missing_manifest(self):
        (self.root / "backup" / "manifest.json").unlink()
        self.cli("preflight", 1, "unexpected or missing")

    def test_bad_json(self):
        (self.root / "backup" / "manifest.json").write_bytes(b"{not json")
        self.cli("preflight", 1, "invalid or unavailable")

    def test_deeply_nested_manifest_has_sanitized_diagnostic(self):
        (self.root / "backup" / "manifest.json").write_bytes(b"[" * 2000 + b"0" + b"]" * 2000)
        for command in ("preflight", "rehearse"):
            with self.subTest(command=command):
                result = self.cli(command, 1, "STOP ")
                # Python versions differ in whether parsing this depth raises
                # RecursionError or succeeds and rejects the receipt's shape.
                self.assertIn(result.stdout, ("STOP invalid or unavailable fixture evidence\n",
                                              "STOP invalid backup receipt\n"))

    def test_duplicate_manifest_key(self):
        (self.root / "backup" / "manifest.json").write_bytes(b'{"source": 1, "source": 2}')
        self.cli("preflight", 1, "duplicate JSON field")

    def test_stale_backup(self):
        self.rehash(self.now - recovery.MAX_AGE - 5)
        self.cli("rehearse", 1, "stale or future backup")

    def test_future_backup(self):
        self.rehash(self.now + 60)
        self.cli("preflight", 1, "stale or future backup")

    def test_capture_preceding_observation(self):
        self.rehash(self.now - 10)
        self.cli("preflight", 1, "source observation follows backup capture")

    def test_source_mismatch_even_if_rehashed(self):
        self.edit_db("backup", recovery.STORES[0], "UPDATE snapshot SET source = 'other'")
        self.rehash()
        self.cli("preflight", 1, "source or snapshot generation mismatch")

    def test_updater_hold_and_config_mismatch(self):
        (self.root / "backup" / "configuration.json").write_bytes(
            recovery.encode({**recovery.config(), "updater_enabled": True}))
        self.rehash()
        self.cli("preflight", 1, "configuration, source identity or hold mismatch")

    def test_missing_records_even_if_rehashed(self):
        self.edit_db("backup", recovery.STORES[1], "DELETE FROM sessions")
        self.rehash()
        self.cli("preflight", 1, "incomplete or inaccurate session records")

    def test_cross_store_consistency(self):
        # A writer advanced only one store. Both observations are recent and
        # the manifest checksums are valid, but the cut is inconsistent.
        self.edit_db("backup", recovery.STORES[1], "UPDATE snapshot SET observed_at = ?", (self.now,))
        self.rehash()
        self.cli("preflight", 1, "inconsistent store snapshots")

    def test_stale_source_even_with_fresh_backup(self):
        for directory in ("original", "backup"):
            for store in recovery.STORES:
                self.edit_db(directory, store, "UPDATE snapshot SET observed_at = ?",
                             (self.now - recovery.MAX_AGE - 5,))
        self.rehash()
        self.cli("preflight", 1, "stale or future source observation")

    def test_backup_is_coherent_but_not_original(self):
        for store in recovery.STORES:
            self.edit_db("backup", store, "UPDATE snapshot SET observed_at = ?", (self.now,))
        self.rehash()
        self.cli("preflight", 1, "backup differs from source snapshot")

    def test_wal_sidecar_rejected(self):
        (self.root / "original" / (recovery.STORES[0] + "-wal")).write_bytes(b"pending")
        self.cli("preflight", 1, "unexpected or missing")

    def test_link_rejected(self):
        file = self.root / "backup" / recovery.STORES[0]
        file.unlink()
        file.symlink_to(self.root / "original" / recovery.STORES[0])
        self.cli("preflight", 1, "invalid or unavailable")

    def test_hardlink_rejected(self):
        file = self.root / "backup" / recovery.STORES[0]
        file.unlink()
        os.link(self.root / "original" / recovery.STORES[0], file)
        self.cli("preflight", 1, "unsafe fixture file")

    def test_destination_must_be_new(self):
        original, backup, _, _, captured_at, _ = recovery.preflight(self.root)
        before = self.fingerprint()
        for directory in (self.root / "original", self.root / "backup", Path(self.temp.name)):
            with self.subTest(directory=directory.name), self.assertRaises(FileExistsError):
                recovery.restore(backup, directory, captured_at)
        empty = Path(self.temp.name) / "empty"
        empty.mkdir()
        with self.assertRaises(FileExistsError):
            recovery.restore(backup, empty, captured_at)
        self.assertEqual(list(empty.iterdir()), [])
        self.assertEqual(before, self.fingerprint())
        restored = Path(self.temp.name) / "new"
        recovery.restore(backup, restored, captured_at)
        self.assertEqual(recovery.snapshot(restored, recovery.STATE_FILES), original)

    def test_failed_rollback_is_not_success(self):
        # A fresh rollback process failed after successful baseline/candidate
        # control and detected update failure. The rehearsal must fail closed.
        before = self.fingerprint()
        with patch.object(recovery, "restart", side_effect=[
            (0, b"PASS simulated health and freshness\n"),
            (0, b"PASS simulated health and freshness\n"),
            (1, b"STOP incomplete or inaccurate session records\n"),
            (1, b"STOP restart image mismatch\n"),
        ]), self.assertRaisesRegex(recovery.Rejected, "rollback restart failed"):
            recovery.rehearse(self.root)
        self.assertEqual(before, self.fingerprint())

    def set_observation(self, observed_at):
        for directory in ("original", "backup"):
            for store in recovery.STORES:
                self.edit_db(directory, store, "UPDATE snapshot SET observed_at = ?", (observed_at,))
        self.rehash()

    def rehearse_at_boundary(self, now, advance_before=None, advance_after=None):
        # Use a deterministic clock and execute the same probe entry point as
        # the real subprocess. Advance at stage boundaries without sleeping.
        # Separate subprocess tests below verify that a child uses its own time.
        clock = [now]
        outcomes = []

        def restart(directory, image, role, captured_at):
            self.assertEqual(captured_at, self.now)
            stage = len(outcomes) + 1
            if stage == advance_before:
                clock[0] += 1
            output = io.StringIO()
            with redirect_stdout(output):
                code = recovery.main(["_probe", str(directory), str(image), role, str(captured_at)])
            result = (code, output.getvalue().encode())
            outcomes.append(result)
            if stage == advance_after:
                clock[0] += 1
            return result

        before = self.fingerprint()
        output = io.StringIO()
        with patch.object(recovery.time, "time", side_effect=lambda: clock[0]), \
                patch.object(recovery, "restart", side_effect=restart), redirect_stdout(output):
            code = recovery.main(["rehearse", str(self.root)])
        self.assertEqual(before, self.fingerprint())
        return code, output.getvalue(), outcomes

    def test_freshness_at_exact_source_and_backup_boundaries(self):
        for observed_at in (self.now - 5, self.now):
            with self.subTest(observed_at=observed_at):
                self.set_observation(observed_at)
                # The final restart advances from age 299 to 300, which is
                # inclusive. When observed_at == capture both ages are 300.
                code, output, outcomes = self.rehearse_at_boundary(
                    observed_at + recovery.MAX_AGE - 1, advance_before=4)
                self.assertEqual((code, output), (0, "PASS synthetic rehearse\n"))
                self.assertEqual([result[0] for result in outcomes], [0, 0, 1, 0])

    def test_expiry_during_each_rehearsal_stage(self):
        for observed_at, reason in (
            (self.now - 5, "stale or future source observation"),
            (self.now, "stale or future backup"),
        ):
            self.set_observation(observed_at)
            boundary = observed_at + recovery.MAX_AGE
            for stage, message in (
                (1, "baseline restart failed"),
                (2, "candidate control failed"),
                (3, "simulated update failure was not detected"),
                (4, "rollback restart failed"),
            ):
                with self.subTest(reason=reason, before_stage=stage):
                    code, output, outcomes = self.rehearse_at_boundary(boundary, advance_before=stage)
                    self.assertEqual((code, output), (1, "STOP " + message + "\n"))
                    self.assertEqual(len(outcomes), stage)
                    self.assertEqual(outcomes[-1], (1, ("STOP " + reason + "\n").encode()))
            for stage in (3, 4):
                # Expiry immediately after the failed update prevents restore;
                # expiry after a healthy rollback prevents final success.
                with self.subTest(reason=reason, after_stage=stage):
                    code, output, outcomes = self.rehearse_at_boundary(boundary, advance_after=stage)
                    self.assertEqual((code, output), (1, "STOP " + reason + "\n"))
                    self.assertEqual([result[0] for result in outcomes], [0, 0, 1, 0][:stage])

    def test_actual_probe_rechecks_freshness_using_child_clock(self):
        for captured_at, observed_at, reason in (
            (self.now - 100, self.now - 350, "stale or future source observation"),
            (self.now - 350, self.now - 350, "stale or future backup"),
        ):
            with self.subTest(reason=reason):
                self.set_observation(observed_at)
                self.rehash(captured_at)
                before = self.fingerprint()
                result = subprocess.run(
                    [sys.executable, "-B", str(Path(recovery.__file__)), "_probe",
                     str(self.root / "original"), str(self.root / "images" / "rollback"),
                     "rollback", str(captured_at)],
                    capture_output=True, text=True, timeout=30)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "STOP " + reason + "\n", ""))
                self.assertEqual(before, self.fingerprint())


if __name__ == "__main__":
    unittest.main()
