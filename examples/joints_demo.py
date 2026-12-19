"""A small gimbal with joints, for the viewer's Joints panel.

    python examples/joints_demo.py [--port 3939] [--version NAME] [--pose NAME]

A fixed base with a pillar; a pitch arm on the pillar (`pitch`), a lamp head
under the arm's tip that turns on it (`yaw`, a child of `pitch`), an idler
on the pillar geared to the arm at -2:1 (`idler`, a follower without a slider
of its own), a shade that slides along the top of the lamp (`shade`, a
prismatic joint, a child of `yaw`), and a cable from the base to the arm that is right only as built
(`pose_dependent`). The agent's limit for lowering the arm is too generous on
purpose: past about 40 degrees the lamp runs into the base plate, which the
collisions toggle shows and lists.

`--version NAME` keeps the show as a new version of the tab, with the head a
little longer, to try a version step with a pose on.
"""

import argparse

from build123d import Box, Compound, Cylinder, Pos, Rot

from ocp_viewer import Joint, Pose, show


def named(shape, label, color=None):
    shape.label = label
    if color is not None:
        shape.color = color
    return shape


def gimbal(head_length=40):
    """The parts, in model coordinates as built: every joint at its `at`."""
    base = named(Pos(0, 0, 5) * Box(110, 70, 10), "base plate", "#8a8f98")
    pillar = named(Pos(-6, 0, 50) * Box(12, 30, 80), "pillar", "#8a8f98")
    # The pitch axis: along y through the top of the pillar.
    arm = Compound(
        label="pitch arm",
        children=[
            named(Pos(30, 0, 90) * Box(64, 20, 8), "beam", "#3f7fd0"),
            named(Pos(0, 0, 90) * (Rot(90, 0, 0) * Cylinder(9, 28)), "hub", "#3f7fd0"),
        ],
    )
    # The yaw axis: along z through the arm's tip. The neck ends flush on the
    # beam's underside: touching, so turning the head is no collision.
    head = Compound(
        label="head",
        children=[
            named(Pos(55, 0, 78) * Cylinder(8, 16), "neck", "#e0a030"),
            named(Pos(55 + head_length / 2 - 8, 0, 63.5) * Box(head_length, 18, 12), "lamp", "#e0a030"),
        ],
    )
    # On the pillar's side, geared to the arm: a disc with a tab that shows it turn.
    idler = Compound(
        label="idler",
        children=[
            named(Pos(0, -21, 50) * (Rot(90, 0, 0) * Cylinder(10, 6)), "idler disc", "#50a050"),
            named(Pos(0, -21, 62) * Box(4, 6, 8), "idler tab", "#50a050"),
        ],
    )
    # On the lamp's top, 0.5 mm clear of it (faces flush across two joints
    # read as colliding, see SESSION.md), sliding along the lamp.
    shade = named(Pos(76, 0, 71.5) * Box(14, 16, 3), "shade", "#c8c8c8")
    cable = named(Pos(-15, 0, 50) * Cylinder(1.5, 80), "cable", "#202020")
    return [base, pillar, arm, head, idler, shade, cable]


JOINTS = [
    Joint(
        "pitch",
        parts=["pitch arm"],
        axis=(0, 1, 0),
        origin=(0, 0, 90),
        at=0,
        limits=(-60, 60),
        limit_notes=("beam × pillar", "cable wrap"),
        note="the arm on the pillar",
    ),
    Joint("yaw", parent="pitch", parts=["head"], axis=(0, 0, 1), origin=(55, 0, 0), at=0, limits=(-120, 120)),
    Joint(
        "shade",
        kind="prismatic",
        parent="yaw",
        parts=["shade"],
        axis=(1, 0, 0),
        origin=None,
        at=0,
        limits=(-4, 8),
        limit_notes=("neck", "lamp's end"),
    ),
    Joint(
        "idler",
        parts=["idler"],
        axis=(0, 1, 0),
        origin=(0, 0, 50),
        at=0,
        limits=(-180, 180),
        follows=("pitch", -2),
        note="geared to the arm, -2:1",
    ),
]

POSES = [
    Pose("reach", pitch=35, yaw=45, note="reading position"),
    Pose("stowed", pitch=-55, yaw=0, note="arm up, out of the way"),
    Pose("low", pitch=55, yaw=-30, note="as low as the limits allow"),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--version", default=None, help="keep this show as a new version of the tab")
    parser.add_argument("--pose", default=None, help="a configuration to show the model at")
    options = parser.parse_args()
    parts = gimbal(head_length=48 if options.version else 40)
    show(
        *parts,
        names=[part.label for part in parts],
        joints=JOINTS,
        poses=POSES,
        pose=options.pose,
        pose_dependent=["cable"],
        project="joints-demo",
        scene="gimbal",
        new_version=options.version or False,
        port=options.port,
    )


if __name__ == "__main__":
    main()
