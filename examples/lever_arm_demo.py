"""The gimbal's lever arm explained as a 2D drawing, two ways: one tab each, to compare.

    python examples/lever_arm_demo.py [--port 3939] [--watch]

The head's weight pulls down at its centre; what the pitch motor holds is
that weight times the horizontal distance from the pitch axis to it, which
changes as the arm turns. Both tabs draw that: the axis, the weight, the
lever arm with its length, the arm's angle, the torque.

- "lever arm: section view" (route A, a camera preset onto the cut model):
  the model cut at y = 0, seen square from the front, ortho, with the
  drawing on the cut plane over it. The drawing is a function of `pitch`,
  so it follows the slider in the page: the weight stays vertical while the
  arm turns, and the lever arm and torque change.
- "lever arm: inset" (route B, a true 2D inset in the HUD): the 3D view as
  usual, and beside it a flat picture of the section at y = 0 with the same
  drawing, made in Python with matplotlib. It is a picture of one pose: with
  `--watch` the script draws it again whenever the slider is let go, and
  sends it with `ocp_viewer.annotate`, without sending the model again.

The geometry and joints are the joints demo's (examples/joints_demo.py).
"""

import argparse
import math
import sys
import time
from pathlib import Path

from build123d import Axis, GeomType, Plane, section

sys.path.insert(0, str(Path(__file__).parent))
from joints_demo import JOINTS, POSES, gimbal

from ocp_viewer import (
    Angle,
    Arrow,
    CentreMark,
    Distance,
    Drawing,
    Hud,
    Line,
    Polyline,
    Text,
    annotate,
    current_pose,
    show,
)
from ocp_viewer.drawing import _paths

PROJECT = "joints-demo"
VIEW_TAB, INSET_TAB = "lever arm: section view", "lever arm: inset"

# The pitch axis seen end on: (x, z) on the plane y = 0.
AXIS = (0.0, 90.0)
# The head's centre of mass as built, roughly the lamp's middle (x, z), and its mass.
HEAD_CENTRE, HEAD_MASS_KG = (67.0, 66.0), 0.15
WEIGHT_ARROW = 28.0  # mm drawn per weight, not to any scale
RED = "#c92a2a"


def turned(point, pitch):
    """A point of the arm (x, z) where `pitch` puts it: turned about the pitch axis (y), right-handed."""
    x, z = point[0] - AXIS[0], point[1] - AXIS[1]
    t = math.radians(pitch)
    return (AXIS[0] + x * math.cos(t) + z * math.sin(t), AXIS[1] - x * math.sin(t) + z * math.cos(t))


def lever_arm(pitch):
    """The drawing at `pitch`, in the plane y = 0 seen from the front (u = x, v = z)."""
    gx, gz = turned(HEAD_CENTRE, pitch)
    arm = gx - AXIS[0]
    torque = HEAD_MASS_KG * 9.81 * arm / 1000
    return [
        CentreMark(AXIS, 5),
        # The axis's vertical, from which the lever arm is measured.
        Line(AXIS, (AXIS[0], gz - 6), dash=True),
        CentreMark((gx, gz), 3.5, color=RED),
        Arrow((gx, gz), (gx, gz - WEIGHT_ARROW), color=RED, width=2.2),
        Text((gx + 14, gz - WEIGHT_ARROW + 4), f"{HEAD_MASS_KG * 9.81:.1f} N", color=RED),
        Distance((AXIS[0], gz - 6), (gx, gz - 6), f"lever arm {arm:.0f} mm"),
        Angle(AXIS, 24, 0, -pitch, text=f"{pitch:.0f}°") if abs(pitch) > 2 else Text((AXIS[0] + 30, AXIS[1]), "0°"),
        Text((AXIS[0] + 20, AXIS[1] + 22), f"{torque:.2f} N·m at the motor"),
    ]


PLANE = Plane.XZ  # u = x, v = z: the drawing's coordinates are the model's x and z


def show_view(port):
    """Route A: the cut model seen square, the drawing live over it."""
    parts = gimbal()
    show(
        *parts,
        names=[part.label for part in parts],
        joints=JOINTS,
        poses=POSES,
        pose_dependent=["cable"],
        drawings=[Drawing(PLANE, lever_arm)],
        caption="lever arm of the head's weight about the pitch axis",
        # Cut at y = 0, keeping y > 0: the clip slider counts from the box's
        # centre, which is at y = 0 for this model.
        tab="clip",  # the cut applies while the Clip tab is open
        clip_normal_0=[0, 1, 0],
        clip_slider_0=0,
        clip_object_colors=True,
        # Square from the front (-y), ortho.
        ortho=True,
        up="Z",
        reset_camera="reset",
        position=[40, -600, 60],
        quaternion=[math.sqrt(0.5), 0, 0, math.sqrt(0.5)],
        target=[40, 0, 60],
        zoom=1.2,
        project=PROJECT,
        scene=VIEW_TAB,
        port=port,
    )


# ---------------------------------------------------------------- route B


def posed_leaves(parts, pitch):
    """The parts' leaves at `pitch`, each with its colour: the arm's, the head's and the shade's turn about the
    pitch axis. Leaves, since a Compound turned keeps its children where they were."""
    axis = Axis((0, 0, 90), (0, 1, 0))
    moving = {"pitch arm", "head", "shade"}
    out = []
    for part in parts:
        for leaf in part.children or [part]:
            moved = leaf.rotate(axis, pitch) if part.label in moving else leaf
            moved.color = leaf.color
            out.append(moved)
    return out


def outline(face):
    """A face's outer wire as (x, z) points: a line's ends, a curve sampled."""
    points = []
    for edge in face.outer_wire().edges():
        n = 1 if edge.geom_type == GeomType.LINE else 24
        points += [edge.position_at(i / n) for i in range(n)]
    return [(p.X, p.Z) for p in points]


def inset_figure(pitch):
    """Route B: the section at y = 0 at `pitch`, flat, with the drawing over it; None without matplotlib."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Polygon
    except ImportError:
        return None
    figure, axes = plt.subplots(figsize=(3.4, 3.2))
    for leaf in posed_leaves(gimbal(), pitch):
        cut = section(leaf, section_by=Plane.XZ)
        color = tuple(leaf.color)[:3] if leaf.color is not None else (0.6, 0.6, 0.6)
        for face in cut.faces():
            axes.add_patch(Polygon(outline(face), closed=True, facecolor=(*color, 0.35), edgecolor="#333",
                                   hatch="////", linewidth=0.8))
    default = {"color": "#1d3557", "width": 1.6}
    for item in lever_arm(pitch):
        for path in _paths(item, default):
            if "at_uv" in path:
                axes.text(*path["at_uv"], path["text"], color=path["color"], fontsize=8, ha="center",
                          va="center", weight="bold",
                          bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "none", "pad": 1})
                continue
            us, vs = zip(*path["uv"])
            dash = (0, path["dash"]) if "dash" in path else None
            axes.plot(us, vs, color=path["color"], linewidth=path["width"] * 0.6, linestyle=dash or "-")
            if path.get("arrow") in ("end", "both"):
                axes.annotate("", xy=path["uv"][-1], xytext=path["uv"][-2],
                              arrowprops={"arrowstyle": "-|>", "color": path["color"], "lw": 0})
            if path.get("arrow") in ("start", "both"):
                axes.annotate("", xy=path["uv"][0], xytext=path["uv"][1],
                              arrowprops={"arrowstyle": "-|>", "color": path["color"], "lw": 0})
    axes.set_aspect("equal")
    axes.autoscale_view()
    axes.margins(0.06)
    axes.set_axis_off()
    figure.suptitle(f"section y = 0, pitch {pitch:.0f}°", fontsize=9, y=0.995)
    figure.tight_layout()
    plt.close(figure)
    return figure


def inset_hud(pitch):
    figure = inset_figure(pitch)
    return [] if figure is None else [Hud(figure, corner="top-left", width=340)]


# Where the inset's section is taken, outlined on the model.
SECTION_OUTLINE = Drawing(
    PLANE, [Polyline([(-30, 0), (120, 0), (120, 112), (-30, 112)], closed=True, dash=True), Text((112, 104), "y = 0")]
)


def show_inset(port, pitch=0.0):
    parts = gimbal()
    show(
        *parts,
        names=[part.label for part in parts],
        joints=JOINTS,
        poses=POSES,
        pose_dependent=["cable"],
        hud=inset_hud(pitch),
        drawings=[SECTION_OUTLINE],
        project=PROJECT,
        scene=INSET_TAB,
        port=port,
    )


def watch(port):
    """Draw the inset again at each pitch the user leaves the inset tab at, until interrupted."""
    seen = (current_pose(project=PROJECT, scene=INSET_TAB, port=port) or {"time": 0.0})["time"]
    print("watching the inset tab: move the pitch slider and let go (Ctrl+C ends)", flush=True)
    while True:
        time.sleep(0.5)
        pose = current_pose(project=PROJECT, scene=INSET_TAB, port=port)
        if pose is None or pose["time"] <= seen:
            continue
        seen = pose["time"]
        pitch = pose["values"].get("pitch", 0.0)
        annotate(project=PROJECT, scene=INSET_TAB, hud=inset_hud(pitch), drawings=[SECTION_OUTLINE], port=port)
        print(f"inset drawn at pitch {pitch:.0f}°", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--watch", action="store_true", help="keep running, and redraw the inset at each pose")
    options = parser.parse_args()
    show_inset(options.port)
    show_view(options.port)
    if options.watch:
        try:
            watch(options.port)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
