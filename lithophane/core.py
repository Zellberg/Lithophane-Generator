"""Kernlogik des Lithophan-Generators.

Ein Bild wird in eine Höhenkarte umgewandelt (dunkel = dick, hell = dünn),
2D-Skizzen (geschlossene Polygone in Bildpixelkoordinaten) begrenzen den
Festkörper, und das Ergebnis wird als wasserdichter Festkörper über
OpenCascade (CadQuery) als STEP- oder STL-Datei exportiert.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

import cadquery as cq
import numpy as np
from PIL import Image, ImageFilter

Point = Tuple[float, float]
Polygon = List[Point]

KEEP_INSIDE = "inside"
KEEP_OUTSIDE = "outside"

# Reliefrichtung relativ zum Betrachter. In beiden Fällen liegt die ebene Seite bei
# z = 0 (so wird gedruckt: ebene Seite nach unten), das Relief wächst nach +z.
#  - RELIEF_AWAY:   Betrachter sieht die ebene Seite (Blick von z < 0), das Relief
#                   zeigt vom Betrachter weg.
#  - RELIEF_TOWARD: Betrachter sieht die Reliefseite (Blick von z > 0), das Relief
#                   zeigt zum Betrachter hin. Das Modell wird dafür gespiegelt, damit
#                   das Bild von der Ansichtsseite aus seitenrichtig erscheint.
RELIEF_AWAY = "away"
RELIEF_TOWARD = "toward"


@dataclass
class LithophaneParams:
    """Alle einstellbaren Parameter der Lithophan-Berechnung."""

    width_mm: float = 100.0
    base_thickness_mm: float = 0.8
    relief_depth_mm: float = 2.2
    resolution_px: int = 150
    gamma: float = 1.0
    blur_px: float = 0.0
    invert: bool = False
    keep_mode: str = KEEP_INSIDE
    rotation_deg: float = 0.0          # Bilddrehung, positiv = gegen den Uhrzeigersinn
    relief_direction: str = RELIEF_AWAY
    # Skizzen in ZELLkoordinaten der Höhenkarte (Umrechnung: sketches_to_cells)
    sketches: List[Polygon] = field(default_factory=list)


def heightmap_size(image_size: Tuple[int, int], resolution_px: int) -> Tuple[int, int]:
    """Zellanzahl (Breite, Höhe) der Höhenkarte für ein Bild der Größe image_size."""
    width, height = image_size
    scale = resolution_px / width
    return (max(2, resolution_px), max(2, int(round(height * scale))))


def sketches_to_cells(
    sketches: Sequence[Polygon], image_size: Tuple[int, int], resolution_px: int
) -> List[Polygon]:
    """Skizzen von Bildpixel- in Zellkoordinaten der Höhenkarte umrechnen.

    `sketch_mask`/`LithophaneParams.sketches` erwarten Zellkoordinaten; in der
    Oberfläche werden Skizzen dagegen in Bildpixeln gezeichnet.
    """
    cells_w, cells_h = heightmap_size(image_size, resolution_px)
    sx = cells_w / image_size[0]
    sy = cells_h / image_size[1]
    return [[(x * sx, y * sy) for x, y in polygon] for polygon in sketches]


def _is_zero_rotation(angle_deg: float) -> bool:
    return abs(((angle_deg + 180.0) % 360.0) - 180.0) < 1e-9


def rotate_image(image: Image.Image, angle_deg: float, fill=(255, 255, 255)) -> Image.Image:
    """Bild um einen beliebigen Winkel drehen (positiv = gegen den Uhrzeigersinn).

    Die Leinwand wird vergrößert (nichts wird abgeschnitten); neue Ecken werden mit
    `fill` gefüllt (Weiß = dünnste Stelle, nur Grundplatte). Vielfache von 90° sind
    verlustfrei.
    """
    if _is_zero_rotation(angle_deg):
        return image
    if image.mode == "L" and isinstance(fill, tuple):
        fill = fill[0]
    return image.rotate(angle_deg % 360.0, resample=Image.BICUBIC, expand=True,
                        fillcolor=fill)


def rotate_vector(v: Point, angle_deg: float) -> Point:
    """Richtungsvektor wie die Bilddrehung drehen (Bildkoordinaten, y nach unten)."""
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return (v[0] * c + v[1] * s, -v[0] * s + v[1] * c)


def rotate_point(
    p: Point, from_size: Tuple[float, float], to_size: Tuple[float, float], angle_deg: float
) -> Point:
    """Punkt so abbilden, wie `rotate_image` das Bild abbildet.

    Gedreht wird um die Bildmitte; die Mitte des Quellbilds landet in der Mitte des
    (bei Drehung vergrößerten) Zielbilds. Für die Rückrichtung -angle_deg verwenden
    und from_size/to_size vertauschen.
    """
    vx, vy = rotate_vector((p[0] - from_size[0] / 2.0, p[1] - from_size[1] / 2.0), angle_deg)
    return (to_size[0] / 2.0 + vx, to_size[1] / 2.0 + vy)


def load_heightmap(
    path: str,
    resolution_px: int,
    invert: bool = False,
    gamma: float = 1.0,
    blur_px: float = 0.0,
    rotation_deg: float = 0.0,
) -> np.ndarray:
    """Bild laden und in eine normalisierte Höhenkarte (0..1) umwandeln.

    Rückgabe: 2D-Array, Wert 0 = maximale Materialstärke (schwarz),
    Wert 1 = Grundplattendicke (weiß).
    """
    image = rotate_image(Image.open(path).convert("L"), rotation_deg, fill=255)
    new_size = heightmap_size(image.size, resolution_px)
    image = image.resize(new_size, Image.LANCZOS)
    if blur_px > 0:
        image = image.filter(ImageFilter.GaussianBlur(blur_px))
    pixels = np.asarray(image, dtype=np.float64) / 255.0
    if invert:
        pixels = 1.0 - pixels
    if gamma != 1.0 and gamma > 0:
        pixels = np.power(pixels, gamma)
    return pixels


def points_in_polygon(
    px: np.ndarray, py: np.ndarray, polygon: Sequence[Point]
) -> np.ndarray:
    """Even-Odd-Punkt-in-Polygon-Test, vektorisiert über px/py."""
    px = np.asarray(px, dtype=np.float64)
    py = np.asarray(py, dtype=np.float64)
    inside = np.zeros(np.broadcast(px, py).shape, dtype=bool)
    count = len(polygon)
    if count < 3:
        return inside
    for i in range(count):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % count]
        crosses = (y1 > py) != (y2 > py)
        if not crosses.any():
            continue
        with np.errstate(divide="ignore", invalid="ignore"):
            x_intersect = (x2 - x1) * (py - y1) / (y2 - y1) + x1
        inside ^= crosses & (px < x_intersect)
    return inside


def sketch_mask(
    heightmap: np.ndarray, sketches: Sequence[Polygon], keep_mode: str
) -> np.ndarray:
    """Maske für Zellmittelpunkte: True = Zelle behalten.

    Die Skizzen liegen in Bildpixelkoordinaten (x nach rechts, y nach unten,
    wie die Bildpixel). Mehrere Skizzen werden vereinigt.
    """
    height, width = heightmap.shape
    cx = (np.arange(width) + 0.5)[None, :]
    cy = (np.arange(height) + 0.5)[:, None]
    valid = [p for p in sketches if len(p) >= 3]
    if not valid:
        return np.ones((height, width), dtype=bool)
    inside_any = np.zeros((height, width), dtype=bool)
    for polygon in valid:
        inside_any |= points_in_polygon(cx, cy, polygon)
    if keep_mode == KEEP_OUTSIDE:
        return ~inside_any
    return inside_any


def _thickness_and_mask(
    heightmap: np.ndarray, params: LithophaneParams
) -> Tuple[np.ndarray, np.ndarray]:
    """Dickenkarte und Behalten-Maske in Modellorientierung (je Zeile ein y-Wert)."""
    thickness = params.base_thickness_mm + (1.0 - heightmap) * params.relief_depth_mm
    keep = sketch_mask(heightmap, params.sketches, params.keep_mode)
    if params.relief_direction == RELIEF_TOWARD:
        # Blick von der Reliefseite (+z): y zeigt nach oben, daher Bildzeilen umkehren
        thickness = np.flipud(thickness)
        keep = np.flipud(keep)
    return thickness, keep


def build_lithophane(
    heightmap: np.ndarray,
    params: LithophaneParams,
    progress: Optional[Callable[[float, str], None]] = None,
) -> cq.Shape:
    """Aus einer Höhenkarte einen wasserdichten Festkörper aufbauen.

    Die Oberseite folgt der Höhenkarte (Zellflächen mit vier Eckhöhen),
    die Unterseite ist eben (z = 0). An Zellen, die durch die Skizzen
    entfernt wurden, entstehen seitliche Begrenzungswände.
    """
    if progress:
        progress(0.05, "Höhenkarte wird vorbereitet ...")

    height, width = heightmap.shape
    pixel_size = params.width_mm / width
    thickness, keep = _thickness_and_mask(heightmap, params)
    if not keep.any():
        raise ValueError(
            "Keine Zellen innerhalb der Skizzen. Bitte Skizze über das Motiv zeichnen "
            "oder den Behalten-Modus ändern."
        )

    node_z = np.pad(thickness, 1, mode="edge")

    xs = np.arange(width + 1) * pixel_size
    ys = np.arange(height + 1) * pixel_size

    faces: List[cq.Face] = []

    def quad(p1, p2, p3, p4) -> cq.Face:
        wire = cq.Wire.makePolygon(
            [cq.Vector(x, y, z) for x, y, z in (p1, p2, p3, p4, p1)]
        )
        return cq.Face.makeFromWires(wire)

    def tri(p1, p2, p3) -> cq.Face:
        wire = cq.Wire.makePolygon([cq.Vector(x, y, z) for x, y, z in (p1, p2, p3, p1)])
        return cq.Face.makeFromWires(wire)

    def emit_cell(i: int, j: int) -> None:
        x0, x1 = xs[i], xs[i + 1]
        y0, y1 = ys[j], ys[j + 1]
        z00 = node_z[j, i]
        z10 = node_z[j, i + 1]
        z11 = node_z[j + 1, i + 1]
        z01 = node_z[j + 1, i]
        if abs(z00 - z11) <= abs(z10 - z01):
            faces.append(tri((x0, y0, z00), (x1, y0, z10), (x1, y1, z11)))
            faces.append(tri((x0, y0, z00), (x1, y1, z11), (x0, y1, z01)))
        else:
            faces.append(tri((x0, y0, z00), (x1, y0, z10), (x0, y1, z01)))
            faces.append(tri((x1, y0, z10), (x1, y1, z11), (x0, y1, z01)))
        faces.append(quad((x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)))
        if j == 0 or not keep[j - 1, i]:
            faces.append(quad((x0, y0, 0.0), (x1, y0, 0.0), (x1, y0, z10), (x0, y0, z00)))
        if j == height - 1 or not keep[j + 1, i]:
            faces.append(quad((x1, y1, 0.0), (x0, y1, 0.0), (x0, y1, z01), (x1, y1, z11)))
        if i == 0 or not keep[j, i - 1]:
            faces.append(quad((x0, y1, 0.0), (x0, y0, 0.0), (x0, y0, z00), (x0, y1, z01)))
        if i == width - 1 or not keep[j, i + 1]:
            faces.append(quad((x1, y0, 0.0), (x1, y1, 0.0), (x1, y1, z11), (x1, y0, z10)))

    total = int(keep.sum())
    done = 0
    step = max(1, total // 50)
    for j in range(height):
        row = keep[j]
        for i in range(width):
            if row[i]:
                emit_cell(i, j)
                done += 1
                if progress and done % step == 0:
                    progress(
                        0.05 + 0.75 * done / total,
                        f"Zellen {done}/{total} ...",
                    )

    if progress:
        progress(0.85, f"{len(faces)} Flächen werden vernäht ...")

    sewn = cq.Shell.makeShell(faces)
    # Getrennte Bereiche (z. B. zwei sich nicht berührende Skizzen) ergeben mehrere
    # Hüllen: pro Hülle ein Festkörper, zusammengefasst in einem Compound.
    shells = sewn.Shells() or [sewn]
    solids = []
    for shell in shells:
        part = cq.Solid.makeSolid(shell)
        if not part.isValid():
            part = part.fix()
        solids.append(part)
    solid = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)

    if progress:
        progress(0.95, "Festkörper geprüft.")
    return solid


def export_model(solid: cq.Shape, path: str, tolerance: float = 0.05) -> None:
    """Festkörper als STEP (oder STL anhand der Endung) exportieren."""
    lower = path.lower()
    if lower.endswith(".step") or lower.endswith(".stp"):
        cq.exporters.export(solid, path, opt={"write_pcurves": False})
    elif lower.endswith(".stl"):
        cq.exporters.export(solid, path, tolerance=tolerance, angularTolerance=0.2)
    else:
        raise ValueError("Nur .step/.stp oder .stl Endungen werden unterstützt.")


def describe_model(heightmap: np.ndarray, params: LithophaneParams) -> dict:
    """Eigenschaften des Modells vorab berechnen, ohne es zu bauen (schnell).

    Maße, Zellen, Flächenzahl und Volumen folgen exakt der Geometrie aus
    `build_lithophane`; die Dateigrößen sind Schätzungen (STL binär: exakt).
    """
    height, width = heightmap.shape
    thickness, keep = _thickness_and_mask(heightmap, params)
    cells = int(keep.sum())
    if cells == 0:
        raise ValueError("Keine Zellen innerhalb der Skizzen.")
    pixel = params.width_mm / width
    node_z = np.pad(thickness, 1, mode="edge")
    z00 = node_z[0:height, 0:width]
    z10 = node_z[0:height, 1:width + 1]
    z11 = node_z[1:height + 1, 1:width + 1]
    z01 = node_z[1:height + 1, 0:width]

    use_first_diagonal = np.abs(z00 - z11) <= np.abs(z10 - z01)
    half = pixel * pixel / 2.0
    vol_first = half * ((z00 + z10 + z11) + (z00 + z11 + z01)) / 3.0
    vol_second = half * ((z00 + z10 + z01) + (z10 + z11 + z01)) / 3.0
    volume_mm3 = float(np.where(use_first_diagonal, vol_first, vol_second)[keep].sum())
    z_max = float(np.maximum.reduce([z00, z10, z11, z01])[keep].max())

    rows, cols = np.where(keep)
    width_mm = float((cols.max() - cols.min() + 1) * pixel)
    height_mm = float((rows.max() - rows.min() + 1) * pixel)

    padded = np.pad(keep, 1)
    wall_cells = int(
        (keep & ~padded[:-2, 1:-1]).sum() + (keep & ~padded[2:, 1:-1]).sum()
        + (keep & ~padded[1:-1, :-2]).sum() + (keep & ~padded[1:-1, 2:]).sum()
    )
    faces = 3 * cells + wall_cells
    triangles = 4 * cells + 2 * wall_cells
    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "thickness_mm": z_max,
        "aspect_ratio": height_mm / width_mm,
        "cells": cells,
        "faces": faces,
        "volume_cm3": volume_mm3 / 1000.0,
        "step_bytes_est": int(STEP_BASE_BYTES + STEP_BYTES_PER_FACE * faces),
        "stl_bytes_est": 84 + 50 * triangles,
    }


def format_aspect_ratio(height: float, width: float) -> str:
    """Seitenverhältnis Höhe : Breite, z. B. '0.750 (3:4)'."""
    if width <= 0 or height <= 0:
        return "-"
    ratio = height / width
    for q in range(1, 21):
        p = round(ratio * q)
        if p >= 1 and abs(ratio - p / q) <= 0.004 * ratio:
            return f"{ratio:.3f} ({p}:{q})"
    return f"{ratio:.3f} (1:{1 / ratio:.2f})"


def format_bytes(count: float) -> str:
    """Dateigröße lesbar, z. B. '1.3 MB'."""
    if count < 1024:
        return f"{int(count)} B"
    if count < 1024 ** 2:
        return f"{count / 1024:.1f} KB"
    return f"{count / 1024 ** 2:.1f} MB"


# Kalibrierung der STEP-Dateigröße: gemessen ca. 1010 Byte je Fläche (± 4 %),
# unabhängig von Auflösung und Skizzenform. STL (binär) ist exakt berechenbar.
STEP_BASE_BYTES = 0
STEP_BYTES_PER_FACE = 1010.0


def temp_output_path(path: str) -> str:
    """Name der Zwischendatei, in die zuerst geschrieben wird (gleiche Endung)."""
    root, ext = os.path.splitext(path)
    return f"{root}.partial{ext}"


def _export_one(
    heightmap: np.ndarray,
    output_path: str,
    params: LithophaneParams,
    progress: Optional[Callable[[float, str], None]] = None,
) -> dict:
    """Festkörper aus der Höhenkarte bauen und atomar exportieren."""
    solid = build_lithophane(heightmap, params, progress=progress)
    if progress:
        progress(0.97, "Export läuft ...")
    # Erst in eine Zwischendatei schreiben und bei Erfolg umbenennen: Bricht der
    # Export ab (z. B. per „Abbrechen“), bleibt keine halbfertige Datei zurück
    # und eine bereits vorhandene Zieldatei wird nicht beschädigt.
    partial = temp_output_path(output_path)
    try:
        export_model(solid, partial)
        os.replace(partial, output_path)
    finally:
        if os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass
    bbox = solid.BoundingBox()
    return {
        "output": output_path,
        # tatsächliche Modellmaße (bei Skizzen kleiner als das Gesamtbild)
        "width_mm": bbox.xlen,
        "height_mm": bbox.ylen,
        "thickness_mm": bbox.zlen,
        "aspect_ratio": bbox.ylen / bbox.xlen if bbox.xlen else 0.0,
        "cells": int(sketch_mask(heightmap, params.sketches, params.keep_mode).sum()),
        "volume_cm3": solid.Volume() / 1000.0,
        "bbox_mm": (bbox.xlen, bbox.ylen, bbox.zlen),
        "size_bytes": os.path.getsize(output_path),
    }


def generate(
    image_path: str,
    output_path: str,
    params: LithophaneParams,
    progress: Optional[Callable[[float, str], None]] = None,
) -> dict:
    """Gesamtpipeline: Bild laden, Lithophan bauen, exportieren.

    Alle Skizzen in `params.sketches` werden vereinigt und ergeben EINE Datei.
    """
    heightmap = load_heightmap(
        image_path,
        resolution_px=params.resolution_px,
        invert=params.invert,
        gamma=params.gamma,
        blur_px=params.blur_px,
        rotation_deg=params.rotation_deg,
    )
    if progress:
        progress(0.02, "Bild geladen.")
    info = _export_one(heightmap, output_path, params, progress)
    if progress:
        progress(1.0, "Fertig.")
    return info


def numbered_output_paths(path: str, count: int) -> List[str]:
    """Dateinamen für mehrere Ausgaben: name.step -> name_01.step, name_02.step, ..."""
    if count <= 1:
        return [path]
    root, ext = os.path.splitext(path)
    return [f"{root}_{i:02d}{ext}" for i in range(1, count + 1)]


def generate_separate(
    image_path: str,
    output_path: str,
    params: LithophaneParams,
    progress: Optional[Callable[[float, str], None]] = None,
    on_file_done: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Jede Skizze begrenzt ein eigenes Lithophan, das als eigene Datei gespeichert wird.

    Bei mehreren Skizzen werden die Dateien nummeriert (name_01.step, name_02.step ...);
    die Nummer entspricht der Zeichenreihenfolge der Skizzen. Skizzen ohne Überlappung
    mit dem Motiv werden übersprungen und in `skipped` gemeldet.
    """
    import dataclasses

    polygons = [p for p in params.sketches if len(p) >= 3]
    if not polygons:
        raise ValueError("Keine geschlossene Skizze vorhanden.")
    heightmap = load_heightmap(
        image_path,
        resolution_px=params.resolution_px,
        invert=params.invert,
        gamma=params.gamma,
        blur_px=params.blur_px,
        rotation_deg=params.rotation_deg,
    )
    paths = numbered_output_paths(output_path, len(polygons))
    total = len(polygons)
    results: List[dict] = []
    skipped: List[int] = []
    for index, (polygon, path) in enumerate(zip(polygons, paths), start=1):
        sub = dataclasses.replace(params, sketches=[polygon])
        if not sketch_mask(heightmap, sub.sketches, sub.keep_mode).any():
            skipped.append(index)
            continue

        def sub_progress(fraction: float, message: str, _i=index) -> None:
            if progress:
                progress((_i - 1 + fraction) / total, f"Skizze {_i}/{total}: {message}")

        info = _export_one(heightmap, path, sub, sub_progress)
        results.append(info)
        if on_file_done:
            on_file_done(info)
    if not results:
        raise ValueError(
            "Keine Skizze überdeckt das Motiv. Bitte Skizzen über das Bild zeichnen "
            "oder den Behalten-Modus ändern."
        )
    if progress:
        progress(1.0, "Fertig.")
    return {"files": results, "skipped": skipped}
