# OS-Install-Crashcart

Portables KVM-Crashcart für agentengesteuerte OS-Installationen. Ein Agent
bedient ein Zielgerät ohne Netzwerkzugang über BIOS/UEFI, Bootmenüs und
Installer: Bild per HDMI-Capture, Tastatur und Maus per USB-HID.

```
Ziel (nuk)                          Crashcart                     Host (latitude)
┌───────────┐  HDMI   ┌─────────────────────┐  USB   ┌───────────────┐
│  Grafik   ├────────►│ MS2109-Capture      ├───────►│ ustreamer     │
│  USB-HID  │◄────────┤ ESP32-S3 (CH9329)   │◄─UART──┤ COM 9600 8N1  │
└───────────┘  USB    └─────────────────────┘        └───────┬───────┘
                                                             │ Unix-Socket
                                                      ┌──────▼───────┐
                                                      │ Vermittler   │
                                                      └──────▲───────┘
                                                             │ JSON-CLI
                                                          Agent
```

Der ESP32 bezieht Strom über die UART-Brücke von `latitude` und bleibt
dadurch erreichbar, auch wenn das Ziel aus ist.

## Komponenten

| Pfad | Inhalt |
|---|---|
| `firmware/` | ESP32-S3-Firmware: Boot-Tastatur, relative und absolute Maus als drei HID-Interfaces, CH9329-Protokoll über UART. Details: [firmware/README.md](firmware/README.md) |
| `vermittler/` | Host-Daemon auf `latitude`: hält Capture-Stream und COM-Port exklusiv, CLI mit JSON-Ausgabe und Exit-Codes, Vorschaufenster. Details: [vermittler/README.md](vermittler/README.md) |
| `vermittler/skill/` | Bedien-Skill für Agents: Arbeitsschleife, Befehle, Sicherheitsregeln |
| `docs/ADR.md` | Architekturentscheidungen |
| `scripts/check.sh` | Qualitätsgrenze: C-Hosttests, Python-Tests, ESP-IDF-Build |

## Schnellstart

```bash
# Host
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r vermittler/requirements.txt
sudo apt install ustreamer

# Firmware (ESP-IDF 5.5, esp_tinyusb)
source ~/esp/esp-idf/export.sh
idf.py -C firmware build
idf.py -C firmware -p /dev/ttyACM0 flash
```

```bash
export CRASHCART_CONTROLLER=mein-agent
vermittler/bin/crashcart screenshot
vermittler/bin/crashcart click 640 360
vermittler/bin/crashcart type "hallo"
vermittler/bin/crashcart repeat F2 --duration 10
vermittler/bin/crashcart wait change --timeout 30
vermittler/bin/crashcart info
```

Der Daemon startet beim ersten Aufruf selbst, hält den Capture-Stream offen
und öffnet ein Vorschaufenster. Jede Antwort ist JSON; Exit-Codes: `0`
Erfolg, `1` interner Fehler, `2` ungültige Eingabe, `3` Timeout, `4`
Hardware-/Capture-Fehler, `5` anderer Agent steuert, `6` Screenshot veraltet,
`7` abgebrochen.

Wichtige Umgebungsvariablen (Details in [vermittler/README.md](vermittler/README.md)):
`CRASHCART_CONTROLLER` (Pflicht für Eingaben), `CRASHCART_STATE_DIR`,
`CRASHCART_SERIAL_PORT`, `CRASHCART_CAPTURE_DEVICE`, `CRASHCART_PREVIEW`.

## Betriebsregeln

- Der MS2109 meldet HPD/EDID nur bei laufendem UVC-Stream. Daemon und Stream
  während BIOS/Neustart nicht stoppen; bei schwarzem Bild oder Timeout zuerst
  Stream und Daemon prüfen, nicht Kabel oder Standby verdächtigen.
- `/dev/video*` und `/dev/tty*` nie selbst öffnen, nur die CLI verwenden.
- Destruktive Aktionen (Partitionieren, Formatieren, Installationsziel) nur
  nach ausdrücklicher Freigabe; Neustart, Herunterfahren und Standby jeweils
  pro Vorgang freigeben lassen.
- Nach jedem Signalwechsel `wait stable`, dann `screenshot`, dann genau eine
  Aktion.

## Tests

```bash
./scripts/check.sh
```

Läuft ohne Hardware gegen Fake-COM-Port, Fake-Capture und gespeicherte
Frames; baut zusätzlich die Firmware, wenn ESP-IDF gefunden wird.

## Stand

- Firmware (#8) und Vermittler (#9) sind umgesetzt, geprüft und abgenommen.
- Offen ist die Abnahme #10: Schritte 1–2 sind belegt, Schritt 3
  (Debian-Installation auf einen zweiten USB-Stick bei deaktivierter NVMe)
  braucht Sticks, Wartungsfenster und Freigabe.
- Spec und Tickets: <https://github.com/Bene77-w/os-install-crashcart/issues>
