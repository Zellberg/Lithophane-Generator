"""Tkinter-Bedienoberfläche des Lithophan-Generators.

Links: Bildvorschau mit Zeichenfläche für 2D-Skizzen (geschlossene Polygone),
die das Lithophan begrenzen, dazu Werkzeugleiste, Raster und Hilfslinien.
Rechts: Parameter und Export-Steuerung (mit „Abbrechen“).
"""

from __future__ import annotations

import dataclasses
import math
import multiprocessing
import os
import queue
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image, ImageTk

from .core import (
    KEEP_INSIDE,
    KEEP_OUTSIDE,
    RELIEF_AWAY,
    RELIEF_TOWARD,
    LithophaneParams,
    Point,
    describe_model,
    format_aspect_ratio,
    format_bytes,
    generate,
    generate_separate,
    load_heightmap,
    numbered_output_paths,
    rotate_image,
    rotate_point,
    rotate_vector,
    sketch_mask,
    sketches_to_cells,
    temp_output_path,
)
from .sketch import (
    EPS,
    Guide,
    Shape,
    arc_through_three_points,
    catmull_rom,
    circle_points,
    circle_snap_points,
    clip_guide_to_rect,
    dist,
    hit_test,
    mirror_point,
    nearest_guide,
    rectangle_from_size,
    rectangle_points,
    rectangle_snap_points,
    snap_point,
    translate_point,
)

CANVAS_INIT = 500      # Startgröße der Zeichenfläche; passt sich der Fenstergröße an
SNAP_PX = 9            # Fangradius in Bildschirmpixeln
MIN_GRID_PX = 6        # engere Rasterlinien werden zusammengefasst

COLOR_SHAPE = "#ff5555"
COLOR_SELECTED = "#35d0ff"
COLOR_PATH = "#ffdd55"
COLOR_GUIDE = "#2ee6a6"
COLOR_GRID = "#4aa3ff"
COLOR_SNAP = {"point": "#ffffff", "intersection": "#ff66ff",
              "guide": COLOR_GUIDE, "grid": COLOR_GRID}

TOOLS = [
    ("select", "Auswahl"),
    ("path", "Pfad"),
    ("spline", "Spline-Fläche"),
    ("circle", "Kreis"),
    ("rect", "Rechteck"),
    ("guide", "Hilfslinie"),
    ("mirror", "Spiegeln"),
    ("copy", "Kopieren"),
]

TOOL_HINTS = {
    "select": "Auswahl: Skizze anklicken und mit gedrückter Maustaste ziehen = verschieben "
              "(Esc bricht ab). Pfeiltasten verschieben um 1 mm (Umschalt: 10 mm), "
              "Entf löscht.",
    "path": "Pfad: Klick setzt den Startpunkt, weitere Klicks je nach Segmentart "
            "(Linie: Endpunkt; Rundung: Zwischenpunkt, dann Endpunkt; Spline: beliebig "
            "viele Punkte, Enter/Doppelklick beendet das Segment). Doppelklick oder "
            "„Schließen“ schließt das Polygon.",
    "spline": "Spline-Fläche: Klicks setzen Stützpunkte, Doppelklick/Enter schließt "
              "die glatte Kurve.",
    "circle": "Kreis: Klick auf den Mittelpunkt, zweiter Klick legt den Radius fest.",
    "rect": "Rechteck: zwei gegenüberliegende Ecken anklicken.",
    "guide": "Hilfslinie: Frei = zwei Punkte, Horizontal/Vertikal = ein Klick. "
             "Hilfslinien werden nicht exportiert.",
    "mirror": "Spiegeln: Skizze wählen (anderes Objekt anklicken wechselt die Auswahl), "
              "dann eine Hilfslinie anklicken – oder zwei Punkte als Spiegelachse setzen.",
    "copy": "Kopieren: Skizze wählen, Basispunkt klicken, dann beliebig oft die "
            "Zielpunkte klicken. Esc beendet.",
}

RELIEF_LABELS = {
    RELIEF_AWAY: "Vom Betrachter weg (ebene Seite vorn)",
    RELIEF_TOWARD: "Zum Betrachter hin (Relief vorn)",
}
RELIEF_HELP = {
    RELIEF_AWAY: "Betrachter sieht die ebene Seite, das Relief liegt dahinter.",
    RELIEF_TOWARD: "Betrachter sieht die Reliefseite; Modell wird gespiegelt, "
                   "damit das Bild von dort seitenrichtig ist.",
}

SNAP_NAMES = {"point": "Objektpunkt", "intersection": "Schnittpunkt",
              "guide": "Hilfslinie", "grid": "Raster"}


# ---------------------------------------------------- Export im Hintergrund


def _generate_in_process(image_path, output_path, params, separate, out_queue) -> None:
    """Läuft in einem eigenen Prozess, damit „Abbrechen“ sofort wirken kann."""
    try:
        def progress(fraction: float, message: str) -> None:
            out_queue.put(("progress", fraction * 100, message))

        def describe(f: dict) -> str:
            return (
                f"{os.path.basename(f['output'])}\n"
                f"   {f['width_mm']:.1f} x {f['height_mm']:.1f} x {f['thickness_mm']:.2f} mm "
                f"(B x H x D) | Seitenverhältnis H:B = "
                f"{format_aspect_ratio(f['height_mm'], f['width_mm'])}\n"
                f"   Volumen {f['volume_cm3']:.2f} cm³ | Dateigröße "
                f"{format_bytes(f['size_bytes'])}"
            )

        if separate:
            def file_done(info: dict) -> None:
                out_queue.put(("file", 0, info["output"]))

            result = generate_separate(image_path, output_path, params,
                                       progress=progress, on_file_done=file_done)
            files = result["files"]
            text = (f"{len(files)} Datei(en) gespeichert in "
                    f"{os.path.dirname(files[0]['output'])}:\n\n")
            text += "\n".join(describe(f) for f in files)
            if result["skipped"]:
                text += ("\n\nÜbersprungen (keine Überdeckung mit dem Motiv): Skizze "
                         + ", ".join(str(i) for i in result["skipped"]))
            out_queue.put(("done", 100, text))
        else:
            info = generate(image_path, output_path, params, progress=progress)
            out_queue.put(("done", 100, "Gespeichert: " + describe(info)))
    except Exception as exc:  # noqa: BLE001 - Meldung an die Oberfläche weiterreichen
        out_queue.put(("error", 0, str(exc)))


class LithophaneApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Lithophan-Generator (STEP)")
        self.minsize(1000, 640)
        width = min(1240, self.winfo_screenwidth() - 40)
        height = min(940, self.winfo_screenheight() - 90)
        self.geometry(f"{width}x{height}+10+10")

        self.image: Optional[Image.Image] = None          # angezeigtes (gedrehtes) Bild
        self.image_orig: Optional[Image.Image] = None     # Original ohne Drehung
        self.rotation_applied = 0.0
        self.drag: Optional[dict] = None
        self.image_path: Optional[str] = None
        self.display_scale = 1.0
        self.heightmap: Optional[np.ndarray] = None
        self.preview_pil: Optional[Image.Image] = None   # Stärkenvorschau (Zellauflösung)
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._photo_key = None
        self._hm_cache: Optional[Tuple[tuple, np.ndarray]] = None
        self._info_job = None
        self._resize_job = None

        # Skizzenzustand
        self.shapes: List[Shape] = []
        self.guides: List[Guide] = []
        self.selected: Optional[int] = None
        self.path_pts: List[Point] = []
        self.path_keys: List[Point] = []
        self.path_segments: List[Tuple[int, int]] = []
        self.pending: List[Point] = []
        self.anchor: Optional[Point] = None
        self.copy_src: Optional[int] = None
        self.cursor: Optional[Point] = None
        self.cursor_kind: Optional[str] = None

        # Export im Hintergrundprozess
        self.mp_ctx = multiprocessing.get_context("spawn")
        self.mp_queue = None
        self.proc = None
        self.export_target: Optional[str] = None
        self.export_finished = False
        self.export_total = 0
        self.export_done_count = 0
        self.export_paths: List[str] = []

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._on_tool_change()
        self.after(100, self._poll_progress)

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        self.tool = tk.StringVar(value="path")
        self.seg_mode = tk.StringVar(value="line")
        self.guide_mode = tk.StringVar(value="free")
        self.grid_show = tk.BooleanVar(value=True)
        self.grid_snap = tk.BooleanVar(value=False)
        self.obj_snap = tk.BooleanVar(value=True)
        self.grid_mm = tk.DoubleVar(value=10.0)
        self.mirror_keep = tk.BooleanVar(value=True)
        self.keep_mode = tk.StringVar(value=KEEP_INSIDE)
        self.export_mode = tk.StringVar(value="separate")
        self.coord_text = tk.StringVar(value="")
        self.hint_text = tk.StringVar(value="")
        # Maßeingaben (Texte, damit auch "12,5" funktioniert)
        self.construction = tk.BooleanVar(value=False)
        self.rect_fixed = tk.BooleanVar(value=False)
        self.rect_w = tk.StringVar(value="30")
        self.rect_h = tk.StringVar(value="20")
        self.rect_ref = tk.StringVar(value="Mitte")
        self.circle_fixed = tk.BooleanVar(value=False)
        self.circle_d = tk.StringVar(value="20")
        self.circle_r = tk.StringVar(value="10")
        self.guide_value = tk.StringVar(value="50")
        self.guide_value_label = tk.StringVar(value="")
        self.sel_text = tk.StringVar(value="")
        self.sel_construction = tk.BooleanVar(value=False)
        self._sync_lock = False
        self.rotation = tk.StringVar(value="0")
        self.rotate_sketches = tk.BooleanVar(value=True)
        self.relief_label = tk.StringVar(value=RELIEF_LABELS[RELIEF_AWAY])
        self.relief_help = tk.StringVar(value=RELIEF_HELP[RELIEF_AWAY])
        self.move_dx = tk.StringVar(value="0")
        self.move_dy = tk.StringVar(value="0")

        main = ttk.Frame(self, padding=8)
        main.pack(fill=tk.BOTH, expand=True)

        # ---- linke Spalte: Werkzeuge + Zeichenfläche
        left = ttk.LabelFrame(main, text="Motiv und 2D-Skizzen", padding=4)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        tools = ttk.Frame(left)
        tools.pack(fill=tk.X)
        for value, label in TOOLS:
            ttk.Radiobutton(
                tools, text=label, value=value, variable=self.tool,
                style="Toolbutton", command=self._on_tool_change,
            ).pack(side=tk.LEFT, padx=1, ipadx=2)

        actions = ttk.Frame(left)
        actions.pack(fill=tk.X, pady=(4, 0))
        for text, command in (
            ("Schließen", self.close_polygon),
            ("Schritt zurück", self.undo_point),
            ("Auswahl löschen", self.delete_selected),
            ("Hilfslinien löschen", self.clear_guides),
            ("Alle Skizzen löschen", self.clear_sketches),
        ):
            ttk.Button(actions, text=text, command=command).pack(
                side=tk.LEFT, padx=1, fill=tk.X, expand=True
            )

        options = ttk.Frame(left)
        options.pack(fill=tk.X, pady=(4, 0))

        seg_frame = ttk.LabelFrame(options, text="Pfad-Segment", padding=3)
        seg_frame.pack(side=tk.LEFT, fill=tk.Y)
        for value, label in (("line", "Linie"), ("arc", "3-Punkt-Rundung"),
                             ("spline", "Spline")):
            ttk.Radiobutton(seg_frame, text=label, value=value,
                            variable=self.seg_mode,
                            command=self._on_segment_change).pack(anchor=tk.W)

        guide_frame = ttk.LabelFrame(options, text="Hilfslinie / Spiegeln", padding=3)
        guide_frame.pack(side=tk.LEFT, fill=tk.Y, padx=(4, 0))
        combo = ttk.Combobox(
            guide_frame, state="readonly", width=16,
            values=("Frei (2 Punkte)", "Horizontal", "Vertikal", "Winkel"),
        )
        combo.current(0)
        combo.pack(anchor=tk.W)
        combo.bind("<<ComboboxSelected>>", lambda e: self._set_guide_mode(combo.current()))
        ttk.Checkbutton(guide_frame, text="Original beim Spiegeln behalten",
                        variable=self.mirror_keep).pack(anchor=tk.W, pady=(2, 0))

        grid_frame = ttk.LabelFrame(options, text="Raster und Fang", padding=3)
        grid_frame.pack(side=tk.LEFT, fill=tk.Y, padx=(4, 0))
        row = ttk.Frame(grid_frame)
        row.pack(fill=tk.X)
        ttk.Checkbutton(row, text="Raster", variable=self.grid_show,
                        command=self.redraw).pack(side=tk.LEFT)
        ttk.Label(row, text="  Abstand (mm)").pack(side=tk.LEFT)
        spin = ttk.Spinbox(row, from_=0.5, to=100.0, increment=0.5,
                           textvariable=self.grid_mm, width=6,
                           command=self.redraw)
        spin.pack(side=tk.LEFT, padx=(2, 0))
        spin.bind("<Return>", lambda e: self.redraw())
        spin.bind("<FocusOut>", lambda e: self.redraw())
        ttk.Checkbutton(grid_frame, text="Am Raster fangen",
                        variable=self.grid_snap).pack(anchor=tk.W)
        ttk.Checkbutton(grid_frame, text="Objektfang (Punkte, Hilfslinien)",
                        variable=self.obj_snap).pack(anchor=tk.W)

        self._build_dims(left)

        ttk.Label(left, textvariable=self.hint_text, wraplength=700).pack(
            side=tk.BOTTOM, fill=tk.X, pady=(2, 0))
        ttk.Label(left, textvariable=self.coord_text, font=("TkFixedFont", 9)).pack(
            side=tk.BOTTOM, fill=tk.X, pady=(4, 0))

        info_frame = ttk.LabelFrame(left, text="Informationen zu den zu erzeugenden Dateien",
                                    padding=3)
        info_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        self.info_box = tk.Text(info_frame, height=6, wrap=tk.WORD, relief=tk.FLAT,
                                font=("TkFixedFont", 9), state=tk.DISABLED)
        info_scroll = ttk.Scrollbar(info_frame, command=self.info_box.yview)
        self.info_box.config(yscrollcommand=info_scroll.set)
        info_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.info_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(
            left, width=CANVAS_INIT, height=CANVAS_INIT, bg="#202020",
            highlightthickness=0, cursor="crosshair",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<Button-3>", self._on_right_click)
        if sys.platform == "darwin":
            self.canvas.bind("<Button-2>", self._on_right_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<B1-Motion>", self._on_b1_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.canvas.bind(f"<{key}>", lambda e, a=dx, b=dy: self._nudge(a, b, 1.0))
            self.canvas.bind(f"<Shift-{key}>", lambda e, a=dx, b=dy: self._nudge(a, b, 10.0))
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Enter>", lambda e: self.canvas.focus_set())
        self.canvas.bind("<Escape>", self._on_escape)
        self.canvas.bind("<Return>", self._on_enter)
        self.canvas.bind("<KP_Enter>", self._on_enter)
        self.canvas.bind("<Delete>", lambda e: self.delete_selected())
        self.canvas.bind("<BackSpace>", lambda e: self.undo_point())

        # ---- rechte Spalte: Parameter, Vorschau, Export
        controls = ttk.Frame(main)
        controls.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))

        file_frame = ttk.LabelFrame(controls, text="Bild", padding=6)
        file_frame.pack(fill=tk.X)
        ttk.Button(file_frame, text="Bild laden ...", command=self.load_image).pack(
            fill=tk.X
        )
        self.file_label = ttk.Label(file_frame, text="Kein Bild geladen", wraplength=240)
        self.file_label.pack(fill=tk.X, pady=(4, 0))

        rot = ttk.Frame(file_frame)
        rot.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(rot, text="Drehen (°)").pack(side=tk.LEFT)
        self.rot_spin = ttk.Spinbox(rot, from_=-360, to=360, increment=1, width=6,
                                    textvariable=self.rotation,
                                    command=self._commit_rotation)
        self.rot_spin.pack(side=tk.LEFT, padx=(4, 4))
        self.rot_spin.bind("<Return>", self._commit_rotation)
        self.rot_spin.bind("<FocusOut>", self._commit_rotation)
        ttk.Button(rot, text="-90°", width=5,
                   command=lambda: self._rotate_by(-90)).pack(side=tk.LEFT)
        ttk.Button(rot, text="+90°", width=5,
                   command=lambda: self._rotate_by(90)).pack(side=tk.LEFT, padx=(2, 0))
        ttk.Checkbutton(file_frame, text="Skizzen mitdrehen",
                        variable=self.rotate_sketches).pack(anchor=tk.W)

        param_frame = ttk.LabelFrame(controls, text="Lithophan-Parameter", padding=6)
        param_frame.pack(fill=tk.X, pady=(8, 0))

        self.vars = {
            "width_mm": tk.DoubleVar(value=100.0),
            "base_thickness_mm": tk.DoubleVar(value=0.8),
            "relief_depth_mm": tk.DoubleVar(value=2.2),
            "resolution_px": tk.IntVar(value=150),
            "gamma": tk.DoubleVar(value=1.0),
            "blur_px": tk.DoubleVar(value=0.0),
            "invert": tk.BooleanVar(value=False),
        }
        rows = [
            ("Breite (mm)", "width_mm", (10.0, 400.0, 0.5)),
            ("Grundplatte (mm)", "base_thickness_mm", (0.2, 10.0, 0.05)),
            ("Relief-Tiefe (mm)", "relief_depth_mm", (0.2, 10.0, 0.05)),
            ("Auflösung (Pixel)", "resolution_px", (40, 400, 10)),
            ("Gamma", "gamma", (0.2, 4.0, 0.05)),
            ("Weichzeichnen (px)", "blur_px", (0.0, 10.0, 0.5)),
        ]
        for label, key, rng in rows:
            row = ttk.Frame(param_frame)
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=label, width=18).pack(side=tk.LEFT)
            ttk.Spinbox(
                row, from_=rng[0], to=rng[1], increment=rng[2],
                textvariable=self.vars[key], width=8,
            ).pack(side=tk.RIGHT)
        # Breite bestimmt den mm-Maßstab des Rasters
        self.vars["width_mm"].trace_add("write", lambda *a: self._schedule_redraw())
        for var in self.vars.values():
            var.trace_add("write", lambda *a: self._schedule_info())
        self.keep_mode.trace_add("write", lambda *a: self._schedule_info())
        self.export_mode.trace_add("write", lambda *a: self._schedule_info())
        self.relief_label.trace_add("write", lambda *a: self._schedule_info())

        ttk.Checkbutton(
            param_frame, text="Bild invertieren (dunkel = dünn)",
            variable=self.vars["invert"],
        ).pack(anchor=tk.W, pady=(6, 0))

        ttk.Label(param_frame, text="Reliefrichtung").pack(anchor=tk.W, pady=(6, 0))
        relief_combo = ttk.Combobox(
            param_frame, state="readonly", textvariable=self.relief_label,
            values=list(RELIEF_LABELS.values()))
        relief_combo.pack(fill=tk.X)
        relief_combo.bind("<<ComboboxSelected>>", lambda e: self._on_relief_change())
        ttk.Label(param_frame, textvariable=self.relief_help, wraplength=240,
                  foreground="#555555").pack(fill=tk.X)

        sketch_frame = ttk.LabelFrame(controls, text="Begrenzung durch Skizzen", padding=6)
        sketch_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Radiobutton(
            sketch_frame, text="Innerhalb der Skizze behalten",
            value=KEEP_INSIDE, variable=self.keep_mode,
        ).pack(anchor=tk.W)
        ttk.Radiobutton(
            sketch_frame, text="Außerhalb der Skizze behalten",
            value=KEEP_OUTSIDE, variable=self.keep_mode,
        ).pack(anchor=tk.W)
        ttk.Separator(sketch_frame).pack(fill=tk.X, pady=4)
        ttk.Radiobutton(
            sketch_frame, text="Jede Skizze = eigene Datei",
            value="separate", variable=self.export_mode,
            command=self._update_sketch_info,
        ).pack(anchor=tk.W)
        ttk.Radiobutton(
            sketch_frame, text="Alle Skizzen vereinigt = eine Datei",
            value="merged", variable=self.export_mode,
            command=self._update_sketch_info,
        ).pack(anchor=tk.W)
        self.sketch_info = ttk.Label(sketch_frame, text="", wraplength=240)
        self.sketch_info.pack(fill=tk.X, pady=(4, 0))

        export_frame = ttk.LabelFrame(controls, text="Vorschau und Export", padding=6)
        export_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(export_frame, text="Vorschau aktualisieren",
                   command=self.update_preview).pack(fill=tk.X, pady=(0, 4))
        self.step_button = ttk.Button(export_frame, text="STEP exportieren ...",
                                      command=lambda: self.export(".step"))
        self.step_button.pack(fill=tk.X, pady=1)
        self.stl_button = ttk.Button(export_frame, text="STL exportieren ...",
                                     command=lambda: self.export(".stl"))
        self.stl_button.pack(fill=tk.X, pady=1)
        self.cancel_button = ttk.Button(export_frame, text="Abbrechen",
                                        command=self.cancel_export, state=tk.DISABLED)
        self.cancel_button.pack(fill=tk.X, pady=(6, 1))

        self.progress = ttk.Progressbar(controls, maximum=100)
        self.progress.pack(fill=tk.X, pady=(12, 2))
        self.status = ttk.Label(controls, text="Bereit.", wraplength=240)
        self.status.pack(fill=tk.X)

    # ------------------------------------------------------ Maße (numerisch)

    def _build_dims(self, parent) -> None:
        frame = ttk.LabelFrame(parent, text="Maße (mm)", padding=3)
        frame.pack(fill=tk.X, pady=(4, 0))
        self.dims_frame = frame
        self.dim_panels = {}

        def entry(master, var, width=7):
            e = ttk.Entry(master, textvariable=var, width=width)
            e.bind("<Return>", lambda ev: self.redraw_overlay())
            return e

        # Rechteck
        p = ttk.Frame(frame)
        ttk.Checkbutton(p, text="Feste Größe", variable=self.rect_fixed,
                        command=self._on_fixed_toggle).grid(row=0, column=0, sticky=tk.W)
        ttk.Label(p, text="  Breite").grid(row=0, column=1)
        entry(p, self.rect_w).grid(row=0, column=2)
        ttk.Label(p, text="  Höhe").grid(row=0, column=3)
        entry(p, self.rect_h).grid(row=0, column=4)
        ttk.Label(p, text="  Klick =").grid(row=0, column=5)
        ref = ttk.Combobox(p, state="readonly", width=15, textvariable=self.rect_ref,
                           values=("Mitte", "Ecke oben links"))
        ref.grid(row=0, column=6)
        ttk.Checkbutton(p, text="Als Hilfsgeometrie (nicht exportieren)",
                        variable=self.construction).grid(
            row=1, column=0, columnspan=4, sticky=tk.W, pady=(2, 0))
        ttk.Button(p, text="In Bildmitte einfügen", command=self._insert_rect_center).grid(
            row=1, column=4, columnspan=3, sticky=tk.E, pady=(2, 0))
        self.dim_panels["rect"] = p

        # Kreis
        p = ttk.Frame(frame)
        ttk.Checkbutton(p, text="Feste Größe", variable=self.circle_fixed,
                        command=self._on_fixed_toggle).grid(row=0, column=0, sticky=tk.W)
        ttk.Label(p, text="  Durchmesser").grid(row=0, column=1)
        entry(p, self.circle_d).grid(row=0, column=2)
        ttk.Label(p, text="  Radius").grid(row=0, column=3)
        entry(p, self.circle_r).grid(row=0, column=4)
        ttk.Checkbutton(p, text="Als Hilfsgeometrie (nicht exportieren)",
                        variable=self.construction).grid(
            row=1, column=0, columnspan=4, sticky=tk.W, pady=(2, 0))
        ttk.Button(p, text="In Bildmitte einfügen", command=self._insert_circle_center).grid(
            row=1, column=4, columnspan=3, sticky=tk.E, pady=(2, 0))
        self.dim_panels["circle"] = p
        self.circle_d.trace_add("write", lambda *a: self._sync_circle("d"))
        self.circle_r.trace_add("write", lambda *a: self._sync_circle("r"))

        # Hilfslinie
        p = ttk.Frame(frame)
        ttk.Label(p, textvariable=self.guide_value_label).grid(row=0, column=0, sticky=tk.W)
        self.guide_entry = entry(p, self.guide_value)
        self.guide_entry.grid(row=0, column=1, padx=4)
        ttk.Button(p, text="Ohne Klick setzen", command=self._set_guide_numeric).grid(
            row=0, column=2)
        ttk.Label(p, text="Maße von der oberen linken Bildecke aus. Winkel: 0° = waagerecht, "
                          "90° = senkrecht, gegen den Uhrzeigersinn.",
                  wraplength=520, foreground="#555555").grid(
            row=1, column=0, columnspan=3, sticky=tk.W, pady=(2, 0))
        self.dim_panels["guide"] = p

        # Auswahl: Skizze verschieben
        p = ttk.Frame(frame)
        ttk.Label(p, text="Auswahl verschieben um  dx").grid(row=0, column=0)
        entry(p, self.move_dx, 6).grid(row=0, column=1, padx=(2, 6))
        ttk.Label(p, text="dy").grid(row=0, column=2)
        entry(p, self.move_dy, 6).grid(row=0, column=3, padx=(2, 6))
        ttk.Label(p, text="mm").grid(row=0, column=4)
        ttk.Button(p, text="Verschieben", command=self._move_numeric).grid(
            row=0, column=5, padx=(8, 0))
        ttk.Label(p, text="dx nach rechts +, dy nach unten +. Mit der Maus ziehen oder "
                          "Pfeiltasten: 1 mm (Umschalt: 10 mm).",
                  foreground="#555555").grid(row=1, column=0, columnspan=6, sticky=tk.W,
                                             pady=(2, 0))
        self.dim_panels["select"] = p

        # Werkzeuge ohne feste Maße
        p = ttk.Frame(frame)
        ttk.Label(p, text="Keine festen Maße bei diesem Werkzeug – Längen und Winkel "
                          "erscheinen live in der Statuszeile.",
                  foreground="#555555").pack(anchor=tk.W)
        self.dim_panels["none"] = p

        # Immer sichtbar: Maße der Auswahl
        sel = ttk.Frame(frame)
        sel.pack(side=tk.BOTTOM, fill=tk.X, pady=(3, 0))
        ttk.Label(sel, textvariable=self.sel_text, font=("TkFixedFont", 9)).pack(
            side=tk.LEFT)
        self.sel_check = ttk.Checkbutton(
            sel, text="Auswahl ist Hilfsgeometrie", variable=self.sel_construction,
            command=self._toggle_selected_construction)
        self.sel_check.pack(side=tk.RIGHT)

    def _show_dim_panel(self) -> None:
        tool = self.tool.get()
        key = tool if tool in ("rect", "circle", "guide", "select") else "none"
        for name, panel in self.dim_panels.items():
            panel.pack_forget()
        self.dim_panels[key].pack(fill=tk.X, side=tk.TOP)
        self._update_guide_value_label()

    def _num(self, var: tk.StringVar, minimum: float = 0.0) -> Optional[float]:
        """Zahl aus einem Eingabefeld lesen (Komma oder Punkt); None bei ungültiger Eingabe."""
        try:
            value = float(var.get().strip().replace(",", "."))
        except ValueError:
            return None
        return value if value > minimum else None

    def _num_any(self, var: tk.StringVar) -> Optional[float]:
        try:
            return float(var.get().strip().replace(",", "."))
        except ValueError:
            return None

    def _sync_circle(self, source: str) -> None:
        """Durchmesser und Radius gegenseitig nachführen."""
        if self._sync_lock:
            return
        value = self._num(self.circle_d if source == "d" else self.circle_r)
        if value is not None:
            self._sync_lock = True
            try:
                if source == "d":
                    self.circle_r.set(f"{value / 2:g}")
                else:
                    self.circle_d.set(f"{value * 2:g}")
            finally:
                self._sync_lock = False
        self.redraw_overlay()

    def _on_fixed_toggle(self) -> None:
        self.anchor = None
        self.redraw()

    def _to_px(self, mm: float) -> float:
        return mm / self._mm_per_px()

    def _fixed_rect_corners(self, pt: Point, center: Optional[bool] = None):
        width, height = self._num(self.rect_w), self._num(self.rect_h)
        if width is None or height is None:
            return None
        if center is None:
            center = self.rect_ref.get() == "Mitte"
        return rectangle_from_size(pt, self._to_px(width), self._to_px(height), center)

    def _fixed_circle_radius(self) -> Optional[float]:
        radius = self._num(self.circle_r)
        return None if radius is None else self._to_px(radius)

    def _need_image(self) -> bool:
        if self.image is None:
            messagebox.showinfo("Hinweis", "Bitte zuerst ein Bild laden.")
            return False
        return True

    def _insert_rect_center(self) -> None:
        if not self._need_image():
            return
        corners = self._fixed_rect_corners(
            (self.image.width / 2, self.image.height / 2), center=True)
        if corners is None:
            messagebox.showwarning("Eingabe", "Bitte Breite und Höhe als Zahl > 0 eingeben.")
            return
        self._finish_rect(*corners)
        self.redraw()

    def _insert_circle_center(self) -> None:
        if not self._need_image():
            return
        radius = self._fixed_circle_radius()
        if radius is None:
            messagebox.showwarning("Eingabe", "Bitte Durchmesser/Radius als Zahl > 0 eingeben.")
            return
        center = (self.image.width / 2, self.image.height / 2)
        self._finish_circle(center, (center[0] + radius, center[1]))
        self.redraw()

    def _update_guide_value_label(self) -> None:
        mode = self.guide_mode.get()
        text, state = {
            "free": ("Frei: zwei Punkte klicken", tk.DISABLED),
            "horizontal": ("y-Position (mm)", tk.NORMAL),
            "vertical": ("x-Position (mm)", tk.NORMAL),
            "angle": ("Winkel (°) – Klick setzt den Punkt", tk.NORMAL),
        }[mode]
        self.guide_value_label.set(text)
        self.guide_entry.config(state=state)

    def _set_guide_numeric(self) -> None:
        """Hilfslinie aus dem Zahlenwert setzen (ohne Mausklick)."""
        if not self._need_image():
            return
        mode = self.guide_mode.get()
        if mode == "free":
            messagebox.showinfo("Hinweis", "Frei: bitte zwei Punkte im Bild anklicken. "
                                           "Für Zahlenwerte Horizontal, Vertikal oder Winkel wählen.")
            return
        value = self._num_any(self.guide_value)
        if value is None:
            messagebox.showwarning("Eingabe", "Bitte eine Zahl eingeben.")
            return
        if mode == "horizontal":
            self.guides.append(Guide((0.0, self._to_px(value)), (1.0, 0.0)))
        elif mode == "vertical":
            self.guides.append(Guide((self._to_px(value), 0.0), (0.0, 1.0)))
        else:
            center = (self.image.width / 2, self.image.height / 2)
            self.guides.append(Guide.from_angle(center, value))
        self.redraw()

    def _live_info(self, cur: Point) -> str:
        """Maße der gerade gezeichneten Geometrie in mm."""
        k = self._mm_per_px()
        tool = self.tool.get()
        a = self.anchor

        def angle(p: Point, q: Point) -> float:
            return math.degrees(math.atan2(-(q[1] - p[1]), q[0] - p[0]))

        if tool == "rect" and a is not None:
            return (f"B = {abs(cur[0] - a[0]) * k:.2f} mm   "
                    f"H = {abs(cur[1] - a[1]) * k:.2f} mm")
        if tool == "circle" and a is not None:
            r = dist(a, cur) * k
            return f"Ø = {2 * r:.2f} mm   r = {r:.2f} mm"
        if tool == "path" and self.path_pts and not self.pending:
            last = self.path_pts[-1]
            return (f"Länge = {dist(last, cur) * k:.2f} mm   "
                    f"Winkel = {angle(last, cur):.1f}°")
        if tool == "guide" and self.guide_mode.get() == "free" and a is not None:
            return f"Winkel = {angle(a, cur):.1f}°"
        if tool == "copy" and a is not None:
            return (f"Versatz dx = {(cur[0] - a[0]) * k:.2f} mm   "
                    f"dy = {(cur[1] - a[1]) * k:.2f} mm")
        return ""

    def _sync_selection_widgets(self) -> None:
        if self.selected is None or not (0 <= self.selected < len(self.shapes)):
            self.sel_text.set("Keine Auswahl")
            self.sel_construction.set(False)
            self.sel_check.state(["disabled"])
            return
        shape = self.shapes[self.selected]
        width, height = shape.extent()
        k = self._mm_per_px()
        names = {"rect": "Rechteck", "circle": "Kreis", "path": "Pfad",
                 "spline": "Spline-Fläche"}
        self.sel_text.set(
            f"Auswahl: {names.get(shape.kind, 'Skizze')}  "
            f"B = {width * k:.2f} mm  H = {height * k:.2f} mm  "
            f"Mitte = ({self._shape_center(shape)[0] * k:.2f} | "
            f"{self._shape_center(shape)[1] * k:.2f}) mm")
        self.sel_construction.set(shape.construction)
        self.sel_check.state(["!disabled"])

    @staticmethod
    def _shape_center(shape: Shape) -> Point:
        xs = [p[0] for p in shape.points]
        ys = [p[1] for p in shape.points]
        return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)

    def _toggle_selected_construction(self) -> None:
        if self.selected is not None and 0 <= self.selected < len(self.shapes):
            self.shapes[self.selected].construction = bool(self.sel_construction.get())
        self.redraw()

    # ------------------------------------------- Dateiinformationen (vorab)

    def _get_heightmap(self, params: LithophaneParams) -> np.ndarray:
        key = (self.image_path, params.resolution_px, params.invert,
               params.gamma, params.blur_px, params.rotation_deg)
        if self._hm_cache is not None and self._hm_cache[0] == key:
            return self._hm_cache[1]
        heightmap = load_heightmap(
            self.image_path,
            resolution_px=params.resolution_px,
            invert=params.invert,
            gamma=params.gamma,
            blur_px=params.blur_px,
            rotation_deg=params.rotation_deg,
        )
        self._hm_cache = (key, heightmap)
        return heightmap

    def _schedule_info(self) -> None:
        if self._info_job is not None:
            self.after_cancel(self._info_job)
        self._info_job = self.after(250, self._refresh_info)

    def _set_info(self, text: str) -> None:
        self.info_box.config(state=tk.NORMAL)
        self.info_box.delete("1.0", tk.END)
        self.info_box.insert("1.0", text)
        self.info_box.config(state=tk.DISABLED)

    def _refresh_info(self) -> None:
        """Maße, Seitenverhältnis (Höhe : Breite) und Dateigröße jeder Ausgabedatei."""
        self._info_job = None
        if self.image is None:
            self._set_info("Kein Bild geladen.")
            return
        try:
            params = self._collect_params()
            heightmap = self._get_heightmap(params)
        except (tk.TclError, ValueError, OSError):
            self._set_info("Bitte die Parameter prüfen (ungültige Eingabe).")
            return

        polygons = [p for p in params.sketches if len(p) >= 3]
        if not polygons:
            groups = [(None, [])]
        elif self.export_mode.get() == "separate":
            groups = [(i + 1, [poly]) for i, poly in enumerate(polygons)]
        else:
            groups = [(None, polygons)]

        lines: List[str] = []
        files = 0
        for number, sketches in groups:
            sub = dataclasses.replace(params, sketches=sketches)
            try:
                d = describe_model(heightmap, sub)
            except ValueError:
                lines.append(f"Skizze {number}: überdeckt das Motiv nicht, wird übersprungen.")
                continue
            files += 1
            if number is not None:
                title = f"Datei {number}" if len(groups) > 1 else "Datei"
            else:
                title = "Datei (gesamtes Bild)" if not polygons else "Datei (alle Skizzen)"
            lines.append(
                f"{title}: {d['width_mm']:.1f} x {d['height_mm']:.1f} x "
                f"{d['thickness_mm']:.2f} mm (B x H x D)")
            lines.append(
                f"   Seitenverhältnis H:B = {format_aspect_ratio(d['height_mm'], d['width_mm'])}")
            lines.append(
                f"   Volumen {d['volume_cm3']:.2f} cm³ | {d['cells']} Zellen | "
                f"{d['faces']} Flächen")
            lines.append(
                f"   Dateigröße: STEP ca. {format_bytes(d['step_bytes_est'])} | "
                f"STL {format_bytes(d['stl_bytes_est'])}")
        if files > 1:
            lines.insert(0, f"{files} Dateien werden erzeugt (Basisname_01, _02, ...).")
        cell = params.width_mm / heightmap.shape[1]
        if abs(params.rotation_deg) > 1e-9:
            lines.append(f"Bild gedreht um {params.rotation_deg:g}° "
                         "(Breite bezieht sich auf das gedrehte Bild).")
        lines.append(f"Reliefrichtung: {RELIEF_LABELS[params.relief_direction]}.")
        lines.append(f"Hinweis: Maße sind auf ganze Zellen von {cell:.2f} mm gerundet "
                     "(höhere Auflösung = genauer, aber größere Dateien).")
        self._set_info("\n".join(lines))

    # ------------------------------------------------- Zeichenfläche/Größe

    def _on_canvas_configure(self, event) -> None:
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(80, self._apply_canvas_size)

    def _apply_canvas_size(self) -> None:
        self._resize_job = None
        if self.image is None:
            return
        old = self.display_scale
        self._fit_canvas_to_image()
        if abs(self.display_scale - old) > 1e-4:
            self.redraw()

    def _background_photo(self) -> Optional[ImageTk.PhotoImage]:
        """Hintergrund (Stärkenvorschau oder Bild) in der aktuellen Anzeigegröße."""
        source = self.preview_pil if self.preview_pil is not None else self.image
        if source is None:
            return None
        key = (id(source), round(self.display_scale, 5))
        if key != self._photo_key:
            size = (max(1, int(self.image.width * self.display_scale)),
                    max(1, int(self.image.height * self.display_scale)))
            resample = Image.NEAREST if source is self.preview_pil else Image.BILINEAR
            self._photo = ImageTk.PhotoImage(source.resize(size, resample))
            self._photo_key = key
        return self._photo

    # --------------------------------------------------------- Hilfsfunktionen

    def _c(self, p: Point) -> Tuple[float, float]:
        return (p[0] * self.display_scale, p[1] * self.display_scale)

    def _flat(self, pts) -> List[float]:
        return [c for p in pts for c in self._c(p)]

    def _width_mm(self) -> float:
        try:
            value = float(self.vars["width_mm"].get())
            return value if value > 0 else 100.0
        except (tk.TclError, ValueError):
            return 100.0

    def _mm_per_px(self) -> float:
        if self.image is None:
            return 1.0
        return self._width_mm() / self.image.width

    def _grid_step_px(self) -> Optional[float]:
        """Wirksamer Rasterabstand in Bildpixeln (bei zu dichtem Raster vergröbert)."""
        if self.image is None:
            return None
        try:
            spacing_mm = float(self.grid_mm.get())
        except (tk.TclError, ValueError):
            return None
        if spacing_mm <= 0:
            return None
        step = spacing_mm / self._mm_per_px()
        screen = step * self.display_scale
        if screen <= 0:
            return None
        factors = (1, 2, 5)
        k, mult = 0, 1
        while screen * mult < MIN_GRID_PX and k < 60:
            k += 1
            mult = factors[k % 3] * 10 ** (k // 3)
        return step * mult

    def _key_points(self, exclude: Optional[int] = None) -> List[Point]:
        pts: List[Point] = []
        for idx, shape in enumerate(self.shapes):
            if idx != exclude:
                pts.extend(shape.snap_points)
        pts.extend(self.path_keys)
        pts.extend(self.pending)
        return pts

    def _snap(self, event, exclude: Optional[int] = None) -> Tuple[Point, Optional[str]]:
        raw = (event.x / self.display_scale, event.y / self.display_scale)
        tol = SNAP_PX / self.display_scale
        grid = self._grid_step_px() if self.grid_snap.get() else None
        if self.obj_snap.get():
            return snap_point(raw, tol, self._key_points(exclude), self.guides, grid)
        return snap_point(raw, tol, (), (), grid)

    def _raw(self, event) -> Point:
        return (event.x / self.display_scale, event.y / self.display_scale)

    def _pick_shape(self, raw: Point) -> Optional[int]:
        tol = SNAP_PX / self.display_scale
        for idx in range(len(self.shapes) - 1, -1, -1):
            if hit_test(self.shapes[idx].points, raw, tol):
                return idx
        return None

    def _schedule_redraw(self) -> None:
        if getattr(self, "_redraw_job", None):
            self.after_cancel(self._redraw_job)
        self._redraw_job = self.after(150, self.redraw)

    # ------------------------------------------------------------- Bild/Laden

    def load_image(self) -> None:
        path = filedialog.askopenfilename(
            title="Bild auswählen",
            filetypes=[
                ("Bilddateien", "*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp"),
                ("Alle Dateien", "*.*"),
            ],
        )
        if not path:
            return
        try:
            loaded = Image.open(path).convert("RGB")
        except Exception as exc:
            messagebox.showerror("Fehler", f"Bild konnte nicht geladen werden:\n{exc}")
            return
        self.image_orig = loaded
        self.image = loaded
        self.rotation_applied = 0.0
        self.rotation.set("0")
        self.image_path = path
        self.file_label.config(text=os.path.basename(path))
        self.preview_pil = None
        self._hm_cache = None
        self._photo_key = None
        self._fit_canvas_to_image()
        self.update_preview()

    def _relief_direction(self) -> str:
        for key, label in RELIEF_LABELS.items():
            if label == self.relief_label.get():
                return key
        return RELIEF_AWAY

    def _on_relief_change(self) -> None:
        self.relief_help.set(RELIEF_HELP[self._relief_direction()])
        self._schedule_info()

    def _rotate_by(self, delta: float) -> None:
        current = self._num_any(self.rotation)
        value = (self.rotation_applied if current is None else current) + delta
        value = ((value + 180.0) % 360.0) - 180.0
        self.rotation.set(f"{value:g}")
        self._commit_rotation()

    def _commit_rotation(self, event=None) -> None:
        """Eingegebenen Drehwinkel (Grad, gegen den Uhrzeigersinn) auf das Bild anwenden."""
        if self.image_orig is None:
            return
        angle = self._num_any(self.rotation)
        if angle is None:
            self.rotation.set(f"{self.rotation_applied:g}")
            return
        if abs(angle - self.rotation_applied) < 1e-9:
            return
        self._apply_rotation(angle)

    def _apply_rotation(self, angle: float) -> None:
        old_angle = self.rotation_applied
        old_size = self.image.size
        orig_size = self.image_orig.size
        new_image = rotate_image(self.image_orig, angle)
        new_size = new_image.size
        if self.rotate_sketches.get() and (self.shapes or self.guides):
            # Skizzen und Hilfslinien wandern mit dem Motiv: erst zurück auf das
            # Originalbild abbilden, dann mit dem neuen Winkel vorwärts.
            def follow(p: Point) -> Point:
                original = rotate_point(p, old_size, orig_size, -old_angle)
                return rotate_point(original, orig_size, new_size, angle)

            delta = angle - old_angle
            self.shapes = [sh.transformed(follow) for sh in self.shapes]
            self.guides = [Guide(follow(g.point), rotate_vector(g.direction, delta))
                           for g in self.guides]
        self._reset_transient()
        self.drag = None
        self.image = new_image
        self.rotation_applied = angle
        self.preview_pil = None
        self._photo_key = None
        self._hm_cache = None
        self._fit_canvas_to_image()
        self.update_preview()

    def _fit_canvas_to_image(self) -> None:
        """Anzeigemaßstab so wählen, dass das Bild in die Zeichenfläche passt."""
        if self.image is None:
            return
        self.update_idletasks()
        width, height = self.image.size
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 50 or ch < 50:
            cw = ch = CANVAS_INIT
        self.display_scale = min(cw / width, ch / height)

    # ---------------------------------------------------------- Werkzeugwechsel

    def _on_tool_change(self) -> None:
        self._reset_transient()
        self._show_dim_panel()
        self._update_hint()
        self.redraw()

    def _on_segment_change(self) -> None:
        if self.pending:
            self.pending = []
        self._update_hint()
        self.redraw()

    def _set_guide_mode(self, index: int) -> None:
        self.guide_mode.set(("free", "horizontal", "vertical", "angle")[index])
        self.anchor = None
        self._update_guide_value_label()
        self.redraw()

    def _reset_transient(self) -> None:
        self.path_pts, self.path_keys, self.path_segments = [], [], []
        self.pending = []
        self.anchor = None
        self.copy_src = None

    def _update_hint(self) -> None:
        self.hint_text.set(TOOL_HINTS[self.tool.get()])

    # ------------------------------------------------------------ Mausereignisse

    def _on_motion(self, event) -> None:
        if self.image is None:
            return
        self.cursor, self.cursor_kind = self._snap(event)
        x_mm = self.cursor[0] * self._mm_per_px()
        y_mm = self.cursor[1] * self._mm_per_px()
        text = f"x = {x_mm:8.2f} mm    y = {y_mm:8.2f} mm"
        if self.cursor_kind:
            text += f"    Fang: {SNAP_NAMES[self.cursor_kind]}"
        live = self._live_info(self.cursor)
        if live:
            text += f"    |  {live}"
        self.coord_text.set(text)
        self.redraw_overlay()

    def _on_leave(self, event) -> None:
        self.cursor = None
        self.cursor_kind = None
        self.coord_text.set("")
        self.redraw_overlay()

    def _on_click(self, event) -> None:
        if self.image is None:
            return
        self.canvas.focus_set()
        tool = self.tool.get()
        pt, kind = self._snap(event)
        self.cursor, self.cursor_kind = pt, kind

        if tool == "select":
            self.selected = self._pick_shape(self._raw(event))
            if self.selected is not None:
                self.drag = {"idx": self.selected, "ref": pt,
                             "orig": self.shapes[self.selected], "moved": False}
        elif tool == "path":
            self._path_click(pt)
        elif tool == "spline":
            if not self.pending or dist(self.pending[-1], pt) > EPS:
                self.pending.append(pt)
        elif tool == "circle":
            if self.circle_fixed.get():
                self._place_fixed_circle(pt)
            else:
                self._two_click(pt, self._finish_circle)
        elif tool == "rect":
            if self.rect_fixed.get():
                self._place_fixed_rect(pt)
            else:
                self._two_click(pt, self._finish_rect)
        elif tool == "guide":
            self._guide_click(pt)
        elif tool == "mirror":
            self._mirror_click(event, pt)
        elif tool == "copy":
            self._copy_click(event, pt)
        self.redraw()

    def _on_double_click(self, event) -> None:
        tool = self.tool.get()
        if tool == "path":
            if self.seg_mode.get() == "spline" and self.pending:
                self._commit_spline()
            else:
                self.close_polygon()
            self.redraw()
        elif tool == "spline":
            self._finish_spline_shape()
            self.redraw()
        else:
            self._on_click(event)

    def _on_right_click(self, event) -> None:
        self.undo_point()

    def _on_b1_motion(self, event) -> None:
        """Maus bewegt mit gedrückter Taste: Skizze ziehen, sonst normale Mausbewegung."""
        if self.drag is None or self.tool.get() != "select" or self.image is None:
            self._on_motion(event)
            return
        drag = self.drag
        pt, kind = self._snap(event, exclude=drag["idx"])
        self.cursor, self.cursor_kind = pt, kind
        dx, dy = pt[0] - drag["ref"][0], pt[1] - drag["ref"][1]
        if not drag["moved"] and math.hypot(dx, dy) * self.display_scale < 3:
            return                                   # kleine Zitterbewegung beim Klicken
        drag["moved"] = True
        self.shapes[drag["idx"]] = drag["orig"].transformed(
            lambda p: translate_point(p, dx, dy))
        k = self._mm_per_px()
        self.coord_text.set(f"Verschieben: dx = {dx * k:.2f} mm   dy = {dy * k:.2f} mm")
        self.redraw()

    def _on_release(self, event) -> None:
        if self.drag is not None:
            self.drag = None
            self.redraw()

    def _move_selected(self, dx_px: float, dy_px: float) -> None:
        if self.selected is None or not (0 <= self.selected < len(self.shapes)):
            return
        self.shapes[self.selected] = self.shapes[self.selected].transformed(
            lambda p: translate_point(p, dx_px, dy_px))
        self.redraw()

    def _nudge(self, sx: int, sy: int, step_mm: float) -> None:
        if self.tool.get() == "select" and self.image is not None:
            self._move_selected(sx * self._to_px(step_mm), sy * self._to_px(step_mm))

    def _move_numeric(self) -> None:
        if self.selected is None:
            messagebox.showinfo("Hinweis", "Bitte zuerst eine Skizze auswählen.")
            return
        dx, dy = self._num_any(self.move_dx), self._num_any(self.move_dy)
        if dx is None or dy is None:
            messagebox.showwarning("Eingabe", "Bitte dx und dy als Zahl eingeben.")
            return
        self._move_selected(self._to_px(dx), self._to_px(dy))

    def _on_escape(self, event) -> None:
        if self.drag is not None:
            # Ziehen abbrechen: ursprüngliche Lage wiederherstellen
            if 0 <= self.drag["idx"] < len(self.shapes):
                self.shapes[self.drag["idx"]] = self.drag["orig"]
            self.drag = None
            self.redraw()
            return
        if self.pending or self.anchor is not None or self.path_pts:
            self._reset_transient()
        else:
            self.selected = None
        self.redraw()

    def _on_enter(self, event) -> None:
        tool = self.tool.get()
        if tool == "path":
            if self.seg_mode.get() == "spline" and self.pending:
                self._commit_spline()
            else:
                self.close_polygon()
        elif tool == "spline":
            self._finish_spline_shape()
        self.redraw()

    # ----------------------------------------------------------------- Pfad

    def _add_segment(self, points: List[Point], keys: List[Point]) -> None:
        self.path_pts.extend(points)
        self.path_keys.extend(keys)
        self.path_segments.append((len(points), len(keys)))

    def _path_click(self, pt: Point) -> None:
        if not self.path_pts:
            self.path_pts, self.path_keys, self.path_segments = [pt], [pt], [(1, 1)]
            return
        last = self.path_pts[-1]
        mode = self.seg_mode.get()
        if mode == "line":
            if dist(pt, last) < EPS:
                return
            if len(self.path_pts) >= 3 and dist(pt, self.path_pts[0]) < EPS:
                self.close_polygon()
                return
            self._add_segment([pt], [pt])
        elif mode == "arc":
            if not self.pending:
                self.pending = [pt]
                return
            mid = self.pending[0]
            self.pending = []
            if dist(pt, last) < EPS:
                return
            arc = arc_through_three_points(last, mid, pt)
            self._add_segment(arc[1:], [mid, pt])
            self._autoclose_if_at_start(pt)
        elif mode == "spline":
            if not self.pending or dist(self.pending[-1], pt) > EPS:
                self.pending.append(pt)

    def _commit_spline(self) -> None:
        """Offenes Spline-Segment ab dem letzten Pfadpunkt abschließen."""
        if not self.pending or not self.path_pts:
            self.pending = []
            return
        control = [self.path_pts[-1]] + self.pending
        curve = catmull_rom(control, closed=False)
        end = self.pending[-1]
        keys = list(self.pending)
        self.pending = []
        if len(curve) >= 2:
            self._add_segment(curve[1:], keys)
            self._autoclose_if_at_start(end)

    def _autoclose_if_at_start(self, end: Point) -> None:
        if len(self.path_pts) >= 4 and dist(end, self.path_pts[0]) < EPS:
            self.close_polygon()

    def close_polygon(self) -> None:
        if self.tool.get() == "path" and self.seg_mode.get() == "spline":
            self._commit_spline()
        elif self.tool.get() == "spline":
            self._finish_spline_shape()
            self.redraw()
            return
        self.pending = []
        if len(self.path_pts) >= 2 and dist(self.path_pts[-1], self.path_pts[0]) < EPS:
            self.path_pts.pop()
        if len(self.path_pts) >= 3:
            self.shapes.append(
                Shape(list(self.path_pts), list(self.path_keys), "path")
            )
            self.selected = len(self.shapes) - 1
        self.path_pts, self.path_keys, self.path_segments = [], [], []
        self.redraw()

    def _finish_spline_shape(self) -> None:
        if len(self.pending) >= 3:
            curve = catmull_rom(self.pending, closed=True)
            self.shapes.append(Shape(curve, list(self.pending), "spline"))
            self.selected = len(self.shapes) - 1
        self.pending = []

    # ------------------------------------------------- Kreis, Rechteck, Hilfslinie

    def _two_click(self, pt: Point, finish) -> None:
        if self.anchor is None:
            self.anchor = pt
            return
        first, self.anchor = self.anchor, None
        finish(first, pt)

    def _finish_circle(self, center: Point, edge: Point) -> None:
        radius = dist(center, edge)
        if radius <= EPS:
            return
        self.shapes.append(Shape(
            circle_points(center, radius), circle_snap_points(center, radius), "circle",
            self.construction.get()))
        self.selected = len(self.shapes) - 1

    def _place_fixed_circle(self, center: Point) -> None:
        radius = self._fixed_circle_radius()
        if radius is None:
            messagebox.showwarning("Eingabe", "Bitte Durchmesser/Radius als Zahl > 0 eingeben.")
            return
        self._finish_circle(center, (center[0] + radius, center[1]))

    def _place_fixed_rect(self, pt: Point) -> None:
        corners = self._fixed_rect_corners(pt)
        if corners is None:
            messagebox.showwarning("Eingabe", "Bitte Breite und Höhe als Zahl > 0 eingeben.")
            return
        self._finish_rect(*corners)

    def _finish_rect(self, p1: Point, p2: Point) -> None:
        if abs(p1[0] - p2[0]) <= EPS or abs(p1[1] - p2[1]) <= EPS:
            return
        self.shapes.append(Shape(
            rectangle_points(p1, p2), rectangle_snap_points(p1, p2), "rect",
            self.construction.get()))
        self.selected = len(self.shapes) - 1

    def _guide_click(self, pt: Point) -> None:
        mode = self.guide_mode.get()
        if mode == "horizontal":
            self.guides.append(Guide(pt, (1.0, 0.0)))
        elif mode == "vertical":
            self.guides.append(Guide(pt, (0.0, 1.0)))
        elif mode == "angle":
            angle = self._num_any(self.guide_value)
            if angle is None:
                messagebox.showwarning("Eingabe", "Bitte den Winkel als Zahl eingeben.")
                return
            self.guides.append(Guide.from_angle(pt, angle))
        elif self.anchor is None:
            self.anchor = pt
        else:
            guide = Guide.through(self.anchor, pt)
            self.anchor = None
            if guide is not None:
                self.guides.append(guide)

    # ------------------------------------------------------- Spiegeln, Kopieren

    def _reselect(self, event, pt: Point) -> bool:
        """Anderes Objekt anklicken wählt es aus.

        Ausnahme: Der Klick fängt einen Punkt der aktuell gewählten Skizze
        (Basispunkt beim Kopieren, Achsenpunkt beim Spiegeln).
        """
        idx = self._pick_shape(self._raw(event))
        if idx is None or idx == self.selected:
            return False
        if self.selected is not None and any(
                dist(pt, k) < EPS for k in self.shapes[self.selected].snap_points):
            return False
        self.selected = idx
        return True

    def _mirror_click(self, event, pt: Point) -> None:
        if self.selected is None:
            self.selected = self._pick_shape(self._raw(event))
            return
        if self.anchor is None:
            tol = SNAP_PX / self.display_scale
            guide = nearest_guide(self._raw(event), self.guides, tol)
            if guide is not None:
                a = guide.point
                b = (a[0] + guide.direction[0], a[1] + guide.direction[1])
                self._do_mirror(a, b)
                return
            if self._reselect(event, pt):
                return
            self.anchor = pt
        else:
            a, self.anchor = self.anchor, None
            if dist(a, pt) > EPS:
                self._do_mirror(a, pt)

    def _do_mirror(self, a: Point, b: Point) -> None:
        if self.selected is None:
            return
        mirrored = self.shapes[self.selected].transformed(
            lambda p: mirror_point(p, a, b))
        if self.mirror_keep.get():
            self.shapes.append(mirrored)
            self.selected = len(self.shapes) - 1
        else:
            self.shapes[self.selected] = mirrored

    def _copy_click(self, event, pt: Point) -> None:
        if self.selected is None:
            self.selected = self._pick_shape(self._raw(event))
            return
        if self.anchor is None:
            if self._reselect(event, pt):
                return
            self.anchor = pt
            self.copy_src = self.selected
            return
        dx, dy = pt[0] - self.anchor[0], pt[1] - self.anchor[1]
        if math.hypot(dx, dy) <= EPS or self.copy_src is None:
            return
        source = self.shapes[self.copy_src]
        self.shapes.append(source.transformed(lambda p: translate_point(p, dx, dy)))

    # --------------------------------------------------- Rückgängig / Löschen

    def undo_point(self) -> None:
        if self.pending:
            self.pending.pop()
        elif self.anchor is not None:
            self.anchor = None
        elif self.path_segments:
            n_pts, n_keys = self.path_segments.pop()
            del self.path_pts[len(self.path_pts) - n_pts:]
            del self.path_keys[len(self.path_keys) - n_keys:]
        elif self.shapes:
            self.shapes.pop()
            self.selected = None
        self.redraw()

    def delete_selected(self) -> None:
        if self.selected is not None and 0 <= self.selected < len(self.shapes):
            del self.shapes[self.selected]
            self.selected = None
            self.copy_src = None
            self.anchor = None
        self.redraw()

    def clear_guides(self) -> None:
        self.guides = []
        self.redraw()

    def clear_sketches(self) -> None:
        self.shapes = []
        self.selected = None
        self._reset_transient()
        self.redraw()

    # ------------------------------------------------------------ Vorschau

    def _collect_params(self) -> LithophaneParams:
        params = LithophaneParams()
        params.width_mm = float(self.vars["width_mm"].get())
        params.base_thickness_mm = float(self.vars["base_thickness_mm"].get())
        params.relief_depth_mm = float(self.vars["relief_depth_mm"].get())
        params.resolution_px = int(self.vars["resolution_px"].get())
        params.gamma = float(self.vars["gamma"].get())
        params.blur_px = float(self.vars["blur_px"].get())
        params.invert = bool(self.vars["invert"].get())
        params.keep_mode = self.keep_mode.get()
        params.rotation_deg = self.rotation_applied
        params.relief_direction = self._relief_direction()
        if self.image is not None:
            params.sketches = sketches_to_cells(
                [s.points for s in self.shapes if not s.construction],
                self.image.size, params.resolution_px)
        return params

    def _update_sketch_info(self) -> None:
        count = sum(1 for sh in self.shapes if not sh.construction)
        helpers = len(self.shapes) - count
        if count == 0:
            text = "Keine Skizze: das ganze Bild wird exportiert."
        elif self.export_mode.get() == "separate" and count > 1:
            text = f"{count} Skizzen -> {count} Dateien (name_01, name_02, ...)."
        else:
            text = f"{count} Skizze(n) -> 1 Datei."
        if helpers:
            text += f" ({helpers} Hilfsgeometrie(n) werden nicht exportiert.)"
        self.sketch_info.config(text=text)
        self._schedule_info()

    def update_preview(self) -> None:
        if self.image is None:
            messagebox.showinfo("Hinweis", "Bitte zuerst ein Bild laden.")
            return
        try:
            params = self._collect_params()
            heightmap = self._get_heightmap(params)
        except Exception as exc:
            messagebox.showerror("Fehler", f"Vorschau fehlgeschlagen:\n{exc}")
            return
        self.heightmap = heightmap
        thickness = params.base_thickness_mm + (1.0 - heightmap) * params.relief_depth_mm
        keep = sketch_mask(heightmap, params.sketches, params.keep_mode)
        if params.sketches:
            thickness = np.where(keep, thickness, 0.0)

        max_t = thickness.max()
        if max_t > 0:
            gray = (thickness / max_t * 255).astype(np.uint8)
        else:
            gray = np.zeros_like(thickness, dtype=np.uint8)
        self.preview_pil = Image.fromarray(gray, mode="L").convert("RGB")
        self._photo_key = None
        self.redraw()
        self._refresh_info()

    # ------------------------------------------------------------- Zeichnen

    def redraw(self) -> None:
        self._update_sketch_info()
        self._sync_selection_widgets()
        canvas = self.canvas
        canvas.delete("all")
        if self.image is None:
            return
        photo = self._background_photo()
        if photo is not None:
            canvas.create_image(0, 0, anchor=tk.NW, image=photo)

        self._draw_grid()
        self._draw_guides()
        for idx, shape in enumerate(self.shapes):
            self._draw_shape(shape, idx == self.selected)
        self._draw_path()
        self.redraw_overlay()

    def _draw_grid(self) -> None:
        if not self.grid_show.get():
            return
        step = self._grid_step_px()
        if not step:
            return
        w, h = self.image.size
        s = self.display_scale
        mm_per_px = self._mm_per_px()
        i = 0
        while i * step <= w + 1e-6:
            x = i * step * s
            major = i % 5 == 0
            self.canvas.create_line(x, 0, x, h * s, fill=COLOR_GRID,
                                    dash=None if major else (1, 4), tags="grid")
            if major:
                self.canvas.create_text(
                    x + 2, 2, anchor=tk.NW, fill="#bfe0ff", font=("TkDefaultFont", 7),
                    text=f"{round(i * step * mm_per_px, 2):g}", tags="grid")
            i += 1
        j = 0
        while j * step <= h + 1e-6:
            y = j * step * s
            major = j % 5 == 0
            self.canvas.create_line(0, y, w * s, y, fill=COLOR_GRID,
                                    dash=None if major else (1, 4), tags="grid")
            if major and j > 0:
                self.canvas.create_text(
                    2, y + 2, anchor=tk.NW, fill="#bfe0ff", font=("TkDefaultFont", 7),
                    text=f"{round(j * step * mm_per_px, 2):g}", tags="grid")
            j += 1

    def _draw_guides(self) -> None:
        w, h = self.image.size
        for guide in self.guides:
            clipped = clip_guide_to_rect(guide, w, h)
            if clipped is None:
                continue
            a, b = clipped
            self.canvas.create_line(*self._c(a), *self._c(b), fill=COLOR_GUIDE,
                                    dash=(8, 4), width=1, tags="guide")

    def _draw_shape(self, shape: Shape, selected: bool) -> None:
        color = COLOR_SELECTED if selected else (
            COLOR_GUIDE if shape.construction else COLOR_SHAPE)
        if len(shape.points) >= 3:
            self.canvas.create_polygon(
                self._flat(shape.points), outline=color, fill="",
                width=3 if selected else 2,
                dash=(6, 4) if shape.construction else None, tags="shape")
        r = 4 if selected else 2.5
        for p in shape.snap_points:
            x, y = self._c(p)
            self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=color,
                                    outline="", tags="shape")

    def _draw_path(self) -> None:
        if len(self.path_pts) >= 2:
            self.canvas.create_line(*self._flat(self.path_pts), fill=COLOR_PATH,
                                    width=2, tags="path")
        for p in self.path_keys:
            x, y = self._c(p)
            self.canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=COLOR_PATH,
                                    outline="", tags="path")
        for p in self.pending:
            x, y = self._c(p)
            self.canvas.create_rectangle(x - 3, y - 3, x + 3, y + 3,
                                         outline=COLOR_PATH, tags="path")
        if self.tool.get() == "spline" and len(self.pending) >= 2:
            self.canvas.create_line(*self._flat(self.pending), fill=COLOR_PATH,
                                    dash=(3, 3), tags="path")
        if self.anchor is not None:
            x, y = self._c(self.anchor)
            self.canvas.create_oval(x - 4, y - 4, x + 4, y + 4, outline=COLOR_PATH,
                                    width=2, tags="path")

    def redraw_overlay(self) -> None:
        """Gummiband-Vorschau und Fangmarke; wird bei jeder Mausbewegung neu gezeichnet."""
        self.canvas.delete("overlay")
        if self.image is None or self.cursor is None:
            return
        cur = self.cursor
        tool = self.tool.get()
        line = dict(fill=COLOR_PATH, dash=(4, 3), width=2, tags="overlay")

        def poly(points, closed=False, **kw):
            opts = dict(line, **kw)
            pts = list(points) + ([points[0]] if closed and points else [])
            if len(pts) >= 2:
                self.canvas.create_line(*self._flat(pts), **opts)

        if tool == "path" and self.path_pts:
            last = self.path_pts[-1]
            mode = self.seg_mode.get()
            if mode == "line":
                poly([last, cur])
            elif mode == "arc":
                if self.pending:
                    poly(arc_through_three_points(last, self.pending[0], cur))
                else:
                    poly([last, cur])
            else:
                poly(catmull_rom([last] + self.pending + [cur]))
            if len(self.path_pts) >= 3:
                poly([cur, self.path_pts[0]], fill="#887733", dash=(2, 4), width=1)
        elif tool == "spline" and self.pending:
            poly(catmull_rom(self.pending + [cur], closed=len(self.pending) >= 2))
        elif tool == "circle" and self.circle_fixed.get():
            radius = self._fixed_circle_radius()
            if radius:
                poly(circle_points(cur, radius), closed=True)
        elif tool == "rect" and self.rect_fixed.get():
            corners = self._fixed_rect_corners(cur)
            if corners:
                poly(rectangle_points(*corners), closed=True)
        elif tool == "circle" and self.anchor is not None:
            radius = dist(self.anchor, cur)
            if radius > EPS:
                poly(circle_points(self.anchor, radius), closed=True)
        elif tool == "rect" and self.anchor is not None:
            poly(rectangle_points(self.anchor, cur), closed=True)
        elif tool == "guide":
            mode = self.guide_mode.get()
            w, h = self.image.size
            if mode == "free" and self.anchor is not None:
                g = Guide.through(self.anchor, cur)
            elif mode == "horizontal":
                g = Guide(cur, (1.0, 0.0))
            elif mode == "vertical":
                g = Guide(cur, (0.0, 1.0))
            elif mode == "angle":
                angle = self._num_any(self.guide_value)
                g = Guide.from_angle(cur, angle) if angle is not None else None
            else:
                g = None
            clipped = clip_guide_to_rect(g, w, h) if g else None
            if clipped:
                poly(list(clipped), fill=COLOR_GUIDE, dash=(8, 4), width=1)
        elif tool == "mirror" and self.selected is not None:
            if self.anchor is not None and dist(self.anchor, cur) > EPS:
                a, b = self.anchor, cur
                w, h = self.image.size
                g = Guide.through(a, b)
                clipped = clip_guide_to_rect(g, w, h) if g else None
                if clipped:
                    poly(list(clipped), fill=COLOR_GUIDE, dash=(8, 4), width=1)
                ghost = self.shapes[self.selected].transformed(
                    lambda p: mirror_point(p, a, b))
                poly(ghost.points, closed=True)
        elif tool == "copy" and self.anchor is not None and self.copy_src is not None:
            dx, dy = cur[0] - self.anchor[0], cur[1] - self.anchor[1]
            ghost = self.shapes[self.copy_src].transformed(
                lambda p: translate_point(p, dx, dy))
            poly(ghost.points, closed=True)
            poly([self.anchor, cur], fill="#887733", dash=(2, 4), width=1)

        if self.cursor_kind:
            x, y = self._c(cur)
            color = COLOR_SNAP[self.cursor_kind]
            r = 5
            if self.cursor_kind == "grid":
                self.canvas.create_line(x - r, y, x + r, y, fill=color, tags="overlay")
                self.canvas.create_line(x, y - r, x, y + r, fill=color, tags="overlay")
            elif self.cursor_kind == "guide":
                self.canvas.create_polygon(x, y - r, x + r, y, x, y + r, x - r, y,
                                           outline=color, fill="", width=2,
                                           tags="overlay")
            else:
                self.canvas.create_rectangle(x - r, y - r, x + r, y + r, outline=color,
                                             width=2, tags="overlay")

    # -------------------------------------------------------------- Export

    def _is_exporting(self) -> bool:
        return (self.proc is not None and not self.export_finished
                and self.proc.is_alive())

    def _reap_process(self) -> None:
        """Beendeten Hintergrundprozess einsammeln (er räumt nach der Meldung noch kurz auf)."""
        proc = self.proc
        if proc is not None:
            proc.join(3)
            if proc.is_alive():
                proc.terminate()
                proc.join(2)
        self.proc = None

    def _set_busy(self, busy: bool) -> None:
        self.step_button.config(state=tk.DISABLED if busy else tk.NORMAL)
        self.stl_button.config(state=tk.DISABLED if busy else tk.NORMAL)
        self.cancel_button.config(state=tk.NORMAL if busy else tk.DISABLED)

    def export(self, extension: str) -> None:
        if self.image is None:
            messagebox.showinfo("Hinweis", "Bitte zuerst ein Bild laden.")
            return
        if self._is_exporting():
            messagebox.showwarning("Beschäftigt", "Es läuft bereits eine Berechnung.")
            return
        count = sum(1 for sh in self.shapes if len(sh.points) >= 3 and not sh.construction)
        separate = self.export_mode.get() == "separate" and count >= 1
        multi = separate and count > 1
        path = filedialog.asksaveasfilename(
            title=("Basisname wählen – es wird _01, _02 ... angehängt" if multi
                   else "Ausgabedatei wählen"),
            defaultextension=extension,
            filetypes=[("STEP", "*.step *.stp")] if extension == ".step"
            else [("STL", "*.stl")],
        )
        if not path:
            return
        targets = numbered_output_paths(path, count) if separate else [path]
        existing = [t for t in targets if os.path.exists(t)]
        if multi and existing:
            names = "\n".join(os.path.basename(t) for t in existing[:8])
            if not messagebox.askyesno(
                    "Dateien überschreiben?",
                    f"Diese Dateien existieren bereits:\n{names}\n\nÜberschreiben?"):
                return
        params = self._collect_params()
        self.progress["value"] = 0
        self.status.config(text="Berechnung läuft ...")
        self.export_target = path
        self.export_paths = targets
        self.export_total = len(targets)
        self.export_done_count = 0
        self.export_finished = False
        self.mp_queue = self.mp_ctx.Queue()
        self.proc = self.mp_ctx.Process(
            target=_generate_in_process,
            args=(self.image_path, path, params, separate, self.mp_queue),
            daemon=True,
        )
        self.proc.start()
        self._set_busy(True)

    def cancel_export(self) -> None:
        """Laufende Berechnung/Export sofort beenden und Zwischendateien entfernen."""
        if not self._is_exporting():
            return
        self._stop_process()
        self.export_finished = True
        self.progress["value"] = 0
        text = "Export abgebrochen."
        if self.export_total > 1 and self.export_done_count:
            text += (f" {self.export_done_count} von {self.export_total} Dateien "
                     "waren bereits fertig und bleiben erhalten.")
        self.status.config(text=text)
        self._set_busy(False)

    def _stop_process(self) -> None:
        proc = self.proc
        if proc is not None and proc.is_alive():
            proc.terminate()
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join(2)
        for target in set(self.export_paths + ([self.export_target] if self.export_target else [])):
            partial = temp_output_path(target)
            if os.path.exists(partial):
                try:
                    os.remove(partial)
                except OSError:
                    pass
        self.proc = None

    def _handle_message(self, kind: str, value: float, message: str) -> None:
        if kind == "progress":
            self.progress["value"] = value
            self.status.config(text=message)
        elif kind == "file":
            self.export_done_count += 1
        elif kind == "done":
            self.export_finished = True
            self.progress["value"] = 100
            self.status.config(text=message.splitlines()[0])
            self._set_busy(False)
            self._reap_process()
            messagebox.showinfo("Fertig", message)
        elif kind == "error":
            self.export_finished = True
            self.progress["value"] = 0
            self.status.config(text="Fehler.")
            self._set_busy(False)
            self._reap_process()
            messagebox.showerror("Fehler", message)

    def _poll_progress(self) -> None:
        if self.mp_queue is not None and not self.export_finished:
            try:
                while True:
                    kind, value, message = self.mp_queue.get_nowait()
                    self._handle_message(kind, value, message)
                    if self.export_finished:
                        break
            except queue.Empty:
                pass
            if (not self.export_finished and self.proc is not None
                    and not self.proc.is_alive()):
                # Prozess ist beendet: letzte Meldungen abholen, sonst Absturz melden
                try:
                    while not self.export_finished:
                        kind, value, message = self.mp_queue.get(timeout=0.2)
                        self._handle_message(kind, value, message)
                except queue.Empty:
                    pass
                if not self.export_finished:
                    self._handle_message(
                        "error", 0,
                        "Die Berechnung wurde unerwartet beendet "
                        "(möglicherweise zu wenig Arbeitsspeicher).")
        self.after(100, self._poll_progress)

    def _on_close(self) -> None:
        if self._is_exporting():
            if not messagebox.askyesno(
                    "Beenden", "Der Export läuft noch. Abbrechen und Programm beenden?"):
                return
            self._stop_process()
        self.destroy()


def run_gui() -> None:
    app = LithophaneApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    run_gui()
