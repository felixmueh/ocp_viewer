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
`overlay` (edges overlay) puts A and B at the same place too, A solid and of B
its edges only, in one colour (the leaves' `edge_color`, which three-cad-viewer
draws over other edges, and as feature edges on a mesh, which has none).
`diff` (boolean diff) draws what only A has green (added, A being usually
the newest), what only B has red (removed) and what both have grey, from
booleans on the versions' B-reps, which take seconds and so run in a worker
process (diff.py) while A stays on screen. It pairs the versions' parts and
draws a part that only moved in a blue tint at A's place, B's place as blue
edges, with a label; its shape changes switch (`Comparison.changes_shown`)
draws changed parts grey, so that only the moves stand out. Its animate
switch (`Comparison.animating`) has every page glide the moved parts from
their old place to their new one and back, until it is turned off; the page
moves what it has (the `moves` of the `compare` entry), so nothing is drawn
again.

Swap exchanges A and B in the mode on screen (`Comparison.swapped`): which
side of the split each is on, which is solid in the overlay, which way the
diff reads. A mode says what swap does in it (`Mode.swap`): the page swaps
split's sides by itself, from the `tabs` message, without a new scene; the
overlay is composed again, with B solid and A's edges over it, and the diff
drawn again from the same booleans, its cuts' colours the other way round.

The joints: in the modes that compose the versions' models (all but the diff,
whose booleans are of the versions as built), the composed model carries the
sides' joints as one set of sliders (`_joints_together`), so one slider moves
the joint of that name on every side, and two versions are compared in any
pose, not only as built. The pose is A's tab's, before and after compare too.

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
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple

import orjson

from .diff import DiffResult, Worker
from .diff import legend as diff_legend
from .scene import CAMERA_KEYS, KEEP, Scene
from .tabs import Tab


class Swap(Enum):
    """What swap does in a mode (`Mode.swap`)."""

    # Nothing: the mode has no two sides to exchange (side by side).
    NOTHING = "nothing"
    # The page draws the sides the other way round by itself, from the `tabs`
    # message, without a new scene (split).
    IN_PAGE = "page"
    # The mode's scene is composed again, the other way round (the overlay,
    # the diff).
    IN_SCENE = "scene"


@dataclass(frozen=True)
class Mode:
    """How a compare mode behaves: its camera, its swap, and how its scene is made."""

    # Whether turning it on keeps the page's camera; otherwise it fits the
    # view to what it draws, and leaving it restores the camera from before.
    keeps_camera: bool
    swap: Swap
    # Composes its scene from the model messages of A and the sides it draws,
    # A's first, their labels, and whether A and B are swapped: a model
    # message. None for a mode made from the versions' B-reps in the worker
    # process instead (the diff), which needs a B-rep on either side.
    compose: Callable[[list, list, bool], dict] | None = None
    # Whether it draws every side (side by side), or A and B, the first.
    every_side: bool = False
    # What its colours mean, for the toolbar, from A's and B's letters and
    # whether they are swapped: [{"color", "style": "fill" | "line",
    # "text"}]. None for a mode whose colours are the versions' own, and
    # for the diff, whose legend depends on what it found (`diff.legend`).
    legend: Callable[[str, str, bool], list] | None = None

    @property
    def from_breps(self):
        return self.compose is None


class DrawnDiff(NamedTuple):
    """The diff as it is drawn for one look (`Comparison._drawn_diff`)."""

    # The model message the page draws.
    scene: Scene
    # The measure tools' model for it.
    measured: dict
    # The moves the page animates (`diff.DiffResult.drawn`).
    moves: list


SIDE = "side"
SPLIT = "split"
OVERLAY = "overlay"
DIFF = "diff"
# The modes in the order the toolbar shows them. The composing functions are
# defined further down, past the comparison that uses them.
MODES = {
    SIDE: Mode(
        keeps_camera=False,
        swap=Swap.NOTHING,
        compose=lambda messages, labels, _swapped: side_by_side(messages, labels),
        every_side=True,
    ),
    SPLIT: Mode(
        keeps_camera=True,
        swap=Swap.IN_PAGE,
        compose=lambda messages, labels, _swapped: split(messages, labels),
    ),
    OVERLAY: Mode(
        keeps_camera=True,
        swap=Swap.IN_SCENE,
        compose=lambda messages, labels, swapped: overlay(messages, labels, solid=1 if swapped else 0),
        legend=lambda a, b, swapped: [
            {"color": OVERLAY_EDGE_COLOR, "style": "line", "text": f"edges of {a if swapped else b}"}
        ],
    ),
    DIFF: Mode(keeps_camera=True, swap=Swap.IN_SCENE),
}

NO_BASELINE = "no baseline: shift-click a tab"
NOTHING_ON_SCREEN = "nothing on screen"
# An STL, 3MF or GLB file is triangles, which OCCT's booleans cannot take; a
# show sends a B-rep, and so does a STEP file tab.
NEEDS_BREP = "diff needs B-rep (STEP or a shown model)"

# The gap between two sides of the row, as a share of the widest side's width.
ROW_GAP = 0.25
# The gap when every side is flat in X (a sketch in the YZ plane), in mm.
MIN_GAP = 1.0

# Where a side's label plate goes from the top of the side, in screen pixels (x, y up).
LABEL_LEADER = [0.0, 40.0]

# The colour of the edges the overlay draws over the solid side: a clear blue,
# apart from the default part colours and the black or grey edges.
OVERLAY_EDGE_COLOR = "#0073ff"

# Where split's divider starts, as a share of the view's width.
SPLIT_MIDDLE = 0.5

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

    def label(self, a):
        """What the toolbar and the label over the side call it, next to A: `B main 2/3`.

        The version only when the tab has several, the project only when it is
        not A's.
        """
        name = self.tab.label()
        if self is not a and self.tab.project != a.tab.project:
            name = f"{self.tab.project}: {name}"
        if len(self.tab.versions) > 1:
            name += f" {self.index + 1}/{len(self.tab.versions)}"
        return f"{self.letter} {name}"

    @property
    def has_brep(self):
        """Whether the diff can read it. One without a B-rep may be one whose model has just
        arrived, its B-rep still on the way: the toolbar is sent again when it is there
        (sockets._backend)."""
        return not self.tab.holds_mesh and self.version.backend is not None


@dataclass
class Lineup:
    """What is compared now: A, and the sides in order (B, C, ...)."""

    a: Side
    sides: list[Side]

    @property
    def b(self):
        """The side the two-sided modes compare A with; None without one."""
        return self.sides[0] if self.sides else None


class Comparison:
    """Whether compare is on and in which mode, the camera to return to, and the composed scenes."""

    def __init__(self):
        # The mode on screen, a key of MODES, or None with compare off.
        self.mode: str | None = None
        # Whether A and B are swapped in the mode on screen; compare off
        # forgets it.
        self.swapped = False
        # Where split's divider is, as a share of the view's width from its
        # left edge: the page drags it and says where it left it, and every
        # page and a reload draw it there. Kept while split stays on.
        self.divider = SPLIT_MIDDLE
        # Whether the diff draws changed parts' red and green; without, they
        # are grey as identical ones, so that only moves stand out. Every
        # page draws the same; compare off forgets it.
        self.changes_shown = True
        # Whether the pages animate the diff's moves, in a loop; only in the
        # diff, so leaving it, to off or to another mode, stops it.
        self.animating = False
        # The page's camera when a mode that fits the view went on, which
        # leaving it restores.
        self._camera_before = None
        # drawn_identity -> (the composed Scene, its groups). The key holds
        # the Scene objects, compared by identity: a plain show replaces a
        # version's scene with a new object, so the key moves with it.
        self._composed_scenes = {}
        # The diffs, by the pair of backend messages, in either order
        # (`_diff_key`): one result serves A and B both ways round, and swap
        # only recolours it. Keyed on the B-rep, not the version: a plain
        # show replaces the newest version's model in place, and a version's
        # B-rep arrives after its model (`Tabs.take_data` forgets the old one
        # meanwhile). A failure is kept too, so that a pair that kills the
        # worker is not tried again on every redraw. Up to `MAX_CACHED`,
        # B-reps included.
        self._diffs: dict[frozenset[str], DiffResult] = {}
        # The keys of the diffs being computed, in the worker process.
        self._computing: set[frozenset[str]] = set()
        # The diffs as drawn, (Scene, measure model), by A's and B's backend
        # messages, letters and the swap: the same Scene object for as long as
        # what it draws stays, which is how the server tells that the scene on
        # screen changed.
        self._drawn_diffs = {}
        self._worker = Worker()

    # -- what is compared ------------------------------------------------------

    def lineup(self, tabs):
        """A, lettered "A", and the sides in order; None with nothing on screen."""
        tab = tabs.active_tab()
        if tab is None:
            return None
        a = Side(tab, tab.version_index, "A")
        pinned = [
            Side(tabs.get(name), tabs.get(name).versions.index(version), tabs.pin_letter(name))
            for name, version in tabs.pins
            if version is not a.version
        ]
        if pinned:
            return Lineup(a, pinned)
        if a.index > 0:
            return Lineup(a, [Side(tab, a.index - 1, "B")])
        return Lineup(a, [])

    def why_not(self, tabs):
        """{mode: None when it can be drawn, else why not}, for the toolbar."""
        lineup = self.lineup(tabs)
        reason = NOTHING_ON_SCREEN if lineup is None else (NO_BASELINE if lineup.b is None else None)
        reasons = {name: reason for name in MODES}
        if reason is None:
            for name, mode in MODES.items():
                if mode.from_breps:
                    reasons[name] = self._why_no_diff(lineup)
        return reasons

    def describe(self, tabs):
        """The `compare` entry of the `tabs` message."""
        lineup = self.lineup(tabs)
        a = lineup.a if lineup is not None else None
        computing = lineup is not None and lineup.b is not None and self._diff_key(lineup) in self._computing
        return {
            "mode": self.mode,
            "a": None if a is None else _side_entry(a, a),
            "sides": [{**_side_entry(side, a), "letter": side.letter} for side in lineup.sides] if lineup else [],
            "swapped": self.swapped,
            "divider": self.divider,
            "modes": self.why_not(tabs),
            # The modes in which swap does something, which the toolbar
            # offers it in.
            "swaps": [name for name, mode in MODES.items() if mode.swap is not Swap.NOTHING],
            # The modes being computed in the background for what is compared
            # now, whichever mode is on screen: the diff's button spins.
            "busy": [name for name, mode in MODES.items() if mode.from_breps] if computing else [],
            "legend": self._legend(tabs, lineup),
            "changes": self.changes_shown,
            "animate": self.animating,
            # The moves the diff on screen draws, for the page to animate
            # (`diff.DiffResult.drawn`); none in another mode, or while the
            # diff is computed.
            "moves": self._moves(tabs, lineup),
        }

    def _mode_comparing(self, tabs, lineup):
        """The mode on screen while it draws A against B; None while A is drawn alone, and the toolbar says why."""
        if self.mode is None or lineup is None or lineup.b is None or self.why_not(tabs)[self.mode] is not None:
            return None
        return MODES[self.mode]

    def _moves(self, tabs, lineup):
        mode = self._mode_comparing(tabs, lineup)
        if mode is None or not mode.from_breps:
            return []
        drawn = self._drawn_diff(lineup)
        return [] if drawn is None else drawn.moves

    def _legend(self, tabs, lineup):
        """What the colours on screen mean, while the mode on screen draws its own (`Mode.legend`)."""
        mode = self._mode_comparing(tabs, lineup)
        if mode is None:
            return []
        if mode.from_breps:
            drawn = self._drawn_diff(lineup)
            # A is on screen, in its own colours, while its diff is computed.
            if drawn is None:
                return []
            return diff_legend(lineup.a.letter, lineup.b.letter, self.swapped, moved=bool(drawn.moves))
        return [] if mode.legend is None else mode.legend(lineup.a.letter, lineup.b.letter, self.swapped)

    def stop(self):
        """End the diff's worker process, for a server that stops."""
        self._worker.stop()

    # -- what the page asks -----------------------------------------------------

    def switch(self, mode, page_camera):
        """Turn compare on in `mode`, or off with None; where the page's camera goes.

        KEEP for a mode that keeps the camera; None, the fit the composed
        scene asks for, on entering one that fits the view (side by side),
        which remembers `page_camera`; that camera again on leaving it, to
        off or to another mode. Off forgets a swap; leaving split, the place
        of its divider.
        """
        leaving_fit = self.mode is not None and not MODES[self.mode].keeps_camera
        entering_fit = mode is not None and not MODES[mode].keeps_camera
        if entering_fit:
            if not leaving_fit:
                self._camera_before = page_camera
            camera = None
        elif leaving_fit:
            camera, self._camera_before = self._camera_before, None
        else:
            camera = KEEP
        self.mode = mode
        if mode is None:
            self.swapped = False
            self.changes_shown = True
        if mode != SPLIT:
            self.divider = SPLIT_MIDDLE
        if mode != DIFF:
            self.animating = False
        return camera

    def swap(self):
        """Swap A and B in the mode on screen, or swap them back; nothing with compare off."""
        if self.mode is not None:
            self.swapped = not self.swapped

    def show_changes(self, shown):
        """Draw the diff's changed parts with their red and green, or grey as identical ones."""
        self.changes_shown = bool(shown)

    def animate(self, on):
        """Animate the diff's moves on every page, or stop; nothing outside the diff.

        Whether it has moves to animate is the page's to show: a version step
        may bring them back, and the loop with them.
        """
        self.animating = bool(on) and self.mode == DIFF

    def move_divider(self, position):
        """Put split's divider at `position`, a share of the view's width, kept within the view."""
        self.divider = min(1.0, max(0.0, float(position)))

    # -- what the page draws ----------------------------------------------------

    def drawn_identity(self, tabs):
        """What the page draws while compare is on: the mode, and the scenes and labels of A and the sides.

        The Scene objects, compared by identity: a show into a version
        replaces its scene with a new object, so a show into A's tab or a
        pinned one changes it, and a show into any other tab does not.
        The labels, since a new version in a pinned tab renames its side
        (`2/2` becomes `2/3`), and an unpin re-letters the pins after it.
        The swap, in a mode whose scene it changes.
        """
        lineup = self.lineup(tabs)
        everyone = [lineup.a, *lineup.sides] if lineup is not None else []
        swapped = self.mode is not None and MODES[self.mode].swap is Swap.IN_SCENE and self.swapped
        return (
            self.mode,
            swapped,
            *(side.version.scene for side in everyone),
            *(side.label(lineup.a) for side in everyone),
        )

    def scene(self, tabs, ready=None):
        """The Scene the page draws while compare is on: the composed one, else A's own; None with no tab.

        A diff that is not computed yet is started, and A is drawn meanwhile;
        `ready(apply)` is called from another thread when it is done, and
        must call `apply()`, which stores the result, under the lock it holds
        around this call (the server's scene lock).
        """
        lineup = self.lineup(tabs)
        if lineup is None:
            return None
        if self.mode is None or self.why_not(tabs)[self.mode] is not None:
            # Nothing to compare A with, or not in this mode: A alone, as
            # without compare. The toolbar says why.
            return lineup.a.version.scene
        if MODES[self.mode].from_breps:
            drawn = self._drawn_diff(lineup, ready)
            return lineup.a.version.scene if drawn is None else drawn.scene
        return self._composed(tabs, lineup)[0]

    def backend(self, tabs):
        """The measure tools' model for the composed scene on screen, or None when none is composed.

        The page's selections carry the composed scene's ids, so the backend
        models of its versions are put together the same way: each under its
        group's path, each leaf moved along X as its group is. A version whose
        backend model has not arrived (it follows its model message) is left
        out, and its side cannot be measured until it comes. Put together on
        each call rather than cached, for that reason; loading it into the
        backend, which rebuilds every B-rep, costs more anyway.

        The diff has a model of its own, which the worker made with it; while
        it is computed, A is drawn, and measured as A (None here).
        """
        lineup = self.lineup(tabs)
        if self.mode is None or lineup is None or lineup.b is None:
            return None
        if MODES[self.mode].from_breps:
            drawn = self._drawn_diff(lineup)
            return None if drawn is None else drawn.measured
        parts = []
        for version, path, offset in self._composed(tabs, lineup)[1]:
            model = version.backend_model()
            if model is None:
                continue
            _rebase(model, path, 0)
            if offset:
                _move_leaves(model, offset)
            parts.append(model)
        return {"id": "/compare", "parts": parts} if parts else None

    def draws_backend(self, tabs, payload):
        """Whether the backend message `payload` belongs to a version in the composed scene on screen.

        By identity: `Tabs.take_backend` keeps the payload in its version.
        """
        lineup = self.lineup(tabs)
        if self.mode is None or MODES[self.mode].from_breps or lineup is None or lineup.b is None:
            return False
        return any(version.backend is payload for version, _path, _offset in self._composed(tabs, lineup)[1])

    def _composed(self, tabs, lineup):
        """(the composed Scene, its groups as (Version, path, x offset)), from the cache or composed now."""
        identity = self.drawn_identity(tabs)
        composed = self._composed_scenes.get(identity)
        if composed is None:
            composed = self._compose(lineup)
            _keep(self._composed_scenes, identity, composed)
        return composed

    def _compose(self, lineup):
        """The scene of the mode on screen, as a model message in a Scene of its own, and its groups."""
        assert self.mode is not None, "composed only while compare is on"
        mode = MODES[self.mode]
        drawn = [lineup.a, *lineup.sides] if mode.every_side else [lineup.a, lineup.b]
        messages = [side.version.scene.model() for side in drawn]
        if any(message is None for message in messages):
            # A side was cleared: nothing to lay out but A.
            return lineup.a.version.scene, []
        labels = [side.label(lineup.a) for side in drawn]
        assert mode.compose is not None, "a mode made from B-reps is drawn by _drawn_diff"
        composed = mode.compose(messages, labels, self.swapped)
        scene = Scene()
        scene.take_data(orjson.dumps(composed).decode("utf-8"), composed)
        groups = [
            (side.version, group["id"], group["loc"][0][0])
            for side, group in zip(drawn, composed["data"]["shapes"]["parts"])
        ]
        return scene, groups

    # -- the boolean diff ---------------------------------------------------------

    def _diff_key(self, lineup):
        return frozenset((lineup.a.version.backend, lineup.b.version.backend))

    def _why_no_diff(self, lineup):
        if not (lineup.a.has_brep and lineup.b.has_brep):
            return NEEDS_BREP
        result = self._diffs.get(self._diff_key(lineup))
        return None if result is None else result.error

    def _drawn_diff(self, lineup, ready=None):
        """The diff of A and B as drawn now (`DrawnDiff`), if it is computed; else None.

        With `ready`, a diff that is neither computed nor being computed is
        started (`scene`).
        """
        a, b = lineup.a, lineup.b
        key = self._diff_key(lineup)
        result = self._diffs.get(key)
        if result is None:
            if ready is not None and key not in self._computing:
                self._start_diff(key, a.version.backend, b.version.backend, ready)
            return None
        if result.error is not None:
            return None
        look = (a.version.backend, b.version.backend, a.letter, b.letter, self.swapped, self.changes_shown)
        drawn = self._drawn_diffs.get(look)
        if drawn is None:
            data, measured, moves = result.drawn(
                a.version.backend, a.letter, b.letter, self.swapped, self.changes_shown
            )
            # A's config, so the diff is drawn as A was, but keeping the
            # page's camera.
            model = a.version.scene.model() or {}
            config = {k: v for k, v in (model.get("config") or {}).items() if k not in CAMERA_KEYS}
            config["resetCamera"] = KEEP
            # A moved part's old place is its edges only: the page applies
            # these over the tree states it had for the same ids, as for the
            # overlay.
            config["states"] = _states(data["shapes"])
            message = {"type": "data", "data": data, "config": config, "count": len(data["shapes"]["parts"])}
            scene = Scene()
            scene.take_data(orjson.dumps(message).decode("utf-8"), message)
            drawn = DrawnDiff(scene, measured, moves)
            _keep(self._drawn_diffs, look, drawn)
        return drawn

    def _start_diff(self, key, first_backend, second_backend, ready):
        """Compute the diff of two backend messages in the worker; `ready(apply)` when it is done."""

        def finished(result, error):
            ready(lambda: self._store(key, first_backend, result, error))

        self._computing.add(key)
        self._worker.submit(finished, first_backend, second_backend)

    def _store(self, key, first_backend, result, error):
        """Keep a finished diff, or why it failed."""
        self._computing.discard(key)
        if error is not None:
            print(f"Warning: {error}")
            kept = DiffResult(first_backend, error=error)
        else:
            data, measured, parts = result
            kept = DiffResult(first_backend, data, measured, tuple(parts))
        _keep(self._diffs, key, kept)


def _side_entry(side, a):
    """A side in the `compare` entry; `path` is the id of its group in the composed scene, if the mode draws it."""
    label = side.label(a)
    return {"id": side.tab.name, "index": side.index, "label": label, "path": group_path(label)}


def _keep(cache, key, value):
    """Put `value` in `cache`, dropping the oldest entry beyond MAX_CACHED."""
    if len(cache) >= MAX_CACHED:
        del cache[next(iter(cache))]
    cache[key] = value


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

    merged, new_ids = _merge(messages, labels, offsets)
    annotations = {"labels": []}
    for position, (message, box, offset, label) in enumerate(zip(messages, boxes, offsets, labels)):
        source = _riding_on(message["data"]["shapes"].get("annotations"), new_ids[position])
        _move_annotations(source, offset, annotations, first=position == 0)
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
    """
    return _at_one_place(messages, labels)


def _at_one_place(messages, labels):
    """One model message with A's and B's models at the same place, for split and the overlay.

    The annotations are A's only, which are A's to keep where they are; B's
    would land over A's side. The camera stays where the page has it
    (sockets._compare sends the scene with KEEP); a page that opens later
    gets a reset, as for any kept show.
    """
    merged, new_ids = _merge(messages, labels, [0.0] * len(messages))
    a_annotations = messages[0]["data"]["shapes"].get("annotations")
    if a_annotations:
        merged["data"]["shapes"]["annotations"] = _riding_on(a_annotations, new_ids[0])
    merged["config"]["resetCamera"] = "keep"
    return merged


# ==============================================================================
# Edges overlay: one side solid, the other's edges over it in one colour
# ==============================================================================


def overlay(messages, labels, solid):
    """One model message with A's and B's models at the same place, `messages[solid]` solid, the other as edges.

    The edges side's shapes keep their edges only, in OVERLAY_EDGE_COLOR (the
    leaf's `edge_color`, which three-cad-viewer keeps through the black edges
    setting, draws over the solid side's own edges where they lie on each
    other, faint where the solid side hides them, so that what A filled of
    B's shows too, and on a mesh, which has no edges, draws its feature
    edges). The solid side is drawn as it was shown, its own edges included:
    a part's outline that did not change shows as blue on black.

    The page restores the tree states it had for the ids that are still there,
    which after a swap are the same ids with faces and edges the other way
    round; the states go in the config too, which the page applies instead.
    """
    merged = _at_one_place(messages, labels)
    groups = merged["data"]["shapes"]["parts"]
    for position, group in enumerate(groups):
        if position != solid:
            _edges_only(group, OVERLAY_EDGE_COLOR)
    merged["config"]["states"] = _states(merged["data"]["shapes"])
    return merged


def _edges_only(node, color):
    """Hide the faces of every shape under `node` and colour every edge `color`.

    A leaf of edges alone (a sketch, a wire) is coloured too; vertices stay
    as they are.
    """
    for part in node.get("parts") or []:
        if "parts" in part:
            _edges_only(part, color)
        elif part.get("type") in ("shapes", "edges"):
            part["edge_color"] = color
            if part.get("type") == "shapes" and part.get("state"):
                part["state"] = [0, part["state"][1]]


def _states(node, into=None):
    """{leaf id: its state}, for every leaf under `node` that has one."""
    into = {} if into is None else into
    for part in node.get("parts") or []:
        if "parts" in part:
            _states(part, into)
        elif part.get("state") is not None:
            into[part["id"]] = part["state"]
    return into


# ==============================================================================
# Composing: several models' shape trees as groups of one model
# ==============================================================================


def _merge(messages, labels, offsets):
    """One model message whose groups are the models of `messages`, each moved along X by its offset; and per
    model, {the id a node had: its id in the merged model}.

    Each group is named by its side's label and its ids rebased under
    `group_path(label)`, so two versions with the same part names stay apart
    in the renderer's tree; the instances of all sides are one list, so each
    group's references move past the instances before it. The bounding box
    covers every group where it is. The rest of the message, config included,
    is the first model's, without annotations.

    The root names A's tab (`scene`, `project`), as A's own model does: the
    page's Joints panel keeps a pose per tab, and the comparison is drawn in
    A's. Its `mechanism` is the sides' joints together.
    """
    boxes = [_box(message) for message in messages]
    instances = []
    groups = []
    new_ids = []
    mechanisms = []
    for message, offset, label in zip(messages, offsets, labels):
        data = message["data"]
        group = copy.deepcopy(data["shapes"])
        path = group_path(label)
        renamed = {}
        _rebase(group, path, len(instances), renamed)
        new_ids.append(renamed)
        mechanisms.append(_side_mechanism(group.get("mechanism"), label, renamed, offset))
        for key in ("version", "scene", "project", "new_version", "annotations", "bb", "mechanism"):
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
    for key in ("scene", "project"):
        if key in first["data"]["shapes"]:
            shapes[key] = first["data"]["shapes"][key]
    mechanism = _joints_together(mechanisms)
    if mechanism is not None:
        shapes["mechanism"] = mechanism
    config = dict(first.get("config", {}))
    merged = {**first, "data": {**first["data"], "instances": instances, "shapes": shapes}, "config": config}
    return merged, new_ids


# ==============================================================================
# Joints: one set of sliders for every side
# ==============================================================================


def _side_mechanism(mechanism, label, new_ids, offset):
    """One side's `mechanism` (mechanism.py) for the merged model, or an empty one for a side without.

    Its parts by their new ids, and the points its joints turn about moved
    along X with the side; an axis is a direction, which a shift leaves.
    `letter` and `path` say which side it is, for the page.
    """
    mechanism = mechanism or {}

    def parts(paths):
        return [new_ids.get(path, path) for path in paths or []]

    return {
        "choices": [],
        "poses": [],
        "pose": None,
        **mechanism,
        # Side.label starts with the side's letter.
        "letter": label.split(" ", 1)[0],
        "path": group_path(label),
        "joints": [
            {
                **joint,
                "parts": parts(joint["parts"]),
                "origin": None if joint["origin"] is None else _moved(joint["origin"], offset),
            }
            for joint in mechanism.get("joints") or []
        ],
        "pose_dependent": parts(mechanism.get("pose_dependent")),
    }


def _joints_together(sides):
    """The merged model's `mechanism`: the joints of all `sides`, one slider per name; None when no side has any.

    What the page draws its sliders from is a mechanism like any other: A's,
    with the joints only another side has after A's own. A's configurations,
    `pose` and choices stand for all, as the page keeps the pose in A's tab.
    What moves is in `sides`: every side is posed by its own joints (axes,
    `at`, followers and parts may all differ between versions) at the values
    the sliders say.

    A follower only another side has is left out: it still moves its parts, but
    there is nothing to set, and a model may have dozens (a spring's coils),
    which would push the configurations off the panel.

    A joint with other limits on another side gets a slider over both ranges,
    and each side stops at its own limit: that one version reaches further
    is what a comparison should show. A joint of another kind than the one
    with its name before it (degrees against mm) is not that joint; its side
    keeps it at its `at` by limits without a range.

    TODO: the other sides' configurations are not offered (they are named and
    saved per tab, and the panel shows A's tab).
    """
    first = sides[0]
    shown = {joint["name"] for side in sides for joint in side["joints"] if side is first or joint["follows"] is None}
    together = {}
    for side in sides:
        parents = {joint["name"]: joint["parent"] for joint in side["joints"]}
        for joint in side["joints"]:
            if joint["name"] not in shown:
                continue
            shared = together.get(joint["name"])
            if shared is None:
                # Listed under the nearest joint up its chain that is shown.
                parent = joint["parent"]
                while parent is not None and parent not in shown:
                    parent = parents[parent]
                together[joint["name"]] = {**joint, "parent": parent}
            elif shared["kind"] != joint["kind"]:
                joint["limits"] = [joint["at"], joint["at"]]
            elif shared["follows"] is None and joint["follows"] is None:
                _widen(shared, joint)
    if not together and not first["choices"]:
        return None
    return {
        "joints": list(together.values()),
        "poses": first["poses"],
        "pose_dependent": [path for side in sides for path in side["pose_dependent"]],
        "pose": first["pose"],
        "choices": first["choices"],
        "sides": sides,
    }


def _widen(shared, joint):
    """Widen the slider `shared` over the limits of `joint`, each end with the note of the limit it is."""
    limits = list(shared["limits"])
    notes = list(shared.get("limit_notes") or [None, None])
    for end, further in ((0, joint["limits"][0] < limits[0]), (1, joint["limits"][1] > limits[1])):
        if further:
            limits[end] = joint["limits"][end]
            notes[end] = (joint.get("limit_notes") or [None, None])[end]
    shared["limits"] = limits
    shared["limit_notes"] = None if notes == [None, None] else notes


def _box(message):
    """The model's bounding box, with every key; a box the show left out counts as a point at the origin."""
    box = message["data"]["shapes"].get("bb") or {}
    return {key: float(box.get(key, 0.0)) for key in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")}


def _rebase(node, new_id, ref_offset, renamed=None):
    """Give `node` and its parts ids under `new_id`, and point their shapes past the instances before them.

    The renderer's tree finds a part by its id, a path of the names down to
    it, so two sides with the same part names need ids of their own; and the
    instances of all sides are one list, so a reference moves by the count of
    the sides' instances before it. `renamed`, a dict, collects {old id: new
    id}, for what names parts by them (joints, annotations).
    """
    renamed = {} if renamed is None else renamed
    old_id = node.get("id", "")
    renamed[old_id] = new_id
    for part in node.get("parts") or []:
        part_id = part.get("id", "")
        part_new = new_id + part_id[len(old_id) :] if part_id.startswith(old_id) else f"{new_id}/{part.get('name')}"
        if "parts" in part:
            _rebase(part, part_new, ref_offset, renamed)
            continue
        renamed[part_id] = part_new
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


def _riding_on(annotations, new_ids):
    """A side's annotations with the parts they ride on (`on=`) named by their ids in the merged model.

    One names its part by the part's id: a `group`, or a dimension's two
    `groups`. Under the old id it would name nothing and stay put when a
    joint moves the part.
    """

    def renamed(entry):
        changes = {}
        if entry.get("group") is not None:
            changes["group"] = new_ids.get(entry["group"], entry["group"])
        if entry.get("groups") is not None:
            changes["groups"] = [new_ids.get(group, group) for group in entry["groups"]]
        return {**entry, **changes}

    return {
        key: [renamed(entry) for entry in value] if isinstance(value, list) else value
        for key, value in (annotations or {}).items()
    }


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
    for drawing in source.get("drawings") or []:
        moved = {**drawing, "items": _moved_items(drawing["items"], offset)}
        if "table" in drawing:
            frames = [_moved_items(frame, offset) for frame in drawing["table"]["frames"]]
            moved["table"] = {**drawing["table"], "frames": frames}
        into.setdefault("drawings", []).append(moved)
    for edge in source.get("edges") or []:
        into.setdefault("edges", []).append({**edge, "segments": _moved_flat(edge["segments"], offset)})
    for face in source.get("faces") or []:
        into.setdefault("faces", []).append({**face, "vertices": _moved_flat(face["vertices"], offset)})
    if first:
        for key in ("caption", "scale_bar", "text_scale", "hud"):
            if key in source:
                into[key] = source[key]


def _moved(point, offset):
    return [point[0] + offset, *point[1:]]


def _moved_items(items, offset):
    """A drawing's paths and texts (drawing.py, `encode_items`) moved along X."""
    return [
        {**item, "points": [_moved(p, offset) for p in item["points"]]}
        if "points" in item
        else {**item, "at": _moved(item["at"], offset)}
        for item in items
    ]


def _moved_flat(values, offset):
    """A flat list of x, y, z, x, y, z, ... moved along X."""
    return [value + offset if i % 3 == 0 else value for i, value in enumerate(values)]
