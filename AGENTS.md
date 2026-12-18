# Projektregeln

## Qualitätsgrenze

- Vor der Übergabe einer Codeänderung muss `scripts/check.sh` erfolgreich laufen. Das Skript baut und führt die Host-Tests des CH9329-Codecs aus, prüft und testet den Vermittler in Python (Unittest gegen Fake-COM-Port, Fake-Capture und gespeicherte Frames) und baut, sofern ESP-IDF unter `~/esp/esp-idf` (oder `IDF_PATH`) liegt, die ESP32-S3-Firmware.
- Firmware-Hosttests kompilieren mit `-Wall -Wextra -Werror -pedantic`; Compilerwarnungen sind Fehler.

## Hardware und Zielgerät

- Steuere Capture-Stick, ESP32 und Zielgerät nur über die `crashcart`-CLI (`vermittler/bin/crashcart`). Fehlt eine Funktion, ergänze sie im Vermittler mit Test, statt Skripte direkt gegen `/dev/tty*`, `/dev/video*` oder `ustreamer` zu schreiben. Beende den Vermittler nicht für Experimente: Ohne laufenden Capture-Stream meldet der MS2109-Stick kein HDMI, und das Ziel zeigt kein Bild.
- Das Zielgerät `nuk` hostet produktive Dienste. Jeder Neustart, jedes Herunterfahren und jeder Standby braucht eine eigene Freigabe des Users pro Vorgang; eine frühere Freigabe gilt nicht weiter.
- Beende Prozesse nur über ihre PID, nie per `pkill -f` mit Mustern, die auch die eigene Shell treffen.
- Nachweise (Videos, Screenshots) gehören nicht ungetrackt ins Repo; verlinke sie im Ticket als Anhang statt als lokalen Pfad.
