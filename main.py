"""Einstiegspunkt: GUI starten oder headless konvertieren.

Beispiele:
    python -m lithophane.gui                  (GUI)
    python main.py foto.png lithophan.step --width 120 --resolution 200
"""

from __future__ import annotations

import multiprocessing
import sys

from lithophane.core import (
    RELIEF_AWAY,
    RELIEF_TOWARD,
    LithophaneParams,
    format_aspect_ratio,
    format_bytes,
    generate,
)


def run_cli(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Bild in ein Lithophan im STEP-Format umwandeln."
    )
    parser.add_argument("image", help="Eingabebild (PNG, JPG, ...)")
    parser.add_argument("output", help="Ausgabedatei (.step/.stp oder .stl)")
    parser.add_argument("--width", type=float, default=100.0, help="Breite in mm")
    parser.add_argument("--base", type=float, default=0.8, help="Grundplattendicke in mm")
    parser.add_argument("--depth", type=float, default=2.2, help="Relief-Tiefe in mm")
    parser.add_argument("--resolution", type=int, default=150, help="Pixel entlang der Breite")
    parser.add_argument("--gamma", type=float, default=1.0)
    parser.add_argument("--blur", type=float, default=0.0, help="Weichzeichnen in px")
    parser.add_argument("--invert", action="store_true", help="Hell = dick")
    parser.add_argument("--rotate", type=float, default=0.0,
                        help="Bild drehen in Grad (positiv = gegen den Uhrzeigersinn)")
    parser.add_argument("--relief", choices=("weg", "hin"), default="weg",
                        help="Reliefrichtung: weg = vom Betrachter weg (ebene Seite "
                             "vorn), hin = zum Betrachter hin (Relief vorn)")
    args = parser.parse_args(argv)

    params = LithophaneParams(
        width_mm=args.width,
        base_thickness_mm=args.base,
        relief_depth_mm=args.depth,
        resolution_px=args.resolution,
        gamma=args.gamma,
        blur_px=args.blur,
        invert=args.invert,
        rotation_deg=args.rotate,
        relief_direction=RELIEF_TOWARD if args.relief == "hin" else RELIEF_AWAY,
    )

    def progress(fraction: float, message: str) -> None:
        sys.stdout.write(f"\r{int(fraction * 100):3d}%  {message}    ")
        sys.stdout.flush()

    info = generate(args.image, args.output, params, progress=progress)
    print(
        f"\nFertig: {info['output']}\n"
        f"  Maße B x H x D: {info['width_mm']:.1f} x {info['height_mm']:.1f} x "
        f"{info['thickness_mm']:.2f} mm\n"
        f"  Seitenverhältnis H:B = {format_aspect_ratio(info['height_mm'], info['width_mm'])}\n"
        f"  Volumen {info['volume_cm3']:.1f} cm³ | Dateigröße {format_bytes(info['size_bytes'])}"
    )
    return 0


def main() -> int:
    if len(sys.argv) > 2:
        return run_cli(sys.argv[1:])
    from lithophane.gui import run_gui

    run_gui()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
