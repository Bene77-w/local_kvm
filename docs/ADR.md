# Architekturentscheidungen

## Firmware nutzt das CH9329-Protokoll über UART

Die ESP32-S3-Firmware ist nur über das dokumentierte CH9329-Befehlsprotokoll an die Host-Software gekoppelt, nicht über ein eigenes ASCII- oder Binärprotokoll. So bleiben Firmware und Vermittler unabhängig austauschbar, und vorhandene CH9329-Hostwerkzeuge können die Firmware ansprechen, wenn sie auf 115200 Baud eingestellt sind (CH9329-Standard: 9600).

## Drei HID-Interfaces ohne Consumer-Control

Das Zielgerät sieht eine Boot-Tastatur, eine relative 3-Byte-Boot-Maus und eine absolute 7-Byte-Maus. Eine vierte Consumer-Control-Schnittstelle wurde verworfen, weil BIOS/UEFI nur die Boot-Interfaces bedient und die Abnahme ausdrücklich drei HID-Interfaces prüft; deshalb wird `0x03` beim Loslassen mit Erfolg und beim Drücken einer Medientaste mit `E6` beantwortet.

## Scrollen nur über die absolute Maus

Bei `0x05` (relative Maus) wird das Wheel-Byte verworfen; Scrollen läuft über `0x04` (absolute Maus). Ein zusätzlicher absoluter Report fürs Rad würde den Cursor zur zuletzt gemerkten Absolutposition zurückspringen lassen, weil Linux beide Mäuse auf denselben Zeiger abbildet, und bringt im BIOS ohnehin keine Wirkung.

## Nicht ausgeführte Konfigurationsbefehle melden E6

Die Firmware hat feste Einstellungen und beantwortet `0x09` (Parameter schreiben), `0x0B` (USB-String schreiben) und `0x0F` (Reset) mit `E6`, nur `0x0C` (Standardwerte) mit Erfolg. Ein echter CH9329 meldet Erfolg, aber ein Host-Werkzeug darf nicht glauben, eine Einstellung sei übernommen, die nie wirkt.

## Frames enden nach Länge, Bytes vor dem Header werden verworfen

Die Firmware beendet ein Frame, sobald sein Längenbyte erfüllt ist, verwirft Bytes vor `57 AB` ohne Antwort und nutzt die 3-ms-Pause nur noch für abgeschnittene Frames. Reines Pausen-Framing ließ direkt aufeinanderfolgende Frames und Störbyte plus Frame zu einem Fehler verschmelzen; eine Fehlerantwort auf Rauschen nützt keinem Sender. Der Vermittler leert zusätzlich vor jedem Befehl den Empfangspuffer, damit eine verspätete Antwort nicht als Bestätigung des nächsten gleichen Befehls gilt.

## Koordinatenbefehle prüfen den Screenshot auf Aktualität

Vor `move`, `click`, `double-click`, `right-click` und `drag` vergleicht der Vermittler ein frisches Bild mit dem zuletzt ausgelieferten Screenshot (128×72, Schwelle 0,3 % veränderter Felder) und bricht bei Abweichung oder Auflösungswechsel mit `stale` (Exit 6) ab. Ein Klick auf ein inzwischen geöffnetes Menü kann am Ziel irreversibel wirken (Fehlklick auf „Bereitschaft“); dagegen kostet die Prüfung nur einen Snapshot pro Befehl. Nur `screenshot` setzt die Klick-Geometrie, `wait` nicht.

## Eingaben brauchen eine Agentenkennung, die Not-Freigabe nicht

Ohne `--controller`/`CRASHCART_CONTROLLER` lehnt der Daemon Eingaben ab; der frühere Standard `default` ließ zwei Agenten ohne Kennung unbemerkt gleichzeitig steuern. Lesebefehle und `release` bleiben ohne Kennung erlaubt, `release` auch während ein anderer Agent steuert und ohne die Lease zu übernehmen, weil Freigeben nichts auslöst, eine blockierte Freigabe aber Tasten hängen lässt. `stop` zählt als Eingabe: Es schaltet den Capture-Stream ab, und ohne Stream meldet der MS2109 dem Ziel kein HDMI mehr.

## Not-Freigabe unterbricht laufende Aktionen

Der Daemon nimmt jede Verbindung in einem eigenen Thread an, führt Aktionen aber weiter nacheinander aus. `release` erhöht vor dem Warten einen Abbruchzähler. Jede Anfrage merkt sich den Zählerstand bei Annahme und prüft ihn vor jedem Eingabe-Report und in jeder Warteschleife; laufende und schon wartende Aktionen brechen mit `cancelled` ab, nur Freigabe-Reports gehen danach noch hinaus. Bekommt das Beenden den Ausführungslock nicht binnen 5 s, rührt es den COM-Port nicht an und überlässt das Loslassen dem Firmware-Watchdog. Bei rein serieller Annahme wartete `release` hinter einem `type` oder `key --hold`, also genau dann, wenn es gebraucht wird. Parallele Ausführung kam nicht in Frage, weil sich Befehle am COM-Port nicht überlappen dürfen.

## Klickbezug je Agent

Bezugsbild für die Aktualitätsprüfung und Basis für `wait change` hält der Daemon je Agentenkennung. Mit einem gemeinsamen Bezugsbild verschob der Screenshot eines zuschauenden Agenten die Prüfung: Der steuernde Agent konnte nach einem Bildwechsel, den er nie gesehen hatte, mit alten Koordinaten klicken. Das Tastaturlayout bleibt gemeinsam, weil es eine Eigenschaft des Ziels ist.

## Menüwege sind Tastenfolgen, keine eingebauten PS4-Befehle

`keys` sendet eine beliebige Folge und wartet nach jedem Schritt auf ein stehendes Bild; die Wege der PS4 stehen als Beispiele in `skill/PS4.md`. Eingebaute Befehle wie `ps4 netzwerk` oder ein eigener PS4-Vermittler wurden verworfen: Menüs ändern sich mit Sprache und Systemsoftware, eine Anleitung ist schneller angepasst als Code, und jede Korrektur am Vermittler müsste sonst doppelt gepflegt werden. Preis: Ob der Weg am richtigen Ort endet, prüft der Agent am letzten Screenshot, nicht der Vermittler.
