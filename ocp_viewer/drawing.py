"""Drawings on a plane in the model: the 2D lines of an explanation, drawn over the 3D view.

A lever arm, an angle with its value, a force arrow, a centre mark, a hatched
section: items in the plane's own coordinates (u along its x direction, v
along its y direction, model units), turned into model points here and drawn
by the page's annotation overlay, over the model and readable from any side.

    Drawing(Plane.XZ, [CentreMark((0, 90)), Arrow((67, 64), (67, 34)),
                       Distance((0, 64), (67, 64), "lever arm")], on="pitch arm")

`items` may be a function of joints instead, as a `Label`'s text may: its
parameters name them, and the drawing is tabulated over their limits, so the
page redraws it as a slider moves (a force that stays vertical while the arm
it acts on turns). `on=` rides the whole drawing on a part as a label rides.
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

import math
from dataclasses import dataclass
from typing import Any

__all__ = [
    "Angle",
    "Arc",
    "Arrow",
    "CentreMark",
    "Circle",
    "Distance",
    "Drawing",
    "Hatch",
    "Line",
    "Polyline",
    "Text",
]

# The ink of a drawing whose items name no colour: dark, apart from the
# dimensions' orange and the highlights' colours.
INK = "#1d3557"
# Line width in screen pixels.
WIDTH = 1.6
# Segments of a full circle; an arc gets its share.
CIRCLE_SEGMENTS = 64
# Samples of a drawing that is a function of joints, by how many joints it
# reads: fewer than a label's text, since each sample is a whole drawing.
DRAWING_SAMPLES = {1: 61, 2: 13, 3: 7}


@dataclass(kw_only=True)
class _Style:
    """Colour (CSS), width (screen pixels) and dash (screen pixels: (dash, gap) or True) of an item."""

    color: str | None = None
    width: float | None = None
    dash: Any = None


@dataclass
class Line(_Style):
    a: Any
    b: Any


@dataclass
class Polyline(_Style):
    points: Any
    closed: bool = False
    fill: str | None = None


@dataclass
class Arrow(_Style):
    """An arrow from `a` to `b`, its head at `b` (both ends with `both=True`): a force, a motion."""

    a: Any
    b: Any
    both: bool = False


@dataclass
class Distance(_Style):
    """A distance from `a` to `b` with arrows at both ends and its text in the middle (default its length)."""

    a: Any
    b: Any
    text: str | None = None


@dataclass
class Circle(_Style):
    center: Any
    radius: float
    fill: str | None = None


@dataclass
class Arc(_Style):
    """An arc about `center`, from `start` to `end` degrees (counter-clockwise from the plane's x direction)."""

    center: Any
    radius: float
    start: float
    end: float
    arrow: str | None = None  # "end", "start" or "both"


@dataclass
class Angle(_Style):
    """An angle: an arc from `start` to `end` degrees with arrows at both ends and its value (or `text`)."""

    center: Any
    radius: float
    start: float
    end: float
    text: str | None = None


@dataclass
class CentreMark(_Style):
    """A cross with a small circle: an axis seen end on, a centre of mass. `size`: the cross's half length."""

    center: Any
    size: float = 6.0


@dataclass
class Text(_Style):
    at: Any
    text: str


@dataclass
class Hatch(_Style):
    """A closed outline hatched at `angle` degrees every `spacing` (model units): a section's cut face."""

    points: Any
    spacing: float = 3.0
    angle: float = 45.0
    fill: str | None = None


ITEMS = (Line, Polyline, Arrow, Distance, Circle, Arc, Angle, CentreMark, Text, Hatch)


@dataclass
class Drawing:
    """Items on a plane of the model (see the module's docstring).

    - `plane`: a build123d `Plane`, or `(origin, normal)` / `(origin, normal,
      x_dir)`; an item's (u, v) is origin + u·x_dir + v·y_dir.
    - `items`: a list of Line, Polyline, Arrow, Distance, Circle, Arc, Angle,
      CentreMark, Text, Hatch; or a function of joints that returns one.
    - `on`: the part the drawing rides on, as for `Label`.
    - `color`, `width`: what an item that names none is drawn with.
    """

    plane: Any
    items: Any
    on: str | None = None
    color: str = INK
    width: float = WIDTH


# ---------------------------------------------------------------- the plane


def _vector(v) -> tuple[float, float, float]:
    if hasattr(v, "X") and not callable(v.X):  # build123d Vector
        return (float(v.X), float(v.Y), float(v.Z))
    values = tuple(float(x) for x in v)
    if len(values) != 3:
        raise ValueError(f"Drawing: a plane's origin and directions are 3D, not {v!r}")
    return values


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v, what):
    length = math.sqrt(sum(x * x for x in v))
    if length < 1e-12:
        raise ValueError(f"Drawing: the plane's {what} has no length")
    return tuple(x / length for x in v)


def plane_frame(plane) -> tuple[tuple, tuple, tuple]:
    """(origin, x_dir, y_dir) of a build123d Plane or of (origin, normal[, x_dir])."""
    if hasattr(plane, "x_dir") and hasattr(plane, "z_dir"):
        origin, x_dir, normal = _vector(plane.origin), _vector(plane.x_dir), _vector(plane.z_dir)
    elif isinstance(plane, (list, tuple)) and len(plane) in (2, 3):
        origin, normal = _vector(plane[0]), _unit(_vector(plane[1]), "normal")
        if len(plane) == 3:
            x_dir = _vector(plane[2])
        else:
            # Any direction square to the normal: the world's X, else Y.
            helper = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
            x_dir = _cross(_cross(normal, helper), normal)
    else:
        raise ValueError(f"Drawing: plane is a build123d Plane or (origin, normal[, x_dir]), not {plane!r}")
    normal = _unit(normal, "normal")
    # x_dir made square to the normal, then y_dir = normal × x_dir (right-handed).
    dot = sum(a * b for a, b in zip(x_dir, normal))
    x_dir = _unit(tuple(a - dot * b for a, b in zip(x_dir, normal)), "x direction")
    return origin, x_dir, _cross(normal, x_dir)


# ---------------------------------------------------------------- the items


def _uv(p, what) -> tuple[float, float]:
    try:
        values = [float(x) for x in p]
    except TypeError:
        raise ValueError(f"{what}: a point on the plane is (u, v), not {p!r}") from None
    if len(values) != 2:
        raise ValueError(f"{what}: a point on the plane is (u, v), not {p!r}")
    return values[0], values[1]


def _arc_points(center, radius, start, end) -> list[tuple[float, float]]:
    cu, cv = center
    sweep = end - start
    n = max(2, math.ceil(abs(sweep) / 360 * CIRCLE_SEGMENTS))
    return [
        (cu + radius * math.cos(math.radians(start + sweep * i / n)), cv + radius * math.sin(math.radians(start + sweep * i / n)))
        for i in range(n + 1)
    ]


def _hatch_lines(polygon, spacing, angle) -> list[list[tuple[float, float]]]:
    """The hatch lines inside a closed polygon (even-odd), each [(u, v), (u, v)]."""
    if spacing <= 0:
        raise ValueError(f"Hatch: spacing is a length above 0, not {spacing!r}")
    turn = math.radians(angle)
    c, s = math.cos(turn), math.sin(turn)
    # In a frame turned by `angle`, hatch lines are horizontal: y = const.
    turned = [(u * c + v * s, -u * s + v * c) for u, v in polygon]
    ys = [y for _, y in turned]
    lines = []
    y = math.floor(min(ys) / spacing) * spacing + spacing / 2
    while y < max(ys):
        xs = []
        for (x0, y0), (x1, y1) in zip(turned, turned[1:] + turned[:1]):
            if (y0 <= y < y1) or (y1 <= y < y0):
                xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
        xs.sort()
        for xa, xb in zip(xs[::2], xs[1::2]):
            lines.append([(xa * c - y * s, xa * s + y * c), (xb * c - y * s, xb * s + y * c)])
        y += spacing
    return lines


def _paths(item, default) -> list[dict]:
    """The paths and texts an item is drawn as, in plane coordinates: dicts with "uv" or "at"."""
    if not isinstance(item, ITEMS):
        raise TypeError(f"Drawing: an item is one of {', '.join(cls.__name__ for cls in ITEMS)}, not {item!r}")
    name = type(item).__name__
    style = {
        "color": item.color or default["color"],
        "width": float(item.width) if item.width is not None else default["width"],
    }
    if item.dash:
        style["dash"] = [4.0, 3.0] if item.dash is True else [float(x) for x in item.dash]

    def path(points, **more):
        return {"uv": [_uv(p, name) for p in points], **style, **more}

    def text(at, value):
        return {"at_uv": _uv(at, name), "text": str(value), "color": style["color"]}

    if isinstance(item, Line):
        return [path([item.a, item.b])]
    if isinstance(item, Polyline):
        return [path(item.points, closed=bool(item.closed), **({"fill": item.fill} if item.fill else {}))]
    if isinstance(item, Arrow):
        return [path([item.a, item.b], arrow="both" if item.both else "end")]
    if isinstance(item, Distance):
        (au, av), (bu, bv) = _uv(item.a, name), _uv(item.b, name)
        label = item.text if item.text is not None else f"{math.hypot(bu - au, bv - av):.1f}"
        return [path([(au, av), (bu, bv)], arrow="both"), text(((au + bu) / 2, (av + bv) / 2), label)]
    if isinstance(item, Circle):
        points = _arc_points(_uv(item.center, name), float(item.radius), 0.0, 360.0)[:-1]
        return [path(points, closed=True, **({"fill": item.fill} if item.fill else {}))]
    if isinstance(item, Arc):
        if item.arrow not in (None, "end", "start", "both"):
            raise ValueError(f"Arc: arrow is 'end', 'start', 'both' or None, not {item.arrow!r}")
        points = _arc_points(_uv(item.center, name), float(item.radius), float(item.start), float(item.end))
        return [path(points, **({"arrow": item.arrow} if item.arrow else {}))]
    if isinstance(item, Angle):
        center, radius = _uv(item.center, name), float(item.radius)
        start, end = float(item.start), float(item.end)
        mid = math.radians((start + end) / 2)
        # The value just outside the arc's middle.
        at = (center[0] + 1.25 * radius * math.cos(mid), center[1] + 1.25 * radius * math.sin(mid))
        label = item.text if item.text is not None else f"{abs(end - start):.0f}°"
        return [path(_arc_points(center, radius, start, end), arrow="both"), text(at, label)]
    if isinstance(item, CentreMark):
        (u, v), size = _uv(item.center, name), float(item.size)
        circle = _arc_points((u, v), size / 2, 0.0, 360.0)[:-1]
        return [path([(u - size, v), (u + size, v)]), path([(u, v - size), (u, v + size)]), path(circle, closed=True)]
    if isinstance(item, Text):
        return [text(item.at, item.text)]
    if isinstance(item, Hatch):
        outline = [_uv(p, name) for p in item.points]
        if len(outline) < 3:
            raise ValueError("Hatch: an outline needs 3 points or more")
        hatch = {**style, "width": max(style["width"] * 0.6, 0.6)}
        return [path(outline, closed=True, **({"fill": item.fill} if item.fill else {}))] + [
            {"uv": line, **hatch} for line in _hatch_lines(outline, float(item.spacing), float(item.angle))
        ]
    raise AssertionError(f"Drawing: no paths for {name}")  # every class of ITEMS is handled above


def _rounded(values) -> list[float]:
    return [round(x, 4) for x in values]


def encode_items(items, plane, default) -> list[dict]:
    """A drawing's items as the page draws them: paths of model points and texts at model points.

    A path: {"points": [[x, y, z], ...], "color", "width", "dash"?, "closed"?,
    "arrow"?: "end" | "start" | "both", "fill"?}; a text: {"at": [x, y, z],
    "text", "color"}.
    """
    origin, x_dir, y_dir = plane_frame(plane)

    def point(uv):
        u, v = uv
        return _rounded(o + u * x + v * y for o, x, y in zip(origin, x_dir, y_dir))

    if not isinstance(items, (list, tuple)):
        items = [items]
    out = []
    for item in items:
        for entry in _paths(item, default):
            if "uv" in entry:
                entry = {"points": [point(uv) for uv in entry.pop("uv")], **entry}
            else:
                entry = {"at": point(entry.pop("at_uv")), **entry}
            out.append(entry)
    return out
