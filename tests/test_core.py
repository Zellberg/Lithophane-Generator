"""Einfache Tests ohne Testframework: python tests/test_core.py"""

import math
import os
import sys
import tempfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lithophane.core import (  # noqa: E402
    LithophaneParams,
    generate,
    RELIEF_AWAY,
    RELIEF_TOWARD,
    _thickness_and_mask,
    describe_model,
    format_aspect_ratio,
    format_bytes,
    rotate_image,
    rotate_point,
    rotate_vector,
    generate_separate,
    load_heightmap,
    numbered_output_paths,
    sketches_to_cells,
    points_in_polygon,
    sketch_mask,
)


def make_test_image(path: str) -> None:
    x = np.linspace(0, 1, 200)
    xx, yy = np.meshgrid(x, x)
    r = np.sqrt((xx - 0.5) ** 2 + (yy - 0.5) ** 2)
    arr = (255 * np.clip(1 - r * 1.6, 0, 1)).astype(np.uint8)
    Image.fromarray(arr).save(path)


def test_points_in_polygon() -> None:
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    px = np.array([5.0, 15.0, 5.0])
    py = np.array([5.0, 5.0, -1.0])
    result = points_in_polygon(px, py, square)
    assert result.tolist() == [True, False, False], result


def test_mask_without_sketches() -> None:
    heightmap = np.zeros((10, 10))
    assert sketch_mask(heightmap, [], "inside").all()


def test_sketch_limits_model() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "motiv.png")
        make_test_image(image)
        heightmap = load_heightmap(image, resolution_px=100)
        assert heightmap.shape == (100, 100)

        circle = [
            (50 + 30 * math.cos(2 * math.pi * k / 48),
             50 + 30 * math.sin(2 * math.pi * k / 48))
            for k in range(48)
        ]
        inside = sketch_mask(heightmap, [circle], "inside")
        outside = sketch_mask(heightmap, [circle], "outside")
        expected = 2828
        assert inside.sum() == expected, inside.sum()
        assert outside.sum() == 10000 - expected

        params = LithophaneParams(width_mm=60, resolution_px=100, sketches=[circle])
        step_path = os.path.join(tmp, "lithophan.step")
        info = generate(image, step_path, params)
        assert os.path.exists(step_path)
        # tatsächliche Modellgröße: Kreis mit Radius 30 Zellen à 0,6 mm = ca. 36 mm
        assert 35 < info["height_mm"] < 37, info["height_mm"]
        assert 35 < info["width_mm"] < 37, info["width_mm"]

        stl_path = os.path.join(tmp, "lithophan.stl")
        generate(image, stl_path, params)
        assert os.path.exists(stl_path)

    print("Alle Tests bestanden.")


def test_sketch_limits_in_image_pixels() -> None:
    """Skizzen in Bildpixeln müssen unabhängig von der Auflösung exakt eingrenzen."""
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "motiv.png")
        Image.fromarray((np.random.rand(400, 400) * 255).astype(np.uint8)).save(image)
        rect = [(100, 100), (300, 100), (300, 300), (100, 300)]   # 200 x 200 px
        for resolution in (100, 150, 237):
            cells = sketches_to_cells([rect], (400, 400), resolution)
            params = LithophaneParams(width_mm=100, resolution_px=resolution,
                                      sketches=cells)
            info = generate(image, os.path.join(tmp, f"r{resolution}.step"), params)
            # 200 von 400 px bei 100 mm Breite = 50 mm (± eine Zelle)
            cell = 100 / resolution
            assert abs(info["bbox_mm"][0] - 50) <= cell, info["bbox_mm"]
            assert abs(info["bbox_mm"][1] - 50) <= cell, info["bbox_mm"]


def test_separate_files_per_sketch() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "motiv.png")
        Image.fromarray((np.random.rand(300, 300) * 255).astype(np.uint8)).save(image)
        a = [(20, 20), (120, 20), (120, 120), (20, 120)]          # 100 px = 33,3 mm
        b = [(150, 150), (270, 150), (270, 270), (150, 270)]      # 120 px = 40 mm
        outside = [(-50, -50), (-10, -50), (-10, -10), (-50, -10)]  # ohne Überdeckung
        params = LithophaneParams(
            width_mm=100, resolution_px=150,
            sketches=sketches_to_cells([a, outside, b], (300, 300), 150))
        done = []
        result = generate_separate(image, os.path.join(tmp, "out.step"), params,
                                   on_file_done=done.append)
        names = sorted(os.path.basename(f["output"]) for f in result["files"])
        assert names == ["out_01.step", "out_03.step"], names
        assert result["skipped"] == [2] and len(done) == 2
        assert abs(result["files"][0]["bbox_mm"][0] - 33.3) < 1.0
        assert abs(result["files"][1]["bbox_mm"][0] - 40.0) < 1.0
        for f in result["files"]:
            assert os.path.exists(f["output"])
        assert not [n for n in os.listdir(tmp) if "partial" in n]
        # eine einzelne Skizze: kein Nummernzusatz
        assert numbered_output_paths("x.step", 1) == ["x.step"]
        assert numbered_output_paths("x.step", 2) == ["x_01.step", "x_02.step"]


def test_merged_disjoint_sketches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "motiv.png")
        Image.fromarray((np.random.rand(300, 300) * 255).astype(np.uint8)).save(image)
        a = [(20, 20), (120, 20), (120, 120), (20, 120)]
        b = [(180, 180), (280, 180), (280, 280), (180, 280)]
        params = LithophaneParams(width_mm=100, resolution_px=60,
                                  sketches=sketches_to_cells([a, b], (300, 300), 60))
        info = generate(image, os.path.join(tmp, "all.step"), params)
        assert os.path.exists(os.path.join(tmp, "all.step"))
        assert info["volume_cm3"] > 0


def test_describe_model_matches_real_export() -> None:
    """Vorab berechnete Maße/Volumen/Dateigrößen müssen zum echten Export passen."""
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "motiv.png")
        yy, xx = np.mgrid[0:300, 0:400]
        arr = (255 * (0.5 + 0.5 * np.sin(xx / 17.0) * np.cos(yy / 23.0))).astype(np.uint8)
        Image.fromarray(arr).save(image)
        poly = [(40, 40), (300, 60), (250, 260), (60, 220)]
        for res in (40, 80):
            params = LithophaneParams(width_mm=100, resolution_px=res,
                                      sketches=sketches_to_cells([poly], (400, 300), res))
            heightmap = load_heightmap(image, res)
            d = describe_model(heightmap, params)
            step = os.path.join(tmp, f"m{res}.step")
            stl = os.path.join(tmp, f"m{res}.stl")
            info = generate(image, step, params)
            generate(image, stl, params)
            assert abs(d["width_mm"] - info["width_mm"]) < 1e-6
            assert abs(d["height_mm"] - info["height_mm"]) < 1e-6
            assert abs(d["thickness_mm"] - info["thickness_mm"]) < 1e-6
            assert abs(d["volume_cm3"] - info["volume_cm3"]) < 1e-6
            assert abs(d["aspect_ratio"] - info["aspect_ratio"]) < 1e-9
            assert d["stl_bytes_est"] == os.path.getsize(stl)           # binäres STL: exakt
            assert info["size_bytes"] == os.path.getsize(step)
            assert abs(d["step_bytes_est"] / os.path.getsize(step) - 1) < 0.08


def test_formatting() -> None:
    assert format_aspect_ratio(75, 100) == "0.750 (3:4)"
    assert format_aspect_ratio(100, 100) == "1.000 (1:1)"
    assert format_aspect_ratio(0, 5) == "-"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.5 KB"
    assert format_bytes(3 * 1024 ** 2) == "3.0 MB"


def test_rotation_mapping_matches_image() -> None:
    """rotate_point muss exakt dorthin zeigen, wohin rotate_image einen Punkt dreht."""
    base = Image.new("L", (80, 50), 255)
    for x in range(20, 23):
        for y in range(10, 13):
            base.putpixel((x, y), 0)
    for angle in (0, 30, 90, 137, 180, -20, 270, 359.5):
        rotated = rotate_image(base, angle, fill=255)
        arr = 255.0 - np.asarray(rotated, dtype=float)
        total = arr.sum()
        ys, xs = np.mgrid[0:arr.shape[0], 0:arr.shape[1]]
        cx = (arr * (xs + 0.5)).sum() / total
        cy = (arr * (ys + 0.5)).sum() / total
        px, py = rotate_point((21.5, 11.5), base.size, rotated.size, angle)
        assert abs(cx - px) < 1.0 and abs(cy - py) < 1.0, (angle, (cx, cy), (px, py))
        # Rückrichtung bildet auf den Ausgangspunkt zurück
        bx, by = rotate_point((px, py), rotated.size, base.size, -angle)
        assert abs(bx - 21.5) < 1e-6 and abs(by - 11.5) < 1e-6
    assert rotate_image(base, 90).size == (50, 80)         # Querformat -> Hochformat
    assert rotate_image(base, 0) is base and rotate_image(base, 360) is base
    assert rotate_image(base, 45).size[0] > 80              # Leinwand wächst mit
    vx, vy = rotate_vector((1.0, 0.0), 90)                  # nach rechts -> nach oben
    assert abs(vx) < 1e-9 and abs(vy + 1.0) < 1e-9


def test_rotated_heightmap_and_export() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "motiv.png")
        Image.fromarray((np.random.rand(200, 400) * 255).astype(np.uint8)).save(image)
        assert load_heightmap(image, 100).shape == (50, 100)
        assert load_heightmap(image, 100, rotation_deg=90).shape == (200, 100)
        params = LithophaneParams(width_mm=100, resolution_px=60, rotation_deg=90)
        info = generate(image, os.path.join(tmp, "r.step"), params)
        assert abs(info["width_mm"] - 100) < 1e-6
        assert abs(info["height_mm"] - 200) < 1.0      # 400x200 gedreht = 200x400 -> 1:2
        assert abs(info["aspect_ratio"] - 2.0) < 0.02


def test_relief_direction() -> None:
    """Zum Betrachter hin: gleiches Volumen/Maße, aber Bildzeilen gespiegelt (y)."""
    heightmap = np.ones((10, 10))
    heightmap[:5, :] = 0.0                                   # obere Bildhälfte schwarz = dick
    away = LithophaneParams(width_mm=10, relief_direction=RELIEF_AWAY)
    toward = LithophaneParams(width_mm=10, relief_direction=RELIEF_TOWARD)
    t_away, _ = _thickness_and_mask(heightmap, away)
    t_toward, _ = _thickness_and_mask(heightmap, toward)
    assert t_away[0, 0] > t_away[-1, 0]                       # dick bei kleinem y
    assert t_toward[0, 0] < t_toward[-1, 0]                   # dick bei großem y
    assert np.array_equal(t_toward, np.flipud(t_away))
    # Skizzen wandern mit dem Motiv (gespiegelt, nicht verschoben)
    poly = [(0, 0), (10, 0), (10, 3), (0, 3)]                # oberer Bildstreifen
    a = LithophaneParams(width_mm=10, sketches=[poly], relief_direction=RELIEF_AWAY)
    t = LithophaneParams(width_mm=10, sketches=[poly], relief_direction=RELIEF_TOWARD)
    _, keep_a = _thickness_and_mask(heightmap, a)
    _, keep_t = _thickness_and_mask(heightmap, t)
    assert keep_a[0].all() and not keep_a[-1].any()
    assert keep_t[-1].all() and not keep_t[0].any()

    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "m.png")
        yy, xx = np.mgrid[0:100, 0:100]
        Image.fromarray((255 * (0.5 + 0.5 * np.sin(xx / 9.0) * (yy / 100.0))).astype(np.uint8)).save(image)
        results = {}
        for name, direction in (("away", RELIEF_AWAY), ("toward", RELIEF_TOWARD)):
            params = LithophaneParams(width_mm=50, resolution_px=40,
                                      sketches=[[(5, 5), (30, 5), (30, 20), (5, 20)]],
                                      relief_direction=direction)
            info = generate(image, os.path.join(tmp, name + ".step"), params)
            d = describe_model(load_heightmap(image, 40), params)
            assert abs(d["volume_cm3"] - info["volume_cm3"]) < 1e-6      # Vorabwerte exakt
            results[name] = info
        assert abs(results["away"]["volume_cm3"] - results["toward"]["volume_cm3"]) < 0.05
        assert abs(results["away"]["width_mm"] - results["toward"]["width_mm"]) < 1e-6


if __name__ == "__main__":
    test_rotation_mapping_matches_image()
    test_rotated_heightmap_and_export()
    test_relief_direction()
    test_describe_model_matches_real_export()
    test_formatting()
    test_merged_disjoint_sketches()
    test_sketch_limits_in_image_pixels()
    test_separate_files_per_sketch()
    test_points_in_polygon()
    test_mask_without_sketches()
    test_sketch_limits_model()
