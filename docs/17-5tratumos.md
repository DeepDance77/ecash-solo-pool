# Phase 17 – 5tratumOS

> **Hinweis zur Zugehörigkeit:** Dieses Projekt ist **kein offizielles Produkt** von 5tratum/WillItMod und steht in keiner Verbindung zu deren Marken. Die Namen werden nur genannt, um die Kompatibilität zu beschreiben (so erlaubt es deren Markenrichtlinie). Es wurden keine Logos, Texte oder Quelltexte übernommen.

## Was bekannt ist
Aus den öffentlichen Store-Dateien (nur gelesen) ergibt sich: Apps für 5tratumOS liegen im **Umbrel-Format** (`umbrel-app.yml` + `docker-compose.yml`). Die App aus Phase 18 (`umbrel/ecash-solo-pool/`) ist deshalb der Kandidat für 5tratumOS.

## Was **nicht** bekannt ist
Ob 5tratumOS **eigene (fremde) App-Stores** einbinden kann und wie, ist aus den vorliegenden Dateien **nicht belegt**: Im Changelog taucht ein Hinweis auf „custom store" auf, eine Spezifikation für Dritte liegt nicht vor. Auch ob die Basis (Umbrel-Compose, `app_proxy`) in allen Punkten wie in umbrelOS arbeitet, ist ungeprüft. Es wird **keine Systemdatei von 5tratumOS verändert**.

## Vorgehen (zu prüfen auf einem Pi mit 5tratumOS)
1. Store-Verzeichnis erzeugen und als eigenes GitHub-Repository veröffentlichen (siehe `docs/18-umbrel.md`).
2. In der Oberfläche von 5tratumOS nach der Möglichkeit suchen, einen **Community-/Custom-Store per GitHub-URL** hinzuzufügen (so wie in umbrelOS). Wenn vorhanden: URL des Store-Repositorys eintragen, App „eCash Solo Pool" installieren.
3. Wenn 5tratumOS das nicht anbietet: **Nicht** auf dem System herumbasteln. Alternativen: (a) den Hersteller über dessen offizielle Kanäle nach der Einbindung fremder Apps fragen, (b) den Pi mit Raspberry Pi OS betreiben (Phase 16), (c) die Docker-Compose-Variante aus `docker-compose.yml` neben 5tratumOS betreiben – **nur** wenn dessen Dokumentation das ausdrücklich erlaubt.
4. Nach der Installation: Dashboard über den Port der App öffnen (8781 hinter dem App-Proxy), dann wie in Phase 16 (kein Passwort).

## Anforderungen aus dem Auftrag
| Anforderung | Stand |
|---|---|
| als eigenständige App installierbar | Umbrel-Format vorhanden und geprüft; Installation in 5tratumOS **ungeprüft** |
| keine internen Systemdateien verändern | erfüllt (die App schreibt nur in ihren eigenen App-Datenordner) |
| Installation über die App-Oberfläche | abhängig von der Store-Einbindung (siehe oben) |
| Dashboard direkt erreichbar | über den App-Proxy (Port 8781) – ungeprüft |
| Updates ohne Datenverlust | Daten liegen unter `${APP_DATA_DIR}/data`; Update ersetzt nur die Images – ungeprüft |
