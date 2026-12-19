"""Joints and configurations: what `show(joints=, poses=, pose=, pose_dependent=)` sends, and every mistake it refuses.

The `mechanism` travels on the root of the shapes tree, next to
`annotations`, with its globs resolved to leaf paths (mechanism.py). Run
offline, as test_see_through.py does: the core hands back what it would send.
"""

import inspect

import pytest

import ocp_viewer
from ocp_viewer import Joint, Pose

build123d = pytest.importorskip("build123d")


@pytest.fixture(autouse=True)
def _no_sending(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")


def _wrist():
    """A two-joint wrist: a yoke and a drum on pitch, a head on yaw, a cable, and a fixed base."""

    def part(shape, label):
        shape.label = label
        return shape

    yoke = build123d.Compound(
        children=[part(build123d.Box(1, 1, 1), "yoke"), part(build123d.Cylinder(1, 1), "pitch drum")],
        label="pitch stage",
    )
    return [
        part(build123d.Box(4, 4, 1), "base"),
        yoke,
        part(build123d.Box(1, 2, 1), "head"),
        part(build123d.Cylinder(0.2, 3), "cable"),
    ]


def _joints(**pitch_overrides):
    pitch = {
        "name": "pitch",
        "parts": ["pitch stage"],
        "axis": (0, 2, 0),
        "origin": (30, 0, 0),
        "at": 80,
        "limits": (-40, 136),
        "limit_notes": ("cable wrap", "head rim × forearm"),
    }
    pitch.update(pitch_overrides)
    return [
        Joint(**pitch),
        Joint("yaw", parent="pitch", parts="head", axis=(0, 0, 1), origin=(48, 0, 0), at=40, limits=(-60, 60)),
    ]


def _mechanism(**kwargs):
    (_instances, shapes, *_), _mapping = ocp_viewer.show(
        *_wrist(), names=["base", "pitch stage", "head", "cable"], progress=None, **kwargs
    )
    return shapes.get("mechanism")


# ==============================================================================
# The encoding
# ==============================================================================


def test_the_mechanism_travels_on_the_root_in_the_spec_s_shape():
    mechanism = _mechanism(
        joints=_joints(),
        poses=[Pose("task", pitch=80, yaw=40), Pose("up-light", pitch=-40, yaw=0, note="rest pose up-light")],
        pose="task",
        pose_dependent=["cable*"],
    )
    assert mechanism == {
        "joints": [
            {
                "name": "pitch",
                "kind": "revolute",
                "parent": None,
                # unit length on the wire
                "axis": [0.0, 1.0, 0.0],
                "origin": [30.0, 0.0, 0.0],
                "at": 80.0,
                "limits": [-40.0, 136.0],
                "limit_notes": ["cable wrap", "head rim × forearm"],
                # a group's name takes its leaves
                "parts": ["/Group/pitch stage/yoke", "/Group/pitch stage/pitch drum"],
                "follows": None,
                "drag_with": None,
                "drag_as": None,
                "note": None,
            },
            {
                "name": "yaw",
                "kind": "revolute",
                "parent": "pitch",
                "axis": [0.0, 0.0, 1.0],
                "origin": [48.0, 0.0, 0.0],
                "at": 40.0,
                "limits": [-60.0, 60.0],
                "limit_notes": None,
                "parts": ["/Group/head"],
                "follows": None,
                "drag_with": None,
                "drag_as": None,
                "note": None,
            },
        ],
        "poses": [
            {"name": "task", "values": {"pitch": 80.0, "yaw": 40.0}, "note": None},
            {"name": "up-light", "values": {"pitch": -40.0, "yaw": 0.0}, "note": "rest pose up-light"},
        ],
        "pose_dependent": ["/Group/cable"],
        "pose": "task",
    }


def test_a_pose_of_values_and_a_follower_and_a_prismatic_joint():
    joints = [
        *_joints(),
        Joint("idler", parts="cable", axis=(0, 1, 0), origin=(0, 0, 0), at=0, limits=(-360, 360),
              follows=("pitch", -2)),
        Joint("slide", parts="base", axis=(3, 0, 0), origin=None, at=0, limits=(0, 10), kind="prismatic"),
    ]
    mechanism = _mechanism(joints=joints, pose={"pitch": 10, "slide": 5})
    by_name = {joint["name"]: joint for joint in mechanism["joints"]}
    assert by_name["idler"]["follows"] == {"joint": "pitch", "ratio": -2.0}
    assert by_name["slide"]["kind"] == "prismatic"
    assert by_name["slide"]["origin"] is None
    assert by_name["slide"]["axis"] == [1.0, 0.0, 0.0]
    assert mechanism["pose"] == {"pitch": 10.0, "slide": 5.0}
    assert mechanism["poses"] == []
    assert mechanism["pose_dependent"] == []


def _slides(**overrides):
    """A part on two slides, x then height, the height dragged with x."""
    height = {"parent": "x", "parts": "head", "axis": (0, 0, 1), "origin": None, "kind": "prismatic",
              "drag_with": "x"} | overrides
    return [
        Joint("x", parts="base", axis=(1, 0, 0), origin=None, at=0, limits=(-10, 10), kind="prismatic"),
        Joint("height", at=0, limits=(-10, 10), **height),
    ]


def test_a_flip_dragged_as_the_slides_that_carry_it():
    flip = Joint("flip", parent="height", parts="cable", axis=(0, 0, 1), origin=(0, 0, 0), at=0, limits=(0, 180),
                 drag_as="height")
    by_name = {joint["name"]: joint for joint in _mechanism(joints=[*_slides(), flip])["joints"]}
    assert by_name["flip"]["drag_as"] == "height"


def test_a_slide_dragged_with_its_parent_names_it():
    by_name = {joint["name"]: joint for joint in _mechanism(joints=_slides())["joints"]}
    assert by_name["height"]["drag_with"] == "x"


def test_without_pose_the_page_keeps_its_own():
    assert _mechanism(joints=_joints())["pose"] is None


def test_a_name_no_agent_pose_has_goes_on_for_the_page_to_resolve():
    # A configuration Felix saved: offline, no viewer is asked.
    assert _mechanism(joints=_joints(), pose="too close")["pose"] == "too close"


def test_globs_match_as_see_through_does():
    mechanism = _mechanism(joints=_joints(parts=["yok*", "pitch stage/pitch drum"]))
    assert mechanism["joints"][0]["parts"] == ["/Group/pitch stage/yoke", "/Group/pitch stage/pitch drum"]


def test_the_next_show_does_not_repeat_it():
    _mechanism(joints=_joints())
    assert _mechanism() is None


def test_show_s_signature_lists_the_keywords():
    params = inspect.signature(ocp_viewer.show).parameters
    for name in ("joints", "poses", "pose", "pose_dependent"):
        assert name in params


# ==============================================================================
# The mistakes, each a ValueError naming it
# ==============================================================================


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        # a glob that matches no part, in a joint or in pose_dependent
        ({"joints": _joints(parts="yolk")}, "joint 'pitch': no part is named 'yolk'"),
        ({"joints": _joints(), "pose_dependent": "cabel"}, "pose_dependent=: no part is named 'cabel'"),
        # a part in two joints
        ({"joints": _joints(parts=["pitch stage", "head"])}, "'/Group/head' is in two joints"),
        # an unknown parent or leader
        ({"joints": [*_joints()[:1], Joint("yaw", parent="pich", parts="head", axis=(0, 0, 1), origin=(0, 0, 0),
                                            at=0, limits=(-1, 1))]}, "no parent joint 'pich'"),
        ({"joints": [*_joints(), Joint("idler", parts="cable", axis=(0, 1, 0), origin=(0, 0, 0), at=0,
                                        limits=(-1, 1), follows=("pich", 1))]}, "no joint 'pich' to follow"),
        ({"joints": [*_joints(), Joint("idler", parts="cable", axis=(0, 1, 0), origin=(0, 0, 0), at=0,
                                        limits=(-1, 1), follows=("idler", 1))]}, "cannot follow itself"),
        # a cycle
        ({"joints": _joints(parent="yaw")}, "parents form a cycle"),
        # a zero axis
        ({"joints": _joints(axis=(0, 0, 0))}, "has no direction"),
        # at or a pose value outside the limits
        ({"joints": _joints(at=140)}, "at=140 is outside its limits"),
        ({"joints": _joints(), "poses": [Pose("far", pitch=200)]}, "pitch=200 is outside its limits"),
        ({"joints": _joints(), "pose": {"yaw": -61}}, "yaw=-61 is outside its limits"),
        # a duplicate name
        ({"joints": [*_joints(), *_joints()[1:]]}, "two joints are named 'yaw'"),
        ({"joints": _joints(), "poses": [Pose("task"), Pose("task")]}, "two poses are named 'task'"),
        # and the rest a typo could bring
        ({"joints": _joints(), "poses": [Pose("task", pich=3)]}, "there is no joint 'pich'"),
        ({"joints": _joints(limits=(10, -10), at=0)}, "lo above hi"),
        ({"joints": _joints(kind="hinge")}, "kind must be one of"),
        ({"joints": _joints(origin=None)}, "origin must be three numbers"),
        ({"joints": _joints(at=True)}, "must be a finite number"),
        ({"joints": _joints(parts=[])}, "names parts"),
        ({"joints": _joints(), "pose": 3}, "pose= is a pose's name"),
        ({"poses": [Pose("task")]}, "poses= needs joints="),
        ({"pose": "task"}, "pose= needs joints="),
        ({"joints": [*_joints(), Joint("idler", parts="cable", axis=(0, 1, 0), origin=(0, 0, 0), at=0,
                                        limits=(-1, 1), follows=("pitch", 1))],
              "poses": [Pose("p", idler=0)]}, "its value is derived"),
        # drag_with: only the parent, only slides, not along the same axis
        ({"joints": _slides(parent=None)}, "drag_with names its parent joint"),
        ({"joints": _slides(kind="revolute", origin=(0, 0, 0))}, "drag_with joins two prismatic joints"),
        ({"joints": _slides(axis=(2, 0, 0))}, "not parallel to 'x'"),
        ({"joints": [*_slides(), Joint("flip", parts="cable", axis=(0, 0, 1), origin=(0, 0, 0), at=0, limits=(0, 1),
                                       drag_as="height")]}, "drag_as names one of its ancestor joints"),
    ],
)
def test_a_mistake_raises_naming_it(kwargs, message):
    with pytest.raises(ValueError, match=message.replace("(", r"\(").replace(")", r"\)").replace("*", r"\*")):
        _mechanism(**kwargs)


def test_a_follower_of_a_follower_is_refused():
    joints = [
        *_joints(),
        Joint("idler", parts="cable", axis=(0, 1, 0), origin=(0, 0, 0), at=0, limits=(-1, 1), follows=("pitch", 1)),
        Joint("idler 2", parts="base", axis=(0, 1, 0), origin=(0, 0, 0), at=0, limits=(-1, 1), follows=("idler", 1)),
    ]
    with pytest.raises(ValueError, match="follows another joint itself"):
        _mechanism(joints=joints)
