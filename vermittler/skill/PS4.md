# PS4 bedienen

Ergänzt [SKILL.md](SKILL.md), wenn das Zielgerät eine PS4 ist. Gemessen an
Systemsoftware 13.52 mit deutscher Oberfläche.

## Tasten

| Controller | `key` / `keys` | Hinweis |
|---|---|---|
| Steuerkreuz | `up` `down` `left` `right` | |
| Kreuz, Kreis | `cross`, `circle` | bestätigen, zurück |
| Dreieck, Quadrat | `triangle`, `square` | |
| Options, Share | `options`, `share` | |
| PS kurz | `ps` | zum Startbildschirm; ist er schon offen, zurück zur laufenden App |
| PS lang | `key ps --hold 1.5` | Schnellmenü; vorausgewählt ist **Power** |

- L1, L2, L3, R1, R2, R3, Sticks und Touchpad haben keine Taste. Im Browser
  liegen Zurück, Vor und Zoom ersatzweise im Menü `options`.
- Die Maus wirkt nicht, auch nicht im Browser. `click`, `move`, `scroll`,
  `rmove` und `drag` deshalb nicht verwenden.
- Einschalten geht nur am Gerät oder mit dem Controller.
- Text mit `type --layout de` senden, wenn die Konsole auf Deutsch steht.
- Das Bild rauscht ständig. `changed` ist deshalb bei `--screenshot` immer
  `true` und sagt nichts aus; entscheidend ist, was der Screenshot zeigt.
  `wait stable` funktioniert.

## Menüwege

`keys` sendet einen ganzen Weg in einem Aufruf. Leisten und Listen merken
sich ihre Position, haben aber feste Enden: erst ans Ende fahren, dann
zählen. In der oberen Leiste immer von links zählen, denn rechts neben
„Einstellungen“ liegt „Power“.

`keys` wartet auf ein stehendes Bild, erkennt aber nicht, welches Menü es
zeigt. Deshalb endet ein Aufruf spätestens mit dem ersten `cross`; erst
wenn der Screenshot die erwartete Seite zeigt, folgt der nächste Aufruf.

```bash
# aus einer App oder einem Menü zu den Einstellungen
crashcart keys ps up left:12 right:8 cross --screenshot
# dasselbe vom Startbildschirm aus, ohne `ps`
crashcart keys up left:12 right:8 cross --screenshot
# Einstellungsliste ist zu sehen: weiter zu Netzwerk
crashcart keys up:25 down:6 cross --screenshot
```

Position in der Einstellungsliste, gezählt mit `down` ab dem oberen Ende:

| | | | |
|---|---|---|---|
| 0 Benutzerhandbuch | 6 Netzwerk | 12 Sound und Bildschirm | 18 Datum und Uhrzeit |
| 1 Gerätedaten | 7 Mitteilungen | 13 Systemsoftware-Update | 19 Sprache |
| 2 Barrierefreiheit | 8 Geräte | 14 Teilen und Übertragungen | 20 Energiespar-Einstellungen |
| 3 Konto-Verwaltung | 9 Speicher | 15 Mobile App | 21 System |
| 4 Kindersicherung | 10 Designs | 16 Remote Play | 22 **Initialisierung** |
| 5 Login-Einstellungen | 11 Gespeicherte Daten | 17 Video-Wiedergabe | |

Die Kacheln auf dem Startbildschirm sortieren sich nach letzter Nutzung um.
Dort nicht blind zählen, sondern den Screenshot ansehen.

## Regeln

- Ein Weg in `keys` endet auf der Seite **vor** der Änderung. Die Taste, die
  etwas umschaltet oder bestätigt, einzeln mit `key` senden und das Ergebnis
  am Bild prüfen.
- Bei `ps` zuerst wissen, ob der Startbildschirm offen ist, sonst landet der
  Rest des Wegs in der laufenden App.
- Bricht `keys` ab, nennt der Fehler den Schritt. Dann `screenshot` holen und
  von dort neu planen, den Weg nicht wiederholen.
- Nur nach ausdrücklicher Freigabe: Initialisierung, Löschen, Käufe, Konto-
  und Profiländerungen, Systemsoftware-Update sowie Ausschalten, Neustart und
  Ruhemodus.
- Passcode und Passwörter gibt der Mensch am Controller ein.

## Browser

- Ohne Internetverbindung zeigt der Browser beim Start eine Fehlermeldung;
  mit `circle` schließen.
- `key up --hold 1.5` springt vom Seiteninhalt in die Adresszeile, `key cross`
  öffnet sie. Mit `key ctrl+a` den Inhalt markieren, dann `type` und `cross`.
- `triangle` öffnet die Suche, `square` schaltet Vollbild um, `options`
  enthält Verlauf, Lesezeichen und Zoom, `circle` geht zurück.
- Wie gut sich Links auf einer geladenen Seite ansteuern lassen, ist noch
  nicht getestet.
