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
    describe_model,
    format_aspect_ratio,
    format_bytes,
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


if __name__ == "__main__":
    test_describe_model_matches_real_export()
    test_formatting()
    test_merged_disjoint_sketches()
    test_sketch_limits_in_image_pixels()
    test_separate_files_per_sketch()
    test_points_in_polygon()
    test_mask_without_sketches()
    test_sketch_limits_model()
