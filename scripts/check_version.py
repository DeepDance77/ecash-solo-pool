#!/usr/bin/env python3
"""Prueft, dass alle Versionsangaben mit der Datei VERSION uebereinstimmen (SemVer).
Optional: --tag vX.Y.Z (Release-Workflow) muss zu VERSION passen."""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")


def versions():
    out = {"VERSION": (ROOT / "VERSION").read_text().strip()}
    for p in ("backend/pyproject.toml", "common/pyproject.toml", "stratum/pyproject.toml"):
        m = re.search(r'^version\s*=\s*"([^"]+)"', (ROOT / p).read_text(), re.M)
        out[p] = m.group(1) if m else None
    for p in ("backend/app/__init__.py", "common/xeccommon/__init__.py", "stratum/xecpool/__init__.py"):
        m = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / p).read_text())
        out[p] = m.group(1) if m else None
    out["frontend/package.json"] = json.loads((ROOT / "frontend/package.json").read_text()).get("version")
    return out


def check(tag=None):
    v = versions()
    want = v["VERSION"]
    problems = []
    if not SEMVER.match(want):
        problems.append("VERSION ist keine gueltige SemVer-Version: %r" % want)
    problems += ["%s: %r (erwartet %r)" % (k, x, want) for k, x in v.items() if x != want]
    if tag is not None and tag != "v" + want:
        problems.append("Tag %r passt nicht zu VERSION %r" % (tag, want))
    return problems


if __name__ == "__main__":
    tag = sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else None
    probs = check(tag)
    for p in probs:
        print("FEHLER:", p)
    print("Versionen konsistent: %s" % versions()["VERSION"] if not probs else "")
    sys.exit(1 if probs else 0)
