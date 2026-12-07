#!/usr/bin/env python3
"""Erzeugt aus den Vorlagen in umbrel/ ein fertiges Community-App-Store-Verzeichnis (Phase 18).
Die Vorlagen enthalten die Platzhalter __GITHUB_OWNER__, __STORE_REPO__ und __VERSION__, weil dein GitHub-Name und die Version erst
beim Veroeffentlichen feststehen. Es wird NICHTS am Quellordner veraendert.

    python scripts/render_store.py --owner MEIN-GITHUB-NAME --version 0.1.0 --out /pfad/zum/store-repo

Das Ergebnis ist der Inhalt des Store-Repositorys (umbrel-app-store.yml im Wurzelordner, App-Ordner daneben)."""
import argparse
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_RE = re.compile(r"__[A-Z_]+__")


def render(owner: str, version: str, store_repo: str, out: str, src: str | None = None) -> list[str]:
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", owner):
        raise SystemExit("--owner muss ein GitHub-Name sein (Buchstaben, Ziffern, Bindestriche)")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version):
        raise SystemExit("--version muss eine Versionsnummer wie 0.1.0 sein")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", store_repo):
        raise SystemExit("--store-repo enthaelt ungueltige Zeichen")
    src = src or os.path.join(ROOT, "umbrel")
    # Docker-Imagenamen muessen kleingeschrieben sein; die Image-Tags tragen ein "v" (wie der Git-Tag im Release-Workflow).
    values = {"__GITHUB_OWNER_LC__": owner.lower(), "__GITHUB_OWNER__": owner, "__VERSION__": version, "__STORE_REPO__": store_repo}
    written = []
    for dirpath, _dirs, files in os.walk(src):
        for name in files:
            sp = os.path.join(dirpath, name)
            rel = os.path.relpath(sp, src)
            dp = os.path.join(out, rel)
            os.makedirs(os.path.dirname(dp), exist_ok=True)
            if name.endswith((".yml", ".yaml", ".svg", ".md", ".txt")):
                with open(sp, encoding="utf-8") as fh:
                    text = fh.read()
                for k, v in values.items():
                    text = text.replace(k, v)
                left = TOKEN_RE.findall(text)
                if left:
                    raise SystemExit(f"{rel}: nicht ersetzte Platzhalter {sorted(set(left))}")
                with open(dp, "w", encoding="utf-8") as fh:
                    fh.write(text)
            else:
                shutil.copyfile(sp, dp)
            written.append(rel)
    return sorted(written)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--owner", required=True, help="GitHub-Name oder -Organisation, die die Images (ghcr.io) und das Repository besitzt")
    ap.add_argument("--version", required=True)
    ap.add_argument("--store-repo", default="deepdance-solo-pools-store", help="Name des gemeinsamen Store-Repositorys (Standard: deepdance-solo-pools-store)")
    ap.add_argument("--out", required=True, help="Zielordner (wird angelegt)")
    a = ap.parse_args()
    for f in render(a.owner, a.version, a.store_repo, a.out):
        print("geschrieben:", os.path.join(a.out, f))
    return 0


if __name__ == "__main__":
    sys.exit(main())
