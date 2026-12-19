"""Joints and configurations: an assembly's moving parts, declared once, moved in the viewer.

An agent that builds an assembly with moving parts (the letos lamp's wrist: a
pitch and a yaw joint) used to hard-code each pose in its script and show each
pose as a tab of its own, so Felix saw frozen snapshots. Now it declares the
joints once and the viewer lets Felix move them (`.scratch/viewer-joints/spec.md`,
decided with Felix on 2026-12-19):

    show(parts,
         joints=[Joint("pitch", parts=["yoke*"], axis=(0, 1, 0), origin=(30, 0, 0),
                       at=80, limits=(-40, 136))],
         poses=[Pose("task", pitch=80)], pose="task", pose_dependent=["cable*"])

The model's geometry is the pose where every joint is at its `at` ("as built"),
and every axis is given in the coordinates of the model as shown, so the page
needs no frame bookkeeping: a part on a joint chain `root ... j` is drawn at
`M_root ∘ ... ∘ M_j` applied to its as-built geometry, where `M_j(v)` turns by
`v - at` degrees about the joint's axis through its origin (revolute) or shifts
by `v - at` mm along it (prismatic).

What travels to the page is `mechanism` on the root of the shapes tree, next to
`annotations` (annotations.py), every glob resolved to the tree paths of the
leaves it names:

    {"joints": [{"name", "kind", "parent", "axis", "origin", "at", "limits",
                 "limit_notes", "parts", "follows", "drag_with", "drag_as", "note"}, ...],
     "poses": [{"name", "values", "note"}, ...],
     "pose_dependent": [path, ...],
     "pose": name | {joint: value} | null}

Checked in two steps, so a mistake is found before any tessellating where it
can be: `check_mechanism` takes what the agent wrote (names, parents, limits,
poses) when `show()` is called; `resolve_mechanism` takes the globs to the
shapes tree once it exists, and raises for one that names nothing. Every
mistake is a `ValueError` naming it: an agent's typo would otherwise leave a
part fixed or a slider wrong without a word.

TODO: closed loops (a four-bar, a parallel linkage) need joints that close a
chain back onto another part and a solver (OndselSolver or MuJoCo were the
candidates). The format leaves room for them: a joint list that is not a
tree, and a `loops` entry beside `joints`, are additions, not changes.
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

import math
from dataclasses import dataclass, field
from typing import Any

__all__ = ["Joint", "Pose", "check_mechanism", "resolve_mechanism"]

REVOLUTE = "revolute"
PRISMATIC = "prismatic"
KINDS = (REVOLUTE, PRISMATIC)


# ==============================================================================
# What the agent writes
# ==============================================================================


@dataclass
class Joint:
    """A joint that moves `parts` about (revolute) or along (prismatic) `axis`.

    - `parts`: globs on part names or tree paths, as `see_through=` takes them;
      a group's name takes its whole subtree. A part belongs to at most one
      joint, and one no joint names stays fixed.
    - `axis`, `origin`: the axis as a direction and a point on it, in model
      coordinates as the model is shown. A prismatic joint uses the direction
      only; its `origin` may be None.
    - `at`: the joint's value in the model as built (degrees or mm).
    - `limits`: `(lo, hi)`, which the agent measured; `limit_notes` says why
      each, shown at the slider's ends.
    - `parent`: the joint whose motion this joint's parts also follow.
    - `follows=("pitch", ratio)`: no slider of its own; its offset from `at` is
      `ratio` times the leader's offset from the leader's `at`, then clamped
      to its own limits.
    - `drag_with="x"`: for a prismatic joint whose parent `x` is prismatic on
      another axis: dragging this joint's parts moves both, the grabbed point
      following the mouse in the plane of the two axes (its handle still moves
      this joint alone).
    - `drag_as="y"`: a press on this joint's parts drags (and selects) the
      ancestor joint `y` instead, e.g. a flip turned only from its handle,
      its parts pulled as the slides that carry it.
    """

    name: str
    parts: Any
    axis: Any
    origin: Any
    at: float
    limits: Any
    kind: str = REVOLUTE
    parent: str | None = None
    limit_notes: Any = None
    follows: Any = None
    note: str | None = None
    drag_with: str | None = None
    drag_as: str | None = None


@dataclass
class Pose:
    """A named configuration: joint values by joint name; joints left out stay at their `at`.

    `Pose("task", pitch=80, yaw=40)`; a joint whose name is not a Python
    identifier goes in as `Pose("task", **{"pitch 2": 80})`.
    """

    name: str
    note: str | None = None
    values: dict[str, float] = field(default_factory=dict)

    def __init__(self, name: str, note: str | None = None, **values: float):
        self.name = name
        self.note = note
        self.values = values


# ==============================================================================
# Checking what the agent wrote, before tessellating
# ==============================================================================


def _number(value, what) -> float:
    # bool is an int to Python; `at=True` is a mistake, not 1 degree
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what} must be a finite number, not {value!r}")
    return float(value)


def _vector(value, what) -> list[float]:
    """Three floats from a tuple or a build123d Vector."""
    if hasattr(value, "X") and not callable(value.X):  # build123d Vector, Vertex
        value = (value.X, value.Y, value.Z)
    if isinstance(value, (str, bytes)) or not hasattr(value, "__iter__"):
        raise ValueError(f"{what} must be three numbers, not {value!r}")
    values = list(value)
    if len(values) != 3:
        raise ValueError(f"{what} must be three numbers, not {value!r}")
    return [_number(v, what) for v in values]


def _globs(value, what) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not value or not all(isinstance(p, str) and p for p in value):
        raise ValueError(f"{what} names parts: a name or glob, or a list of them, not {value!r}")
    return list(value)


def _optional_text(value, what) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{what} must be a string or None, not {value!r}")
    return value


def _joint(joint) -> dict:
    """A joint's entry, its globs not yet resolved (`parts` holds them)."""
    if not isinstance(joint, Joint):
        raise ValueError(f"joints= takes Joint(...) entries, not {joint!r}")  # noqa: TRY004 - one kind of error for every mistake in show()'s keywords
    name = joint.name
    if not isinstance(name, str) or not name:
        raise ValueError(f"a joint's name must be a non-empty string, not {name!r}")
    where = f"joint {name!r}"

    if joint.kind not in KINDS:
        raise ValueError(f"{where}: kind must be one of {', '.join(map(repr, KINDS))}, not {joint.kind!r}")
    axis = _vector(joint.axis, f"{where}: axis")
    length = math.sqrt(sum(v * v for v in axis))
    if length < 1e-12:
        raise ValueError(f"{where}: the axis {axis} has no direction (zero length)")
    # Unit length on the wire, so the page reads a prismatic shift as mm along
    # it without normalising, and a revolute one turns about it as given.
    axis = [v / length for v in axis]
    if joint.kind == REVOLUTE or joint.origin is not None:
        origin = _vector(joint.origin, f"{where}: origin")
    else:
        origin = None  # a prismatic joint ignores it

    limits = joint.limits
    if isinstance(limits, (str, bytes)) or not isinstance(limits, (list, tuple)) or len(limits) != 2:
        raise ValueError(f"{where}: limits must be (lo, hi), not {limits!r}")
    lo, hi = _number(limits[0], f"{where}: limits"), _number(limits[1], f"{where}: limits")
    if lo > hi:
        raise ValueError(f"{where}: limits ({lo:g}, {hi:g}) have lo above hi")
    at = _number(joint.at, f"{where}: at")
    if not lo <= at <= hi:
        raise ValueError(f"{where}: at={at:g} is outside its limits ({lo:g}, {hi:g})")

    notes = joint.limit_notes
    if notes is not None:
        if isinstance(notes, (str, bytes)) or not isinstance(notes, (list, tuple)) or len(notes) != 2:
            raise ValueError(f"{where}: limit_notes must be (why lo, why hi), not {notes!r}")
        notes = [_optional_text(n, f"{where}: limit_notes") for n in notes]

    follows = joint.follows
    if follows is not None:
        if isinstance(follows, (str, bytes)) or not isinstance(follows, (list, tuple)) or len(follows) != 2:
            raise ValueError(f"{where}: follows must be (leader, ratio), not {follows!r}")
        leader, ratio = follows
        if not isinstance(leader, str):
            raise ValueError(f"{where}: follows names its leader by name, not {leader!r}")
        follows = {"joint": leader, "ratio": _number(ratio, f"{where}: the follows ratio")}

    return {
        "name": name,
        "kind": joint.kind,
        "parent": _optional_text(joint.parent, f"{where}: parent"),
        "axis": axis,
        "origin": origin,
        "at": at,
        "limits": [lo, hi],
        "limit_notes": notes,
        "parts": _globs(joint.parts, f"{where}: parts"),
        "follows": follows,
        "drag_with": _optional_text(joint.drag_with, f"{where}: drag_with"),
        "drag_as": _optional_text(joint.drag_as, f"{where}: drag_as"),
        "note": _optional_text(joint.note, f"{where}: note"),
    }


def _values(values, joints, where) -> dict[str, float]:
    """A configuration's joint values, checked against the joints: known, with a slider, within limits."""
    if not isinstance(values, dict):
        raise ValueError(f"{where} must be joint values by name, not {values!r}")  # noqa: TRY004 - as above
    out = {}
    for name, value in values.items():
        joint = joints.get(name)
        if joint is None:
            raise ValueError(f"{where}: there is no joint {name!r}")
        if joint["follows"] is not None:
            raise ValueError(
                f"{where}: the joint {name!r} follows {joint['follows']['joint']!r}; its value is derived, not set"
            )
        value = _number(value, f"{where}: {name}")
        lo, hi = joint["limits"]
        if not lo <= value <= hi:
            raise ValueError(f"{where}: {name}={value:g} is outside its limits ({lo:g}, {hi:g})")
        out[name] = value
    return out


def check_mechanism(joints, poses=None, pose=None, pose_dependent=None) -> dict | None:
    """The `mechanism` of `show(joints=, poses=, pose=, pose_dependent=)` with its globs unresolved; None without joints.

    Raises ValueError for every mistake that does not need the shapes tree.
    A `pose` naming no agent pose is passed on as it is: it may name a
    configuration Felix saved, which only the viewer knows (the caller asks
    it, `show`'s `_check_saved_pose`).
    """
    if joints is None:
        for keyword, value in (("poses", poses), ("pose", pose), ("pose_dependent", pose_dependent)):
            if value is not None:
                raise ValueError(f"{keyword}= needs joints= to go with it")
        return None
    if isinstance(joints, Joint):
        joints = [joints]
    if not isinstance(joints, (list, tuple)) or not joints:
        raise ValueError(f"joints= takes a list of Joint(...), not {joints!r}")

    entries = [_joint(joint) for joint in joints]
    by_name: dict[str, dict] = {}
    for entry in entries:
        if entry["name"] in by_name:
            raise ValueError(f"two joints are named {entry['name']!r}")
        by_name[entry["name"]] = entry

    # Parents and leaders: known, and no chain that comes back to itself
    for entry in entries:
        where = f"joint {entry['name']!r}"
        if entry["parent"] is not None and entry["parent"] not in by_name:
            raise ValueError(f"{where}: there is no parent joint {entry['parent']!r}")
        follows = entry["follows"]
        if follows is not None:
            leader = by_name.get(follows["joint"])
            if leader is None:
                raise ValueError(f"{where}: there is no joint {follows['joint']!r} to follow")
            if leader is entry:
                raise ValueError(f"{where} cannot follow itself")
            # One step only, so the page derives a follower from a slider
            # directly. TODO: chains of followers, if a gear train needs them.
            if leader["follows"] is not None:
                raise ValueError(
                    f"{where} follows {leader['name']!r}, which follows another joint itself; follow a joint with a slider"
                )
    for entry in entries:
        proxy = entry["drag_as"]
        if proxy is None:
            continue
        ancestors, ancestor = set(), entry["parent"]
        while ancestor is not None and ancestor != proxy and ancestor not in ancestors:
            ancestors.add(ancestor)
            ancestor = by_name[ancestor]["parent"]
        if ancestor != proxy:
            where = f"joint {entry['name']!r}"
            raise ValueError(f"{where}: drag_as names one of its ancestor joints, not {proxy!r}")
    for entry in entries:
        partner_name = entry["drag_with"]
        if partner_name is None:
            continue
        where = f"joint {entry['name']!r}"
        if partner_name != entry["parent"]:
            raise ValueError(f"{where}: drag_with names its parent joint, not {partner_name!r}")
        partner = by_name[partner_name]
        if entry["kind"] != PRISMATIC or partner["kind"] != PRISMATIC:
            raise ValueError(f"{where}: drag_with joins two prismatic joints")
        a, b = entry["axis"], partner["axis"]
        cross = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        if math.sqrt(sum(v * v for v in cross)) < 1e-6:
            raise ValueError(f"{where}: drag_with needs an axis not parallel to {partner_name!r}'s")
    for entry in entries:
        chain = [entry["name"]]
        parent = entry["parent"]
        while parent is not None:
            if parent in chain:
                raise ValueError(f"the joints' parents form a cycle: {' -> '.join([*chain, parent])}")
            chain.append(parent)
            parent = by_name[parent]["parent"]

    # The agent's poses
    pose_entries = []
    if isinstance(poses, Pose):
        poses = [poses]
    for item in poses or []:
        if not isinstance(item, Pose):
            raise ValueError(f"poses= takes Pose(...) entries, not {item!r}")  # noqa: TRY004 - as above
        if not isinstance(item.name, str) or not item.name:
            raise ValueError(f"a pose's name must be a non-empty string, not {item.name!r}")
        if any(p["name"] == item.name for p in pose_entries):
            raise ValueError(f"two poses are named {item.name!r}")
        pose_entries.append(
            {
                "name": item.name,
                "values": _values(item.values, by_name, f"pose {item.name!r}"),
                "note": _optional_text(item.note, f"pose {item.name!r}: note"),
            }
        )

    # The pose to start in: a name, or values of its own
    if pose is not None and not (isinstance(pose, str) and pose) and not isinstance(pose, dict):
        raise ValueError(f"pose= is a pose's name or joint values by name, not {pose!r}")
    if isinstance(pose, dict):
        pose = _values(pose, by_name, "pose=")

    return {
        "joints": entries,
        "poses": pose_entries,
        "pose_dependent": [] if pose_dependent is None else _globs(pose_dependent, "pose_dependent="),
        "pose": pose,
    }


# ==============================================================================
# Resolving the globs, once the shapes tree exists
# ==============================================================================


def resolve_mechanism(shapes: dict, mechanism: dict, names_node) -> dict:
    """`mechanism` with every glob replaced by the paths of the leaves of `shapes` it names.

    `names_node(node, pattern)` is how see_through matches (annotations.py),
    so the two keywords name parts alike. A glob naming a group takes the
    leaves under it. A glob that names nothing, and a leaf two joints name,
    raise.
    """

    def leaves_named(pattern) -> list[str]:
        found: list[str] = []

        def walk(node, inherited):
            for part in node.get("parts") or []:
                named = inherited or names_node(part, pattern)
                if "parts" in part:
                    walk(part, named)
                elif named:
                    found.append(part["id"])

        walk(shapes, False)
        return found

    def resolve(patterns, what) -> list[str]:
        paths: dict[str, None] = {}  # ordered, without repeats
        for pattern in patterns:
            found = leaves_named(pattern)
            if not found:
                raise ValueError(f"{what}: no part is named {pattern!r}")
            paths.update(dict.fromkeys(found))
        return list(paths)

    owner: dict[str, str] = {}
    joints = []
    for joint in mechanism["joints"]:
        parts = resolve(joint["parts"], f"joint {joint['name']!r}")
        for path in parts:
            if path in owner:
                raise ValueError(f"the part {path!r} is in two joints, {owner[path]!r} and {joint['name']!r}")
            owner[path] = joint["name"]
        joints.append({**joint, "parts": parts})
    return {
        **mechanism,
        "joints": joints,
        "pose_dependent": resolve(mechanism["pose_dependent"], "pose_dependent="),
    }
