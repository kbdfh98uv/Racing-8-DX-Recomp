"""Keep the single roadmap/branch invariant executable without external dependencies."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

class RepositoryPolicy(unittest.TestCase):
    def test_canonical_phase_order_and_active_gate(self):
        text = (ROOT / "docs/DEVELOPMENT_ROADMAP.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| (\d\d) \| \d \| (Closed|Partial|Certification|Pending) \| (.+)$", text, re.M)
        self.assertEqual([int(n) for n, _, _ in rows], list(range(1, 21)))
        active = [int(n) for n, _, desc in rows if "**ACTIVE IMPLEMENTATION:**" in desc]
        partial = [int(n) for n, status, _ in rows if status in ("Partial", "Pending")]
        self.assertEqual(active, partial[:1])
        evidence = ROOT / "docs/PHASE09_EVIDENCE.md"
        self.assertTrue(evidence.is_file())
        self.assertIn("(PHASE09_EVIDENCE.md)", text)
        workflow = (ROOT / ".github/workflows/independent-recompiler.yml").read_text()
        for watched in ("docs/DEVELOPMENT_ROADMAP.md", "docs/PHASE09_EVIDENCE.md"):
            self.assertIn(f"'{watched}'", workflow)

    def test_no_obsolete_automatic_phase_branches(self):
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            for branches in re.findall(r"^\s+branches:\s*\[([^\]]+)\]", text, re.M):
                self.assertEqual(branches.strip(), "low-spec-optimization", path.name)
