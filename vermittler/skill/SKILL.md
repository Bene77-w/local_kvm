---
name: os-install-crashcart
description: Vor jedem Zugriff auf Capture-Stick, ESP32 oder Zielgerät laden. Bedient ein Zielgerät über das portable KVM-Crashcart (Screenshot, Tastatur, Maus, Warten) für BIOS/UEFI, Bootmenüs, OS-Installationen und die PS4.
---

# OS-Install-Crashcart bedienen

Du steuerst ein Zielgerät (`nuk`), das nur über HDMI-Bild und USB-HID
erreichbar ist. Der Vermittler auf dem Host hält Capture-Stick und COM-Port
exklusiv; öffne niemals selbst `/dev/video*` oder `/dev/tty*`. Ist das Ziel
eine PS4, lies zusätzlich [PS4.md](PS4.md). Nutze nur die CLI (im Repo
`vermittler/bin/crashcart`, im PATH ggf. `crashcart`). Jeder Befehl gibt
JSON aus (auch Syntaxfehler) und liefert Exit-Codes: `0` Erfolg, `1` interner Fehler, `2` ungültige Eingabe, `3` Timeout, `4`
Hardware-/Capture-/Gerätefehler, `5` anderer steuernder Agent aktiv, `6`
Screenshot veraltet (`stale`), `7` abgebrochen (`cancelled`), `130` per
Strg+C abgebrochen.

Jede Eingabe braucht eine eindeutige Agentenkennung (z. B. Thread-Name),
entweder per `--controller <kennung>` oder als Umgebungsvariable
`CRASHCART_CONTROLLER`. Behält deine Shell Umgebungsvariablen nicht
zwischen Aufrufen, gib sie bei jedem Aufruf mit
(`CRASHCART_CONTROLLER=<kennung> crashcart key Return`). Ohne Kennung lehnt
der Vermittler Eingaben mit Exit-Code 2 ab; `screenshot`, `wait`, `info`
und die Not-Freigabe `release` gehen auch ohne.

Fehlt dir eine Funktion, schreibe keine eigenen Skripte gegen den seriellen
Port oder `ustreamer` und beende den Vermittler nicht für Experimente
(`crashcart stop` schaltet den Capture-Stream ab, ohne Stream meldet der
Stick kein HDMI und das Ziel zeigt kein Bild). Ergänze die Funktion mit
Test im Vermittler, wenn du am Projekt entwickelst, sonst melde die Lücke
dem Betreiber.

## Arbeitsregel

Arbeite immer in dieser Schleife:

1. `screenshot` holen und das Bild ansehen.
2. Genau **eine** Aktion ausführen (Taste, Klick, Text, Scrollen usw.).
   Ausnahme: ein bekannter Menüweg mit `keys`.
3. Auf die Reaktion warten: `wait change` (Bild anders als der letzte
   Screenshot) oder `wait stable` (Bild steht wieder). Nach jedem
   Signalwechsel (Boot, BIOS→Bootloader, Installer-Start, Auflösungswechsel)
   **erst** `wait stable`, dann `screenshot`; niemals blind weiterklicken.
4. Neuen Screenshot holen und prüfen, ob die Aktion gewirkt hat.

Schritte 2–4 gehen in einem Aufruf: Jede Eingabe (`key`, `keys`, `repeat`,
`type`, Klicks, `move`, `scroll`, `rmove`, `rclick`, `drag`) nimmt `--screenshot`.
Dann wartet der Vermittler bis 1 s auf eine Bildänderung und bis 10 s auf
ein stehendes Bild und liefert unter `screenshot` Pfad, Größe sowie
`changed`/`stable`. Verglichen wird mit dem Bild direkt vor der Eingabe, auf
voller Auflösung. `changed: false` heißt: bis zum Screenshot (gut 1 s) hat
sich sichtbar nichts getan. Programmstart, Installer oder Speichern im BIOS
können länger brauchen; deshalb vor dem Wiederholen erst `wait change` oder
einen neuen `screenshot` holen. `changed: true` kann auch vom Mauszeiger,
einem blinkenden Cursor oder der Uhr kommen; ob die Eingabe das Richtige
bewirkt hat, zeigt nur das Bild. Scheitert nur das Bild, meldet die Antwort
die Eingabe trotzdem als erfolgt (`screenshot.error`); dann nicht
wiederholen, sondern `screenshot` holen.

```bash
crashcart key Down --screenshot
crashcart key Return --screenshot
```

Ein Screenshot ist immer ein gültiges Bild (nie ein schwarzer/grüner
Platzhalter-Frame). Die gelieferte Breite ist höchstens 1280 px,
Seitenverhältnis bleibt erhalten (1920×1080 → 1280×720). Klick- und
Drag-Koordinaten gelten genau im Raum dieses zuletzt gelieferten
Screenshots; ein Klick auf Pixel `(x, y)` trifft dieselbe Stelle am Ziel.
Vor jedem Koordinatenbefehl prüft der Vermittler, ob der Bildschirm noch so
aussieht wie dieser Screenshot. Hat er sich geändert (anderes Fenster,
Bildschirmschoner, Auflösungswechsel), bricht der Befehl mit Exit-Code 6
ab, ohne die Maus zu bewegen (bei schwarzem Bild ohne Signal mit
Exit-Code 3): dann neuen `screenshot` holen und die
Koordinate neu bestimmen, nie dieselbe Koordinate wiederholen.

## Befehle

### Bild und Warten

```bash
crashcart screenshot [--timeout 10] [--output /pfad/bild.png]
crashcart screenshot --region 400 200 320 120   # Ausschnitt x y Breite Höhe
crashcart wait change [--timeout 30] [--interval 0.1]
crashcart wait stable [--timeout 30] [--interval 0.1]
```

- `screenshot` liefert `{"ok": true, "path": "...", "width": 1280, "height": 720}`.
- `screenshot --region x y w h` speichert einen Ausschnitt in voller
  Capture-Auflösung, um kleine Schrift sicher zu lesen (BIOS-Werte,
  Laufwerksnamen, Seriennummern). Koordinaten wie beim Klicken; `scale`
  rechnet Pixel im Ausschnitt zurück (`x = region.x + px / scale`). Der
  Ausschnitt ändert den Klickbezug nicht. Lies Werte, auf die es ankommt
  (Enabled/Disabled, Bootreihenfolge, Zielplatte), im Zweifel so nach.
- Screenshots sind Wegwerfbilder: Der Vermittler behält die letzten 20 und
  löscht sie, wenn er endet. Was bleiben soll, mit `--output` speichern.
- `wait change` kehrt zurück, sobald sich das Bild gegenüber dem letzten
  Screenshot sichtbar ändert; speichert selbst keinen Screenshot, aktualisiert
  aber die Vergleichsbasis. Reagiert nur auf größere Änderungen; einzelne
  Zeichen oder Werte meldet `changed` bei `--screenshot`.
- `wait stable` wartet auf mehrere gleiche gültige Frames; ideal nach
  Neustart, BIOS-Umschaltung oder Installerstart.
- Bei Timeout: Exit-Code 3, JSON mit `"kind": "timeout"`.
- Bei schwarzem Bild oder Timeout zuerst prüfen, ob Vermittler-Daemon und
  Capture-Stream laufen; nicht vorschnell Kabel, Monitor oder Standby
  verdächtigen.

### Tastatur

```bash
crashcart key Return
crashcart key ctrl+alt+Delete
crashcart key Down --count 4 --screenshot   # vier Menüpunkte tiefer
crashcart key kpplus                        # Wert erhöhen (AMI/Phoenix)
crashcart repeat F2 --duration 10 --interval 0.15
crashcart type "Text" --layout us
crashcart type "Text" --layout de --delay 0.02
crashcart layout us        # umschalten
crashcart layout de
crashcart layout           # aktuelles Layout abfragen
```

- `key` sendet eine Taste oder Kombination (`ctrl+alt+Delete`, `F2`,
  `Enter`/`Return`, `Esc`, `Tab`, `Backspace`, `Delete`, Pfeile, `F1`–`F12`,
  `ctrl+c`, …) und gibt sie sicher wieder frei. Modifier gehen auch allein:
  `super` öffnet das Startmenü, `shift` weckt den Bildschirm.
- `´` im Layout `de` kommt unter Linux als `'` an (Tottaste mit Leerzeichen).
- `key --count <n>` drückt die Taste n-mal (höchstens 100) mit
  `--interval` Pause; für Menünavigation statt n einzelner Aufrufe.
- Ziffernblock: `kp0`–`kp9`, `kpplus`, `kpminus`, `kpmultiply`,
  `kpdivide`, `kpenter`, `kpdot`; dazu `menu`. Viele BIOS ändern Werte mit
  `kpplus`/`kpminus` oder `F5`/`F6`; die Hilfezeile am Bildrand nennt die
  Tasten. `kp0`–`kp9` und `kpdot` tippen nur bei aktivem NumLock Ziffern
  (`info`: `leds` Bit 0), sonst wirken sie als Pfeile, Pos1, Entf usw.
- `keys <taste[:anzahl]> …` sendet eine Tastenfolge und wartet nach jedem
  Schritt auf ein stehendes Bild (`keys up:25 down:6 Return --screenshot`).
  Steht das Bild nicht still, endet die Folge dort, und der Fehler nennt den
  Schritt. Ob das richtige Menü zu sehen ist, prüft nur dein Blick auf den
  Screenshot. Nur für bekannte Menüwege, deren Zwischenbilder keine
  Entscheidung verlangen; Speichern, Bestätigen und Umschalten einzeln mit
  `key` senden.
- `key --hold <s>` hält eine Taste beliebig lange; der Vermittler frischt
  den Zustand auf, sodass auch Halten über 2 s funktioniert.
- `repeat` drückt eine Taste über einen Zeitraum wiederholt (Boot-Fenster).
  Für NUC/BIOS-Setup üblicherweise `repeat F2 --duration 10 --interval 0.15`,
  fürs Bootmenü `repeat F10 --duration 10 --interval 0.15`. Danach
  `wait stable` und `screenshot`. Transiente CH9329-Fehler `E6` (z. B.
  während der USB-Reenummerierung beim Neustart) werden übersprungen; die
  Antwort nennt `count` Drücke mit bestätigter Freigabe und `failed`
  übersprungene Versuche. Lässt sich die Taste am Ende nicht freigeben,
  endet `repeat` mit Exit-Code 4: dann `release` und `info` prüfen.
- `type` hält jede Taste 20 ms. Fehlen Zeichen im Ergebnis (langsames
  BIOS), mit `--hold 0.04` wiederholen.
- `type` tippt Text im aktuellen bzw. angegebenen Layout und schaltet das
  Sitzungslayout bei `--layout` um. Layout `us` ist Standard; Layout `de`
  unterstützt `ä ö ü ß Ä Ö Ü`, `€`, `@`, `^`, backtick, `|` usw. Sobald im
  Installer ein anderes Tastaturlayout gewählt wurde, sofort mit
  `crashcart layout de` (oder `us`) umschalten, bevor weiterer Text getippt
  wird.
- Sonderzeichen und Umlaute immer im passenden Layout senden; nicht im
  falschen Layout raten. Das Sitzungslayout gilt auch für einzelne Zeichen
  in `key` und `repeat`: im Layout `de` ergibt `key y` ein y und
  `key ctrl+z` Strg+Z. Benannte Tasten (`F2`, `minus`, `slash`) sind
  physische Tasten nach US-Position. Tottasten (`^`, `` ` `` im Layout
  `de`) nur mit `type` senden.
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
  (siehe oben). Ohne vorherigen `screenshot` lehnt der Vermittler sie ab.
  Ein dunkler Bildschirm (Standby, Bildschirmschoner) wird mit
  `key Shift` oder `rmove 1 0` geweckt, nicht mit einem Klick.
  `click`/`double-click`/`right-click`/`drag` nutzen die absolute Maus für
  Linux-Desktop und Installer.
- `scroll` nutzt die zuletzt gesetzte absolute Mausposition (anfangs
  Bildmitte) und scrollt an dieser Stelle. Nach einer Zeigerbewegung kann
  die erste Raste wirkungslos bleiben.
- **Im BIOS/UEFI funktioniert die absolute Maus nicht.** Dort ausschließlich
  Tastatur oder die relative Maus verwenden:

```bash
crashcart rmove 50 0
crashcart rmove 0 -20
crashcart rclick 25 10                 # relativ bewegen und links klicken
crashcart rclick 25 10 --button right
```

- Die Position der relativen Maus ist unbekannt, und Zeigerbeschleunigung
  macht Bewegungen ungenau. Fahre deshalb zuerst mit `rmove -3000 -3000`
  in die linke obere Ecke, dann in kleinen Schritten zum Ziel und prüfe
  jeden Schritt mit `--screenshot`, bevor du `rclick 0 0` klickst.
- Relative Bewegungen werden automatisch in Schritte innerhalb ±127
  zerlegt. Relative Mausbefehle übertragen kein Scrollrad; Scrolling immer
  über `scroll` (absolute Maus).

### Freigabe und Diagnose

```bash
crashcart release
crashcart info
crashcart release-controller
```

- `release` gibt alle Tastatur- und Maustasten frei und bricht laufende
  sowie bereits wartende Aktionen (auch anderer Agenten) sofort ab; diese
  enden mit Exit-Code 7, ohne danach noch etwas zu drücken oder zu bewegen. Der Vermittler gibt auch bei jedem Fehler und Abbruch frei
  (auch Strg+C oder Client-Timeout während `type`, `repeat` oder
  `--hold`); trotzdem am Ende und nach Fehlermeldungen `release` aufrufen.
- Meldet ein Befehl „Verbindung zu … verloren“ oder „COM-Port … nicht
  verfügbar“ (Exit-Code 4), ist oder war das COM-Kabel getrennt. Den
  Vermittler nicht neu starten: Sobald das Kabel steckt, verbindet er sich
  beim nächsten Befehl neu. Die gemeldete Eingabe kann schon gewirkt haben;
  vor dem Wiederholen `screenshot` holen.
- `info` liefert Firmware-Version, Ziel-USB-Status (`usb_ready`),
  Tastatur-LEDs, Schlafstatus, aktuelles Layout, letzte Screenshotgröße,
  Adresse des Live-Bilds (`stream_url`, nur auf dem Host erreichbar) und
  unter `capture.signal` den Bildzustand: `ok` (Bild da), `placeholder`
  (Stick liefert Schwarz/Grün/„NO SIGNAL“: Ziel aus, im Standby oder ohne
  Grafikausgabe), `offline` (Stream ohne Eingangssignal,
  beim Streamstart auch ein einzelnes kaputtes Bild) oder `error`
  (Stream läuft nicht; Meldung in `capture.error`). Bei schwarzem Bild oder
  Timeout zuerst `info` aufrufen.
- Es gibt höchstens einen aktiven steuernden Agenten (Kennung über
  `--controller`/`CRASHCART_CONTROLLER`). Der Lease läuft nach 300 s ohne
  Aktivität des aktiven Agenten ab. Meldet ein Befehl Exit-Code 5 (`busy`),
  nicht parallel weiterarbeiten; der andere Agent muss mit
  `release-controller` übergeben. Bei Übergabe am Ende `release` und
  `release-controller` ausführen. `crashcart stop` braucht ebenfalls eine
  Kennung und ist gesperrt, solange ein anderer Agent steuert.
- Klickkoordinaten beziehen sich auf deinen eigenen letzten Screenshot
  (je Kennung). Hole Screenshots deshalb mit derselben Kennung, mit der du
  klickst.

## Boot und BIOS/UEFI

1. `screenshot` und Bild prüfen (Gerät an, Bild da).
2. Für BIOS-Setup beim Einschalten `repeat F2 --duration 20 --interval 0.15`
   (NUC: F2 = Setup, F10 = Bootmenü) senden, während das Gerät startet.
   Nach „Save & Exit“ oder einem Neustart sofort starten: das Fenster für
   F2 ist kurz, und USB meldet sich während des Neustarts zeitweise ab
   (`failed` zählt diese Versuche).
3. `wait stable` (Signalwechsel abwarten), dann `screenshot`. Im BIOS
   Tastatur bevorzugen; wenn Maus nötig, nur relative Maus (`rmove`/`rclick`).
4. Jede Aktion mit `--screenshot` ausführen und das Ergebnis prüfen.
5. Vor dem Speichern jeden geänderten Wert per `screenshot --region`
   nachlesen; erst dann speichern (bei vielen BIOS `F10`, Dialog lesen).
6. Setup **ohne Speichern** verlassen, wenn nichts geändert werden sollte.
   Intel Visual BIOS (NUC): `key Escape`, `screenshot`, den Dialog lesen
   und die Taste wählen, die laut Dialogtext **ohne Speichern** verlässt.
   `F10` speichert immer. Den Dialog nie ungelesen mit `Return` bestätigen.

## Dialoge und Menüs

- Jeden Dialog vor der Antwort per `screenshot` lesen. Nie blind `Return`,
  `y` oder `Escape` senden: Die vorausgewählte Schaltfläche ist oft
  „Speichern“, „Herunterfahren“ oder „Bereitschaft“.
- Menüpunkte im Ausschaltmenü (Herunterfahren, Neu starten, Bereitschaft,
  Abmelden) nur nach Freigabe auswählen; vor dem Klick per Screenshot
  prüfen, welcher Punkt unter der Koordinate liegt.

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
- Neustart, Herunterfahren und Standby des Ziels brauchen eine eigene
  Freigabe **pro Vorgang**. Eine frühere Freigabe gilt nicht für den
  nächsten Neustart; das Ziel kann produktive Dienste hosten.
- Bei unerwartetem Dialog, Fehlermeldung oder Timeout: keine Eingaben
  wiederholen, `release` ausführen und Zustand mit `screenshot` prüfen.
