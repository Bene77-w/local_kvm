# Research: HID-Descriptors und Host↔ESP32-UART-Protokoll für den MVP

Ticket: [Bene77-w/os-install-crashcart#4](https://github.com/Bene77-w/os-install-crashcart/issues/4)

## Kurzfassung / Empfehlung

- **USB:** Composite-Gerät mit drei HID-Interfaces (alle ohne Report-ID, je eigener Endpoint):
  1. **Boot-Keyboard** (`SubClass=1`, `Protocol=1`), 8-Byte-Report laut HID-1.11 Appendix B.1.
  2. **Boot-Mouse relativ** (`SubClass=1`, `Protocol=2`), 3-Byte-Report laut HID-1.11 Appendix B.2 – die einzige Maus, die BIOS/UEFI zuverlässig versteht.
  3. **Absolute Maus** (`SubClass=0`, `Protocol=0`, Report-Protokoll) im Stil des QEMU-`usb-tablet`: Desktop-Mouse-Collection mit absoluten X/Y (0…32767), 16 Bit, 7-Byte-Report. Kein Digitizer im MVP.
  4. Optional später: **Consumer Control** (`Usage Page 0x0C`) für Medien-/Lautstärketasten. Kein System-Control/Power (laut Karte ausgeschlossen).
- **UART:** Newline-getrennte ASCII-Frames `@<seq> <OP> [args…] *<CRC16>\n` mit CRC-16/CCITT-FALSE. Absoluter Zustand pro Befehl (`KEY`, `MOUSEABS`, `MOUSEREL`, `RELEASE_ALL`), ACK/ERR mit Sequenznummer, Retry mit Duplikaterkennung (nur letzter finaler Eintrag; transiente Fehler nie cachen). Firmware-Watchdog (500 ms ohne gültigen Frame) und Host-Heartbeat (200 ms) lösen beide `RELEASE_ALL` aus.
- **Wichtigste Hardware-Falle:** Der ESP32-S3 hat nur **ein USB-PHY** für USB-OTG (HID am Ziel) und USB-Serial-JTAG (CDC-ACM am Host). Beides gleichzeitig geht nur mit externem PHY. Der Host-Link muss daher ein **separater physischer UART** sein, nicht der native USB-Serial-JTAG des ESP32-S3. Beim ESP32-S3-DevKitC-1 ist das der vorhandene UART-/COM-Port mit CP210x- bzw. CH343-Brücke; es braucht keine zusätzliche Hardware ([ESP-USB: Hardware Connection / External PHY](https://docs.espressif.com/projects/esp-usb/en/latest/esp32s3/usb_device.html)).

---

## 1. USB-HID

### 1.1 Empfohlene Interface- und Descriptor-Struktur

Grundsatz: **Ein Interface pro HID-Funktion, keine Report-IDs.** Boot-Interfaces haben ein festes Reportformat; HID 1.11 sagt ausdrücklich, dass das BIOS den Report-Descriptor nicht liest und die ersten 8 Bytes (Keyboard) bzw. 3 Bytes (Mouse) dem Boot-Format entsprechen müssen ([HID 1.11, Appendix B](https://www.usb.org/sites/default/files/hid1_11.pdf)). Das ESP-IDF-Referenzbeispiel trennt Keyboard und Mouse aus genau diesem Grund in zwei Boot-Interfaces ohne Report-IDs ([`tusb_hid_example_main.c`](https://github.com/espressif/esp-idf/blob/a2c3a03446a23e173a92424d38a70934b5f6e9e5/examples/peripherals/usb/device/tusb_hid/main/tusb_hid_example_main.c)). TinyUSB setzt bei `report_id != 0` selbst ein ID-Byte vor den Report ([`hid_device.c`](https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/class/hid/hid_device.c)) – bei `report_id = 0` bleibt das Boot-Format unverändert.

| Iface | Funktion | `bInterfaceClass/SubClass/Protocol` | Endpoint IN | Report | Polling |
|---|---|---|---|---|---|
| 0 | Boot-Keyboard | `0x03 / 0x01 / 0x01` | `0x81`, 8 B | 8 B: `mods`, `reserved=0`, 6×Keycode | 10 ms |
| 1 | Boot-Mouse relativ | `0x03 / 0x01 / 0x02` | `0x82`, 8 B | 3 B: `buttons`, `dx` (int8), `dy` (int8) | 10 ms |
| 2 | Absolute Maus | `0x03 / 0x00 / 0x00` | `0x83`, 8 B | 7 B: `buttons`, `x` (uint16 LE), `y` (uint16 LE), `wheel`, `pan` | 10 ms |
| 3 (optional) | Consumer Control | `0x03 / 0x00 / 0x00` | `0x84`, 8 B | 2 B: Usage-ID (uint16 LE) | 10 ms |

- **Device/Config:** `bDeviceClass = 0` (Interface-defined), eine Configuration, `bNumInterfaces = 3` (bzw. 4), Bus-powered, kein IAD nötig (jedes Interface ist eine eigene HID-Funktion). HID-Descriptor-Version `0x0111` setzt TinyUSB automatisch (`TUD_HID_DESCRIPTOR` in [`usbd.h`](https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/device/usbd.h)).
- **Keyboard:** `TUD_HID_REPORT_DESC_KEYBOARD()` (TinyUSB-Template entspricht HID 1.11 B.1) + `tud_hid_n_keyboard_report(0, 0, modifiers, keycodes)`. Report ist immer 8 Bytes, auch im Report-Protokoll, weil kein Report-ID existiert.
- **Boot-Mouse:** exakt den B.2-Descriptor verwenden (Buttons 1–3, 5 Bit Padding, X/Y relativ −127…127) und immer 3 Bytes mit `tud_hid_n_report(1, 0, report, 3)` senden. Damit gibt es **keine protokollabhängige Reportlänge**. (Alternative: TinyUSB-`TUD_HID_REPORT_DESC_MOUSE()` mit 5-Byte-Report und Boot-Zweig wie im ESP-IDF-Beispiel; unnötig, solange kein Rad gebraucht wird.)
- **Absolute Maus:** `TUD_HID_REPORT_DESC_ABSMOUSE()` (Buttons 1–5, X/Y 16 Bit absolut 0…0x7FFF, relative Wheel/Pan) + `tud_hid_n_abs_mouse_report(2, 0, buttons, x, y, 0, 0)`. Der TinyUSB-Report ist 7 Bytes (`hid_abs_mouse_report_t`: 1 + 2 + 2 + 1 + 1). Das entspricht der Collection/Logik des QEMU-`usb-tablet`-Descriptors ([`hw/usb/dev-hid.c`](https://github.com/qemu/qemu/blob/75cad51ead69055b4b192587856afffb5df63f9b/hw/usb/dev-hid.c)), der in VMs mit Windows- und Linux-Gästen Standard ist. `x`/`y` werden vom Host auf 0…32767 normiert.
- **Serial:** Die von esp_tinyusb aus der eFuse-MAC erzeugte 12-stellige Seriennummer verwenden (eindeutig pro Chip, verhindert Device-Instance-Kollisionen bei mehreren Crashcarts/Re-Plug) ([ESP-USB: Serial Number](https://docs.espressif.com/projects/esp-usb/en/latest/esp32s3/usb_device.html)).
- **Endpoints:** ESP32-S3 USB-OTG hat EP0 + 6 zusätzliche Endpoints, max. 5 IN-Endpoints inkl. EP0 ([ESP-USB: Features](https://docs.espressif.com/projects/esp-usb/en/latest/esp32s3/usb_device.html)). 3–4 HID-IN-Endpoints + EP0 passen. `CONFIG_TINYUSB_HID_COUNT` in menuconfig auf 3 (später 4) setzen; `esp_tinyusb` hat keine eigene HID-API, HID läuft direkt über TinyUSB ([`esp_tinyusb/README.md`](https://github.com/espressif/esp-usb/blob/61f97a8e482ea01b20e7cc09eaf2960a6207e55f/device/esp_tinyusb/README.md), [`Kconfig`](https://github.com/espressif/esp-usb/blob/61f97a8e482ea01b20e7cc09eaf2960a6207e55f/device/esp_tinyusb/Kconfig)).

### 1.2 Sondertasten / Keycodes

- **Modifier-Byte** (Bit 0…7): `LeftCtrl, LeftShift, LeftAlt, LeftGUI, RightCtrl, RightShift, RightAlt, RightGUI` (Usages `0xE0…0xE7`). Chords wie `Ctrl+Alt+T` oder `Ctrl+Alt+Del` werden als ein Report mit Modifier-Maske + Keycode gesendet.
- **Keycodes** (Usage Page `0x07`, Keyboard/Keypad): `0x04…0x65`, u. a. Enter `0x28`, Esc `0x29`, Backspace `0x2A`, Tab `0x2B`, Space `0x2C`, Delete `0x4C`, arrows `0x4F…0x52`, Home/End/PageUp/PageDown `0x4A/0x4D/0x4B/0x4E`, Insert `0x49`, F1–F12 `0x3A…0x45`, CapsLock `0x39`, ScrollLock `0x47`, Pause `0x48`, PrintScreen `0x46`. Alle sind im Boot-Protokoll nutzbar (Standard-84-Tasten-Umfang, HID 1.11 F.3).
- **6KRO-Grenze:** Boot-Keyboard kann max. 6 Nicht-Modifier-Tasten gleichzeitig; bei Überschreitung muss `ErrorRollOver` (`0x01`) in allen 6 Slots stehen (HID 1.11 Appendix C / F.3). Der Host begrenzt auf 6 Keycodes; damit ist auch NKRO unnötig.
- **Medien-/Lautstärketasten** gehören auf eine separate Consumer-Control-Collection (`Usage Page 0x0C`, z. B. Volume Increment `0xE9`); sie funktionieren in Linux/Windows, aber nicht im BIOS/UEFI. Für den MVP nicht nötig; erst aufnehmen, wenn ein Installer sie wirklich braucht. System Control (Power/Sleep) bewusst weglassen (Power-Steuerung ist ausgeschlossen).
- **Layout:** Keycodes sind physische US-Layout-Usages; Buchstaben/Sonderzeichen für Tastatureingaben in Installern daher mit US-Layout planen. Navigation/Enter/Esc/F-Tasten sind layoutunabhängig.

### 1.3 Absolute Maus vs. Digitizer

- **Empfehlung: absolute Desktop-Maus (QEMU-Tablet-Muster), kein Digitizer.** Windows liefert für HID-Mäuse den Inbox-Mapper `MOUHID.SYS`/`MOUCLASS.SYS`; `MOUCLASS` unterstützt ausdrücklich sowohl absolute als auch relative Zeigegeräte ([Microsoft Learn: Keyboard and Mouse HID Client Drivers](https://learn.microsoft.com/en-us/windows-hardware/drivers/hid/keyboard-and-mouse-hid-client-drivers)). Linux mappt absolute `X/Y` auf `ABS_X/ABS_Y` ([`hid-input.c`](https://github.com/torvalds/linux/blob/4dd10fbbeb9c33709edc89916e19c03c780a0751/drivers/hid/hid-input.c)).
- **Digitizer wäre ein anderes Gerät:** Windows behandelt Pen/Touch-Digitizer als Windows Pointer Device (WM_POINTER, Touch/Pen-Semantik mit eigenen Descriptor-Anforderungen), nicht als Maus ([Windows Pointer Device Overview](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/windows-pointer-device-overview)); Linux setzt bei Digitizer-Collections `INPUT_PROP_POINTER`/`INPUT_PROP_DIRECT` und behandelt sie als Tablet/Touchscreen ([`hid-input.c`](https://github.com/torvalds/linux/blob/4dd10fbbeb9c33709edc89916e19c03c780a0751/drivers/hid/hid-input.c)). Das bringt Gesten-/Mapping-Nebenwirkungen und keinen Mehrwert für Klicks.
- **UEFI/BIOS nutzt die absolute Maus nicht:** Die EDK2-Referenztreiber binden nur HID-Interfaces mit `SubClass=1 (Boot)` und `Protocol=1 (Keyboard)` bzw. `Protocol=2 (Mouse)` und senden dann `SET_PROTOCOL(Boot)` ([`UsbKbDxe/KeyBoard.c`](https://github.com/tianocore/edk2/blob/c9df1c2a7703e7dc21e75b08c7c13aeddb007b52/MdeModulePkg/Bus/Usb/UsbKbDxe/KeyBoard.c), [`UsbMouseDxe/UsbMouse.c`](https://github.com/tianocore/edk2/blob/c9df1c2a7703e7dc21e75b08c7c13aeddb007b52/MdeModulePkg/Bus/Usb/UsbMouseDxe/UsbMouse.c)). Der EDK2-`UsbMouseAbsolutePointerDxe` bindet ebenfalls nur Boot-Mouse (`SubClass=1`, `Protocol=2`) und interpretiert die ersten 3 Bytes sogar als relative Boot-Mouse-Deltas ([`UsbMouseAbsolutePointer.c`](https://github.com/tianocore/edk2/blob/c9df1c2a7703e7dc21e75b08c7c13aeddb007b52/MdeModulePkg/Bus/Usb/UsbMouseAbsolutePointerDxe/UsbMouseAbsolutePointer.c)). Eine `SubClass=0`-absolute-Maus ist im Firmware-Setup also unsichtbar → relative Boot-Mouse bleibt Pflicht.

### 1.4 HID-Firmware-Fallstricke

- **Default ist Report-Protokoll:** TinyUSB startet mit `protocol_mode = HID_PROTOCOL_REPORT`; Hosts senden `SET_PROTOCOL(Boot)` ([HID 1.11 §7.2.6](https://www.usb.org/sites/default/files/hid1_11.pdf), [`hid_device.c`](https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/class/hid/hid_device.c)). Da unsere Boot-Interfaces in beiden Modi dasselbe Format senden, ist kein Modus-Zweig nötig; trotzdem `tud_hid_n_interface_protocol()`/`tud_hid_n_get_protocol()` beim Debuggen loggen.
- **`GET_REPORT`/Idle:** `tud_hid_get_report_cb()` muss den aktuellen Report liefern; `0` lässt TinyUSB die Kontrollanfrage stallen ([`hid_device.c`](https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/class/hid/hid_device.c)). Boot-Keyboards müssen `SET_IDLE` unterstützen und bei Idle/`GET_REPORT` den aktuellen Zustand senden ([HID 1.11 Appendix C/F.3](https://www.usb.org/sites/default/files/hid1_11.pdf)). `tud_hid_set_idle_cb()` und `tud_hid_set_report_cb()` (LED-Output) dürfen nicht stallen; LEDs können ignoriert, aber die Anfrage akzeptiert werden.
- **Endpoint-Busy:** `tud_hid_n_report()` liefert `false`, wenn der Endpoint beschäftigt ist oder das Gerät nicht mounted ist ([`hid_device.c`](https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/class/hid/hid_device.c)). Der Firmware-Handler reiht Reports ein bzw. wiederholt sie über `tud_hid_n_ready()` und bestätigt dem Host erst nach erfolgreicher Übergabe (oder einem kleinen Send-Puffer).
- **Timing:** Full-Speed-Interrupt-Polling 10 ms ([ESP-IDF-Beispiel](https://github.com/espressif/esp-idf/blob/a2c3a03446a23e173a92424d38a70934b5f6e9e5/examples/peripherals/usb/device/tusb_hid/main/tusb_hid_example_main.c)); Tastendruck mindestens ~30–50 ms halten, damit BIOS/UEFI und Installer ihn sicher sehen. Host steuert `KEY` down → warten → `KEY` up.
- **Reset/Detach/Resume:** Beim USB-Mount, Detach und Resume den Software-Zustand auf Null setzen; nie alte gedrückte Tasten nach einem Reset erneut melden.
- **PM/Light-Sleep:** Im MVP `pm_lock_enable`/TinyUSB-PM deaktiviert lassen; der Host-Link über UART ist ohnehin separat. Ein schlafender USB-Task würde HID-Reports und Watchdog verzögern.

---

## 2. Host↔ESP32-UART-Protokoll

### 2.1 Transport und Randbedingungen

- **Physischer UART** über den vorhandenen UART-/COM-Port des DevKits (USB-UART-Bridge, nicht USB-Serial-JTAG, siehe Kurzfassung/ESP-USB-Doku). 115200 8N1, kein Hardware-Flow-Control nötig; Befehle sind kurz (< 100 Bytes).
- ASCII-Tokens statt JSON/Binary: direkt mit `pyserial` lesbar, im Serial-Monitor debugbar, ohne JSON-Parser auf dem ESP32 testbar. Alle Payloads sind Hex/Dezimal-Tokens.
- Codierung: ASCII, Großbuchstaben für Ops, Hex ohne `0x` (`00…FF`, 16-Bit `0000…7FFF`), Argumente durch einzelne Leerzeichen getrennt.

### 2.2 Framing

```
@<seq> <OP> [arg…]*<crc16>\n
```

- `@` Frame-Start, `<seq>` zwei Hex-Zeichen `00…FF`, Payload zwischen `@` und `*`, `*` + 4 Hex-Zeichen CRC-16/CCITT-FALSE (Poly `0x1021`, Init `0xFFFF`, kein XOR-out) über die ASCII-Bytes der Payload (alles zwischen `@` und `*`), `\n` als Delimiter (`\r` optional tolerieren).
- Max. Payload 96 Zeichen; Puffer > 128 Zeichen verwerfen bis zum nächsten `\n`.
- **Resynchronisation:** Nur Zeilen akzeptieren, die mit `@` beginnen, genau ein `*` und 4 Hex-Zeichen CRC enthalten. Bei CRC-Fehler Frame verwerfen (keine Antwort; Host bemerkt Timeout) oder mit `@?? ERR 01` antworten – Empfehlung: verwerfen, damit korrupte Sequenznummern keine Falsch-ACKs erzeugen.
- Beispiele (CRC nachgerechnet):
  - `@01 KEY 00 04 00 00 00 00 00*10E8` – Key „A“ allein (Keycode `0x04`, keine Modifier).
  - `@02 KEY 00 00 00 00 00 00 00*74B8` – alle Tasten/Modifier loslassen.
  - `@03 MOUSEABS 00 0000 0000*9684` – absolute Maus auf (0,0), keine Buttons.
  - `@04 RELEASE_ALL*5472` – alles freigeben.
  - `@05 PING*2C9D` – Heartbeat.

### 2.3 Befehle (MVP)

| Op | Argumente | Wirkung | Idempotent |
|---|---|---|---|
| `PING` | – | Heartbeat, keine HID-Änderung; Antwort `OK` | ja |
| `HELLO` | – | Session-Start: leert den Dedup-Speicher, keine HID-Änderung; Antwort `OK` | ja |
| `KEY` | `mods_hex k1_hex … k6_hex` | Setzt kompletten Keyboard-Report (Modifier-Maske + genau 6 Keycodes, `00` = leer). 6KRO; Duplikate/Hosts prüfen. | ja (absoluter Zustand) |
| `MOUSEABS` | `buttons_hex x_hex y_hex` | Setzt absoluten Maus-Report: Buttons 1–5 (Bit 0–4), `x,y` in `0000…7FFF`. | ja |
| `MOUSEREL` | `buttons_hex dx_dec dy_dec` | Relativer Boot-Mouse-Report: Buttons 1–3, `dx,dy` als signed Dezimalzahl je Aufruf in `-127…127` (größere Bewegungen vom Host in mehrere Frames splitten); setzt den Button-Zustand des relativen Interfaces. | nein ohne Duplikaterkennung → `seq`-Dedup nötig |
| `RELEASE_ALL` | – | Keyboard-Report `00`×8, Buttons auf beiden Maus-Interfaces `0`, optional Consumer `0`. | ja |
| `INFO` (optional) | – | Firmware-/Protokollversion, USB-mounted, aktives Protokoll je Interface. | ja |

- `KEY`/`MOUSEABS`/`MOUSEREL` sind **Zustandsbefehle**, keine Down/Up-Events. Der Host baut Chords und Klicks aus Zustandsfolgen (`KEY 02 04 00…` → warten → `KEY 00 00…`); damit ist der Firmware-Zustand immer der zuletzt bestätigte Report und Retries sind ungefährlich.
- `MOUSEABS` und `MOUSEREL` werden an getrennte Interfaces gesendet. Der Host wählt im UEFI-/BIOS-Kontext `MOUSEREL`, in Linux/Windows-Installern bevorzugt `MOUSEABS` (relative Maus bleibt als Fallback verfügbar).

### 2.4 ACK/ERR, Retry und Duplikate

- Antworten im selben Framing:
  - `@<seq> OK*<crc16>\n`
  - `@<seq> ERR <code>*<crc16>\n` mit Code: `01` CRC/Framing (nur falls überhaupt antwortbar), `02` unbekanntes Op, `03` ungültiges Argument, `04` HID/USB nicht bereit (nicht mounted/Endpoint blockiert), `05` beschäftigt − erneut versuchen.
- **Bedeutung von `OK`:** Frame gültig, Befehl akzeptiert und HID-Report erfolgreich an TinyUSB übergeben (bzw. bei `PING`/`RELEASE_ALL` ausgeführt). Bei `ERR 04/05` hat der Host nichts angewendet.
- **Sequenz + Dedup:** Wegen Stop-and-Wait merkt sich der ESP32 nur den letzten `(seq, Payload-CRC, Antwort)`-Eintrag. Kommt derselbe `seq` mit demselben Payload-CRC erneut (ACK verloren), wird die gespeicherte Antwort erneut gesendet, ohne den Befehl erneut anzuwenden. Gespeichert werden nur `OK` und endgültige Fehler (`ERR 02`/`03`); transiente Antworten (`ERR 04`/`05`) werden nie gecacht. Beim Verbindungsaufbau sendet der Host `HELLO`, das den Dedup-Speicher leert; so kann eine wiederverwendete `seq` nach Host-Neustart nicht auf ein altes `OK` treffen.
- **Host-Retry:** Antwort-Timeout 100 ms, max. 3 Versuche, gleiche `seq`; dazwischen 20 ms Pause. Nach 3 Fehlversuchen: best-effort `RELEASE_ALL`, Session abbrechen und Fehler melden (keine weitere blinde Eingabe).
- **Host-Fehlerbehandlung:** `ERR 02/03` sind Softwarefehler → sofort abbrechen + `RELEASE_ALL`; `ERR 04` → warten bis Ziel-USB mounted ist (Neuverbindung/Polling) oder abbrechen; `ERR 05` → normaler Retry.

### 2.5 Watchdog, Heartbeat und `release_all`

- **Device-Link-Watchdog:** 500 ms seit dem letzten gültigen Frame (jeder Befehl inkl. `PING` zählt) → `RELEASE_ALL` ausführen, Zustand verwerfen; danach bleibt alles released, bis wieder gültige Befehle kommen. Umsetzung mit `esp_timer`/FreeRTOS-Timer oder im UART-Task; nicht im TinyUSB-Callback blockieren.
- **Host-Heartbeat:** Im verbundenen Zustand alle 200 ms `PING`, auch wenn keine Eingabe läuft (deutlich unter 500 ms). Bei langen Wartezeiten im Installer ist das ein kleiner UART-Verkehr und verhindert versehentliches Release mitten in einem gehaltenen Chord.
- **Task Watchdog:** Haupt-Task mit `esp_task_wdt` überwachen (z. B. 2 s, konfigurierbar über `CONFIG_ESP_TASK_WDT_*`), damit ein hängender Firmware-Task nicht dauerhaft eine Taste unten lässt; Reset führt zu USB-Detach/Reattach. Der Host erkennt den Port-/Antwortausfall und bricht mit `RELEASE_ALL`-Versuch ab ([ESP-IDF Watchdog-Doku](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/system/wdts.html)).
- **Weitere Auslöser für `RELEASE_ALL`:** USB-Detach/Suspend-Event, Host-seitiger Abbruch/Exception, `finally`-Block der Host-Session, vor Programmende; beim USB-Mount Nullzustand initialisieren.
- **Reihenfolge bei `RELEASE_ALL`:** Erst Keyboard-Report `{0}`, dann Buttons auf beiden Maus-Interfaces `0` (und Consumer `0`), jeweils mit Retry, falls Endpoint kurz busy ist. Keyboard hat Priorität gegen „klemmende“ Modifier/Tasten.

### 2.6 Testbarkeit

- **Host-Protokoll ohne Hardware:** Codec (Frame bauen/parsen, CRC, Escaping/Resync, Dedup) als reine Python-Funktionen mit Golden Frames (`@01 KEY …*10E8`) testen; Transport als Fake/`socketpair`/`pty` injizieren.
- **ESP32 ohne USB-Ziel:** UART-Loopback/Serial-Testmodus oder `INFO`-Abfrage; Report-Bytes in Firmware-Log ausgeben und mit erwarteten Bytes vergleichen.
- **USB-Descriptor-Test am Linux-Host:** `lsusb -v`, `hid-decode` aus `hid-tools` auf den Report-Descriptor, `hid-recorder`/`evtest` auf `/dev/input/event*`; prüfen, dass Keyboard als Tastatur, Boot-Mouse als relative Maus und absolute Maus als absolutes Zeigegerät erscheinen ([Linux HID-Doku](https://docs.kernel.org/hid/hidintro.html)).
- **Zieltest nicht-destruktiv:** Auf `nuk` nur UEFI-Setup-Menü und Live-ISO-Installer-UI ansteuern, keinen Installationsschritt bestätigen. Windows-Setup-UI-Test nur mit vorhandenem Medium und ohne destruktive Schritte.

---

## 3. Typische Fallstricke in BIOS/UEFI und Linux-/Windows-Installern

| Bereich | Fallstrick | Vermeidung |
|---|---|---|
| BIOS/UEFI | Liest den Report-Descriptor nicht, nutzt Boot-Format (Keyboard 8 B, Mouse 3 B); meldet nur Boot-Interfaces an | Boot-Keyboard + relative Boot-Mouse als `SubClass=1`, Keycodes = Usage-IDs, kein Report-ID-Byte, 6KRO/ErrorRollOver |
| BIOS/UEFI | `UsbKbDxe`/`UsbMouseDxe` senden `SET_PROTOCOL(Boot)`; TinyUSB-Default ist Report | Boot-Interfaces in beiden Modi mit identischem Format senden; Support für `GET_PROTOCOL`/`SET_PROTOCOL` kommt von TinyUSB |
| BIOS/UEFI | `GET_REPORT`, `SET_IDLE`, LED-`SET_REPORT` können kommen; Stallen führt zu Device-Fehlern | `get_report_cb` liefert aktuellen Zustand, `set_idle_cb=true`, `set_report_cb` akzeptiert LED-Report ohne Fehler |
| BIOS/UEFI | Absolutes Interface (`SubClass=0`) wird ignoriert; EDK2-Absolute-Treiber ist immer noch Boot-Mouse | Im Firmware-Kontext ausschließlich `MOUSEREL`/Boot-Tasten nutzen |
| BIOS/UEFI | Manche Firmwares mögen keine übergroßen/`Report-ID`-Komposite | MVP: genau 3 Interfaces, keine Report-IDs, ein Config-Descriptor; später ggf. Build-Profil nur Boot-Keyboard+Mouse |
| Timing | Tastendruck nur 1–2 ms → UEFI/Windows verliert ihn; zu schnelle Down/Up-Folgen | 30–50 ms Hold-Dauer, mind. 1 Poll-Intervall (10 ms) Abstand; Reports seriell senden |
| Linux | `usbhid` setzt Boot-Interfaces `HID_QUIRK_NOGET` und für Boot-Keyboard LEDs (`usbhid_set_leds`); kein Vendor-Treiber nötig | Reports/Descriptor konsistent halten; LED-Ausgabe akzeptieren |
| Linux | Zwei Maus-Interfaces erzeugen zwei Evdev-Geräte; absolute Maus muss im Treiber als absolut erkannt werden | Absoluten Report-Descriptor vollständig/ korrekt (16-Bit, 0…0x7FFF, absolute Flags) spenden; als QEMU-Tablet-Muster testen |
| Windows | Inbox `MOUHID`/`MOUCLASS` und `KBDHID` übernehmen HID-TLCs automatisch; Tastatur/Maus-TLCs werden exklusiv vom System geöffnet | Keine Vendor-HID-Collection für Steuerung nötig (Steuerung läuft über UART); Standard-TLCs + Separate Interfaces |
| Windows | Falsche absolute Achsen/fehlender Report-Descriptor → Cursor-/Gerätefehler; Digitizer würde Touch/Pen auslösen | Absolute Desktop-Mouse-Collection (QEMU-Stil), keinen Digitizer; 7-Byte-Report exakt zum Descriptor passend |
| Windows | Zwei Geräte mit gleicher Seriennummer kollidieren in Device-Instances | esp_tinyusb-Default-Seriennummer aus eFuse-MAC nutzen |
| Hardware | USB-OTG (HID) und USB-Serial-JTAG (CDC-ACM) teilen ein PHY | Host-Link über den vorhandenen UART-/COM-Port (CP210x/CH343) führen; nativen USB nur für Ziel-HID verwenden |
| Fehlerfall | Host stirbt/ Kabel wackelt → Modifier bleibt gedrückt, Installer bekommt Dauerfeuer | 500 ms Link-Watchdog im ESP32, 200 ms Host-Heartbeat, `RELEASE_ALL` bei Timeout/Detach/Suspend/Exception |
| Fehlerfall | Firmware hängt → Tasten bleiben gedrückt | `esp_task_wdt` + USB-Detach/Reinit; Host erkennt fehlende ACKs und bricht ab |
| Retry | Verlorenes ACK bei relativer Mausbewegung → doppelte Bewegung | `seq` + letzter-Eintrag-Dedup (nur `OK`/terminale Fehler; `HELLO` leert) im ESP32; relative Deltas in `[-127,127]` splitten |

---

## 4. Konkrete Empfehlung für den MVP (Zusammenfassung)

1. **USB-Composite mit 3 HID-Interfaces, keine Report-IDs:** Boot-Keyboard (8 B), Boot-Mouse relativ (3 B), absolute Desktop-Mouse (7 B, 16-Bit 0…0x7FFF, Report-Protokoll). Consumer-Control und Digitizer nicht im MVP.
2. **Host-Link:** vorhandener UART-/COM-Port des DevKits, ASCII-Frames `@seq OP args*CRC16\n`, Zustandsbefehle `KEY`/`MOUSEABS`/`MOUSEREL`/`RELEASE_ALL`/`PING`/`HELLO`, ACK/ERR mit Sequenz und letzter-Eintrag-Dedup, 100 ms Timeout/3 Retries.
3. **Sicherheit:** 500 ms Device-Watchdog + 200 ms Host-Heartbeat + `RELEASE_ALL` bei jedem Fehler-/Abbruchpfad; Task-Watchdog gegen Firmware-Hänger.
4. **Reihenfolge der Umsetzung/Prüfung:** zuerst Boot-Keyboard + relative Boot-Mouse (BIOS/UEFI-Frontier), dann absolute Maus für Linux/Windows-Installer, Consumer-Tasten nur bei Bedarf.

---

## Quellen (Primärquellen)

1. USB-IF, *Device Class Definition for Human Interface Devices (HID) Version 1.11* – §7.2.5/7.2.6, §8.1, Appendix B.1/B.2, Appendix C, F.3–F.5: <https://www.usb.org/sites/default/files/hid1_11.pdf>
2. USB-IF, *HID Usage Tables* (Keyboard/Keypad Page `0x07`, Consumer Page `0x0C`): <https://www.usb.org/sites/default/files/hut1_12v2.pdf> (Übersicht: <https://www.usb.org/hid>)
3. Espressif, *ESP-USB Programming Guide – USB Device Stack (ESP32-S3)* (Single PHY, Endpoints, Descriptor, Serial Number, HID-Kconfig, TinyUSB): <https://docs.espressif.com/projects/esp-usb/en/latest/esp32s3/usb_device.html>
4. Espressif, `esp-usb` / `esp_tinyusb` Quellcode: README (HID direkt über TinyUSB) und Kconfig `TINYUSB_HID_COUNT`: <https://github.com/espressif/esp-usb/blob/61f97a8e482ea01b20e7cc09eaf2960a6207e55f/device/esp_tinyusb/README.md>, <https://github.com/espressif/esp-usb/blob/61f97a8e482ea01b20e7cc09eaf2960a6207e55f/device/esp_tinyusb/Kconfig>
5. Espressif, ESP-IDF `tusb_hid`-Beispiel (Boot-Keyboard + Boot-Mouse, getrennte Interfaces, kein Report-ID, Boot-Reportbranch): <https://github.com/espressif/esp-idf/blob/a2c3a03446a23e173a92424d38a70934b5f6e9e5/examples/peripherals/usb/device/tusb_hid/main/tusb_hid_example_main.c>
6. TinyUSB, HID-Device-Treiber und Descriptor-Templates: <https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/class/hid/hid_device.h>, <https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/class/hid/hid_device.c>, <https://github.com/hathach/tinyusb/blob/b6c2d86551c2009892a9f82006896acb0f8a1b5d/src/device/usbd.h>
7. TianoCore EDK2, UEFI-USB-Treiber: `UsbKbDxe` (erzwingt Boot-Protokoll), `UsbMouseDxe`, `UsbMouseAbsolutePointerDxe` (nur Boot-Subclass/Protocol): <https://github.com/tianocore/edk2/blob/c9df1c2a7703e7dc21e75b08c7c13aeddb007b52/MdeModulePkg/Bus/Usb/UsbKbDxe/KeyBoard.c>, <https://github.com/tianocore/edk2/blob/c9df1c2a7703e7dc21e75b08c7c13aeddb007b52/MdeModulePkg/Bus/Usb/UsbMouseDxe/UsbMouse.c>, <https://github.com/tianocore/edk2/blob/c9df1c2a7703e7dc21e75b08c7c13aeddb007b52/MdeModulePkg/Bus/Usb/UsbMouseAbsolutePointerDxe/UsbMouseAbsolutePointer.c>
8. QEMU, `hw/usb/dev-hid.c` – Referenz-Descriptor für `usb-tablet` (absolute Desktop-Maus, `SubClass=0`, `Protocol=0`): <https://github.com/qemu/qemu/blob/75cad51ead69055b4b192587856afffb5df63f9b/hw/usb/dev-hid.c>
9. Linux-Kernel: `drivers/hid/usbhid/hid-core.c` (Boot-Quirks/LEDs) und `drivers/hid/hid-input.c` (absolute/relative Achsen, Digitizer-Properties): <https://github.com/torvalds/linux/blob/4563e596bd913fb2d5b10b2ef306c754cf97ced2/drivers/hid/usbhid/hid-core.c>, <https://github.com/torvalds/linux/blob/4dd10fbbeb9c33709edc89916e19c03c780a0751/drivers/hid/hid-input.c>, Linux-HID-Doku: <https://docs.kernel.org/hid/hidintro.html>
10. Microsoft Learn: *Developing Keyboard and Mouse HID Client Drivers* (Inbox-Treiber, TLCs, absolute/relative Maus): <https://learn.microsoft.com/en-us/windows-hardware/drivers/hid/keyboard-and-mouse-hid-client-drivers>; *Windows Pointer Device Overview* (Digitizer/Touch/Pen): <https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/windows-pointer-device-overview>
11. Espressif ESP-IDF: UART- und Watchdog-Dokumentation: <https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/peripherals/uart.html>, <https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/system/wdts.html>
12. UEFI Forum, *UEFI Specification* (Legacy-USB-/Input-Dienste; Referenzimplementierung siehe EDK2): <https://uefi.org/specs/UEFI/2.10/>
