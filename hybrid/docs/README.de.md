# MILA NEXT – der Bot, der aus eigenen Spielen lernt

Eigenständiges Lua/Python-Projekt für Dungeon Crawl Stone Soup 0.35.0.
Qwen3-8B V3 läuft lokal über Ollama, entscheidet ausschließlich zwischen
geprüften Angeboten, und der Lua-Bot prüft jede Aktion. Kein Docker,
keine Cloud-API, keine Weitergabe von Spielständen.

## Installation

Linux x86_64, funktionierender NVIDIA-Treiber, bevorzugt 12 GB VRAM,
32 GB RAM und mindestens 100 GB freier Speicher:

    git clone https://github.com/kolki1973/MILA-BOT-LLM.git
    cd MILA-BOT-LLM/hybrid
    ./install.sh
    ./start.sh

Unter Ubuntu/Debian installiert das Skript die Systemabhängigkeiten
mit apt/sudo. Gentoo/andere Distributionen: entsprechende Pakete laut
[englischer Dokumentation](../README.md) installieren, dann
./install.sh --skip-system. Python 3.11–3.13 erforderlich.
Erster Build und Modelldownload können erheblich dauern.

- Spiel: http://127.0.0.1:8083/#watch-MilaNext
- Cockpit: http://127.0.0.1:8085/live
- Standard: Dauerbetrieb; Strg+C speichert und beendet.
- Lernstatus: ./learn.sh --status.

Die mitgelieferte anonymisierte SQLite startet mit mehreren tausend
gemessenen Spielsituationen. Qwen nutzt sie sofort als Gedächtnis. Erst
nach einem Charaktertod, wenn genügend vielfältige Fälle vorliegen,
folgt ein echtes QLoRA-Training. Ein neues GGUF wird nur übernommen,
wenn es die bisherige Prüfbank und neue unabhängige Fälle besteht.
V3 bleibt Rückfallversion. Mit --no-self-learn bleibt das neuronale
Training aus; mit --v3-model wird die V3 fest verwendet.

**Experimentelle Vorschau:** Quellcode, Daten, Adapter und Installationsskript
sind vorhanden; das Skript wurde syntaktisch und per Komponenten-/Unit-Test
geprüft, nicht auf einem komplett frischen Linux-System. Der automatische
neuronale Trainingszyklus hat noch keinen realen qualifizierten Durchlauf
abgeschlossen. Keine Garantie für bessere Spielresultate.

[Englisch](../README.md) · [Lizenzen](../NOTICE.md)

## Update am 31.12.2026
Frühe Gegnergruppen werden zusätzlich nach ihrer gemeinsamen Bedrohung beurteilt.
Gefährliche Fernkämpfer lösen frühere taktische Beratung und gegebenenfalls
Nebelschutz aus; eine nachweislich sichtunterbrechende Bewegung hat Vorrang
vor einer ungünstigen Verfolgungseinschätzung. Auch ohne erneute Qwen-Abfrage
werden tatsächlich geprüfte Handlungsalternativen eines Lua-Spielzugs
protokolliert. Die Freigabeschwellen des neuronalen Trainings bleiben bestehen.
