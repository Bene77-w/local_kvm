---
name: os-install-crashcart
description: Bedient ein Zielgerät über das portable KVM-Crashcart (Screenshot, Tastatur, Maus, Warten) für BIOS/UEFI, Bootmenüs und OS-Installationen.
---

# OS-Install-Crashcart bedienen

Du steuerst ein Zielgerät (`nuk`), das nur über HDMI-Bild und USB-HID
erreichbar ist. Der Vermittler auf dem Host hält Capture-Stick und COM-Port
exklusiv; öffne niemals selbst `/dev/video*` oder `/dev/tty*`. Nutze nur die
CLI (im Repo `vermittler/bin/crashcart`, im PATH ggf. `crashcart`). Jeder
Befehl gibt JSON aus (auch Syntaxfehler) und liefert Exit-Codes: `0` Erfolg,
`1` interner Fehler, `2` ungültige Eingabe, `3` Timeout, `4`
Hardware-/Capture-/Gerätefehler, `5` anderer steuernder Agent aktiv.

## Arbeitsregel

Arbeite immer in dieser Schleife:

1. `screenshot` holen und das Bild ansehen.
2. Genau **eine** Aktion ausführen (Taste, Klick, Text, Scrollen usw.).
3. Auf die Reaktion warten: `wait change` (Bild anders als der letzte
   Screenshot) oder `wait stable` (Bild steht wieder). Nach jedem
   Signalwechsel (Boot, BIOS→Bootloader, Installer-Start, Auflösungswechsel)
   **erst** `wait stable`, dann `screenshot`; niemals blind weiterklicken.
4. Neuen Screenshot holen und prüfen, ob die Aktion gewirkt hat.

Ein Screenshot ist immer ein gültiges Bild (nie ein schwarzer/grüner
Platzhalter-Frame). Die gelieferte Breite ist höchstens 1280 px,
Seitenverhältnis bleibt erhalten (1920×1080 → 1280×720). Klick- und
Drag-Koordinaten gelten genau im Raum dieses zuletzt gelieferten
Screenshots; ein Klick auf Pixel `(x, y)` trifft dieselbe Stelle am Ziel.

## Befehle

### Bild und Warten

```bash
crashcart screenshot [--timeout 10] [--output /pfad/bild.png]
crashcart wait change [--timeout 30] [--interval 0.1]
crashcart wait stable [--timeout 30] [--interval 0.1]
```

- `screenshot` liefert `{"ok": true, "path": "...", "width": 1280, "height": 720}`.
- `wait change` kehrt zurück, sobald sich das Bild gegenüber dem letzten
  Screenshot sichtbar ändert; speichert selbst keinen Screenshot, aktualisiert
  aber die Vergleichsbasis.
- `wait stable` wartet auf mehrere gleiche gültige Frames; ideal nach
  Neustart, BIOS-Umschaltung oder Installerstart.
- Bei Timeout: Exit-Code 3, JSON mit `"kind": "timeout"`.

### Tastatur

```bash
crashcart key Return
crashcart key ctrl+alt+Delete
crashcart repeat F2 --duration 10 --interval 0.15
crashcart type "Text" --layout us
crashcart type "Text" --layout de --delay 0.02
crashcart layout us        # umschalten
crashcart layout de
crashcart layout           # aktuelles Layout abfragen
```

- `key` sendet eine Taste oder Kombination (`ctrl+alt+Delete`, `F2`,
  `Enter`/`Return`, `Esc`, `Tab`, `Backspace`, `Delete`, Pfeile, `F1`–`F12`,
  `ctrl+c`, …) und gibt sie sicher wieder frei.
- `repeat` drückt eine Taste über einen Zeitraum wiederholt (Boot-Fenster).
  Für NUC/BIOS-Setup üblicherweise `repeat F2 --duration 10 --interval 0.15`,
  fürs Bootmenü `repeat F10 --duration 10 --interval 0.15`. Danach
  `wait stable` und `screenshot`. Transiente CH9329-Fehler `E6` (z. B.
  während der USB-Reenummerierung beim Neustart) werden übersprungen; die
  Antwort nennt `count` erfolgreiche und `failed` übersprungene Versuche.
- `type` tippt Text im aktuellen bzw. angegebenen Layout und schaltet das
  Sitzungslayout bei `--layout` um. Layout `us` ist Standard; Layout `de`
  unterstützt `ä ö ü ß Ä Ö Ü`, `€`, `@`, `^`, backtick, `|` usw. Sobald im
  Installer ein anderes Tastaturlayout gewählt wurde, sofort mit
  `crashcart layout de` (oder `us`) umschalten, bevor weiterer Text getippt
  wird.
- Sonderzeichen und Umlaute immer im passenden Layout senden; nicht im
  falschen Layout raten. `y`/`z` sind im DE-Layout vertauscht.
- `info` liefert den Tastatur-LED-Status (`leds`: Bit 0 Num, Bit 1 Caps,
  Bit 2 Scroll). Ist CapsLock aktiv, tippt `type` Großbuchstaben; vor dem
  Tippen mit `crashcart key CapsLock` ausschalten, wenn Kleinbuchstaben
  gewünscht sind.

### Maus

```bash
crashcart click 640 360                 # links, absolute Koordinate
crashcart click 640 360 --button right
crashcart double-click 640 360
crashcart right-click 640 360
crashcart move 640 360
crashcart scroll 3                      # positiv = hoch, negativ = runter
crashcart drag 100 100 500 300 --duration 0.4
```

- Absolute Koordinaten gelten im zuletzt ausgelieferten Screenshot
  (siehe oben). `click`/`double-click`/`right-click`/`drag` nutzen die
  absolute Maus für Linux-Desktop und Installer.
- `scroll` nutzt die zuletzt gesetzte absolute Mausposition (anfangs
  Bildmitte) und scrollt an dieser Stelle.
- **Im BIOS/UEFI funktioniert die absolute Maus nicht.** Dort ausschließlich
  Tastatur oder die relative Maus verwenden:

```bash
crashcart rmove 50 0
crashcart rmove 0 -20
crashcart rclick 25 10                 # relativ bewegen und links klicken
crashcart rclick 25 10 --button right
```

- Relative Bewegungen werden automatisch in Schritte innerhalb ±127
  zerlegt. Relative Mausbefehle übertragen kein Scrollrad; Scrolling immer
  über `scroll` (absolute Maus).

### Freigabe und Diagnose

```bash
crashcart release
crashcart info
crashcart release-controller
```

- `release` gibt alle Tastatur- und Maustasten frei. Der Vermittler versucht
  das auch bei jedem Fehler und Abbruch; trotzdem am Ende und nach
  Fehlermeldungen `release` aufrufen.
- `info` liefert Firmware-Version, Ziel-USB-Status (`usb_ready`),
  Tastatur-LEDs, Schlafstatus, aktuelles Layout und letzte Screenshotgröße.
- Es gibt höchstens einen aktiven steuernden Agenten (Kennung über
  `--controller`/`CRASHCART_CONTROLLER`). Der Lease läuft nach 300 s ohne
  Aktivität des aktiven Agenten ab. Meldet ein Befehl Exit-Code 5 (`busy`),
  nicht parallel weiterarbeiten; der andere Agent muss mit
  `release-controller` übergeben. Bei Übergabe am Ende `release` und
  `release-controller` ausführen.

## Boot und BIOS/UEFI

1. `screenshot` und Bild prüfen (Gerät an, Bild da).
2. Für BIOS-Setup beim Einschalten `repeat F2 --duration 10 --interval 0.15`
   (NUC: F2 = Setup, F10 = Bootmenü) senden, während das Gerät startet.
3. `wait stable` (Signalwechsel abwarten), dann `screenshot`. Im BIOS
   Tastatur bevorzugen; wenn Maus nötig, nur relative Maus (`rmove`/`rclick`).
4. Nach jeder Aktion wieder `wait change`/`screenshot`.

## Sicherheitsregeln für destruktive Aktionen

Destruktiv sind insbesondere Partitionieren, Formatieren, Löschen von
Datenträgern und das Bestätigen des Installationsziels.

- Solche Aktionen nur nach **ausdrücklicher Freigabe** durch den Betreiber
  ausführen.
- Vorher per Screenshot sicherstellen, dass das gewählte Ziellaufwerk
  **eindeutig** das freigegebene Laufwerk ist (Größe/Bezeichnung/Anschluss
  prüfen); im Zweifel abbrechen und nachfragen.
- Niemals die interne NVMe oder vorhandene Datenträger überschreiben, wenn
  die Freigabe nur einem bestimmten USB-Zielstick gilt.
- Human-in-the-loop-Aktionen (Sticks umstecken, Ein-/Ausschalten) nicht
  selbst simulieren; auf den Menschen warten.
- Bei unerwartetem Dialog, Fehlermeldung oder Timeout: keine Eingaben
  wiederholen, `release` ausführen und Zustand mit `screenshot` prüfen.
