# Lithophan-Generator (STEP)

Wandelt Bilddateien in druckfertige Lithophane im **STEP-Format** um (optional STL)
und bietet eine grafische Bedienoberfläche mit Steuerelementen für alle relevanten
Parameter. Zusätzlich lassen sich **2D-Skizzen** (geschlossene Polygone) über das
Motiv zeichnen, die das berechnete Lithophan begrenzen.

## Funktionen

- Bild zu Lithophan: dunkle Bildbereiche werden dick, helle dünn (klassisches Lithophan-Verhalten)
- Export als **STEP** (exakte BREP-Festkörper via OpenCascade/CadQuery) oder STL
- Bedienoberfläche (Tkinter, keine zusätzliche GUI-Abhängigkeit) mit Steuerelementen für:
  - Breite (mm) — die Höhe folgt automatisch dem Bildseitenverhältnis
  - Grundplattendicke (mm) und Relief-Tiefe (mm)
  - Auflösung (Pixel entlang der Breite)
  - Gamma-Korrektur und Weichzeichnen (Gauß) für die Helligkeitsverteilung
  - Invertieren (dunkel = dünn, für Negative/Folien)
- **Bild drehen:** Feld „Drehen (°)“ unter „Bild“ (beliebiger Winkel, positiv = gegen den
  Uhrzeigersinn; Tasten −90° / +90°; Eingabe mit Enter bestätigen). Die Leinwand wird
  vergrößert, nichts wird abgeschnitten; neue Ecken sind weiß (= nur Grundplatte). Mit
  „Skizzen mitdrehen“ (Standard) wandern bereits gezeichnete Skizzen und Hilfslinien mit dem
  Motiv. Die Breite (mm) bezieht sich auf das gedrehte Bild. Per Kommandozeile: `--rotate 15`.
- **Reliefrichtung** (Auswahlfeld unter den Parametern):
  - *Vom Betrachter weg (ebene Seite vorn):* der Betrachter sieht die glatte Seite, das Relief
    liegt dahinter (Standard, wie bisher).
  - *Zum Betrachter hin (Relief vorn):* der Betrachter sieht die Reliefseite, das Relief ragt zu
    ihm hin. Das Modell wird dafür gespiegelt, damit das Bild von der Ansichtsseite aus
    seitenrichtig erscheint (Skizzen werden mitgespiegelt). Maße und Volumen bleiben gleich.
  - In beiden Fällen liegt die ebene Seite bei z = 0 (zum Drucken nach unten legen), das Relief
    wächst nach +z. Per Kommandozeile: `--relief weg|hin`.
- **Skizzen verschieben** (Werkzeug „Auswahl“): Skizze anklicken und mit gedrückter Maustaste
  ziehen (rastet am Raster, an Objektpunkten und Hilfslinien ein; Esc bricht ab), Pfeiltasten
  verschieben um 1 mm (Umschalt: 10 mm), oder Versatz dx/dy in mm eingeben und „Verschieben“
  klicken. Die Auswahl zeigt Breite, Höhe und Mitte in mm.
- **2D-Skizzen über das Motiv legen** (Werkzeugleiste über der Zeichenfläche):
  - **Pfad** – Polygon aus beliebig gemischten Segmenten: *Linie*, *3-Punkt-Rundung*
    (Zwischenpunkt, dann Endpunkt) und *Spline* (beliebig viele Punkte, Enter/Doppelklick
    beendet das Segment). Ein Klick auf den Startpunkt, Doppelklick oder „Schließen“
    schließt das Polygon.
  - **Spline-Fläche** – glatte, geschlossene Kurve durch alle gesetzten Punkte
  - **Kreis** (Mittelpunkt + Radius) und **Rechteck** (zwei Ecken)
  - **Hilfslinie** – frei (2 Punkte), horizontal, vertikal oder nach Winkel; Hilfslinien
    werden nicht exportiert
  - **Maße vorgeben** (Feld „Maße (mm)“ über der Zeichenfläche; Komma oder Punkt):
    - *Rechteck:* „Feste Größe“ mit Breite × Höhe in mm, ein Klick setzt es (Klick = Mitte
      oder Ecke oben links)
    - *Kreis:* „Feste Größe“ mit Durchmesser oder Radius (beide Felder gleichen sich ab)
    - *Hilfslinie:* y-Position (horizontal), x-Position (vertikal) oder Winkel in Grad
      (0° = waagerecht, gegen den Uhrzeigersinn); „Ohne Klick setzen“ platziert sie direkt
    - „In Bildmitte einfügen“ platziert Rechteck/Kreis ohne Mausklick
    - Beim Zeichnen ohne feste Größe zeigt die Statuszeile live Breite/Höhe, Durchmesser,
      Länge, Winkel bzw. Versatz in mm; die Auswahl zeigt ihre Maße
    - **Hilfsgeometrie:** Rechteck und Kreis können als Hilfsgeometrie angelegt werden
      (grün gestrichelt, fangbar, aber nicht exportiert); über „Auswahl ist Hilfsgeometrie“
      lässt sich das nachträglich umschalten
  - **Spiegeln** – gewählte Skizze an einer Hilfslinie oder an einer Achse aus zwei
    Punkten spiegeln (wahlweise Original behalten)
  - **Kopieren** – Basispunkt klicken, dann beliebig oft Zielpunkte klicken
  - **Auswahl** – Skizzen anklicken, mit Entf löschen
  - **Raster** mit einstellbarem Abstand in mm (Beschriftung am Rand), optional mit
    **Rasterfang**; **Objektfang** auf Skizzenpunkte, Hilfslinien und deren Schnittpunkte;
    Anzeige der Cursor-Koordinaten in mm
  - „Schritt zurück“ (auch Rechtsklick / Rücktaste), Esc bricht die aktuelle Eingabe ab
  - **Jede geschlossene Skizze begrenzt ein eigenes Lithophan**, das als eigene Datei
    gespeichert wird: Beim Export wählt man einen Basisnamen, die Dateien heißen dann
    `name_01.step`, `name_02.step` … (Nummer = Zeichenreihenfolge). Bei nur einer Skizze
    entfällt die Nummer. Skizzen, die das Bild nicht überdecken, werden übersprungen.
  - Alternativ: „Alle Skizzen vereinigt = eine Datei“ (auch für getrennte Bereiche)
  - Umschaltbar: Material **innerhalb** (z. B. Rundpanel, Herzform) oder **außerhalb**
    der Skizze behalten (z. B. rechteckige Aussparung)
  - Die Vorschau zeigt die begrenzte Stärkenverteilung in Graustufen
- **Dateiinformationen** (Feld unter der Zeichenfläche, aktualisiert sich automatisch):
  für jede zu erzeugende Datei Maße B × H × D in mm, **Seitenverhältnis Höhe : Breite**
  (z. B. 0.750 (3:4)), Volumen, Zellen, Flächen und **Dateigröße**. STL (binär) ist
  exakt, STEP eine Schätzung (ca. ± 4 %; etwa 1 KB je Fläche, STEP-Dateien sind deutlich
  größer als STL). Nach dem Export meldet das Programm die tatsächliche Größe jeder Datei.
  Die Maße sind auf ganze Zellen gerundet; eine höhere Auflösung macht sie genauer.
- Berechnung und Export laufen in einem Hintergrundprozess mit Fortschrittsbalken; der
  Button **„Abbrechen“** beendet sie jederzeit sofort. Es wird zuerst in eine
  Zwischendatei (`*.partial.step`) geschrieben, daher bleibt nach einem Abbruch keine
  halbfertige Datei zurück und eine vorhandene Zieldatei bleibt unverändert.

## Installation

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Benötigt werden `cadquery` (mit OpenCascade), `numpy` und `Pillow`.
Unter Linux kann zusätzlich `libgl1` nötig sein (`sudo apt install libgl1`).

## Nutzung

### Oberfläche

```bash
python main.py
```

1. „Bild laden …“ – Motiv auswählen (PNG, JPG, BMP, TIFF, WebP, GIF).
2. Parameter einstellen, optional „Vorschau aktualisieren“.
3. Skizzen direkt auf dem Bild zeichnen (siehe oben), um das Lithophan zu begrenzen;
   Raster und Hilfslinien erleichtern das exakte Platzieren.
4. „STEP exportieren …“ (oder STL) – Zieldatei wählen.

### Kommandozeile (ohne Oberfläche)

```bash
python main.py foto.png lithophan.step --width 120 --resolution 200 --gamma 1.2
python main.py foto.png lithophan.stl --width 90 --base 0.6 --depth 2.5 --blur 1
```

Optionen: `--width`, `--base`, `--depth`, `--resolution`, `--gamma`, `--blur`,
`--invert`.

## Programmstruktur

| Datei | Inhalt |
|---|---|
| `lithophane/core.py` | Bildverarbeitung, Höhenkarte, Punkt-in-Polygon-Maske, Festkörper-Aufbau, STEP/STL-Export |
| `lithophane/sketch.py` | Skizzengeometrie: Kreis, Rechteck, 3-Punkt-Bogen, Spline, Spiegeln, Hilfslinien, Fang |
| `lithophane/gui.py` | Tkinter-Bedienoberfläche mit Werkzeugleiste, Raster, Zeichenfläche und Export |
| `main.py` | Einstiegspunkt (GUI oder Kommandozeile) |
| `tests/test_core.py` | Tests Kern: `python tests/test_core.py` |
| `tests/test_sketch.py` | Tests Skizzengeometrie: `python tests/test_sketch.py` |

## Technischer Hintergrund

- Das Bild wird auf die Zellauflösung skaliert, optional geglättet und gamma-korrigiert.
- Die lokale Materialstärke ist `Grundplatte + (1 − Helligkeit) · Relief-Tiefe`.
- Jede Zelle wird als Planarfläche mit vier Eckhöhen (in zwei Dreiecke aufgeteilt,
  damit alle Flächen planar sind) plus Bodenfläche erzeugt; an den Rändern und an
  ausgesparten Skizzenbereichen entstehen senkrechte Wände.
- Alle Flächen werden mit OpenCascade zu einem geschlossenen Festkörper vernäht
  und als STEP geschrieben; das Ergebnis wurde per Reimport auf Gültigkeit geprüft.

## Hinweise

- Höhere Auflösung = feinere Details, aber deutlich längere Rechenzeit und größere
  STEP-Dateien (Richtwert: 150 Pixel ≈ 30–60 s).
- Skizzen werden in Bildpixeln gezeichnet und vor der Berechnung automatisch in die
  Zellen der Höhenkarte umgerechnet (`sketches_to_cells`); die Eingrenzung ist daher
  bei jeder Auflösung exakt (200 von 400 Bildpixeln bei 100 mm Breite = 50 mm).
- Im Modus „Außerhalb behalten“ gilt das je Skizze: Datei n enthält alles außer Skizze n.
- Kreise, Rundungen und Splines werden beim Zeichnen in feine Polygonzüge umgewandelt;
  Spiegeln und Kopieren wirken dadurch auf alle Elemente gleich.
- Der Rastermaßstab folgt der eingestellten Breite (mm); Skizzen bleiben am Bild verankert.
