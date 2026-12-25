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
  Hardware-/Capture-/Gerätefehler, `5` anderer steuernder Agent aktiv, `6`
  Screenshot veraltet (neuen holen), `7` abgebrochen, `130` Strg+C im
  Client. Gleichzeitige
  Erstaufrufe starten den Daemon nur einmal.
- **Not-Aus:** Bricht der Client ab (Strg+C, Timeout), bemerkt der Daemon
  die getrennte Verbindung, beendet die laufende Eingabe und gibt alles frei.
  `release` aus einer zweiten Shell bricht laufende und wartende Aktionen
  ebenfalls sofort ab, statt hinter ihnen zu warten.
- **Daemon** (`crashcart_mediator/daemon.py`) nimmt Anfragen parallel an,
  führt sie aber nacheinander aus (Serialisierung), hält eine
  Steuerungs-Lease (300 s ohne Aktivität) für höchstens einen aktiven
  Agenten und gibt bei Fehlern sowie beim Beenden alle Tasten und
  Maustasten frei. Eingaben und `stop` brauchen eine Agentenkennung
  (`CRASHCART_CONTROLLER`) und sind gesperrt, solange ein anderer Agent
  steuert; Lesebefehle und die Not-Freigabe `release` nicht, `release`
  übernimmt keine Lease. `ustreamer` und Vorschau enden mit dem Daemon, auch
  wenn er hart beendet wird.
- **Capture** (`crashcart_mediator/capture.py`) startet `ustreamer`
  (`--format=MJPEG --resolution=1920x1080 --desired-fps=30`) auf
  `127.0.0.1` auf einem freien Port und holt Snapshots per HTTP. Platzhalter-Frames
  (schwarz/grün/„NO SIGNAL“) und Bilder, die `ustreamer` als offline meldet
  (`X-UStreamer-Online: false`), werden verworfen und nie als Screenshot
  ausgeliefert. Als schwarzer Platzhalter gilt nur ein Bild, in dem
  weniger als 8 Pixel heller als 40 sind; ein Cursor oder eine einzelne
  Bootzeile auf Schwarz ist ein gültiges Bild.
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
  115200 Baud 8N1. Firmware und Vermittler müssen dieselbe Baudrate haben;
  antwortet der ESP32 gar nicht, läuft dort womöglich noch eine Firmware mit
  9600 Baud: neu flashen. Die Firmware versteht `0x01`, `0x02`, `0x04`, `0x05`;
  Fehlerstatus E1–E6 werden als Hardwarefehler gemeldet. `repeat`
  überspringt transiente `E6`-Antworten während der USB-Reenummerierung
  beim Neustart und meldet `count`/`failed`; gezählt wird nur ein Druck mit
  bestätigter Freigabe. Ohne einen erfolgreichen Tastendruck oder ohne
  bestätigte Freigabe schlägt der Befehl fehl. Antworten werden am Header
  `57 AB` und der Prüfsumme neu synchronisiert, Störbytes und verspätete
  Antworten übersprungen. Wird das COM-Kabel abgezogen, scheitert der nächste
  Befehl mit Exit-Code `4`; danach öffnet jeder Befehl den Port neu, ohne
  Daemon oder Stream neu zu starten. Die gescheiterte Eingabe wird nicht
  nachgeholt.
- **Halten:** `--hold` über 0,5 s sendet den gedrückten Zustand alle 0,5 s
  erneut, damit der Freigabe-Watchdog der Firmware (2 s) nicht vorzeitig
  loslässt.
- **Bild/Geometrie** (`image_ops.py`, `geometry.py`) skaliert Screenshots
  auf höchstens 1280 px Breite (1920×1080 → 1280×720) und rechnet
  Klick-Koordinaten aus dem ausgelieferten Screenshot auf CH9329 0…4095 um.
  Koordinatenbefehle (`move`, `click`, `double-click`, `right-click`,
  `drag`) prüfen vorher, ob der Bildschirm noch dem Screenshot entspricht
  (Auflösung gleich, höchstens 0,3 % veränderte Bildfelder bei 128×72);
  sonst Exit-Code `6`. `wait` ändert die Klick-Geometrie nicht. Bezugsbild
  und `wait change`-Basis gelten je Agentenkennung: Screenshots eines
  zuschauenden Agenten verschieben die Klickprüfung des steuernden nicht.
- **Bedienhilfen für Agents:** Jede Eingabe nimmt `--screenshot` (wartet
  auf Änderung und stehendes Bild, liefert dann einen Screenshot),
  `key --count` drückt mehrfach, `keys` sendet eine Tastenfolge und wartet
  nach jedem Schritt auf ein stehendes Bild, `screenshot --region` liefert einen
  Ausschnitt in voller Auflösung, `info` meldet unter `capture.signal` den
  Bildzustand (`ok`, `placeholder`, `offline`, `error`).
- **Tastatur** (`keyboard.py`) enthält US- und DE-Layouts; das Layout ist
  Sitzungszustand und wird über `layout` bzw. `type --layout` umgeschaltet.
  Es gilt für `type` und für einzelne Zeichen in `key`/`repeat` (`key y`
  ergibt im Layout `de` ein y); benannte Tasten (`F2`, `minus`, `Delete`)
  sind physische Tasten.

- **Screenshots** liegen unter `screenshots/` im Zustandsverzeichnis. Der
  Daemon behält die letzten 20 und löscht sie beim Beenden; Dateien aus
  `--output` rührt er nicht an. Der Live-Stream wird nicht gespeichert.

## Installation

Voraussetzungen: Linux, Python 3.12, `ustreamer` (z. B.
`sudo apt install ustreamer`), `Pillow` und `pyserial`; für das
Vorschaufenster zusätzlich GTK3 über PyGObject (`python3-gi`,
`python3-gi-cairo`, `gir1.2-gtk-3.0`).

```bash
cd local_kvm
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r vermittler/requirements.txt
# für Entwicklung zusätzlich ruff und mypy (prüft scripts/check.sh)
.venv/bin/pip install -r vermittler/requirements-dev.txt
```

Konfiguration über Umgebungsvariablen (Standardwerte in Klammern):

- `CRASHCART_STATE_DIR` (`~/.local/state/os-install-crashcart`, Socket,
  Log, Screenshots)
- `CRASHCART_SERIAL_PORT` (erstes `/dev/serial/by-id/usb-1a86_*`, sonst
  `/dev/ttyACM0`)
- `CRASHCART_CAPTURE_DEVICE`
  (`/dev/v4l/by-id/usb-MACROSILICON_USB_Video-video-index0`)
- `CRASHCART_USTREAMER` (`ustreamer`), `CRASHCART_USTREAMER_PORT` (freier
  Port; `info` nennt unter `stream_url` die Adresse des Live-Bilds)
- `CRASHCART_CONTROLLER` (kein Standard; Pflicht für Eingaben)
- `CRASHCART_PREVIEW` (automatisch bei gesetztem `DISPLAY` oder
  `WAYLAND_DISPLAY`; `0` deaktiviert das Vorschaufenster)

## CLI

Alle Befehle geben JSON aus; Beispiele:

```bash
vermittler/bin/crashcart screenshot
vermittler/bin/crashcart screenshot --region 400 200 320 120
vermittler/bin/crashcart key ctrl+alt+Delete
vermittler/bin/crashcart key Down --count 4 --screenshot
vermittler/bin/crashcart keys up:25 down:6 Return --screenshot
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
Arbeitsanleitung für Agents und [skill/PS4.md](skill/PS4.md) für die PS4.

## Tests

```bash
./scripts/check.sh
# oder gezielt:
PYTHONPATH=vermittler python3 -m unittest discover -s vermittler/tests -t vermittler
```

Die Tests laufen ohne Hardware gegen einen Fake-COM-Port, gespeicherte
Platzhalter-/Desktop-Frames (`tests/fixtures/`) und einen Fake-Capture.
