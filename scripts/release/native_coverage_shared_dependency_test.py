from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from native_coverage_shared_dependency import verify_shared_lock
from native_coverage_shared_dependency_fixture import (
    CRATES_IO,
    lock_file,
)
from native_nextest_coverage_commands import OWNER_PACKAGES


class SharedLockTests(unittest.TestCase):
    def test_accepts_registry_rows_bound_by_either_original_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            registry = {"name": "serde", "version": "1.0.0", "source": CRATES_IO,
                        "checksum": "a" * 64}
            html_only = {"name": "html-only", "version": "2.0.0", "source": CRATES_IO,
                         "checksum": "b" * 64}
            svg_lock = lock_file(root / "svg" / "Cargo.lock", [registry])
            html_lock = lock_file(root / "html" / "Cargo.lock", [html_only])
            shared = lock_file(root / "Cargo.lock", [
                {"name": OWNER_PACKAGES["svg"], "version": "0.4.26", "source": None, "checksum": None},
                {"name": OWNER_PACKAGES["html"], "version": "0.4.26", "source": None, "checksum": None},
                registry,
                html_only,
            ])
            self.assertEqual(verify_shared_lock(shared, svg_lock, html_lock),
                             hashlib.sha256(shared.read_bytes()).hexdigest())

    def test_rejects_unbound_version_or_checksum_and_extra_local_package(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            registry = {"name": "serde", "version": "1.0.0", "source": CRATES_IO,
                        "checksum": "a" * 64}
            svg_lock = lock_file(root / "svg" / "Cargo.lock", [registry])
            html_lock = lock_file(root / "html" / "Cargo.lock", [registry])

            def shared(rows: list[dict[str, str | None]]) -> Path:
                return lock_file(root / "Cargo.lock", rows)

            owners = [
                {"name": OWNER_PACKAGES["svg"], "version": "0.4.26", "source": None, "checksum": None},
                {"name": OWNER_PACKAGES["html"], "version": "0.4.26", "source": None, "checksum": None},
            ]
            with self.assertRaisesRegex(ValueError, "unbound version or checksum"):
                verify_shared_lock(shared(owners + [{**registry, "version": "9.9.9"}]), svg_lock, html_lock)
            with self.assertRaisesRegex(ValueError, "unbound version or checksum"):
                verify_shared_lock(shared(owners + [{**registry, "checksum": "c" * 64}]), svg_lock, html_lock)
            with self.assertRaisesRegex(ValueError, "exactly the admitted local owner packages"):
                verify_shared_lock(shared(owners + [{"name": "rogue-owner", "version": "1.0.0",
                                                     "source": None, "checksum": None}]), svg_lock, html_lock)

    def test_accepts_the_optional_bridge_owner_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            registry = {"name": "serde", "version": "1.0.0", "source": CRATES_IO,
                        "checksum": "a" * 64}
            svg_lock = lock_file(root / "svg" / "Cargo.lock", [registry])
            html_lock = lock_file(root / "html" / "Cargo.lock", [registry])
            bridge_lock = lock_file(root / "bridge" / "Cargo.lock", [registry])
            shared = lock_file(root / "Cargo.lock", [
                {"name": OWNER_PACKAGES["svg"], "version": "0.4.26", "source": None, "checksum": None},
                {"name": OWNER_PACKAGES["html"], "version": "0.4.26", "source": None, "checksum": None},
                {"name": OWNER_PACKAGES["bridge"], "version": "0.1.0", "source": None, "checksum": None},
                registry,
            ])
            self.assertEqual(
                verify_shared_lock(shared, svg_lock, html_lock, bridge_lock),
                hashlib.sha256(shared.read_bytes()).hexdigest(),
            )


if __name__ == "__main__":
    from native_coverage_shared_dependency_suites_test import SuiteBinaryTests as SuiteBinaryTests

    unittest.main()
