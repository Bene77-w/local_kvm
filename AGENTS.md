# Projektregeln

## Qualitätsgrenze

- Vor der Übergabe einer Codeänderung muss `scripts/check.sh` erfolgreich laufen. Das Skript baut und führt die Host-Tests des CH9329-Codecs aus, prüft und testet den Vermittler in Python (Unittest gegen Fake-COM-Port, Fake-Capture und gespeicherte Frames) und baut, sofern ESP-IDF unter `~/esp/esp-idf` (oder `IDF_PATH`) liegt, die ESP32-S3-Firmware.
- Firmware-Hosttests kompilieren mit `-Wall -Wextra -Werror -pedantic`; Compilerwarnungen sind Fehler.

## Hardware

- Lies vor jedem Zugriff auf Capture-Stick, ESP32 oder Zielgerät `vermittler/skill/SKILL.md`.
