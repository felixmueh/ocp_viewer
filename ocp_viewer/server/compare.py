"""Comparing versions: the tab on screen (A) and other tabs' versions (B, C, ...) in one view.

Felix often wants to see two versions of a model against each other; agents
already put them in tabs and in a tab's versions (tabs.py), and the viewer
composes the comparison, so no agent lays it out by hand. Spec:
`.scratch/viewer-compare/spec.md` in the cad_viewer repository.

Compare is a state of the view, not a tab: it is on (a mode) or off (None),
and while it is on, what the page draws for the tab on screen is the composed
scene instead of the tab's own. It follows whatever changes A or a side: a tab
switch, a version step, a show into one of their tabs. The server owns it, as
it owns the tabs, so every open page and a reload show the same comparison.

What is compared:

- A is always the tab on screen, at the version on screen.
- The sides are the pinned versions (`Tabs.pins`, shift-click on a tab), in
  the order they were pinned and lettered B, C, ... in that order; a pin on
  A's own version is left out, since a version compared with itself shows
  nothing.
- Without such a pin the side is the baseline: the version before the one on
  screen in A's tab. A tab with one version, a file tab, or the oldest version
  on screen has none, and compare says so instead of drawing.

The modes: `side` (side by side) puts A where it is and the sides in a row
along +X, each labelled. It is composed here, in the server, from the
versions' model messages, so it needs nothing from the renderer: the sides'
shape trees become groups of one model, moved along X, and the labels are the
fork's `labels=` annotations. `split` puts A and B, the first side, as two
groups of one model at the same place; the page tells the renderer which group
to draw on which side of its divider (three-cad-viewer's `Viewer.setSplit`).
The later modes (overlay, diff) extend `MODES` and `_compose`.

Swap exchanges A and B in the mode on screen (`Comparison.swapped`): which
side of the split each is on, and for the later modes which is solid or which
way the diff reads. A mode says what swap does in it (`Mode.swap`): the page
swaps split's sides by itself, from the `tabs` message, without a new scene.

The camera: entering side by side fits the view to the row, and leaving it
restores the page's camera from before. The other modes keep the camera
(`Mode.keeps_camera`), as stepping versions does, and so does everything that
happens within compare, so a camera kept within compare still frames A, which
stays where it is.

Lazy and cached: a mode's scene is composed only when it is drawn, then kept
for that set of versions, so stepping back and forth between two versions does
not compose either again.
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

import copy
from dataclasses import dataclass

import orjson

from .scene import Scene
from .tabs import Tab

# What swap does in a mode (`Mode.swap`): the page draws the swapped sides by
# itself, from the `tabs` message; or the mode's scene is composed again.
SWAP_IN_PAGE = "page"
SWAP_IN_SCENE = "scene"


@dataclass(frozen=True)
class Mode:
    """How a compare mode behaves, besides what it draws."""

    # Whether turning it on keeps the page's camera; otherwise it fits the
    # view to what it draws, and leaving it restores the camera from before.
    keeps_camera: bool
    # What swap does in it: SWAP_IN_PAGE, SWAP_IN_SCENE, or None for nothing.
    swap: str | None = None


SIDE = "side"
SPLIT = "split"
# The modes in the order the toolbar shows them; each later mode adds itself.
MODES = {
    SIDE: Mode(keeps_camera=False),
    SPLIT: Mode(keeps_camera=True, swap=SWAP_IN_PAGE),
}

NO_BASELINE = "no baseline: shift-click a tab"
NOTHING_ON_SCREEN = "nothing on screen"

# The gap between two sides of the row, as a share of the widest side's width.
ROW_GAP = 0.25
# The gap when every side is flat in X (a sketch in the YZ plane), in mm.
MIN_GAP = 1.0

# Where a side's label plate goes from the top of the side, in screen pixels (x, y up).
LABEL_LEADER = [0.0, 40.0]

# The composed scenes kept; a few, so that flipping between versions finds them.
MAX_CACHED = 8


@dataclass
class Side:
    """One version in the comparison: a tab, the index of its version, and its letter."""

    tab: Tab
    index: int
    letter: str

    @property
    def version(self):
        return self.tab.versions[self.index]


class Comparison:
    """Whether compare is on and in which mode, the camera to return to, and the composed scenes."""

    def __init__(self):
        self.mode = None
        # Whether A and B are swapped in the mode on screen; compare off
        # forgets it.
        self.swapped = False
        # The page's camera when compare went on, which leaving it restores.
        self.camera_before = None
        # (mode, the scenes of A and the sides) -> the composed Scene. The key
        # holds the Scene objects, compared by identity: a plain show replaces
        # a version's scene with a new object, so the key moves with it.
        self._cache = {}

    # -- what is compared ------------------------------------------------------

    def sides(self, tabs):
        """(A, the sides): A as a `Side` lettered "A", or None with nothing on screen; the sides in order."""
        tab = tabs.active_tab()
        if tab is None:
            return None, []
        a = Side(tab, tab.version_index, "A")
        pinned = [
            Side(tabs.get(name), tabs.get(name).versions.index(version), tabs.pin_letter(name))
            for name, version in tabs.pins
            if version is not a.version
        ]
        if pinned:
            return a, pinned
        if a.index > 0:
            return a, [Side(tab, a.index - 1, "B")]
        return a, []

    def label(self, side, a):
        """What the toolbar and the label over the side call it: `B main 2/3`.

        The version only when the tab has several, the project only when it is
        not A's.
        """
        tab = side.tab
        name = tab.label()
        if side is not a and tab.project != a.tab.project:
            name = f"{tab.project}: {name}"
        if len(tab.versions) > 1:
            name += f" {side.index + 1}/{len(tab.versions)}"
        return f"{side.letter} {name}"

    def why_not(self, tabs):
        """{mode: None when it can be drawn, else why not}, for the toolbar."""
        a, sides = self.sides(tabs)
        reason = NOTHING_ON_SCREEN if a is None else (NO_BASELINE if not sides else None)
        return {mode: reason for mode in MODES}

    def describe(self, tabs):
        """The `compare` entry of the `tabs` message."""
        a, sides = self.sides(tabs)
        return {
            "mode": self.mode,
            "a": None if a is None else self._side_entry(a, a),
            "sides": [{**self._side_entry(side, a), "letter": side.letter} for side in sides],
            "swapped": self.swapped,
            "modes": self.why_not(tabs),
            # The modes being computed in the background; none yet (diff will).
            "busy": [],
        }

    def _side_entry(self, side, a):
        """A side in the `compare` entry; `path` is the id of its group in the composed scene, if the mode draws it."""
        label = self.label(side, a)
        return {"id": side.tab.name, "index": side.index, "label": label, "path": group_path(label)}

    # -- what the page draws ----------------------------------------------------

    def key(self, tabs):
        """What the page draws while compare is on: the mode, and the scenes and labels of A and the sides.

        The Scene objects, compared by identity: a show into a version
        replaces its scene with a new object, so a show into A's tab or a
        pinned one moves the key, and a show into any other tab does not.
        The labels, since a new version in a pinned tab renames its side
        (`2/2` becomes `2/3`), and an unpin re-letters the pins after it.
        """
        a, sides = self.sides(tabs)
        everyone = [a, *sides] if a is not None else []
        swapped = self.mode is not None and MODES[self.mode].swap == SWAP_IN_SCENE and self.swapped
        return (
            self.mode,
            swapped,
            *(side.version.scene for side in everyone),
            *(self.label(side, a) for side in everyone),
        )

    def scene(self, tabs):
        """The Scene the page draws while compare is on: the composed one, else A's own; None with no tab."""
        a, sides = self.sides(tabs)
        if a is None:
            return None
        if not sides:
            # Nothing to compare A with: A alone, as without compare. The
            # toolbar says why.
            return a.version.scene
        return self._composed(tabs, a, sides)[0]

    def backend(self, tabs):
        """The measure tools' model for the composed scene on screen, or None when none is composed.

        The page's selections carry the composed scene's ids, so the backend
        models of its versions are put together the same way: each under its
        group's path, each leaf moved along X as its group is. A version whose
        backend model has not arrived (it follows its model message) is left
        out, and its side cannot be measured until it comes. Put together on
        each call rather than cached, for that reason; loading it into the
        backend, which rebuilds every B-rep, costs more anyway.
        """
        a, sides = self.sides(tabs)
        if a is None or not sides:
            return None
        parts = []
        for version, path, offset in self._composed(tabs, a, sides)[1]:
            if version.backend is None:
                continue
            model = orjson.loads(version.backend)["model"]
            _rebase(model, path, 0)
            if offset:
                _move_leaves(model, offset)
            parts.append(model)
        return {"id": "/compare", "parts": parts} if parts else None

    def draws_backend(self, tabs, payload):
        """Whether the backend message `payload` belongs to a version in the composed scene on screen.

        By identity: `Tabs.take_backend` keeps the payload in its version.
        """
        a, sides = self.sides(tabs)
        if self.mode is None or a is None or not sides:
            return False
        return any(version.backend is payload for version, _path, _offset in self._composed(tabs, a, sides)[1])

    def _composed(self, tabs, a, sides):
        """(the composed Scene, its groups as (Version, path, x offset)), from the cache or composed now."""
        key = self.key(tabs)
        composed = self._cache.get(key)
        if composed is None:
            composed = self._compose(a, sides)
            if len(self._cache) >= MAX_CACHED:
                del self._cache[next(iter(self._cache))]
            self._cache[key] = composed
        return composed

    def _compose(self, a, sides):
        """The scene of the mode on screen, as a model message in a Scene of its own, and its groups."""
        # Split shows A and the first side only; side by side all of them.
        everyone = [a, sides[0]] if self.mode == SPLIT else [a, *sides]
        messages = [side.version.scene.model() for side in everyone]
        if any(message is None for message in messages):
            # A side was cleared: nothing to lay out but A.
            return a.version.scene, []
        labels = [self.label(side, a) for side in everyone]
        composed = split(messages, labels) if self.mode == SPLIT else side_by_side(messages, labels)
        scene = Scene()
        scene.take_data(orjson.dumps(composed).decode("utf-8"), composed)
        groups = [
            (side.version, group["id"], group["loc"][0][0])
            for side, group in zip(everyone, composed["data"]["shapes"]["parts"])
        ]
        return scene, groups


def group_path(label):
    """The id of a side's group in a composed scene: under `/compare`, named by its label.

    The renderer's tree joins the names of a part's groups with "/" into its
    path, so a name must not hold one: `2/3` becomes `2∕3`, with the division
    slash, which reads the same.
    """
    return "/compare/" + label.replace("/", "\u2215")


# ==============================================================================
# Side by side: the versions' shape trees as groups of one model, in a row
# ==============================================================================


def side_by_side(messages, labels):
    """One model message with the models of `messages` in a row along +X, each labelled.

    The first stays where it is. Each next one starts a gap after the one
    before ends, by the bounding boxes the shows computed, so the row reads
    left to right in the order of the sides. Every model keeps its own place
    in Y and Z, so a part's height can be compared along the row.
    """
    boxes = [_box(message) for message in messages]
    widest = max(box["xmax"] - box["xmin"] for box in boxes)
    gap = ROW_GAP * widest if widest > 0 else MIN_GAP
    offsets = [0.0]
    for before, box, offset in zip(boxes, boxes[1:], offsets):
        offsets.append(before["xmax"] + offset + gap - box["xmin"])

    merged = _merge(messages, labels, offsets)
    annotations = {"labels": []}
    for position, (message, box, offset, label) in enumerate(zip(messages, boxes, offsets, labels)):
        _move_annotations(message["data"]["shapes"].get("annotations"), offset, annotations, first=position == 0)
        annotations["labels"].append(
            {
                "at": [offset + (box["xmin"] + box["xmax"]) / 2, (box["ymin"] + box["ymax"]) / 2, box["zmax"]],
                "text": label,
                # Straight up, in screen pixels: the plate floats over the
                # side instead of covering its top.
                "leader": LABEL_LEADER,
            }
        )
    merged["data"]["shapes"]["annotations"] = annotations
    merged["config"]["resetCamera"] = "reset"
    return merged


# ==============================================================================
# Split: A and B as groups of one model at the same place
# ==============================================================================


def split(messages, labels):
    """One model message with A's and B's models at the same place, as the groups the page splits.

    Nothing is moved: the page draws A's group on one side of its divider and
    B's on the other, through one camera, so a part that moved shows as a jump
    at the divider. The labels are the divider's, not the model's.
    The annotations are A's only, which are A's to keep where they are; B's
    would land over A's side.
    """
    merged = _merge(messages, labels, [0.0] * len(messages))
    a_annotations = messages[0]["data"]["shapes"].get("annotations")
    if a_annotations:
        merged["data"]["shapes"]["annotations"] = a_annotations
    # The camera stays where the page has it (sockets._compare sends the
    # scene with KEEP); a page that opens later gets a reset, as for any kept show.
    merged["config"]["resetCamera"] = "keep"
    return merged


# ==============================================================================
# Composing: several models' shape trees as groups of one model
# ==============================================================================


def _merge(messages, labels, offsets):
    """One model message whose groups are the models of `messages`, each moved along X by its offset.

    Each group is named by its side's label and its ids rebased under
    `group_path(label)`, so two versions with the same part names stay apart
    in the renderer's tree; the instances of all sides are one list, so each
    group's references move past the instances before it. The bounding box
    covers every group where it is. The rest of the message, config included,
    is the first model's, without annotations.
    """
    boxes = [_box(message) for message in messages]
    instances = []
    groups = []
    for message, offset, label in zip(messages, offsets, labels):
        data = message["data"]
        group = copy.deepcopy(data["shapes"])
        path = group_path(label)
        _rebase(group, path, len(instances))
        for key in ("version", "scene", "project", "new_version", "annotations", "bb"):
            group.pop(key, None)
        group["name"] = path.rsplit("/", 1)[1]
        group["loc"] = [[offset, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
        groups.append(group)
        instances.extend(data.get("instances") or [])

    first = messages[0]
    shapes = {
        "version": first["data"]["shapes"].get("version", 3),
        "parts": groups,
        "loc": None,
        "name": "compare",
        "id": "/compare",
        "normal_len": first["data"]["shapes"].get("normal_len", 0),
        "bb": {
            **{
                f"x{end}": pick(box[f"x{end}"] + offset for box, offset in zip(boxes, offsets))
                for end, pick in (("min", min), ("max", max))
            },
            **{
                f"{axis}{end}": pick(box[f"{axis}{end}"] for box in boxes)
                for axis in "yz"
                for end, pick in (("min", min), ("max", max))
            },
        },
    }
    config = dict(first.get("config", {}))
    return {**first, "data": {**first["data"], "instances": instances, "shapes": shapes}, "config": config}


def _box(message):
    """The model's bounding box, with every key; a box the show left out counts as a point at the origin."""
    box = message["data"]["shapes"].get("bb") or {}
    return {key: float(box.get(key, 0.0)) for key in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")}


def _rebase(node, new_id, ref_offset):
    """Give `node` and its parts ids under `new_id`, and point their shapes past the instances before them.

    The renderer's tree finds a part by its id, a path of the names down to
    it, so two sides with the same part names need ids of their own; and the
    instances of all sides are one list, so a reference moves by the count of
    the sides' instances before it.
    """
    old_id = node.get("id", "")
    for part in node.get("parts") or []:
        part_id = part.get("id", "")
        part_new = new_id + part_id[len(old_id) :] if part_id.startswith(old_id) else f"{new_id}/{part.get('name')}"
        if "parts" in part:
            _rebase(part, part_new, ref_offset)
            continue
        part["id"] = part_new
        shape = part.get("shape")
        if isinstance(shape, dict) and isinstance(shape.get("ref"), int):
            part["shape"] = {**shape, "ref": shape["ref"] + ref_offset}
    node["id"] = new_id


def _move_leaves(model, offset):
    """Move every leaf of a backend model along X; its `loc` is already where the leaf is in the world."""
    for part in model.get("parts") or []:
        if "parts" in part:
            _move_leaves(part, offset)
            continue
        position, rotation = part.get("loc") or ([0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0])
        part["loc"] = [[position[0] + offset, *position[1:]], rotation]


def _move_annotations(source, offset, into, first):
    """Add the annotations a side was shown with, moved along X with it.

    The caption and the scale bar are one per view: A's.
    """
    if not source:
        return
    for dim in source.get("dims") or []:
        moved = {**dim, "a": _moved(dim["a"], offset), "b": _moved(dim["b"], offset)}
        into.setdefault("dims", []).append(moved)
    for label in source.get("labels") or []:
        moved = {**label, "at": _moved(label["at"], offset)}
        # A leader to a model point moves too; one in screen pixels (dx, dy) does not.
        if isinstance(label.get("leader"), list) and len(label["leader"]) == 3:
            moved["leader"] = _moved(label["leader"], offset)
        into["labels"].append(moved)
    for edge in source.get("edges") or []:
        into.setdefault("edges", []).append({**edge, "segments": _moved_flat(edge["segments"], offset)})
    for face in source.get("faces") or []:
        into.setdefault("faces", []).append({**face, "vertices": _moved_flat(face["vertices"], offset)})
    if first:
        for key in ("caption", "scale_bar", "text_scale"):
            if key in source:
                into[key] = source[key]


def _moved(point, offset):
    return [point[0] + offset, *point[1:]]


def _moved_flat(values, offset):
    """A flat list of x, y, z, x, y, z, ... moved along X."""
    return [value + offset if i % 3 == 0 else value for i, value in enumerate(values)]
