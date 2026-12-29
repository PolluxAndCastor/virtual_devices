"""Every page stays short and every link between pages leads somewhere.

A new sentence has to be paid for by a cut. Raise a limit only for a fact that has no other home. Generated pages have
no limit, so a recording from a contributor never fails here: `docs/coverage.md` and the READMEs of recorded folders.
"""

import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMITS = {
    "AGENTS.md": 460,
    "CONTRIBUTING.md": 440,
    "README.md": 660,
    "bench/README.md": 1800,
    "docs/fidelity.md": 4000,
    "docs/guests.md": 770,
    "docs/models.md": 2050,
    "docs/recording.md": 1480,
    "docs/running.md": 1200,
    "docs/safety.md": 430,
    "docs/usb.md": 2100,
    "fixtures/README.md": 1620,
    "fixtures/octo-1021/descriptors/README.md": 280,
}
TOTAL = 17000


def words(path):
    return len(path.read_text(encoding="utf-8").split())


def pages(root):
    """Markdown files by path. A link such as CLAUDE.md is the page it points to, and `local/` is private."""
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*.md"))
            if not p.is_symlink() and p.relative_to(root).parts[0] not in ("local", "internal_use")}


def generated(name):
    return name == "docs/coverage.md" or re.fullmatch(r"fixtures/[^/]+/README\.md", name) is not None


def too_long(root, limits, total):
    written = {name: words(path) for name, path in pages(root).items() if not generated(name)}
    out = [f"{name}: no limit in tests/test_docs.py" for name in written if name not in limits]
    out += [f"{name}: {count} words, at most {limits[name]}" for name, count in written.items()
            if count > limits.get(name, count)]
    if sum(written.values()) > total:
        out.append(f"all pages: {sum(written.values())} words, at most {total}")
    return out


def slug(heading):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "").strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def prose(path):
    return re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)


def broken(root):
    out = []
    for name, path in pages(root).items():
        text = re.sub(r"`[^`\n]*`", "", prose(path))
        for target in re.findall(r"""\]\(([^)\s]+)(?: "[^"]*")?\)|\bsrc="([^"]+)"|^\[[^\]]+\]: (\S+)""", text, re.M):
            target = "".join(target)
            if re.match(r"[a-z]+:", target):
                continue
            file, _, anchor = target.partition("#")
            there = (path.parent / file).resolve() if file else path
            if not there.exists():
                out.append(f"{name}: {target}")
            elif anchor and anchor not in {slug(h) for h in re.findall(r"^#+ (.+)$", prose(there), re.M)}:
                out.append(f"{name}: {target}")
    return out


class Docs(unittest.TestCase):
    def test_pages_stay_within_their_limits(self):
        self.assertEqual(too_long(ROOT, LIMITS, TOTAL), [])
        self.assertEqual([name for name in LIMITS if name not in pages(ROOT)], [])

    def test_links_and_headings_exist(self):
        self.assertEqual(broken(ROOT), [])

    def test_a_long_page_fails_and_a_short_one_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, count in (("short.md", 10), ("long.md", 11)):
                (root / name).write_text("word " * count, encoding="utf-8")
            (root / "fixtures/octo-1").mkdir(parents=True)
            (root / "fixtures/octo-1/README.md").write_text("word " * 99, encoding="utf-8")
            limits = {"short.md": 10, "long.md": 10}
            self.assertEqual(too_long(root, limits, 21), ["long.md: 11 words, at most 10"])
            self.assertEqual(too_long(root, limits | {"long.md": 11}, 21), [])
            self.assertEqual(too_long(root, limits | {"long.md": 11}, 20), ["all pages: 21 words, at most 20"])
            self.assertEqual(too_long(root, {"long.md": 11}, 21), ["short.md: no limit in tests/test_docs.py"])

    def test_a_dead_link_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.md").write_text("# One `two`\n[x](#one-two) [y](b.md#there) [z](b.md#gone) [q](c.md \"t\")\n\n[r]: d.md\n", encoding="utf-8")
            (root / "b.md").write_text("## There\n", encoding="utf-8")
            self.assertEqual(broken(root), ["a.md: b.md#gone", "a.md: c.md", "a.md: d.md"])


if __name__ == "__main__":
    unittest.main()
