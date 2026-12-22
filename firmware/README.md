# ESP32-S3-Firmware: CH9329-Brücke

Die Firmware läuft auf einem ESP32-S3 und stellt am Zielgerät ein
USB-HID-Gerät bereit. Sie nimmt hostseitig Befehle im WCH-CH9329-Protokoll
über den `COM`-Port (QinHeng-UART-Brücke, 115200 Baud 8N1) entgegen und meldet
sich zielseitig als Composite-Gerät mit drei HID-Interfaces an (den
HDMI-Capture-Stick bedient der Vermittler auf dem Host, nicht die Firmware):

| Interface | Funktion | Klasse/Subklasse/Protokoll | Endpoint | Report |
|---|---|---|---|---|
| 0 | Boot-Keyboard | `03/01/01` | `0x81` IN, 8 B | 8 B (Modifier, `00`, 6 Keycodes) |
| 1 | Relative Boot-Maus | `03/01/02` | `0x82` IN, 8 B | 3 B (Buttons, dx, dy) |
| 2 | Absolute Maus | `03/00/00` | `0x83` IN, 8 B | 7 B (Buttons, X/Y 0…32767, Wheel, Pan) |

Die Boot-Interfaces sind pflichtig, weil BIOS/UEFI nur diese bedient. Die
absolute Maus folgt dem QEMU-Tablet-Muster und wird in Linux/Installern für
präzise Klicks verwendet. Es gibt keine Report-IDs; der Writer der Firmware
ist das CH9329-Protokoll (siehe Spec #7).

Der USB-Produktname muss „Mouse“ enthalten (`sdkconfig.defaults`): GTK stuft
ein absolutes Zeigegerät sonst als Touchscreen ein, und Ziehen markiert dort
keinen Text. Ein vorhandenes `firmware/sdkconfig` übernimmt geänderte
Defaults nicht; vor dem Bauen löschen oder den Wert dort anpassen.

## Verhalten

- `0x01` GET_INFO: Antwort `0x81` mit Version `0x31`, USB-Status
  (`01` = vom Ziel erkannt), Tastatur-LEDs (Bit 0 Num, Bit 1 Caps,
  Bit 2 Scroll), Schlafstatus (`03` bei USB-Suspend des Ziels, sonst `00`)
  und reservierten Nullen.
- `0x02` Tastatur: 8-Byte-Boot-Report, wird an Interface 0 gesendet.
- `0x03` Medientasten: Payload wird nach WCH-Format geprüft (4 Bytes mit
  Typ `02` oder 2 Bytes mit Typ `01`). Der MVP hat kein
  Consumer-Control-Interface; ein Loslassen-Frame (alle Nutzlast-Bytes 0)
  wird mit Erfolg quittiert, eine gedrückte Medientaste mit `E6`
  abgelehnt, ungültige Payload mit `E5`.
- `0x04` absolute Maus: `02 btn XL XH YL YH wheel`. X/Y sind 12 Bit
  (0…4095) und werden auf 0…32767 skaliert. Der am wenigsten signifikante
  Teil des Reports geht an Interface 2.
- `0x05` relative Maus: `01 btn dx dy wheel`. Buttons und dx/dy gehen an
  Interface 1; das Wheel-Byte wird ignoriert, weil die 3-Byte-Boot-Maus
  kein Rad hat. Scrollen läuft über `0x04` (absolute Maus).
- Weitere CH9329-Befehle für Host-Kompatibilität: `0x08` GET_PARA_CFG
  liefert die festen Standardwerte (50 Bytes), `0x0A` eine leere
  String-Antwort, `0x0C` (Standardwerte setzen) wird quittiert. Die
  Einstellungen sind fest, daher lehnt die Firmware `0x09` (Parameter
  schreiben), `0x0B` (USB-String schreiben) und `0x0F` (Reset) mit `E6` ab.
  Unbekannte Befehle ergeben `E3`.
- Fehlerantworten: falscher Header `E2`, unvollständiges Frame `E1`,
  falsche Prüfsumme `E4`, ungültige Länge/Parameter `E5`, Ausführung
  fehlgeschlagen (z. B. Ziel-USB nicht bereit) `E6`. Jede Antwort hat
  `CMD | 0x80` (Erfolg) bzw. `CMD | 0xC0` (Fehler), `LEN = 01` und ein
  Statusbyte.
- Ein Frame endet, sobald die im Längenbyte angegebene Länge erreicht ist;
  direkt aufeinanderfolgende Frames werden so einzeln verarbeitet. Bytes vor
  dem Header `57 AB` gelten als Störung und werden ohne Antwort verworfen;
  abgeschnittene Frames enden nach 3 ms ohne weiteres Byte.
- **Freigabe-Watchdog:** Sind Tasten oder Maustasten gedrückt und kommt
  2 s lang kein gültiges Frame, sendet die Firmware leere Reports an alle
  drei Interfaces. Ein gültiger Frame setzt den Timer zurück; der Host
  wiederholt gehaltene Zustände einfach.
- USB-Mount, -Detach, -Suspend und -Resume setzen den gespeicherten
  HID-Zustand auf null; die Firmware sendet danach leere Reports, sofern
  das Ziel erreichbar ist.
- Der Task-Watchdog (`esp_task_wdt`, 2 s) überwacht die Hauptschleife.
- Die USB-Seriennummer wird aus der eFuse-MAC abgeleitet.

## Voraussetzungen und Build

ESP-IDF 5.5.x mit `esp_tinyusb` (`firmware/main/idf_component.yml`, Version
`^2.0.0`). Beispielsweise:

```bash
git clone -b v5.5.7 --depth 1 --recursive --shallow-submodules \
  https://github.com/espressif/esp-idf.git ~/esp/esp-idf
~/esp/esp-idf/install.sh esp32s3
source ~/esp/esp-idf/export.sh
idf.py -C firmware set-target esp32s3
idf.py -C firmware build
```

Die Hosttests und der Firmware-Build laufen über:

```bash
./scripts/check.sh
```

## Flashen

Der ESP32-S3 hängt über die QinHeng-UART-Brücke an `latitude`:

```bash
source ~/esp/esp-idf/export.sh
idf.py -C firmware -p /dev/ttyACM0 flash
```

Der Flash-Vorgang nutzt die Auto-Reset-Schaltung über DTR/RTS. Der stabile
Gerätepfad ist `/dev/serial/by-id/usb-1a86_USB_Single_Serial_5D4D087153-if00`
(auf `latitude`).

## COM-Port öffnen ohne Reset

Beim Öffnen des Ports mit `pyserial` (Standard: DTR=True, RTS=True) und
115200 8N1 wurde der ESP32 nicht neu gestartet: GET_INFO antwortet sofort mit
Status `01`, und das HID-Gerät bleibt am Ziel unverändert enummeriert. Die
Auto-Reset-Schaltung löst nur bei der Reset-Sequenz aus, die `esptool`
absichtlich über DTR/RTS fährt. Host-Software soll deshalb:

- den Port mit 115200 Baud, 8N1, ohne Flusskontrolle öffnen und
  standardmäßig DTR/RTS auf High lassen,
- DTR/RTS nicht als Reset- oder Boot-Sequenz toggeln (das ist nur fürs
  Flashen nötig).

## Manuelle Hardwaretests

Für Tastatur, Maus und GET_INFO genügt die Vermittler-CLI
(`vermittler/bin/crashcart info`, `key a`, `repeat F2 --duration 8`). Ein
einzelnes Roh-Frame, etwa um Fehlerantworten zu prüfen, lässt sich bei
gestopptem Vermittler direkt mit `pyserial` senden:

```bash
python -c 'import serial; p=serial.Serial("/dev/ttyACM0",115200,timeout=0.5); \
p.write(bytes.fromhex("57 AB 00 01 00 03")); print(p.read(64).hex(" "))'
```
