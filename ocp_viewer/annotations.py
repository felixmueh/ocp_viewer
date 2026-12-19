"""Annotations: dimensions, labels and highlighted edges and faces over a model.

They travel with the model, as `annotations` on the root of the shapes tree,
and three-cad-viewer draws them: dimensions and labels in a 2D overlay with a
constant size on screen, over the model and never clipped; highlights as thick
lines and tinted faces in 3D, clipped like the model, with a faint copy of
the edges where the model hides them or a clip plane cut them away. A
screenshot carries them.

The common case is one call:

    show(part, dims=[((0, 0, 5), (40, 0, 5))],
         labels=[((20, 10, 5), "arm plate")],
         highlight=[edge])

Entries can be plain tuples, as above, or `Dim`, `Label` and `Highlight` for
the less common options: a text of one's own, a colour, an offset dimension
line, a leader line, and `on=`, the part an annotation rides on when the part
moves (a joint, explode): `Label(at, "pitch arm", on="arm")`. Points are
always given where the parts are as built.
"""

#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

from __future__ import annotations

import functools
import inspect
import math
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any

from ocp_viewer_core.comms import is_pytest
from ocp_viewer_core.show import Viewer

from ocp_viewer.drawing import DRAWING_SAMPLES, Drawing, encode_items
from ocp_viewer.mechanism import (
    TABLE_SAMPLES,
    check_mechanism,
    leaves_named,
    resolve_mechanism,
)

__all__ = ["Dim", "Highlight", "Hud", "Label", "encode_annotations"]

# The sides a label's plate may be asked to go to (`Label(side=)`), as the page names them
SIDES = ("auto", "up", "up-right", "right", "down-right", "down", "down-left", "left", "up-left")


@dataclass
class Dim:
    """A linear dimension from `a` to `b`, in model coordinates (mm).

    `text` replaces the measured length (`12.10`); `offset` moves the dimension
    line by a vector, with extension lines from the measured points.

    `on` attaches the ends to parts that move: a part's name or glob for both
    ends, or a pair `(on_a, on_b)` with None for an end that stays put. The
    length is then measured where the ends are drawn, a gap that closes as a
    joint turns (unless `text` is given). The offset turns with the ends when
    both ride on one part.
    """

    a: Any
    b: Any
    text: str | None = None
    color: Any = None
    offset: Any = None
    on: Any = None


@dataclass
class Label:
    """A text on a plate, with a line to the point `at`.

    The viewer places the plate itself, for each frame: beside the model, not
    on it, clear of other plates, leaders and dimensions, and inside the
    picture. `side` says where it should rather go when it fits there: "up",
    "up-right", "right", "down-right", "down", "down-left", "left",
    "up-left" (default "auto": away from the model's centre). `distance` is a
    factor on the leader's length (default 1).

    `leader` places the plate by hand instead: `(dx, dy)` in screen pixels
    (dx right, dy up), or a model point `(x, y, z)` for where the plate goes;
    False puts the plate on `at`, without a line. True is the default.

    `on` is the part the label rides on, by name or glob as a joint's `parts`
    names it: `at` and a model-point leader then move with the part.

    `text` may be a function of joints, which the label then shows live as a
    slider moves: `text=lambda pitch: f"{force(pitch):.0f} N"`. Its parameters
    name the joints; `(("pitch 2",), function)` names them for a joint whose
    name is no Python name. It runs in Python over the joints' limits, as a
    follower's function does, and the page reads the nearest sample.
    """

    at: Any
    text: Any
    color: Any = None
    leader: Any = None
    on: str | None = None
    side: str | None = None
    distance: float | None = None


@dataclass
class Highlight:
    """Edges, faces or whole shapes drawn thick and coloured over the model.

    `obj` is a build123d (or OCP) shape or a list of them: edges and wires
    become thick lines; faces become tinted faces with their edges; solids
    their edges. `width` is the line width in pixels. `on` is the part the
    highlight rides on, as for `Label`.
    """

    obj: Any
    color: Any = None
    width: float | None = None
    opacity: float | None = None
    on: str | None = None


@dataclass
class Hud:
    """A picture or a text pinned to the view, not to the model: a plot, a sketch, a legend, a longer note.

    - `image`: a matplotlib Figure, SVG text or bytes, PNG bytes, or the path
      of an .svg or .png file. Or `text`: lines split at "\n", on a plate.
    - `corner`: "top-left", "top-right" (default), "bottom-left" or
      "bottom-right"; several in one corner stack.
    - `width`: in screen pixels (default: the picture's own, at most 360).
    - `at`: a model point the picture points at with a line; `on` the part
      that point rides on, as for `Label`.
    - `cursor`: on a matplotlib plot over a joint, a line at the joint's value
      that follows its slider: `cursor="pitch"`, or `("pitch", function)` for
      a dot on the curve too, `function(pitch)` its height in the plot's units.
      The plot's first axes, with linear scales, is the one read.
    """

    image: Any = None
    text: str | None = None
    corner: str = "top-right"
    width: float | None = None
    at: Any = None
    on: str | None = None
    cursor: Any = None


CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
HUD_MAX_WIDTH = 360.0  # screen pixels, for a picture whose width is not given


# ---------------------------------------------------------------- conversion


def _point(p) -> list[float]:
    """A point as three floats: a tuple, a build123d Vector or Vertex, or OCP gp_Pnt."""
    if hasattr(p, "X") and not callable(p.X):  # build123d Vector, Vertex
        return [float(p.X), float(p.Y), float(p.Z)]
    if hasattr(p, "X") and callable(p.X):  # gp_Pnt, gp_Vec
        return [float(p.X()), float(p.Y()), float(p.Z())]
    values = [float(v) for v in p]
    if len(values) == 2:
        values.append(0.0)
    if len(values) != 3:
        raise ValueError(f"annotations: a point needs 3 coordinates, got {p!r}")
    return values


def _color(c) -> str | None:
    """A colour three.js reads: CSS names and #hex pass, RGB tuples become hex."""
    if c is None:
        return None
    if isinstance(c, str):
        return c
    values = [float(v) for v in c][:3]
    if all(v <= 1.0 for v in values):
        values = [v * 255 for v in values]
    return "#" + "".join(f"{max(0, min(255, round(v))):02x}" for v in values)


def _number(length: float) -> str:
    return f"{length:.2f}"


# The key an encoded annotation keeps its `on=` glob under until the shapes tree
# exists (`resolve_attachments`): a name of ours, never sent to the page.
ON = "_on"


def _on(value, what) -> str | None:
    """A part's name or glob for `on=`, checked."""
    if value is not None and not (isinstance(value, str) and value):
        raise ValueError(f"{what}: on= names a part by a name or glob, not {value!r}")
    return value


def _dim_on(value) -> list[str | None] | None:
    """The globs of a dimension's two ends, from one for both or a pair; None for none."""
    if value is None or isinstance(value, str):
        on = _on(value, "Dim")
        return None if on is None else [on, on]
    if isinstance(value, (list, tuple)) and len(value) == 2:
        ends = [_on(end, "Dim") for end in value]
        return None if ends == [None, None] else ends
    raise ValueError(f"Dim: on= is a part's name or glob, or a pair of them (None for a fixed end), not {value!r}")


def _dim(d) -> dict:
    if not isinstance(d, Dim):
        if isinstance(d, dict):
            d = Dim(**d)
        else:
            d = Dim(*d)
    a, b = _point(d.a), _point(d.b)
    text = d.text if d.text is not None else _number(math.dist(a, b))
    out: dict[str, Any] = {"a": a, "b": b, "text": str(text)}
    if d.color is not None:
        out["color"] = _color(d.color)
    if d.offset is not None:
        out["offset"] = _point(d.offset)
    on = _dim_on(d.on)
    if on is not None:
        out[ON] = on
        if d.text is None:
            # the page measures the length where the ends are drawn; `text`
            # stays the length as built, for a page that does not
            out["measured"] = True
    return out


def _joints_of(spec, what) -> tuple[list[str], Any]:
    """The joints a live function reads and the function: its parameters' names, or `(names, function)`."""
    if callable(spec):
        names = [
            p.name
            for p in inspect.signature(spec).parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        return names, spec
    names, function = spec
    return ([names] if isinstance(names, str) else list(names)), function


def _is_live(value) -> bool:
    return callable(value) or (
        isinstance(value, tuple) and len(value) == 2 and callable(value[1]) and not isinstance(value[0], (int, float))
    )


def _table(spec, mechanism, what, numbers, convert=None, samples_by_count=TABLE_SAMPLES) -> tuple[dict, Any]:
    """A live function of joints as a table over their limits (as a follower's), and its value as built.

    `numbers`: the values are numbers, read between the samples; else texts,
    read at the nearest one. `convert`: what makes a value of the function's
    result instead (a drawing's items, as the page draws them); its table
    has `frames`, not `values`.
    """
    names, function = _joints_of(spec, what)
    joints = {j["name"]: j for j in (mechanism or {}).get("joints", [])}
    if not names:
        raise ValueError(f"{what}: a live function needs joints as parameters, e.g. lambda pitch: ...")
    if len(names) > max(TABLE_SAMPLES):
        raise ValueError(f"{what}: a live function reads at most {max(TABLE_SAMPLES)} joints, not {len(names)}")
    for name in names:
        if name not in joints:
            known = ", ".join(joints) or "none: show(joints=) is needed"
            raise ValueError(f"{what}: a live function reads the joint {name!r}, which is not one (joints: {known})")
    leaders = [joints[name] for name in names]

    def value_at(*values):
        try:
            value = function(*values)
        except Exception as error:
            given = ", ".join(f"{n}={v:g}" for n, v in zip(names, values))
            raise ValueError(f"{what}: its function failed at {given}: {error!r}") from error
        if convert is not None:
            return convert(value)
        if numbers:
            return round(float(value), 6)
        return str(value)

    samples = samples_by_count[len(names)]
    axes = [[lo, hi, 1 if lo == hi else samples] for lo, hi in (j["limits"] for j in leaders)]
    grids = [[lo + (hi - lo) * i / max(n - 1, 1) for i in range(n)] for lo, hi, n in axes]
    import itertools

    table = {
        "joints": names,
        "axes": axes,
        "frames" if convert is not None else "values": [value_at(*point) for point in itertools.product(*grids)],
    }
    return table, value_at(*(j["at"] for j in leaders))


def _drawing(d, mechanism=None) -> dict:
    """A Drawing as the page draws it: its items in model points, and a table of them when they follow joints."""
    if not isinstance(d, Drawing):
        raise TypeError(f"drawings: each is an ocp_viewer.Drawing(plane, items), not {d!r}")
    default = {"color": _color(d.color), "width": float(d.width)}

    def encode(items):
        return encode_items(items, d.plane, default)

    out: dict[str, Any] = {}
    if _is_live(d.items):
        out["table"], out["items"] = _table(
            d.items, mechanism, "Drawing with live items", numbers=False, convert=encode,
            samples_by_count=DRAWING_SAMPLES,
        )
    else:
        out["items"] = encode(d.items)
    on = _on(d.on, "Drawing")
    if on is not None:
        out[ON] = on
    return out


def _label(lb, mechanism=None) -> dict:
    if not isinstance(lb, Label):
        if isinstance(lb, dict):
            lb = Label(**lb)
        else:
            lb = Label(*lb)
    text_table = None
    if _is_live(lb.text):
        text_table, text = _table(lb.text, mechanism, "Label with a live text", numbers=False)
        lb = Label(lb.at, text, lb.color, lb.leader, lb.on, lb.side, lb.distance)
    out: dict[str, Any] = {"at": _point(lb.at), "text": str(lb.text)}
    if text_table is not None:
        out["text_table"] = text_table
    if lb.color is not None:
        out["color"] = _color(lb.color)
    where = f"Label {lb.text!r}"
    leader = lb.leader
    by_hand = leader is not None and leader is not True
    if lb.side is not None and lb.side not in SIDES:
        raise ValueError(f"{where}: side= is one of {', '.join(SIDES)}, not {lb.side!r}")
    if by_hand and lb.side is not None:
        raise ValueError(f"{where}: side= and leader= both say where the plate goes; give one")
    if lb.distance is not None and (
        isinstance(lb.distance, bool) or not isinstance(lb.distance, (int, float)) or not lb.distance > 0
    ):
        raise ValueError(f"{where}: distance= is a factor above 0, not {lb.distance!r}")
    if not by_hand:
        # The page places the plate; a page from before that draws it on `at`.
        out["place"] = lb.side or "auto"
        if lb.distance is not None:
            out["distance"] = float(lb.distance)
    elif leader is not False:
        values = list(leader) if not hasattr(leader, "X") else _point(leader)
        out["leader"] = (
            [float(v) for v in values] if len(values) == 2 else _point(values)
        )
    on = _on(lb.on, f"Label {lb.text!r}")
    if on is not None:
        out[ON] = on
    return out


def _wrapped(obj):
    """The OCP shape of a build123d or cadquery object, or the object itself."""
    return getattr(obj, "wrapped", obj)


def _explore(shape, kind):
    """The distinct edges or faces of a shape."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE  # ty: ignore[unresolved-import]
    from OCP.TopExp import TopExp_Explorer  # ty: ignore[unresolved-import]
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_ShapeMapHasher  # ty: ignore[unresolved-import]

    hasher = TopTools_ShapeMapHasher()
    # OCP 7 names the static downcasts Edge_s and Face_s, OCP 8 Edge and Face
    name = "Edge" if kind == "edge" else "Face"
    cast = getattr(TopoDS, name + "_s", None) or getattr(TopoDS, name)
    seen: dict[int, list] = {}
    found = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE if kind == "edge" else TopAbs_FACE)
    while explorer.More():
        current = explorer.Current()
        bucket = seen.setdefault(hasher(current), [])
        if not any(current.IsSame(other) for other in bucket):
            bucket.append(current)
            found.append(cast(current))
        explorer.Next()
    return found


def _size(shape) -> float:
    from OCP.Bnd import Bnd_Box  # ty: ignore[unresolved-import]
    from OCP.BRepBndLib import BRepBndLib  # ty: ignore[unresolved-import]

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        return 1.0
    lo, hi = box.CornerMin(), box.CornerMax()
    return max(lo.Distance(hi), 1e-6)


def _edge_segments(edges, deflection) -> list[float]:
    from OCP.BRep import BRep_Tool  # ty: ignore[unresolved-import]
    from ocp_tessellate.tessellator import discretize_edge

    flat: list[float] = []
    for edge in edges:
        if BRep_Tool.Degenerated_s(edge):
            continue
        for p0, p1 in discretize_edge(edge, deflection):
            flat.extend((float(p0[0]), float(p0[1]), float(p0[2])))
            flat.extend((float(p1[0]), float(p1[1]), float(p1[2])))
    return flat


def _face_mesh(faces, deflection) -> tuple[list[float], list[int]]:
    from OCP.BRep import BRep_Tool  # ty: ignore[unresolved-import]
    from OCP.BRepMesh import BRepMesh_IncrementalMesh  # ty: ignore[unresolved-import]
    from OCP.TopAbs import TopAbs_REVERSED  # ty: ignore[unresolved-import]
    from OCP.TopLoc import TopLoc_Location  # ty: ignore[unresolved-import]

    vertices: list[float] = []
    triangles: list[int] = []
    for face in faces:
        BRepMesh_IncrementalMesh(face, deflection, False, 0.3, True)
        loc = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face, loc)
        if poly is None:
            continue
        trsf = loc.Transformation()
        offset = len(vertices) // 3
        for i in range(1, poly.NbNodes() + 1):
            p = poly.Node(i).Transformed(trsf)
            vertices.extend((p.X(), p.Y(), p.Z()))
        reverse = face.Orientation() == TopAbs_REVERSED
        for i in range(1, poly.NbTriangles() + 1):
            a, b, c = poly.Triangle(i).Get()
            if reverse:
                b, c = c, b
            triangles.extend((offset + a - 1, offset + b - 1, offset + c - 1))
    return vertices, triangles


def _flatten(obj) -> list:
    if isinstance(obj, (list, tuple)) or (
        isinstance(obj, Iterable) and not hasattr(obj, "wrapped")
    ):
        return [shape for item in obj for shape in _flatten(item)]
    return [obj]


def _highlight(h) -> tuple[list[dict], list[dict]]:
    """The edge and face entries of one highlight."""
    if not isinstance(h, Highlight):
        if isinstance(h, dict):
            h = Highlight(**h)
        elif isinstance(h, tuple) and len(h) >= 2 and isinstance(h[1], (str, tuple)):
            h = Highlight(*h)
        else:
            h = Highlight(h)

    color = _color(h.color)
    on = _on(h.on, "Highlight")
    edges, faces = [], []
    for obj in _flatten(h.obj):
        shape = _wrapped(obj)
        kind = shape.ShapeType().name  # TopAbs_EDGE, ...
        # fine enough for a close-up: a polygon shows only when zoomed far in
        deflection = _size(shape) / 3000
        if kind in ("TopAbs_EDGE", "TopAbs_WIRE"):
            edges.append((_explore(shape, "edge"), deflection))
        elif kind in ("TopAbs_FACE", "TopAbs_SHELL"):
            faces.append((_explore(shape, "face"), deflection))
            edges.append((_explore(shape, "edge"), deflection))
        else:
            # a solid or a compound: its edges
            edges.append((_explore(shape, "edge"), deflection))

    edge_entries = []
    for shape_edges, deflection in edges:
        segments = _edge_segments(shape_edges, deflection)
        if segments:
            entry: dict[str, Any] = {"segments": segments}
            if color is not None:
                entry["color"] = color
            if h.width is not None:
                entry["width"] = float(h.width)
            if on is not None:
                entry[ON] = on
            edge_entries.append(entry)
    face_entries = []
    for shape_faces, deflection in faces:
        vertices, triangles = _face_mesh(shape_faces, deflection)
        if triangles:
            entry = {"vertices": vertices, "triangles": triangles}
            if color is not None:
                entry["color"] = color
            if h.opacity is not None:
                entry["opacity"] = float(h.opacity)
            if on is not None:
                entry[ON] = on
            face_entries.append(entry)
    return edge_entries, face_entries


# ---------------------------------------------------------------- the HUD


def _svg_length(value: str | None) -> float | None:
    """An SVG width or height in screen pixels (CSS: 96 px per inch); None for a percentage or none."""
    import re

    if value is None:
        return None
    match = re.fullmatch(r"\s*([0-9.]+)\s*(px|pt|mm|cm|in)?\s*", value)
    if match is None:
        return None
    number, unit = float(match.group(1)), match.group(2) or "px"
    return number * {"px": 1, "pt": 96 / 72, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96}[unit]


def _svg_size(svg: bytes) -> tuple[float, float]:
    import re
    import xml.etree.ElementTree as ET

    root = ET.fromstring(svg)
    width, height = _svg_length(root.get("width")), _svg_length(root.get("height"))
    box = root.get("viewBox")
    if (width is None or height is None) and box:
        _x, _y, w, h = (float(v) for v in re.split(r"[\s,]+", box.strip()))
        if width is None and height is None:
            width, height = w, h
        elif width is None:
            width = height * w / h
        else:
            height = width * h / w
    if width is None or height is None:
        raise ValueError("Hud: an SVG needs a width and height or a viewBox")
    return width, height


def _image(image) -> tuple[str, float, float]:
    """A HUD picture as a data URL, with its own size in screen pixels."""
    import base64
    import io
    import struct
    from pathlib import Path

    if hasattr(image, "savefig"):  # a matplotlib Figure
        buffer = io.BytesIO()
        image.savefig(buffer, format="svg")
        image = buffer.getvalue()
    elif isinstance(image, Path) or (isinstance(image, str) and not image.lstrip().startswith("<")):
        image = Path(image).read_bytes()
    elif isinstance(image, str):
        image = image.encode()
    if not isinstance(image, (bytes, bytearray)):
        raise TypeError(f"Hud: image is a matplotlib Figure, SVG, PNG bytes or a file's path, not {image!r}")
    data = bytes(image)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        width, height = struct.unpack(">II", data[16:24])
        mime = "image/png"
    else:
        width, height = _svg_size(data)
        mime = "image/svg+xml"
    return f"data:{mime};base64,{base64.b64encode(data).decode()}", float(width), float(height)


def _cursor(cursor, figure, mechanism) -> dict:
    """A HUD cursor from `cursor="pitch"` or `("pitch", function)` on a matplotlib figure's first axes."""
    what = "Hud cursor"
    if not hasattr(figure, "axes") or not getattr(figure, "axes", None):
        raise ValueError(f"{what}: a cursor needs a matplotlib Figure with a plot as the image")
    axes = figure.axes[0]
    if axes.get_xscale() != "linear" or axes.get_yscale() != "linear":
        raise ValueError(f"{what}: the plot's scales must be linear")
    joint, curve = (cursor, None) if isinstance(cursor, str) else cursor
    joints = {j["name"] for j in (mechanism or {}).get("joints", [])}
    if joint not in joints:
        raise ValueError(f"{what}: {joint!r} is no joint (joints: {', '.join(sorted(joints)) or 'none'})")
    box = axes.get_position()  # figure fractions, y up
    lo, hi = (float(v) for v in axes.get_xlim())
    out: dict[str, Any] = {
        "joint": joint,
        "x": [float(box.x0), float(box.x1)],
        "range": [lo, hi],
        "y": [1 - float(box.y1), 1 - float(box.y0)],
    }
    if curve is not None:
        y_lo, y_hi = (float(v) for v in axes.get_ylim())

        def height(value):
            # the curve's height as a fraction of the picture, from its top
            return 1 - (box.y0 + (float(curve(value)) - y_lo) / (y_hi - y_lo) * box.height)

        out["dot"], _ = _table(((joint,), height), mechanism, what, numbers=True)
    return out


def _hud(h, mechanism=None) -> dict:
    if not isinstance(h, Hud):
        h = Hud(**h) if isinstance(h, dict) else Hud(h)
    if (h.image is None) == (h.text is None):
        raise ValueError("Hud: give an image or a text, one of them")
    if h.corner not in CORNERS:
        raise ValueError(f"Hud: corner= is one of {', '.join(CORNERS)}, not {h.corner!r}")
    out: dict[str, Any] = {"corner": h.corner}
    if h.text is not None:
        out["text"] = str(h.text)
        if h.width is not None:
            out["width"] = float(h.width)
    else:
        out["src"], width, height = _image(h.image)
        shown = float(h.width) if h.width is not None else min(width, HUD_MAX_WIDTH)
        # Both sizes, so the page keeps the room while the picture loads.
        out["width"], out["height"] = shown, shown * height / width
        if h.cursor is not None:
            out["cursor"] = _cursor(h.cursor, h.image, mechanism)
    if h.cursor is not None and h.text is not None:
        raise ValueError("Hud: a cursor needs a plot as the image")
    if h.at is not None:
        out["at"] = _point(h.at)
    on = _on(h.on, "Hud")
    if on is not None:
        if h.at is None:
            raise ValueError("Hud: on= moves the point `at` with a part, and needs at=")
        out[ON] = on
    return out


def encode_annotations(
    dims=None,
    labels=None,
    highlight=None,
    caption=None,
    scale_bar=None,
    text_scale=None,
    hud=None,
    mechanism=None,
    drawings=None,
) -> dict | None:
    """The `annotations` entry of a model, or None when there is nothing to draw.

    `mechanism`: the checked joints (check_mechanism), whose limits live
    functions (a label's text, a HUD cursor) are tabulated over.
    """
    out: dict[str, Any] = {}
    if dims:
        out["dims"] = [_dim(d) for d in _entries(dims, Dim)]
    if labels:
        out["labels"] = [_label(lb, mechanism) for lb in _entries(labels, Label)]
    if hud:
        out["hud"] = [_hud(h, mechanism) for h in (hud if isinstance(hud, (list, tuple)) else [hud])]
    if drawings:
        out["drawings"] = [
            _drawing(d, mechanism) for d in (drawings if isinstance(drawings, (list, tuple)) else [drawings])
        ]
    if highlight is not None:
        edges, faces = [], []
        for h in _entries(highlight, Highlight):
            e, f = _highlight(h)
            edges += e
            faces += f
        if edges:
            out["edges"] = edges
        if faces:
            out["faces"] = faces
    if caption:
        out["caption"] = str(caption)
    if scale_bar:
        out["scale_bar"] = True
    if text_scale is not None:
        out["text_scale"] = float(text_scale)
    return out or None


def resolve_attachments(shapes: dict, annotations: dict, mechanism: dict | None = None) -> dict:
    """`annotations` with each `on=` glob replaced by the tree path the page attaches the annotation to.

    The path is the first leaf the glob names, not a group: joints move leaves
    (mechanism.py), and a leaf's place carries every move of the groups above
    it too (explode, a move loop). With joints (`mechanism`, resolved), a glob
    whose leaves move under different joints raises, as one that names
    nothing does: the annotation can follow only one of them, and an agent's
    glob that takes in too much would otherwise pick one without a word.
    """
    mover = {path: joint["name"] for joint in (mechanism or {}).get("joints", []) for path in joint["parts"]}

    def path_of(pattern: str, what: str) -> str:
        found = leaves_named(shapes, pattern, _names_node)
        if not found:
            raise ValueError(f"{what}: on={pattern!r} names no part")
        if mechanism is not None:
            moves = {path: mover.get(path) for path in found}
            if len(set(moves.values())) > 1:
                listed = ", ".join(
                    f"{path} ({'fixed' if joint is None else f'joint {joint!r}'})" for path, joint in moves.items()
                )
                raise ValueError(f"{what}: on={pattern!r} names parts that move apart: {listed}; name one of them")
        return found[0]

    out = dict(annotations)
    for key, what in (
        ("labels", "label"),
        ("edges", "highlight"),
        ("faces", "highlight"),
        ("hud", "hud"),
        ("drawings", "drawing"),
    ):
        entries = []
        for entry in annotations.get(key) or []:
            entry = dict(entry)
            on = entry.pop(ON, None)
            if on is not None:
                entry["group"] = path_of(on, f"{what} {entry['text']!r}" if key == "labels" else what)
            entries.append(entry)
        if key in out:
            out[key] = entries
    dims = []
    for entry in annotations.get("dims") or []:
        entry = dict(entry)
        on = entry.pop(ON, None)
        if on is not None:
            entry["groups"] = [None if end is None else path_of(end, f"dim {entry['text']!r}") for end in on]
        dims.append(entry)
    if "dims" in out:
        out["dims"] = dims
    return out


def _entries(value, cls) -> list:
    """A list of entries, also when a single one was given."""
    if isinstance(value, (cls, dict)):
        return [value]
    if cls is Highlight:
        # one shape, or one (shape, colour) pair
        if hasattr(value, "wrapped"):
            return [value]
        if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], str):
            return [value]
        return list(value) if isinstance(value, (list, tuple)) else [value]
    # one (a, b) or (at, text) pair rather than a list of them
    if isinstance(value, (list, tuple)) and len(value) >= 2 and _is_point(value[0]):
        return [value]
    return list(value)


def _is_point(p) -> bool:
    if hasattr(p, "X"):
        return True
    return (
        isinstance(p, (list, tuple))
        and len(p) in (2, 3)
        and all(isinstance(v, (int, float)) for v in p)
    )


# ------------------------------------------------------------- the show hook

ANNOTATION_KEYWORDS = ("dims", "labels", "highlight", "caption", "scale_bar", "text_scale", "hud", "drawings")

_ANNOTATION_DOC = """
Annotations (ocp_viewer), drawn over the model and carried by screenshots:
    dims:       Dimensions: [(a, b), (a, b, "text"), Dim(a, b, text, color, offset, on)];
                a and b are points in mm, the label is the length ("12.10") unless given
    labels:     Texts at points: [(at, "text"), Label(at, text, color, leader, on, side,
                distance)]: the viewer places the plate beside the model, with a line to
                the point; side="left", "up-right", ... where it would rather go, distance
                a factor on the line's length; leader=(dx, dy) pixels (dy up) or a point
                places it by hand, leader=False on the point. text may be a function of
                joints, shown live: lambda pitch: f"{pitch:.0f}°"
    highlight:  Edges, faces or shapes drawn thick and coloured: [edge, (face, "red"),
                Highlight(obj, color, width, opacity, on)]
    on=:        (Dim, Label, Highlight) The part the annotation rides on when it moves
                (joints, explode), by name or glob as Joint's parts; a Dim takes one for
                both ends or a pair (on_a, on_b), None for a fixed end, and then measures
                its length where the ends are drawn. Points are given as built.
    hud:        Pictures and texts pinned to the view, not the model: [Hud(image or text=,
                corner, width, at, on, cursor)]; image a matplotlib Figure, SVG or PNG;
                cursor="pitch" marks the joint's value on a plot as its slider moves
    drawings:   2D drawings on a plane of the model, over the 3D view: [Drawing(plane,
                [Line, Polyline, Arrow, Distance, Circle, Arc, Angle, CentreMark, Text,
                Hatch], on)]; items in the plane's (u, v), or a function of joints
    caption:    A text in the top left corner
    scale_bar:  Draw a scale bar in the bottom left corner (default False)
    text_scale: Factor on the size of all annotation texts (default 1.0)

Tabs (ocp_viewer):
    scene:      The viewer tab to show in, by name: created on first use and put on screen.
                Default: the tab "show". (`tab=` above is the side panel's tab.)
    project:    The project the tab belongs to, drawn as a row above its tabs; tabs are
                told apart by project and scene. A show into a project other than the one
                on screen only marks its tab changed. Default: none (the row "other").
    new_version: Keep what the tab showed so far as an earlier version, which the page
                steps back to, and put this model on top as the newest; a string names
                the new version. Default False: the model replaces the newest version, so
                re-showing while working does not pile up versions. At most 10 are kept.

Parts (ocp_viewer):
    see_through: The parts that start see-through, as the viewer's right-click > "Make
                transparent" leaves them, so the user can switch them back ("Make opaque",
                "Show all", the toolbar's transparency button), unlike an alpha in the
                colour. A name or a list: globs on the part's name or its tree path, whose
                end may be given ("axis/rail"); a group's name takes its whole subtree.
                Default: none. (`transparent=` above is the toolbar's state, for all parts.)

Joints (ocp_viewer), which the viewer's Joints panel moves:
    joints:     [Joint(name, parts, axis, origin, at, limits, kind=, parent=, limit_notes=,
                follows=, note=)]: parts are globs as for see_through; axis and origin in
                model coordinates as shown; at is the value as built (deg or mm)
    poses:      Named configurations: [Pose("task", pitch=80, yaw=40, note=...)]
    pose:       The configuration to start in: a pose's name (the agent's, or one saved
                in the viewer's tab) or joint values {"pitch": 80}. Default: the page
                keeps its current pose, joint by joint.
    pose_dependent: Globs of parts correct only as built (cables, springs): ghosted at
                other poses and left out of the collision check.
    choices:    [Choice(name, options, at, note=)]: options that are not a position, picked
                in the Joints panel. The model is built for each one's `at`; the viewer
                changes no geometry for another option, the script that shows the model
                reads it (ocp_viewer.current_pose) and builds again. Needs no joints.
"""


class AnnotatingViewer(Viewer):
    """The core's Viewer, adding the pending annotations to the model it sends.

    The root of the shapes tree is where three-cad-viewer looks for them, next
    to `materials`; nothing between here and the renderer reads that key.
    """

    _annotations: dict | None = None
    # The viewer tab the model goes to (server/tabs.py) and its project,
    # carried next to the annotations; None for the default tab and for none.
    _scene: str | None = None
    _project: str | None = None
    # True or the new version's name: the tab keeps its scene so far as an
    # earlier version; None replaces the newest.
    _new_version: bool | str | None = None
    # The globs of `show(see_through=)`, or None: their leaves get `see_through`.
    _see_through: list[str] | None = None
    # `show(joints=, choices=, ...)` checked, its globs not yet resolved (mechanism.py), or None.
    _mechanism: dict | None = None

    def _tessellate(self, *cad_objs, **kwargs):
        result = super()._tessellate(*cad_objs, **kwargs)
        mechanism = resolve_mechanism(result[1], self._mechanism, _names_node) if self._mechanism else None
        if self._annotations:
            result[1]["annotations"] = resolve_attachments(result[1], self._annotations, mechanism)
        if self._scene:
            result[1]["scene"] = self._scene
        if self._project:
            result[1]["project"] = self._project
        if self._new_version:
            result[1]["new_version"] = self._new_version
        if self._see_through:
            mark_see_through(result[1], self._see_through)
        if mechanism is not None:
            result[1]["mechanism"] = mechanism
        return result


def _names_node(node: dict, pattern: str) -> bool:
    """Whether `pattern` names a tree node: its name, its path, or the path's end."""
    name, path = node.get("name", ""), node.get("id", "")
    return (
        pattern in (name, path)
        or fnmatchcase(name, pattern)
        or fnmatchcase(path, pattern)
        # "axis/rail" for "/Group/axis/rail": the root's name is show()'s, not the user's
        or fnmatchcase(path, "*/" + pattern.lstrip("/"))
    )


def mark_see_through(shapes: dict, patterns: list[str]) -> None:
    """Set `see_through` on the leaves of `shapes` that `patterns` name, or whose group they name.

    A pattern that names nothing warns: an agent's typo would otherwise leave
    the part opaque without a word.
    """
    used: set[str] = set()

    def walk(node: dict, inherited: bool) -> None:
        for part in node.get("parts") or []:
            named = [p for p in patterns if _names_node(part, p)]
            used.update(named)
            if "parts" in part:
                walk(part, inherited or bool(named))
            elif inherited or named:
                part["see_through"] = True

    walk(shapes, False)
    unused = [p for p in patterns if p not in used]
    if unused:
        warnings.warn(f"see_through: no part is named {', '.join(map(repr, unused))}")


MECHANISM_KEYWORDS = ("joints", "poses", "pose", "pose_dependent", "choices")


def _check_saved_pose(mechanism, project, scene, port):
    """Raise if `pose=` names neither an agent's pose nor a configuration saved in the show's tab.

    Saved configurations live in the viewer (server/tabs.py), so it is asked,
    on the port the show goes to. With no viewer answering, the name is sent
    as it is and the page resolves what it can (spec: the page resolves a
    name; this check only catches an agent's typo early). Not asked in the
    core's offline test mode unless a port is given: finding a port there
    could prompt for one.
    """
    name = mechanism["pose"]
    if any(p["name"] == name for p in mechanism["poses"]):
        return
    if is_pytest() and port is None:
        return
    from ocp_viewer.show import ask_saved_poses  # show.py imports this module

    answer = ask_saved_poses(project=project, scene=scene or "show", port=port)
    if answer is None:
        return
    if answer.get("ok"):
        saved = [p["name"] for p in answer.get("poses", [])]
    elif answer.get("tab_exists") is False:
        saved = []  # a tab the show makes now has saved nothing yet
    else:
        return
    if name not in saved:
        agents = [p["name"] for p in mechanism["poses"]]
        raise ValueError(
            f"pose={name!r} names no pose: the agent's are {agents}, the tab's saved ones {saved}"
        )


def with_annotations(viewer):
    """`viewer.show`, taking the annotation keywords too."""
    core_show = viewer.show

    @functools.wraps(core_show)
    def show(
        *cad_objs,
        dims=None,
        labels=None,
        highlight=None,
        caption=None,
        scale_bar=None,
        text_scale=None,
        hud=None,
        drawings=None,
        scene=None,
        project=None,
        new_version=False,
        see_through=None,
        joints=None,
        poses=None,
        pose=None,
        pose_dependent=None,
        choices=None,
        **kwargs,
    ):
        if scene is not None and not (isinstance(scene, str) and scene != ""):
            raise ValueError(f"scene= names a viewer tab and must be a non-empty string, not {scene!r}")
        if project is not None and not (isinstance(project, str) and project != ""):
            raise ValueError(f"project= names a viewer tab's project and must be a non-empty string, not {project!r}")
        if not (isinstance(new_version, bool) or (isinstance(new_version, str) and new_version != "")):
            raise ValueError(f"new_version= is True, False or the version's name, not {new_version!r}")
        if isinstance(see_through, str):
            see_through = [see_through]
        if see_through is not None and not (
            isinstance(see_through, (list, tuple)) and all(isinstance(p, str) and p for p in see_through)
        ):
            raise ValueError(f"see_through= names parts: a name or glob, or a list of them, not {see_through!r}")
        mechanism = check_mechanism(joints, poses, pose, pose_dependent, choices)
        if mechanism is not None and isinstance(pose, str):
            _check_saved_pose(mechanism, project, scene, kwargs.get("port"))
        viewer._annotations = encode_annotations(
            dims, labels, highlight, caption, scale_bar, text_scale, hud, mechanism, drawings
        )
        viewer._scene = scene
        viewer._project = project
        viewer._new_version = new_version or None
        viewer._see_through = list(see_through) if see_through else None
        viewer._mechanism = mechanism
        try:
            return core_show(*cad_objs, **kwargs)
        finally:
            viewer._annotations = None
            viewer._scene = None
            viewer._project = None
            viewer._new_version = None
            viewer._see_through = None
            viewer._mechanism = None

    signature = inspect.signature(core_show)
    params = list(signature.parameters.values())
    extra = [
        inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None)
        for name in (*ANNOTATION_KEYWORDS, "scene", "project", "see_through", *MECHANISM_KEYWORDS)
    ] + [inspect.Parameter("new_version", inspect.Parameter.KEYWORD_ONLY, default=False)]
    # help() and inspect read it; a function object takes any attribute
    show.__signature__ = signature.replace(  # ty: ignore[unresolved-attribute]
        parameters=params + extra
    )
    show.__doc__ = (core_show.__doc__ or "") + _ANNOTATION_DOC
    return show
