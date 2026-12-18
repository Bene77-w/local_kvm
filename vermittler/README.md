# Vermittler

Der Vermittler (`vermittler/`) ist die Host-Software auf `latitude`. Ein
Daemon-Prozess hält den Capture-Stick (MS2109 über `ustreamer`) und den
COM-Port zum ESP32-S3 dauerhaft offen. Agents sprechen ausschließlich über
die CLI `vermittler/bin/crashcart` mit ihm und greifen nie direkt auf
`/dev/video*` oder `/dev/tty*` zu.

## Architektur

- **CLI** (`crashcart_mediator/cli.py`) sendet eine JSON-Anfrage über einen
  Unix-Socket an den Daemon und startet ihn bei Bedarf automatisch. Jede
  Antwort ist ein JSON-Objekt (auch bei Syntaxfehlern); Exit-Codes: `0`
  Erfolg, `1` interner Fehler, `2` ungültige Eingabe, `3` Timeout, `4`
  Hardware-/Capture-/Gerätefehler, `5` anderer steuernder Agent aktiv.
- **Daemon** (`crashcart_mediator/daemon.py`) verarbeitet Anfragen
  nacheinander (Serialisierung), hält eine Steuerungs-Lease (300 s ohne
  Aktivität) für höchstens einen aktiven Agenten und gibt bei Fehlern sowie
  beim Beenden alle Tasten und Maustasten frei.
- **Capture** (`crashcart_mediator/capture.py`) startet `ustreamer`
  (`--format=MJPEG --resolution=1920x1080 --desired-fps=30`) auf
  `127.0.0.1:8080` und holt Snapshots per HTTP. Platzhalter-Frames
  (schwarz/grün) werden verworfen und nie als Screenshot ausgeliefert.
- **MS2109-Capture-Stick:** Der Stick meldet HPD/EDID am HDMI-Eingang nur,
  solange ein UVC-Videostream geöffnet ist; ohne aktiven Stream bleibt er
  für die Grafikquelle `disconnected` und liefert schwarze Frames. Deshalb
  muss der Stream (z. B. `ustreamer` oder GStreamer) bereits laufen, bevor
  der Zielrechner Grafik ausgibt, und darf während Aufnahme oder
  BIOS-Phase nicht geschlossen werden.
- **Vorschau** (`preview.py`) startet mit dem Daemon automatisch ein
  resizbares GTK-Fenster, das Snapshots des laufenden `ustreamer` abruft
  (kein eigener Gerätezugriff). Das normale Fenster lässt sich minimieren
  oder in den Hintergrund legen; Schließen beendet nur die Vorschau, nicht
  Stream oder Daemon. Ohne `DISPLAY`/`WAYLAND_DISPLAY` oder mit
  `CRASHCART_PREVIEW=0` wird sie still übersprungen.
- **COM-Port** (`crashcart_mediator/serial_port.py`) spricht CH9329 mit
  9600 Baud 8N1. Die Firmware versteht `0x01`, `0x02`, `0x04`, `0x05`;
  Fehlerstatus E1–E6 werden als Hardwarefehler gemeldet. `repeat`
  überspringt transiente `E6`-Antworten während der USB-Reenummerierung
  beim Neustart und meldet `count`/`failed`; ohne einen erfolgreichen
  Tastendruck schlägt der Befehl fehl.
- **Bild/Geometrie** (`image_ops.py`, `geometry.py`) skaliert Screenshots
  auf höchstens 1280 px Breite (1920×1080 → 1280×720) und rechnet
  Klick-Koordinaten aus dem ausgelieferten Screenshot auf CH9329 0…4095 um.
- **Tastatur** (`keyboard.py`) enthält US- und DE-Layouts; das Layout ist
  Sitzungszustand und wird über `layout` bzw. `type --layout` umgeschaltet.

## Installation

Voraussetzungen: Linux, Python 3.12, `ustreamer` (z. B.
`sudo apt install ustreamer`), `Pillow` und `pyserial`; für das
Vorschaufenster zusätzlich GTK3 über PyGObject (`python3-gi`,
`python3-gi-cairo`, `gir1.2-gtk-3.0`).

```bash
cd /home/bene/Projekte/local_kvm
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r vermittler/requirements.txt
```

Konfiguration über Umgebungsvariablen (Standardwerte in Klammern):

- `CRASHCART_STATE_DIR` (`~/.local/state/os-install-crashcart`, Socket,
  Log, Screenshots)
- `CRASHCART_SERIAL_PORT` (erstes `/dev/serial/by-id/usb-1a86_*`, sonst
  `/dev/ttyACM0`)
- `CRASHCART_CAPTURE_DEVICE`
  (`/dev/v4l/by-id/usb-MACROSILICON_USB_Video-video-index0`)
- `CRASHCART_USTREAMER` (`ustreamer`), `CRASHCART_USTREAMER_PORT` (`8080`)
- `CRASHCART_CONTROLLER` (`default`)
- `CRASHCART_PREVIEW` (automatisch bei gesetztem `DISPLAY` oder
  `WAYLAND_DISPLAY`; `0` deaktiviert das Vorschaufenster)

## CLI

Alle Befehle geben JSON aus; Beispiele:

```bash
vermittler/bin/crashcart screenshot
vermittler/bin/crashcart key ctrl+alt+Delete
vermittler/bin/crashcart repeat F2 --duration 10 --interval 0.15
vermittler/bin/crashcart layout de
vermittler/bin/crashcart type "Text mit äöüß"
vermittler/bin/crashcart click 640 360
vermittler/bin/crashcart double-click 640 360
vermittler/bin/crashcart right-click 640 360
vermittler/bin/crashcart scroll 3
vermittler/bin/crashcart rmove 50 0
vermittler/bin/crashcart rclick 10 10
vermittler/bin/crashcart drag 100 100 500 300
vermittler/bin/crashcart release
vermittler/bin/crashcart wait change --timeout 30
vermittler/bin/crashcart wait stable --timeout 30
vermittler/bin/crashcart info
```

Siehe [skill/SKILL.md](skill/SKILL.md) für die vollständige
Arbeitsanleitung für Agents.

## Tests

```bash
./scripts/check.sh
# oder gezielt:
PYTHONPATH=vermittler python3 -m unittest discover -s vermittler/tests -t vermittler
```

Die Tests laufen ohne Hardware gegen einen Fake-COM-Port, gespeicherte
Platzhalter-/Desktop-Frames (`tests/fixtures/`) und einen Fake-Capture.
