# Decision.md (Zwischenprotokoll Firmware #8)

- Branch: `firmware/ch9329` ab `140106b` (main).
- 0x03 Medientasten (Opus, T3-Orchestrator): Payload validieren (4 B Typ `02` oder 2 B Typ `01`); Loslassen aller Bytes 0 → Erfolg `83 01 00`; gedrückte Medientaste → `C3 01 E6`; ungültige Payload → `E5`; keine Consumer-Control-HID-Schnittstelle, damit es bei drei Interfaces bleibt.
- 0x05 Wheel wird verworfen; Buttons/dx/dy an die 3-Byte-Boot-Maus, Scrollen über 0x04. Die Boot-Maus kann kein Rad übertragen; ein Absolut-Report fürs Rad würde den Cursor zur letzten Absolutposition springen lassen.
- Fehlerzuordnung: unvollständiges Frame/3-ms-Timeout → E1, falscher Header → E2, unbekannter Befehl → E3, Prüfsumme → E4, Länge/Parameter (inkl. >64 Datenbytes oder Zusatzbytes) → E5, Ziel-USB nicht bereit → E6.
- 0x08 GET_PARA_CFG liefert WCH-Standardwerte; 0x09/0x0B/0x0C/0x0F werden ohne Persistenz/Resetwirkung mit Erfolg quittiert, 0x0A liefert leere Stringdaten. Unbekannte Befehle bleiben E3.
- USB-Deskriptoren: drei HID-Interfaces ohne Report-IDs, Boot-Keyboard + eigene Boot-Maus (HID 1.11 B.2, 3 B) + ABSMOUSE-Template (7 B); Endpoints 0x81/0x82/0x83, 8 Byte, 10 ms. Seriennummer aus eFuse-MAC (`CONFIG_TINYUSB_DESC_SERIAL_STRING=""`), eigene Produktstrings.
- UART: UART0, GPIO43 TX/GPIO44 RX, 9600 8N1, Frame-Ende nach 3 ms; FreeRTOS 1000 Hz für 3-ms-Timeout; Konsole komplett aus, damit keine Logs in den CH9329-Port gelangen.
- Watchdog: 2 s ohne syntaktisch gültiges Frame bei gedrückter Taste/Maustaste → leere Reports an alle drei Interfaces; Task-Watchdog 2 s (IDF-Default-Konfiguration überschrieben via sdkconfig.defaults) überwacht die Hauptschleife.
- USB-Mount/Detach/Suspend/Resume setzt Zustand und Report-Snapshots zurück und sendet im erreichbaren Zustand leere Reports.
- Host-Öffnen ohne Reset: pyserial-Standard (DTR/RTS High) getestet, kein Reset; DTR/RTS nicht toggeln.
