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
     "pose": name | {joint: value} | null,
     "choices": [{"name", "options", "at", "note"}, ...]}

`follows` is null, `{"joint", "ratio"}`, or for a follower by a function
`{"joint": first leader, "ratio": null, "joints": [leaders], "axes": [[lo, hi,
samples], ...], "values": [...]}`: the function sampled over each leader's
limits, the first leader the slow index.

A **choice** (`Choice`, `show(choices=)`, added 2026-12-19) is an option that
is not a position: the drum inside or outside, which side a motor sits on.
The model is built for its `at`, and unlike a joint the page cannot draw
another option: it shows the choice, tells the server what Felix picked
(`ocp_viewer.current_pose`), and the model's own script builds again. A
model may have choices and no joints; `joints` and `poses` are then empty.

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

import itertools
import math
from dataclasses import dataclass, field
from typing import Any

__all__ = ["Choice", "Joint", "Pose", "check_mechanism", "leaves_named", "resolve_mechanism"]

REVOLUTE = "revolute"
PRISMATIC = "prismatic"
KINDS = (REVOLUTE, PRISMATIC)

# A follower by a function travels as a table: samples per leader, over the
# leader's limits, for one, two and three leaders. The page reads between
# them (linearly), so a sine over 180° is right to 1e-3 of its amplitude with
# two leaders; the table of three is coarse, and four would be too large.
TABLE_SAMPLES = {1: 257, 2: 65, 3: 17}
AS_BUILT_TOLERANCE = 1e-3  # degrees or mm between a follower's `at` and its function as built


# ==============================================================================
# What the agent writes
# ==============================================================================


@dataclass
class Joint:
    """A joint that moves `parts` about (revolute) or along (prismatic) `axis`.

    - `parts`: globs on part names or tree paths, as `see_through=` takes them;
      a group's name takes its whole subtree. A part belongs to at most one
      joint, and one no joint names stays fixed. `[]` for a joint that only
      carries the joints hanging on it by `parent`: a part that slides two
      ways sits on the second of two prismatic joints, the first without parts.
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
    - `follows=(("pitch", "yaw"), function)`: no slider either; its value is
      `function(pitch, yaw)`, the leaders' values in, this joint's value out
      (degrees or mm, not an offset), for motion that is not in proportion
      to one joint: a part held by a constraint whose solution the agent
      knows. One to three leaders. The function runs in Python when `show()`
      is called, over the leaders' limits, and travels as a table the page
      reads between; as built it must give `at`.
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


@dataclass
class Choice:
    """An option that is not a position: one of `options`, the model built for `at`.

    `Choice("drum", ["outside", "inside"], at="outside", note="the shoulder
    drum outside the holder or inside the fork")`. The viewer's Joints panel
    shows a row to pick an option and changes no geometry: the script that
    built the model reads what was picked (`ocp_viewer.current_pose`) and
    builds again, with that option as the next model's `at`.

    - `options`: two or more texts, each once.
    - `at`: the option the model as shown is built for.
    - `note`: what the choice is about, shown on hover.
    """

    name: str
    options: Any
    at: str
    note: str | None = None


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


def _globs(value, what, *, may_be_empty=False) -> list[str]:
    if isinstance(value, str):
        value = [value]
    named = isinstance(value, (list, tuple)) and all(isinstance(p, str) and p for p in value)
    if not named or not (value or may_be_empty):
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
        shape = "(leader, ratio) or (leaders, function)"
        if isinstance(follows, (str, bytes)) or not isinstance(follows, (list, tuple)) or len(follows) != 2:
            raise ValueError(f"{where}: follows must be {shape}, not {follows!r}")
        leader, how = follows
        if callable(how):
            leaders = [leader] if isinstance(leader, str) else leader
            if not isinstance(leaders, (list, tuple)) or not leaders or not all(isinstance(n, str) for n in leaders):
                raise ValueError(f"{where}: follows must be {shape}, the leaders by name, not {follows!r}")
            if len(leaders) > max(TABLE_SAMPLES):
                raise ValueError(f"{where}: a function follows at most {max(TABLE_SAMPLES)} joints, not {len(leaders)}")
            twice = next((n for n in leaders if leaders.count(n) > 1), None)
            if twice is not None:
                raise ValueError(f"{where} follows {twice!r} twice")
            # check_mechanism turns the function into the table, once the leaders are known
            follows = {"joint": leaders[0], "ratio": None, "joints": list(leaders), "function": how}
        else:
            if not isinstance(leader, str):
                raise ValueError(f"{where}: follows names its leader by name, not {leader!r}")
            follows = {"joint": leader, "ratio": _number(how, f"{where}: the follows ratio")}

    return {
        "name": name,
        "kind": joint.kind,
        "parent": _optional_text(joint.parent, f"{where}: parent"),
        "axis": axis,
        "origin": origin,
        "at": at,
        "limits": [lo, hi],
        "limit_notes": notes,
        "parts": _globs(joint.parts, f"{where}: parts", may_be_empty=True),  # check_mechanism: only a parent
        "follows": follows,
        "drag_with": _optional_text(joint.drag_with, f"{where}: drag_with"),
        "drag_as": _optional_text(joint.drag_as, f"{where}: drag_as"),
        "note": _optional_text(joint.note, f"{where}: note"),
    }


def _choices(choices) -> list[dict]:
    """The entries of `show(choices=)`, checked; none for None or an empty list."""
    if isinstance(choices, Choice):
        choices = [choices]
    if choices is not None and not isinstance(choices, (list, tuple)):
        raise ValueError(f"choices= takes a list of Choice(...), not {choices!r}")
    entries: list[dict] = []
    for choice in choices or []:
        if not isinstance(choice, Choice):
            raise ValueError(f"choices= takes Choice(...) entries, not {choice!r}")  # noqa: TRY004 - as for joints
        name = choice.name
        if not isinstance(name, str) or not name:
            raise ValueError(f"a choice's name must be a non-empty string, not {name!r}")
        where = f"choice {name!r}"
        if any(entry["name"] == name for entry in entries):
            raise ValueError(f"two choices are named {name!r}")
        options = choice.options
        # Texts only: an option is what a button says and what a script
        # compares against, and a number would come back from the page as text.
        if isinstance(options, (str, bytes)) or not isinstance(options, (list, tuple)) or not all(
            isinstance(option, str) and option for option in options
        ):
            raise ValueError(f"{where}: options must be a list of non-empty strings, not {options!r}")
        if len(options) < 2:
            raise ValueError(f"{where}: a choice needs two options or more, not {list(options)!r}")
        twice = next((option for option in options if options.count(option) > 1), None)
        if twice is not None:
            raise ValueError(f"{where}: the option {twice!r} is there twice")
        if choice.at not in options:
            raise ValueError(f"{where}: at={choice.at!r} is none of its options {list(options)!r}")
        entries.append(
            {
                "name": name,
                "options": list(options),
                "at": choice.at,
                "note": _optional_text(choice.note, f"{where}: note"),
            }
        )
    return entries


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


def _tabulate(entry, joints) -> None:
    """Replace a follower's function by its table over the leaders' limits (`axes`, `values`)."""
    follows = entry["follows"]
    function = follows.pop("function")
    leaders = [joints[name] for name in follows["joints"]]
    where = f"joint {entry['name']!r}"

    def at(*values) -> float:
        given = ", ".join(f"{leader['name']}={value:g}" for leader, value in zip(leaders, values))
        try:
            value = function(*values)
        except Exception as error:
            raise ValueError(f"{where}: its function failed at {given}: {error!r}") from error
        if hasattr(value, "__float__") and not isinstance(value, (bool, str, bytes)):
            value = float(value)  # a NumPy scalar
        return _number(value, f"{where}: its function must give a finite number at {given}; it")

    built = at(*(leader["at"] for leader in leaders))
    if abs(built - entry["at"]) > AS_BUILT_TOLERANCE:
        given = ", ".join(f"{leader['name']}={leader['at']:g}" for leader in leaders)
        raise ValueError(f"{where}: its function gives {built:g} as built ({given}), not at={entry['at']:g}")
    samples = TABLE_SAMPLES[len(leaders)]
    axes = [[lo, hi, 1 if lo == hi else samples] for lo, hi in (leader["limits"] for leader in leaders)]
    grids = [[lo + (hi - lo) * i / max(n - 1, 1) for i in range(n)] for lo, hi, n in axes]
    follows["axes"] = axes
    # The first leader is the slow index. Six decimals: a nanometre, and a shorter message.
    follows["values"] = [round(at(*point), 6) for point in itertools.product(*grids)]


def check_mechanism(joints, poses=None, pose=None, pose_dependent=None, choices=None) -> dict | None:
    """The `mechanism` of `show(joints=, poses=, pose=, pose_dependent=, choices=)` with its globs unresolved; None
    without joints and choices.

    Raises ValueError for every mistake that does not need the shapes tree.
    A `pose` naming no agent pose is passed on as it is: it may name a
    configuration Felix saved, which only the viewer knows (the caller asks
    it, `show`'s `_check_saved_pose`).
    """
    choice_entries = _choices(choices)
    if joints is None:
        for keyword, value in (("poses", poses), ("pose", pose)):
            if value is not None:
                raise ValueError(f"{keyword}= needs joints= to go with it")
        if not choice_entries:
            if pose_dependent is not None:
                raise ValueError("pose_dependent= needs joints= or choices= to go with it")
            return None
        # Choices alone: nothing moves, but the parts that are right only
        # for the options as built are still ghosted while one waits.
        return {
            "joints": [],
            "poses": [],
            "pose_dependent": [] if pose_dependent is None else _globs(pose_dependent, "pose_dependent="),
            "pose": None,
            "choices": choice_entries,
        }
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
    # One name, one row in the panel: a script reading the pose back would
    # otherwise find "drum" both as a number and as an option.
    for entry in choice_entries:
        if entry["name"] in by_name:
            raise ValueError(f"choice {entry['name']!r}: a joint is named {entry['name']!r} too")

    # Parents and leaders: known, and no chain that comes back to itself
    for entry in entries:
        where = f"joint {entry['name']!r}"
        if entry["parent"] is not None and entry["parent"] not in by_name:
            raise ValueError(f"{where}: there is no parent joint {entry['parent']!r}")
        follows = entry["follows"]
        for name in [] if follows is None else follows.get("joints", [follows["joint"]]):
            leader = by_name.get(name)
            if leader is None:
                raise ValueError(f"{where}: there is no joint {name!r} to follow")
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
        if entry["follows"] is not None and "function" in entry["follows"]:
            _tabulate(entry, by_name)
    # A joint without parts only carries the joints that hang on it
    parents = {entry["parent"] for entry in entries}
    for entry in entries:
        if not entry["parts"] and entry["name"] not in parents:
            raise ValueError(f"joint {entry['name']!r} has no parts and is no joint's parent: it would move nothing")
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
        "choices": choice_entries,
    }


# ==============================================================================
# Resolving the globs, once the shapes tree exists
# ==============================================================================


def leaves_named(shapes: dict, pattern: str, names_node) -> list[str]:
    """The tree paths of the leaves of `shapes` that `pattern` names, or whose group it names, in tree order."""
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


def resolve_mechanism(shapes: dict, mechanism: dict, names_node) -> dict:
    """`mechanism` with every glob replaced by the paths of the leaves of `shapes` it names.

    `names_node(node, pattern)` is how see_through matches (annotations.py),
    so the two keywords name parts alike. A glob naming a group takes the
    leaves under it. A glob that names nothing, and a leaf two joints name,
    raise.
    """

    def resolve(patterns, what) -> list[str]:
        paths: dict[str, None] = {}  # ordered, without repeats
        for pattern in patterns:
            found = leaves_named(shapes, pattern, names_node)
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
