"""A small gimbal with joints, for the viewer's Joints panel.

    python examples/joints_demo.py [--port 3939] [--version NAME] [--pose NAME] [--head short|long] [--watch]

A fixed base with a pillar; a pitch arm on the pillar (`pitch`), a lamp head
under the arm's tip that turns on it (`yaw`, a child of `pitch`), an idler
on the pillar geared to the arm at -2:1 (`idler`, a follower without a slider
of its own), a shade that slides along the top of the lamp (`shade`, a
prismatic joint, a child of `yaw`), and a cable from the base to the arm that is right only as built
(`pose_dependent`). Labels on the arm and the lamp, and the gap between the
lamp and the base plate, ride on their parts (`on=`): the gap is measured
where the lamp is drawn, so it closes as the arm comes down. The arm's label
shows its angle, and a plot in the corner (with matplotlib installed) shows
the lamp's height over the pitch, its cursor on the slider's value. The agent's limit for lowering the arm is too generous on
purpose: past about 40 degrees the lamp runs into the base plate, which the
collisions toggle shows and lists.

`--version NAME` keeps the show as a new version of the tab, with the head a
little longer, to try a version step with a pose on.

The head's length is a choice (`head`, short or long): an option that is not
a position. The panel shows it above the joints; picking the other one moves
nothing, since the page cannot build a longer lamp. `--watch` keeps running
and builds it: it reads the pose the tab was left in (`current_pose`, which
the page sends when a joint is let go or a choice picked) and shows the
gimbal again with the head that was picked.
"""

import argparse
import math
import time

from build123d import Box, Compound, Cylinder, Pos, Rot

from ocp_viewer import Choice, Dim, Hud, Joint, Label, Pose, current_pose, show

PROJECT, SCENE = "joints-demo", "gimbal"
HEAD_LENGTHS = {"short": 40, "long": 48}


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

# Annotations that ride on the moving parts, given where the parts are as built.
# The lamp's underside and the base plate's top below it.
LAMP_UNDERSIDE, PLATE_TOP = (67, 0, 57.5), (67, 0, 10)
LABELS = [
    Label((30, 0, 94), lambda pitch: f"pitch arm, {pitch:.0f}°", on="pitch arm"),
    Label((87, 0, 63.5), "lamp", on="head"),
]
DIMS = [Dim(LAMP_UNDERSIDE, PLATE_TOP, on=("head", None))]


def lamp_height(pitch):
    """The lamp's underside above the base plate (mm), turned by `pitch` about the pitch axis (y through z = 90)."""
    x, z = LAMP_UNDERSIDE[0], LAMP_UNDERSIDE[2] - 90
    turn = math.radians(pitch)
    return -x * math.sin(turn) + z * math.cos(turn) + 90 - PLATE_TOP[2]


def height_plot():
    """The lamp's height over the pitch, for the HUD; None without matplotlib."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    figure, axes = plt.subplots(figsize=(3.2, 2.0))
    pitches = [-60 + i for i in range(121)]
    axes.plot(pitches, [lamp_height(p) for p in pitches], color="#3f7fd0")
    axes.set_xlim(-60, 60)
    axes.set_ylim(0, None)
    axes.set_title("lamp above the plate (mm)", fontsize=10)
    axes.set_xlabel("pitch (°)")
    axes.grid(alpha=0.3)
    figure.tight_layout()
    plt.close(figure)
    return figure


def hud():
    figure = height_plot()
    return [] if figure is None else [Hud(figure, corner="top-left", cursor=("pitch", lamp_height))]

POSES = [
    Pose("reach", pitch=35, yaw=45, note="reading position"),
    Pose("stowed", pitch=-55, yaw=0, note="arm up, out of the way"),
    Pose("low", pitch=55, yaw=-30, note="as low as the limits allow"),
]



def choices(head="short"):
    """The gimbal's choices, for one built with the `head` given."""
    return [Choice("head", list(HEAD_LENGTHS), at=head, note="the lamp's length; --watch rebuilds for it")]


def show_gimbal(head, port, pose=None, version=None):
    parts = gimbal(head_length=HEAD_LENGTHS[head])
    show(
        *parts,
        names=[part.label for part in parts],
        joints=JOINTS,
        poses=POSES,
        pose=pose,
        pose_dependent=["cable"],
        choices=choices(head),
        labels=LABELS,
        dims=DIMS,
        hud=hud(),
        project=PROJECT,
        scene=SCENE,
        new_version=version or False,
        port=port,
    )


def watch(head, port):
    """Show the gimbal again whenever another head is picked in its tab, until interrupted.

    The page sends the tab's pose only for what the user does, never for a
    model that arrives, so the show here does not come back as a change.
    Only the choice needs a rebuild in this demo: the joints the page moves
    itself. A model whose parts follow from the positions (a belt between
    two motors) would build them from `pose["values"]` here too.
    """
    seen = (current_pose(project=PROJECT, scene=SCENE, port=port) or {"time": 0.0})["time"]
    print("watching the tab: pick the other head in the Joints panel (Ctrl+C ends)", flush=True)
    while True:
        time.sleep(0.5)
        pose = current_pose(project=PROJECT, scene=SCENE, port=port)
        if pose is None or pose["time"] <= seen:
            continue
        seen = pose["time"]
        picked = pose["choices"].get("head", head)
        if picked != head:
            head = picked
            show_gimbal(head, port)
            print(f"rebuilt with the {head} head", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--version", default=None, help="keep this show as a new version of the tab")
    parser.add_argument("--pose", default=None, help="a configuration to show the model at")
    parser.add_argument("--head", choices=list(HEAD_LENGTHS), default=None, help="the lamp's length (default: short)")
    parser.add_argument("--watch", action="store_true", help="keep running, and rebuild for the head picked in the tab")
    options = parser.parse_args()
    head = options.head or ("long" if options.version else "short")
    show_gimbal(head, options.port, pose=options.pose, version=options.version)
    if options.watch:
        try:
            watch(head, options.port)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
