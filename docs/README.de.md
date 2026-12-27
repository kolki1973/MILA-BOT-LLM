# MILA-BOT-LLM – Installation und Betrieb

MILA-BOT-LLM spielt Dungeon Crawl Stone Soup 0.35.0 autonom mit einem lokalen Sprachmodell. Es liest das WebTiles-Protokoll direkt; es braucht weder Bildschirmaufzeichnung noch einen Patch des Spiels. Das Spiel kann im Browser beobachtet werden.

## Voraussetzungen

Linux x86_64 (getestet unter Gentoo), Python 3.13 mit venv/pip, Git, GNU make, GCC/G++, Perl, pkg-config, curl, tar, zstd und util-linux. Für die native DCSS-Kompilierung siehe die [Original-Build-Anleitung](https://github.com/crawl/crawl/blob/0.35.0/crawl-ref/INSTALL.md). Systembibliotheken und GPU-Treiber müssen vorhanden sein. Das Projekt installiert selbst nichts über Portage, apt oder andere Systempaketmanager.

Empfohlenes LLM: **Qwen3 8B Q4_K_M** (`qwen3:8b-q4_K_M`, rund 5,2 GB als Download). Eine RTX 4070 mit 12 GB VRAM und 32 GB RAM wurde erfolgreich auf dem Entwicklungsrechner eingesetzt. CPU-Inferenz ist grundsätzlich möglich, aber langsamer. Mindestens 20 GB freier Speicher werden empfohlen.

## Einrichten

```bash
git clone https://github.com/kolki1973/MILA-BOT-LLM.git
cd MILA-BOT-LLM
JOBS=6 ./install.sh
./start.sh
```

Das Skript lädt das offizielle DCSS-Release 0.35.0, kompiliert nativ, richtet eine eigene Python-Umgebung ein, lädt die offizielle Ollama-Version samt Prüfsumme und holt das Modell. Es arbeitet mit lokalen Projektpfaden und ohne Root. Bei Bedarf `PYTHON=/pfad/python3.13` setzen. Das Projektverzeichnis sollte keine Leerzeichen enthalten. Die Erstinstallation benötigt Internet; der normale Spielbetrieb läuft lokal.

**Zuschauen:** http://127.0.0.1:8080/ öffnen und MilaBot in der Lobby auswählen. Zum Zuschauen ist kein Bot-Passwort nötig.

**Beenden:** Einmal Strg+C drücken und warten, bis der Bot seinen Spielstand gespeichert und die Dienste beendet hat. Mit `./start.sh` weiterspielen (gleicher lokaler Account und Save-Pfad). Bei nicht bestätigter Speicherung erscheint ein Fehler; nie gewaltsam beenden, wenn es sich vermeiden lässt. Die vorherige Unterhaltung des LLM wird nicht exakt wiederhergestellt.

## Weitere Befehle

- `./start.sh --services-only`: nur WebTiles und Ollama starten.
- `./start.sh --single`: nach einem Charakter beenden.
- `./install.sh --skip-model` / `./start.sh --pull-model`: Modell separat herunterladen.
- `./start.sh --benchmark`: strukturierte Entscheidungen testen.
- `./start.sh --pilot --steps 24`: isolierter Testlauf mit neuem Testaccount.
- `./test.sh`: Offline-Tests ohne Spiel oder Modell.

Spielsaves, Accountdaten, Konfiguration, Logs, Erfahrungsdaten und Modelle bleiben im lokalen Projektordner und werden von Git ignoriert. JSONL-Erfahrungsdaten können genutzt werden, um für einen Lua-Bot Regeln abzuleiten; das ist kein automatisches Training des LLM.

Bei einem Todesbildschirm schließt der Treiber die bekannten Abschlussdialoge ohne LLM. Erst die Servermeldung bestätigt den Tod. Bei zwölf Entscheidungen ohne Fortschritt wird angehalten und ein lebender Charakter nach Möglichkeit gespeichert.

Das Projekt ist experimentell. Autonomer Spielbetrieb und Speicher-/Fortsetzungslogik wurden auf dem Gentoo-Entwicklungsrechner geprüft. Eine komplette Neuinstallation dieses Veröffentlichungsskripts auf einem sauberen Rechner steht noch aus. Lizenz- und Herkunftshinweise: [PROVENANCE.md](PROVENANCE.md).
