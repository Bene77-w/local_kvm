# Architekturentscheidungen

## Firmware nutzt das CH9329-Protokoll über UART

Die ESP32-S3-Firmware ist nur über das dokumentierte CH9329-Befehlsprotokoll an die Host-Software gekoppelt, nicht über ein eigenes ASCII- oder Binärprotokoll. So bleiben Firmware und Vermittler unabhängig austauschbar, und vorhandene CH9329-Hostwerkzeuge können die Firmware ansprechen.

## Drei HID-Interfaces ohne Consumer-Control

Das Zielgerät sieht eine Boot-Tastatur, eine relative 3-Byte-Boot-Maus und eine absolute 7-Byte-Maus. Eine vierte Consumer-Control-Schnittstelle wurde verworfen, weil BIOS/UEFI nur die Boot-Interfaces bedient und die Abnahme ausdrücklich drei HID-Interfaces prüft; deshalb wird `0x03` beim Loslassen mit Erfolg und beim Drücken einer Medientaste mit `E6` beantwortet.

## Scrollen nur über die absolute Maus

Bei `0x05` (relative Maus) wird das Wheel-Byte verworfen; Scrollen läuft über `0x04` (absolute Maus). Ein zusätzlicher absoluter Report fürs Rad würde den Cursor zur zuletzt gemerkten Absolutposition zurückspringen lassen, weil Linux beide Mäuse auf denselben Zeiger abbildet, und bringt im BIOS ohnehin keine Wirkung.
