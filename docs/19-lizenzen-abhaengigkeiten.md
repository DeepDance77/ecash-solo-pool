# Phase 19 – Lizenzen der Abhängigkeiten, Versionierung, Automatisierung

> **Stand:** Die Lizenzangaben stammen aus dem Wissen über die jeweiligen Projekte und wurden **nicht automatisch aus den installierten Paketen ausgelesen** (kein Netzwerk in der Entwicklungsumgebung). Vor einer Veröffentlichung bitte mit `pip-licenses` bzw. `npx license-checker --production` gegenprüfen.

## Eigener Code
PolyForm Strict License 1.0.0 (`LICENSE`): nichtkommerzielle Nutzung erlaubt, Verändern und Weitergeben nicht. Die unten genannten Fremdkomponenten behalten ihre eigenen Lizenzen. Kein Code aus ckpool (GPLv3), 5tratumOS/AxeSuite/5tratStore (BSL 1.1) oder AxeXEC.

## Laufzeit-Abhängigkeiten
| Paket | Verwendung | Lizenz |
|---|---|---|
| Python-Standardbibliothek (sqlite3, asyncio, hashlib …) | Stratum, Datenbank, Kryptografie (scrypt, SHA256d) | PSF |
| fastapi | HTTP-Transport des Dashboards | MIT |
| uvicorn | ASGI-Server | BSD-3-Clause |
| websockets | WebSocket für uvicorn | BSD-3-Clause |
| React, React DOM | Dashboard | MIT |
| Bitcoin ABC 0.34.6 (Quelltext, selbst gebaut ohne jemalloc) | Node (eigener Container) | MIT |
| tini | Init im Pool-Container | MIT |

## Nur Entwicklung / Test
esbuild (MIT), TypeScript (Apache-2.0), @types/* (MIT), Playwright (Apache-2.0), httpx (BSD-3-Clause).

## Ergebnis
Keine Abhängigkeit mit Copyleft-Wirkung auf den eigenen Code. Es werden keine Bibliotheken eingebunden, die eine private Schlüsselverwaltung brauchen.

## Versionierung
- Einzige Quelle: Datei `VERSION` (SemVer `MAJOR.MINOR.PATCH`). `scripts/check_version.py` prüft, dass alle `pyproject.toml`, `__version__` und `package.json` übereinstimmen (Test `tests/test_version.py`, CI-Schritt).
- Release: Version in `VERSION` und den genannten Dateien erhöhen, `CHANGELOG.md` ergänzen, Tag `vX.Y.Z` setzen. Der Release-Workflow bricht ab, wenn Tag und `VERSION` nicht zusammenpassen.

## GitHub-Workflows (`.github/workflows/`) – **nie ausgeführt**
| Datei | Zweck |
|---|---|
| `ci.yml` | Python-Tests (3.11–3.13), Versionsprüfung, FastAPI-Transport-Smoketest, Frontend (Typprüfung, Tests, Build), Shell-/Compose-Prüfung |
| `docker.yml` | Bau des Pool-Images für amd64 und arm64 (ohne Veröffentlichung); Node-Image (nativ je Architektur) mit den Werten aus `ecash-node/versions.env` |
| `security.yml` | CodeQL, `npm audit`, `pip-audit`, Secret-Scan (wöchentlich und bei jeder Änderung) |
| `release.yml` | bei Tag `vX.Y.Z`: Tests, Multi-Arch-Images nach ghcr.io, Store-Archiv, GitHub-Release |
| `dependabot.yml` | wöchentliche Updates für npm, Actions und Docker |

Die YAML-Dateien sind syntaktisch geprüft; ihr Ablauf auf GitHub ist **ungeprüft**.

## Abhängigkeiten sperren (offen)
Es gibt **keine Lock-Dateien** (`package-lock.json`, Python-Lock): Ohne Netzwerk lassen sie sich hier nicht erzeugen, und erfundene Versionen wären falsch. Auf einem Rechner mit Netzwerk: `cd frontend && npm install` (erzeugt `package-lock.json`, einchecken), danach im Dockerfile `npm ci` statt `npm install` verwenden. Für Python empfiehlt sich ein Lock mit `pip-compile`. Bis dahin sind Versionen nur nach unten begrenzt.
