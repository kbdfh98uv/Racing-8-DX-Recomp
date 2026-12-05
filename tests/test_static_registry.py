#!/usr/bin/env python3
"""Regression tests for the ABI-6 static AOT registration generator.

Uses synthetic module headers only; no game data, generated game code, or Suyu
checkout is needed.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "tools" / "make-static-registry.py"


class StaticRegistryTests(unittest.TestCase):
    def make_module(self, root: pathlib.Path, name: str, abi: int = 6) -> None:
        module = root / name
        module.mkdir(parents=True)
        (module / "CMakeLists.txt").write_text("# synthetic module\n", encoding="utf-8")
        (module / "recomp_export.c").write_text("/* synthetic AOT module */\n", encoding="utf-8")
        (module / "recomp_runtime.h").write_text(
            f"#define RECOMP_IMAGE_ABI {abi}\n", encoding="utf-8"
        )

    def run_generator(self, root: pathlib.Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(GENERATOR), str(root)],
            text=True,
            capture_output=True,
            check=False,
        )

    def test_abi6_registry_orders_modules_and_emits_handshakes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # Deliberately create them out of order; registration order is part
            # of the guest image/base binding contract.
            for name in ("sdk", "subsdk1", "main", "rtld", "subsdk0", "vendor_extra"):
                self.make_module(root, name)

            result = self.run_generator(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("modules: ['rtld', 'main', 'subsdk0', 'subsdk1', 'sdk', 'vendor_extra']", result.stdout)

            registry = (root / "recomp_registration.c").read_text(encoding="utf-8")
            self.assertLess(registry.index('"rtld"'), registry.index('"main"'))
            self.assertLess(registry.index('"main"'), registry.index('"subsdk0"'))
            self.assertLess(registry.index('"subsdk0"'), registry.index('"subsdk1"'))
            self.assertLess(registry.index('"subsdk1"'), registry.index('"sdk"'))
            self.assertIn("suyu_recomp_static_modules_v4", registry)
            self.assertIn("suyu_recomp_static_guard_v2", registry)
            self.assertIn("suyu_recomp_static_fastmem_v1", registry)
            self.assertIn("suyu_recomp_static_features_v1", registry)
            self.assertIn("suyu_recomp_static_guard_gen_v1", registry)
            self.assertIn("suyu_recomp_static_fpx_v1", registry)

            for marker in (
                "recomp_abi_v4.h",
                "recomp_guard_v2.h",
                "recomp_fastmem_v1.h",
                "recomp_fpx_v1.h",
                "recomp_features_v1.h",
                "recomp_guard_gen_v1.h",
            ):
                self.assertTrue((root / marker).is_file(), marker)

    def test_mixed_or_unsupported_abi_is_rejected_before_registry_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.make_module(root, "rtld", abi=6)
            self.make_module(root, "main", abi=5)

            result = self.run_generator(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected all ABI 6 modules", result.stderr)
            self.assertFalse((root / "recomp_registration.c").exists())

    def test_bad_abi_declarations_fail_even_with_python_optimization(self) -> None:
        for declaration in (
            "#define RECOMP_IMAGE_ABI 60\n",
            "// #define RECOMP_IMAGE_ABI 6\n#define RECOMP_IMAGE_ABI 5\n",
            "/*\n#define RECOMP_IMAGE_ABI 6\n*/\n",
            "#define RECOMP_IMAGE_ABI 6\n#define RECOMP_IMAGE_ABI 5\n",
            "#define RECOMP_IMAGE_ABI 6 + 1\n",
        ):
            with self.subTest(declaration=declaration), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                self.make_module(root, "main")
                (root / "main" / "recomp_runtime.h").write_text(declaration, encoding="utf-8")
                for flags in ([], ["-O"]):
                    result = subprocess.run(
                        [sys.executable, *flags, str(GENERATOR), str(root)],
                        text=True, capture_output=True, check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("expected all ABI 6 modules", result.stderr)
                    self.assertFalse((root / "recomp_registration.c").exists())
                    self.assertFalse((root / "recomp_abi_v4.h").exists())

    def test_valid_abi_with_whitespace_and_comment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.make_module(root, "main")
            (root / "main" / "recomp_runtime.h").write_text(
                "  # define RECOMP_IMAGE_ABI 6 /* current ABI */\n", encoding="utf-8"
            )
            result = self.run_generator(root)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_module_identifier_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.make_module(root, "main")
            self.make_module(root, "bad-module")
            result = self.run_generator(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid C module identifier", result.stderr)
            self.assertFalse((root / "recomp_registration.c").exists())

    def test_no_discoverable_modules_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            result = self.run_generator(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected all ABI 6 modules", result.stderr)
            self.assertFalse((root / "recomp_registration.c").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
