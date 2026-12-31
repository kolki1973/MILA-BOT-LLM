# Lua-Python-Schnittstelle: stderr_marker_v1

**Getestet mit der vorhandenen DCSS-0.35.0-Konsolenversion.**
Kein Patch, keine Systeminstallation, kein Netzwerktransport, keine
Aenderung der Lua-Sandbox. Der Hybrid bleibt deaktiviert.

## Transport

- Lua meldet eine streng begrenzte Textzeile mittels der offiziellen
  Funktion `crawl.stderr()`. Python liest den separaten stderr-Kanal.
- Eine Nachricht enthaelt Run-ID, Sequenz, Zug, HP/maxHP, Grund und die von
  Lua angebotenen Kandidaten. Beispiel:
  `MILA_BRIDGE/1 REQUEST 1234abcd5678ef90 1 43 12 19 tactic 0,1,2`.
- Python validiert die Nachricht und schreibt atomar einen kleinen
  Marker in den privaten, pro Lauf neu erzeugten Crawl-Datenordner.
  Beispiel: `mila_bridge_1234abcd5678ef90/reply_1_43_2.lua`.
- Lua prueft den Marker mit dem offiziellen `loadfile()` ausschliesslich
  auf erfolgreiche Kompilierung. **Der geladene Chunk wird niemals
  ausgefuehrt.** Der gewaehlte Kandidat steckt nur im Dateinamen.
  Der Produktions-Publisher schreibt stets die fixe Konstante
  `return true`, niemals erstellten Modellcode.
- Der Client liest nur Kandidaten der eigenen Anfrage. Alte Runs,
  Sequenzen, Zuege und nicht angebotene Kandidaten werden ignoriert;
  mehrere Antworten gleichzeitig werden abgelehnt. Eine Anfrage wird
  nach einer begrenzten Zahl von Polls oder bei Zugwechsel verworfen.
  Die Poll-Funktion wartet selbst nicht und sendet keine Spielbefehle.

Die Kandidaten sind vorlaeufig: 0=kein Rat, 1=Rueckzug, 2=Regeneration,
3=Erkundung, 4=Ausruestung bewerten. Der Transport fuehrt keine dieser
Handlungen aus.

## Tests

Vom Projektordner aus:

    .venv/bin/python -m unittest discover -s tests -v
    .venv/bin/python -m bridge.smoke_test

Der zweite Test startet nur einen privaten Konsolen-Crawl-Testcharakter
mit eigenem HOME, -dir, RC, Makros und Morgue. Er fuehrt keine Spielzuege
aus, verwendet einen simulierten Python-Berater, beendet exakt seinen
eigenen Crawl-Prozess und verwirft den temporären Spielstand. Die kleine
Wartezeit im Testfixture ist NICHT Bestandteil des Lua-Clients.

## Grenzen / naechster Schritt

- Die standardmaessige CLua-Sandbox enthaelt weder io, os noch package.
  Absolute loadfile-Pfade wurden nicht gefunden; ein relativer Pfad
  unter einem isolierten Crawl-Datenordner funktioniert.
- Der Test gilt fuer die lokale DCSS-0.35.0-Konsolenbinary. Lokale Tiles
  und WebTiles sind noch nicht end-to-end geprueft.
- Der Adapter muss noch in die 0.34-Lua-Basis portiert werden (Ziel 0.35).
  Ein optionaler nicht-blockierender Python-Worker fuer Ollama folgt.
- Exakte Zugbindung ist konservativ, kann ein langsames LLM-Ergebnis
  aber veralten lassen. Vor Aktivierung eine unveraenderte taktische
  Situation mit explizitem Kontextfingerabdruck und Wandzeitfrist
  validieren; auch dann bleibt Lua die entscheidende Instanz.
- Vor Dauerbetrieb: Aufraeumen alter Marker, Rate-Limits, Ueberlast-
  und Ausfallbehandlung des Workers; Spielstart und Lernlog integrieren.

## Erweiterung 29.12.2026: Qwen und Protokoll v2

V2 ergaenzt die V1-Momentaufnahme um Ebene, XL, Anzahl bekannter sichtbarer
Gegner und ein Gefahrensignal. V1 bleibt kompatibel. Beispiel:

    MILA_BRIDGE/2 REQUEST 1234abcd5678ef90 1 43 12 19 tactic 0,1 D:3 4 2 1

Der reale Qwen-Worker ist in advisor/ implementiert und geprueft.
Begrenzte asynchrone Kandidatenauswahl; der Lua-Hook in lua/ported/mb.lua
ist im Shadow-Modus, nur bei Blockade oder explizitem Probe-Flag.
Der Kombitest beobachtete die korrekte Ablehnung eines inzwischen
veralteten Vorschlags bei Zug 8. Das Modell antwortete mit 0 (kein Rat).
Keine Aenderung der Lua-Spielentscheidung. Die fruehere Liste offener
Punkte oben ist historisch; die verbleibenden Punkte sind persistenter
Spielstart, Kontextvalidierung fuer tatsaechliche Taktik, Modell-/Wissens-
integration fuer reichere Situationen, Markerbereinigung und Tiles/WebTiles.

Die aktive Lua-Arbeitskopie wurde zuletzt auf den vorhandenen aktuellen
MB35-Alpha.3-Hotfix-Stand rebasiert. 443 Regressionen und der kombinierte
0.35-/Qwen-Test mit 631 Zuegen bestanden. Qwen-Inferenz 238,59 ms warm;
Antwort bei inzwischen fortgeschrittenem Zug in Python und Lua verworfen.
