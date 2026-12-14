"""The plans index's baseline table names real routes and test targets.

Reads ../plans/README.md, so it runs where the repository root is present (CI,
the pre-commit snapshot); a release copy of group_07_project-main skips it.
"""
import re
import unittest
from pathlib import Path

from required import needs

PROJECT = Path(__file__).resolve().parents[1]
INDEX = PROJECT.parent / "plans" / "README.md"
HEADING = "## Baseline"
# Routes main serves that a Done row must name: the prototype's, then sign-in
# and audit (18ac4cb) and the netboot catalog (7d7c1b5; PATCH in 5c24d43).
BUILT = {
    "/control", "/api/files", "/api/upload", "/api/mount_file", "/api/delete",
    "/api/drives", "/api/mount", "/api/unmount", "/ws/client", "/api/power",
    "/api/auth/login", "/api/auth/logout", "/api/audit", "/api/boot-images",
    "/api/netboot",
}


def baseline_rows(text):
    """The cells of each row in the baseline table, or None without the heading."""
    heading = re.search(rf"^{HEADING}\b.*$", text, re.M)
    if heading is None:
        return None
    rows = []
    for line in text[heading.end():].splitlines():
        if line.startswith(("## ", "---")):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells[0] != "Capability" and set(cells[0]) - set("-: "):
            rows.append(cells)
    return rows


def server_routes():
    routes = set()
    for source in (PROJECT / "src").glob("*.cpp"):
        routes.update(route.rstrip("/") for route in re.findall(
            r'"(/(?:api|ws)/[^"*]*|/control)"', source.read_text(errors="replace")))
    return routes


@needs(INDEX.is_file(), "needs the repository's plans/ directory")
class PlansIndexTest(unittest.TestCase):
    def test_baseline_rows_name_real_routes_and_built_rows_say_done(self):
        rows = baseline_rows(INDEX.read_text())
        self.assertIsNotNone(rows, f"plans/README.md has no '{HEADING}' heading")
        self.assertTrue(rows, f"no table rows under '{HEADING}'")
        routes = server_routes()
        targets = set(re.findall(r"^(test-[\w-]+):", (PROJECT / "Makefile").read_text(), re.M))
        named = set()
        for capability, status, *rest in rows:
            text = " ".join(rest)
            paths = {path.rstrip("/") for path in re.findall(r"`(?:[A-Z]+ )?(/[^`\s]*)`", text)}
            with self.subTest(capability=capability):
                # The table's statuses are Done and Missing; anything else is not Done.
                if status == "Done":
                    named |= paths
                    self.assertEqual(sorted(paths - routes), [], "not kvm-web routes")
                else:
                    self.assertEqual(sorted(paths & routes), [],
                                     f"kvm-web serves these, so the row should say Done, not {status!r}")
                for target in re.findall(r"`make (test-[\w-]+)`", text):
                    self.assertIn(target, targets, "no such Makefile target")
        self.assertEqual(sorted(BUILT - named), [], "routes main serves that no Done row names")


if __name__ == "__main__":
    unittest.main()
