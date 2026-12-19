"""The gimbal's lever arm explained as a section drawing over the cut model.

    python examples/lever_arm_demo.py [--port 3939]

The head's weight pulls down at its centre; what the pitch motor holds is
that weight times the horizontal distance from the pitch axis to it, which
changes as the arm turns. The tab "lever arm: section view" draws that: the
model cut at y = 0, seen square from the front, ortho, with the axis, the
weight, the lever arm with its length, the arm's angle and the torque drawn
on the cut plane over it. The drawing is a function of `pitch`, so it
follows the slider in the page: the weight stays vertical while the arm
turns, and the lever arm and torque change.

The geometry and joints are the joints demo's (examples/joints_demo.py).
"""

import argparse
import math
import sys
from pathlib import Path

from build123d import Plane

sys.path.insert(0, str(Path(__file__).parent))
from joints_demo import JOINTS, POSES, gimbal

from ocp_viewer import (
    Angle,
    Arrow,
    CentreMark,
    Distance,
    Drawing,
    Line,
    Text,
    show,
)

PROJECT = "joints-demo"
VIEW_TAB = "lever arm: section view"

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
    """The cut model seen square, the drawing live over it."""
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


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=None)
    options = parser.parse_args()
    show_view(options.port)


if __name__ == "__main__":
    main()
