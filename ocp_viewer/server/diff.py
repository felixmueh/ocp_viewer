"""The boolean diff of two versions' B-reps, computed in a worker process.

The comparison's `diff` mode (compare.py) draws what only one version has
in green, what only the other has in red, and what both have in grey. That
takes booleans on the B-rep, which the server already holds: each show sends
its parts as OCCT binary BReps in the backend message (`B`) after its model,
and a STEP file tab is shown the same way.

Parts, not wholes: the diff pairs the two versions' parts by their path in
the model tree and classes each pair (spec: `.scratch/viewer-compare-moves/`
in the cad_viewer repository). A part that only moved is drawn in a blue
tint at its new place, with its old place as blue edges and a label with the
true delta, instead of a red slab and a green one; only parts whose shape
changed get booleans. Parts that do not pair (a rename, a duplicate path, a
part on one side only) are diffed as one whole against one whole, as before
parts were classed, so a renamed part that did not change still shows grey.

Why a process and not a thread: OCP holds the GIL for the whole of a boolean
(measured: a 7.3 s cut froze a 10 ms ticker thread for 7.3 s), and every
websocket handler of the server is a thread of this process, so a diff in a
thread would freeze page input, shows and status for seconds. A worker
process also survives what OCCT may do to it: a segfault breaks the pool,
which is made again for the next diff, and the diff is reported as failed.

One worker, kept for the server's life, since starting one costs about half a
second of imports; diffs queue behind each other, which is what Felix sees
anyway: one diff at a time. A computation is never cancelled (the spec:
switching away from diff does not cancel it), so its result is cached when
Felix comes back.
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

import base64
import math
import multiprocessing
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import asdict, dataclass
from enum import Enum

import orjson

# The diff's colours, from the prototype (variant 5): what only the version
# the diff reads to has ("added"), what only the one it reads from has
# ("removed"), and what both have, which is drawn faint so that the red and
# green inside it show through.
REMOVED_COLOR = "#d9261f"
ADDED_COLOR = "#26b340"
COMMON_COLOR = "#9e9e9e"
COMMON_ALPHA = 0.18
# A moved part: a blue tint, its edges solid blue, so that a red piece inside
# a moved and changed part shows through (Felix: a move is never red or
# green, those mark shape changes only). Its old place: the same blue, edges only.
MOVED_COLOR = "#1f6fff"
MOVED_ALPHA = 0.35

# The pieces of a diff as the worker names them: what both versions have, what
# only the first has, what only the second has. Which version is A and which
# way the diff reads is the comparison's (`DiffResult.drawn`), so one result
# serves a pair of versions both ways round.
BOTH = "both"
FIRST_ONLY = "first only"
SECOND_ONLY = "second only"
PIECES = (BOTH, FIRST_ONLY, SECOND_ONLY)
# A paired part's whole shape in either version, for what is drawn whole: an
# identical or moved part, a moved part's old place, a changed part while
# shape changes are hidden.
FIRST_WHOLE = "first whole"
SECOND_WHOLE = "second whole"


# A result with less volume than this (mm³) is empty: two versions that agree
# on a face leave slivers of rounding there.
MIN_VOLUME = 1e-6

# The drawn diff's root group; a paired part's group is its path under it,
# and a moved part's pieces are one group more, `MOVING`, which the page
# moves to animate it (ticket 03).
DIFF_ROOT = "/diff"
MOVING = "moved"

# A label's plate, in screen pixels up from the top of the part it labels.
LABEL_LEADER = [0.0, 40.0]
# Equal labels closer than this share of the diff's diagonal are one, `×2`.
LABEL_MERGE = 0.05

# The animation shows a tiny move larger, so that it can be seen (spec,
# "Animate moves"): a shift under this share of the diff's diagonal, with a
# turn under `TINY_TURN` degrees, is shown up to `EXAGGERATION` times, but
# not past `SHOWN_SHIFT` of the diagonal, so 5 to 10 times. A turn needs no
# cap of its own: under 2°, ten times is still under 20°.
TINY_SHIFT = 0.01
TINY_TURN = 2.0
EXAGGERATION = 10.0
SHOWN_SHIFT = 0.05

# A placement that leaves a shape where it is, as [translation, quaternion].
IDENTITY = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


class PartClass(Enum):
    """How a pair of parts differs (`_classify`)."""

    IDENTICAL = "identical"
    MOVED = "moved"
    CHANGED = "changed"
    MOVED_AND_CHANGED = "moved and changed"

    @property
    def moved(self):
        """Whether the part is somewhere else: drawn in the blue tint, with its old place as edges."""
        return self in (PartClass.MOVED, PartClass.MOVED_AND_CHANGED)

    @property
    def changed(self):
        """Whether its shape changed, which takes booleans."""
        return self in (PartClass.CHANGED, PartClass.MOVED_AND_CHANGED)


@dataclass(frozen=True)
class Motion:
    """A rigid move as the page animates it: turned by `angle` degrees about `axis` through `centre`, then shifted.

    `centre` is the part's centre of mass where the move starts, `shift`
    how far that centre goes; `angle` is never negative, its direction is
    in `axis` (the right-hand way round it).
    """

    centre: tuple[float, ...]
    shift: tuple[float, ...]
    axis: tuple[float, ...]
    angle: float

    def reversed(self):
        """The move the other way: from where it ends, back by the same turn and shift."""
        return Motion(
            centre=tuple(c + d for c, d in zip(self.centre, self.shift)),
            shift=tuple(-value for value in self.shift),
            axis=tuple(-value for value in self.axis),
            angle=self.angle,
        )


@dataclass(frozen=True)
class Part:
    """A pair of parts, one from each version, as the worker found them (`boolean_diff`).

    Plain values only, since it comes back from the worker process pickled.
    """

    # Its path below the model's root, `sub/bracket`.
    path: str
    part_class: PartClass
    # {role: the worker's leaf name}: FIRST_WHOLE, SECOND_WHOLE, and the
    # pieces of a changed part that are not empty.
    leaves: dict
    # The placement that takes the second version's part to the first's,
    # [translation, quaternion]; the identity unless it moved.
    transform: list
    # The same move as the page animates it, None unless it moved.
    motion: Motion | None
    # Each version's part's bounding box where it is: [low, high].
    first_box: list
    second_box: list


@dataclass(frozen=True)
class DiffResult:
    """A finished diff of a pair of versions: its pieces, or why it failed."""

    # The backend message the worker read as the first of the pair.
    first: str
    # The pieces' model `data` and the measure tools' model for them, every
    # leaf at the top level under a name of the worker's (`boolean_diff`);
    # None when it failed.
    data: dict | None = None
    measured: dict | None = None
    # The paired parts, how each differs and which leaves are its (`boolean_diff`).
    parts: tuple[Part, ...] = ()
    error: str | None = None

    def drawn(self, a_backend, a_letter, b_letter, swapped, changes_shown=True):
        """(model `data`, measure model, moves) of the diff as A and B read it.

        `a_backend` says which of the pair is A. The diff reads from B to A,
        A usually being the newest version, or from A to B when `swapped`:
        what only the version read to has is green (added), what only the
        one read from has red (removed), what both have grey; a moved part
        is at the place it has in the version read to, in the blue tint,
        and its place in the version read from is blue edges. Without
        `changes_shown`, a changed part is drawn grey and whole, as an
        identical one, and so is what the unpaired parts' diff reads to, so
        that only moves stand out.

        The pieces are named for what they are, so a swap leaves the names:
        `A∩B`, `A−B` (only in A) and `B−A`; a part drawn whole is named by
        its version's letter. A paired part's pieces are in a group named by
        its path, a moved part's in one group more (`MOVING`); the unpaired
        parts' pieces are at the top.

        The moves, for the page to animate (ticket 03), one per moved part,
        in the direction the diff reads: {"path": its `MOVING` group,
        "centre", "shift", "axis", "angle", "label", "shown"}. The group's `loc` puts
        the part at the place it has in the version read to; with the group
        at no `loc` at all, the part is at its place in the version read
        from. The pose `s` of the way between (0 there, 1 at rest) turns the
        group by `s · angle` degrees about `axis` through `centre`, then
        shifts it by `s · shift`; `centre` is the part's centre of mass at
        its place in the version read from, `shift` how far that centre
        moves, `angle` is never negative. `label` is the label's text, which
        is also in the model's annotations, attached to the group (`group`).
        `shown` is how many times larger the animation shows the move (1, or
        up to `EXAGGERATION` for a tiny one); the true move is the one given.
        """
        assert self.data is not None and self.measured is not None, "drawn only when it did not fail"
        a_first = a_backend == self.first
        first_letter, second_letter = (a_letter, b_letter) if a_first else (b_letter, a_letter)
        # Whether the diff reads to the first version: A unless swapped.
        to_first = a_first != swapped
        looks = {
            BOTH: (f"{a_letter}\u2229{b_letter}", COMMON_COLOR, COMMON_ALPHA),
            FIRST_ONLY: (f"{first_letter}\u2212{second_letter}", ADDED_COLOR if to_first else REMOVED_COLOR, 1.0),
            SECOND_ONLY: (f"{second_letter}\u2212{first_letter}", REMOVED_COLOR if to_first else ADDED_COLOR, 1.0),
        }
        tree = _DrawnTree(self.data, self.measured)
        # The size moves are measured against: both versions, where they are.
        diagonal = _diagonal(self.data["shapes"].get("bb") or {})

        # The unpaired parts, one whole against one whole, at the top. With
        # shape changes hidden, the version read to's whole is grey: what
        # both have and what only it has.
        to_only = FIRST_ONLY if to_first else SECOND_ONLY
        for role in PIECES:
            if role not in tree.source:
                continue
            if changes_shown:
                tree.leaf(DIFF_ROOT, *looks[role], role)
            elif role in (BOTH, to_only):
                tree.leaf(DIFF_ROOT, looks[role][0], COMMON_COLOR, COMMON_ALPHA, role)

        moves = []
        labels = []
        for part in self.parts:
            path = f"{DIFF_ROOT}/{part.path}"
            leaves = part.leaves
            if part.part_class is PartClass.IDENTICAL:
                tree.leaf(path, looks[BOTH][0], COMMON_COLOR, COMMON_ALPHA, leaves[SECOND_WHOLE])
            elif part.part_class is PartClass.CHANGED and not changes_shown:
                whole, letter = (FIRST_WHOLE, first_letter) if to_first else (SECOND_WHOLE, second_letter)
                tree.leaf(path, letter, COMMON_COLOR, COMMON_ALPHA, leaves[whole])
            elif part.part_class is PartClass.CHANGED:
                for role in PIECES:
                    if role in leaves:
                        tree.leaf(path, *looks[role], leaves[role])
            else:
                assert part.motion is not None, "a moved part has its motion"
                # Every leaf of a pair is in the second version's frame
                # (`boolean_diff`), and `transform` takes it to the first's.
                transform = part.transform
                to_place, from_place = (transform, IDENTITY) if to_first else (IDENTITY, transform)
                # The group: at rest where the version read to has the part;
                # its leaves, with the group at no `loc`, where the version
                # read from has it, which is where the animation starts.
                moving = f"{path}/{MOVING}"
                tree.group(moving, loc=transform if to_first else _inverse_placement(transform))
                body = BOTH if part.part_class.changed else SECOND_WHOLE
                if body in leaves:
                    tree.leaf(
                        moving, looks[BOTH][0], MOVED_COLOR, MOVED_ALPHA, leaves[body],
                        at=from_place, world=to_place, edge_color=MOVED_COLOR,
                    )
                if part.part_class.changed:
                    for role in (FIRST_ONLY, SECOND_ONLY):
                        if role in leaves:
                            tree.leaf(moving, *looks[role], leaves[role], at=from_place, world=to_place)
                # Its old place: the version read from's own shape, edges
                # only. Read from the first, that is FIRST_WHOLE (the first's
                # shape brought back to the second's frame), which only a
                # changed part has; an only moved part's is the second's.
                ghost = FIRST_WHOLE if part.part_class.changed and not to_first else SECOND_WHOLE
                tree.leaf(
                    path, second_letter if to_first else first_letter, MOVED_COLOR, 1.0, leaves[ghost],
                    at=from_place, world=from_place, edge_color=MOVED_COLOR, edges_only=True,
                )
                motion = part.motion if to_first else part.motion.reversed()
                text = delta_text(motion)
                moves.append({"path": moving, **asdict(motion), "label": text, "shown": _shown(motion, diagonal)})
                (low, high) = part.first_box if to_first else part.second_box
                labels.append(
                    {"at": [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, high[2]], "text": text, "group": moving}
                )

        shapes = {**self.data["shapes"], "id": DIFF_ROOT, "name": DIFF_ROOT[1:], "parts": tree.root["parts"]}
        if labels:
            shapes["annotations"] = {"labels": _merged_labels(labels, diagonal)}
        data = {**self.data, "shapes": shapes}
        measured = {**self.measured, "id": DIFF_ROOT, "parts": tree.measured_root["parts"]}
        return data, measured, moves


class _DrawnTree:
    """The drawn model's tree and the measure model's, built side by side with the same ids."""

    def __init__(self, data, measured):
        # The worker's leaves by their names, model and measure model.
        self.source = {part["name"]: part for part in data["shapes"]["parts"]}
        self.kernel = {part["id"].rsplit("/", 1)[1]: part for part in measured["parts"]}
        self.root = {"id": DIFF_ROOT, "name": DIFF_ROOT[1:], "parts": [], "loc": None}
        self.measured_root = {"id": DIFF_ROOT, "parts": []}
        self._groups = {DIFF_ROOT: (self.root, self.measured_root)}

    def group(self, path, loc=None):
        """The groups at `path`, model and measure model, made with their parents if new.

        A group's `loc` moves what is in it; the measure model has none of
        its own, its leaves being where they are in the world.
        """
        if path not in self._groups:
            parent, measured_parent = self.group(path.rsplit("/", 1)[0])
            node = {"id": path, "name": path.rsplit("/", 1)[1], "parts": [], "loc": loc}
            measured_node = {"id": path, "parts": []}
            parent["parts"].append(node)
            measured_parent["parts"].append(measured_node)
            self._groups[path] = (node, measured_node)
        return self._groups[path]

    def leaf(self, path, name, color, alpha, source, at=IDENTITY, world=IDENTITY, edge_color=None, edges_only=False):
        """Draw the worker's leaf `source` as `name` in the group at `path`.

        `at` places it within its group, `world` where it ends up in the
        world, which is what the measure model needs (the two differ only
        inside a moved part's group). Edges only, it is drawn with its faces
        hidden, which the tree can show again.
        """
        group, measured_group = self.group(path)
        part = self.source[source]
        node = {**part, "id": f"{path}/{name}", "name": name, "color": color, "alpha": alpha}
        node["loc"] = _compose(at, part["loc"])
        if edge_color is not None:
            node["edge_color"] = edge_color
        if edges_only:
            node["state"] = [0, 1]
        group["parts"].append(node)
        measured = self.kernel[source]
        measured_group["parts"].append({**measured, "id": node["id"], "loc": _compose(world, measured["loc"])})


def legend(a_letter, b_letter, swapped, moved):
    """The toolbar's legend for the diff as `DiffResult.drawn` colours it: [{"color", "style", "text"}].

    "moved" only when the diff has `moved` parts, so that the legend does
    not name a colour that is nowhere on screen.
    """
    read_to, read_from = (b_letter, a_letter) if swapped else (a_letter, b_letter)
    entries = [
        {"color": ADDED_COLOR, "style": "fill", "text": f"only in {read_to}"},
        {"color": REMOVED_COLOR, "style": "fill", "text": f"only in {read_from}"},
        {"color": COMMON_COLOR, "style": "fill", "text": "in both"},
    ]
    if moved:
        entries.append({"color": MOVED_COLOR, "style": "fill", "text": "moved"})
    return entries


# ==============================================================================
# Moves as the page reads them: placements, labels
# ==============================================================================


def _rotate(q, v):
    """The vector `v` turned by the unit quaternion `q` (x, y, z, w)."""
    x, y, z, w = q
    # v + 2w (q×v) + 2 q×(q×v), with q the quaternion's vector part.
    cx, cy, cz = y * v[2] - z * v[1], z * v[0] - x * v[2], x * v[1] - y * v[0]
    dx, dy, dz = y * cz - z * cy, z * cx - x * cz, x * cy - y * cx
    return [v[0] + 2 * (w * cx + dx), v[1] + 2 * (w * cy + dy), v[2] + 2 * (w * cz + dz)]


def _compose(outer, inner):
    """The placement `inner`, then `outer`, as [translation, quaternion]; a missing one is the identity."""
    (t1, q1), (t2, q2) = outer or IDENTITY, inner or IDENTITY
    x1, y1, z1, w1 = q1
    x2, y2, z2, w2 = q2
    q = [
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
    ]
    moved = _rotate(q1, t2)
    return [[t1[i] + moved[i] for i in range(3)], q]


def _inverse_placement(placement):
    """The placement ([translation, quaternion]) that undoes `placement`."""
    (t, (x, y, z, w)) = placement
    q = [-x, -y, -z, w]
    back = _rotate(q, t)
    return [[-back[0], -back[1], -back[2]], q]


def delta_text(motion):
    """A move's label: `Δz −1.00`, `Δx +2.00 Δz −1.00`, `turned 15° about Z`, or both, joined by a comma.

    Shifts under 0.005 mm and turns under 0.05° are left out, as rounding; a
    move made only of such says so, so that no moved part goes unlabelled.
    A turn about a main axis is signed, the right-hand way round that axis.
    """

    def signed(value, digits):
        text = f"{value:+.{digits}f}" if digits else f"{value:+}"
        return text.replace("-", "\u2212")

    parts = []
    shifts = [f"\u0394{axis} {signed(value, 2)}" for axis, value in zip("xyz", motion.shift) if abs(value) >= 0.005]
    if shifts:
        parts.append(" ".join(shifts))
    angle, axis = motion.angle, motion.axis
    if angle >= 0.05:
        main = max(range(3), key=lambda i: abs(axis[i]))
        if abs(abs(axis[main]) - 1) < 1e-4:
            turn = math.copysign(angle, axis[main])
            degrees = f"{turn:.1f}".rstrip("0").rstrip(".").replace("-", "\u2212")
            parts.append(f"turned {degrees}\u00b0 about {'XYZ'[main]}")
        else:
            degrees = f"{angle:.1f}".rstrip("0").rstrip(".")
            parts.append(f"turned {degrees}\u00b0 about ({axis[0]:.2f}, {axis[1]:.2f}, {axis[2]:.2f})")
    return ", ".join(parts) or "moved under 0.005 mm and 0.05\u00b0"


def _diagonal(box):
    """The diagonal of a model's `bb`, the size moves are measured against."""
    return math.dist(
        [box.get("xmin", 0.0), box.get("ymin", 0.0), box.get("zmin", 0.0)],
        [box.get("xmax", 0.0), box.get("ymax", 0.0), box.get("zmax", 0.0)],
    )


def _shown(motion, diagonal):
    """How many times larger the animation shows a move: 1 unless it is tiny (as the prototype's `k`)."""
    shift = math.hypot(*motion.shift)
    angle = motion.angle
    if shift >= TINY_SHIFT * diagonal or angle >= TINY_TURN:
        return 1.0
    if shift == 0:
        return EXAGGERATION
    return min(EXAGGERATION, SHOWN_SHIFT * diagonal / shift)


def _merged_labels(labels, diagonal):
    """The moves' labels, blue, with equal ones close together as one: `Δz −1.00 ×2`, at their middle.

    A merged label travels with the first of its parts' groups: equal moves
    close together glide alike.
    """
    clusters = []
    for label in labels:
        for cluster in clusters:
            if cluster[0]["text"] == label["text"] and math.dist(cluster[0]["at"], label["at"]) <= LABEL_MERGE * diagonal:
                cluster.append(label)
                break
        else:
            clusters.append([label])
    merged = []
    for cluster in clusters:
        at = [sum(label["at"][i] for label in cluster) / len(cluster) for i in range(3)]
        text = cluster[0]["text"] + (f" \u00d7{len(cluster)}" if len(cluster) > 1 else "")
        merged.append(
            {"at": at, "text": text, "color": MOVED_COLOR, "leader": LABEL_LEADER, "group": cluster[0]["group"]}
        )
    return merged


class Worker:
    """The worker process that runs `boolean_diff`, started on the first diff."""

    def __init__(self):
        self._pool = None
        self._lock = threading.Lock()

    def submit(self, done, *args):
        """Run `boolean_diff(*args)` in the worker; `done(result, error)` is called with its outcome.

        `done` runs on the pool's thread (on the caller's when the pool is found dead): with what
        `boolean_diff` returns and None, or with None and why it failed.
        """
        with self._lock:
            if self._pool is None:
                # Spawned, not forked: the server process is threaded, and a
                # fork copies whatever locks its other threads hold.
                self._pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))
            pool = self._pool
        try:
            future = pool.submit(boolean_diff, *args)
        except BrokenProcessPool:
            self._broken(pool)
            done(None, "the diff's worker process died")
            return

        def finished(future):
            try:
                done(future.result(), None)
            except BrokenProcessPool:
                self._broken(pool)
                done(None, "the diff's worker process died")
            except Exception as error:  # noqa: BLE001 - OCCT's failures arrive as many kinds
                done(None, f"diff failed: {error}")

        future.add_done_callback(finished)

    def _broken(self, pool):
        """Forget a pool whose process died, so that the next diff starts a new one."""
        with self._lock:
            if self._pool is pool:
                self._pool = None

    def stop(self):
        """End the worker now, also in the middle of a diff, so that a server that stops does not wait for it."""
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is None:
            return
        # `shutdown` waits for the running diff, which may take seconds; there
        # is no public way to end the process before Python 3.14's
        # `terminate_workers`, hence the executor's own list of processes.
        for process in list(getattr(pool, "_processes", {}).values()):
            process.terminate()
        pool.shutdown(wait=False, cancel_futures=True)


# ==============================================================================
# In the worker: B-reps in, the diff's model `data` out
# ==============================================================================


def boolean_diff(first_backend, second_backend):
    """The diff of two backend messages, part by part: (model `data`, backend model, parts).

    The backend model is what the measure tools work on while the diff is on
    screen. Both have every leaf at the top level under a name of the
    worker's; `DiffResult.drawn` puts them in their groups, renames and
    colours them.

    1. Pair the parts by their path below the model's root (`_pairs`).
    2. Class each pair (`_classify`): identical, moved, changed, or moved
       and changed, with the rigid transform that takes the second version's
       part to the first's.
    3. Booleans for changed parts only, each pair's in the second version's
       frame (the first's part brought back by the inverse transform), so a
       moved and changed part's pieces travel with one transform; and one
       whole against one whole for the parts that did not pair.
    4. Tessellate it all at once, every paired leaf in the second version's
       frame; the drawn model places them.

    The parts: one `Part` per pair; its `motion` is the move as a turn
    about the second's centre of mass and a shift.

    Imports here: the worker is spawned and imports only what the diff needs,
    and the server process does not import OCP for this module.
    """
    import numpy as np
    from ocp_tessellate.convert import tessellate_group, to_ocpgroup
    from ocp_tessellate.kernels import encode_kernel_shapes
    from ocp_tessellate.utils import numpy_to_buffer_json
    from ocp_viewer_core.codec import default

    pairs, first_rest, second_rest = _pairs(_solids(first_backend), _solids(second_backend))

    # (leaf name, shape) of everything drawn.
    drawn = []
    parts = []
    for number, (path, first, second) in enumerate(pairs):
        part_class, transform = _classify(first, second)
        leaves = {}

        # `number` and `leaves` bound as defaults, so that the closure
        # cannot see a later pass's (ruff B023); it is only called in this one.
        def draw(role, shape, number=number, leaves=leaves):
            leaves[role] = f"{number}.{role}"
            drawn.append((leaves[role], shape))

        draw(SECOND_WHOLE, second)
        if part_class.changed:
            first_back = first if _is_identity(transform) else first.Moved(_location(np.linalg.inv(transform)))
            draw(FIRST_WHOLE, first_back)
            for role, piece in _three_booleans([first_back], [second]).items():
                draw(role, piece)
        parts.append(
            Part(
                path=path,
                part_class=part_class,
                leaves=leaves,
                transform=_placement(transform),
                motion=_motion(transform, _properties(second)["centre"]) if part_class.moved else None,
                first_box=_box(first),
                second_box=_box(second),
            )
        )
    if first_rest or second_rest:
        drawn.extend(_three_booleans(first_rest, second_rest).items())
    if not drawn:
        raise RuntimeError("neither version has any volume")

    # The colours are `DiffResult.drawn`'s.
    group, instances = to_ocpgroup(
        *(shape for _, shape in drawn),
        names=[name for name, _ in drawn],
        colors=[COMMON_COLOR] * len(drawn),
        alphas=[1.0] * len(drawn),
        modes=[None] * len(drawn),
    )
    # The tolerances left to ocp_tessellate's presets, which a show uses too
    # unless it is given others, so the diff is as fine as A was drawn.
    instances, shapes, mapping = tessellate_group(
        group, instances, {"render_edges": True, "render_normals": False, "timeit": False}
    )
    # Both versions where they are, which a moved part's two places span;
    # the tessellation has every paired part in the second's frame.
    low, high = _box(*(shape for _, first, second in pairs for shape in (first, second)), *first_rest, *second_rest)
    shapes["bb"] = {f"{axis}{end}": float(value) for end, corner in (("min", low), ("max", high)) for axis, value in zip("xyz", corner)}
    # Through JSON, as a show sends it, to plain values the pool can pickle.
    measured = orjson.loads(orjson.dumps(encode_kernel_shapes(mapping), default=default))
    return numpy_to_buffer_json({"instances": instances, "shapes": shapes}), measured, parts


def _solids(backend):
    """(path, shape) of a backend message's parts, each placed where the model shows it.

    The path is the part's id below the model's root, `sub/bracket` for
    `/assembly/sub/bracket`: the root is the model itself, which a show
    names as it likes (`Group` for a bare part).

    A part's `loc` is already the whole way down the tree, as the backend
    itself reads it (ocp_viewer_core backend.py `load_model`). Edges,
    vertices and other kernels' parts have no volume to compare and are
    left out.
    """
    from ocp_tessellate.ocp_utils.location import tq_to_loc
    from ocp_tessellate.ocp_utils.serialize import deserialize

    model = orjson.loads(backend)["model"]
    root = model.get("id", "")
    shapes = []

    def walk(node):
        for part in node.get("parts") or []:
            if part.get("parts") is not None:
                walk(part)
                continue
            shape = part.get("shape")
            if not isinstance(shape, dict) or "kernel" in shape or "obj" not in shape:
                continue
            solid = deserialize(base64.b64decode(shape["obj"]))
            if solid is None:
                raise ValueError(f"the B-rep of {part.get('id')} cannot be read")
            if part.get("loc") is not None:
                solid = solid.Moved(tq_to_loc(*part["loc"]))
            part_id = part.get("id", "")
            shapes.append((part_id[len(root) + 1 :] if part_id.startswith(root + "/") else part_id.strip("/"), solid))

    walk(model)
    return shapes


def _pairs(first, second):
    """([(path, first's shape, second's shape)], first's unpaired shapes, second's unpaired shapes).

    By path; a path held by more than one part on either side pairs none of
    them. When each side has one part, those two pair whatever their names:
    a single part shown under another name is still the same part.
    """
    if len(first) == 1 and len(second) == 1:
        return [(first[0][0], first[0][1], second[0][1])], [], []
    count = {}
    for path, _ in first + second:
        count[path] = count.get(path, 0) + 1
    second_by_path = dict(second)
    pairs, first_rest = [], []
    for path, shape in first:
        if count[path] == 2 and path in second_by_path:
            pairs.append((path, shape, second_by_path.pop(path)))
        else:
            first_rest.append(shape)
    paired = {path for path, _, _ in pairs}
    second_rest = [shape for path, shape in second if path not in paired]
    return pairs, first_rest, second_rest


def _three_booleans(firsts, seconds):
    """{BOTH, FIRST_ONLY, SECOND_ONLY: shape} of two groups of shapes, left out when empty.

    The shapes of a group are one argument of the booleans, not one
    compound: OCCT takes interfering shapes within a group, and an
    assembly's parts often touch or overlap. One intersection for all three
    booleans: it is most of their cost (measured: 24 s for three separate
    booleans, 11.5 s with one shared). A group that is empty needs none.
    """
    from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_Operation, BOPAlgo_PaveFiller
    from OCP.BRep import BRep_Builder
    from OCP.collections import List_TopoDS_Shape
    from OCP.TopoDS import TopoDS_Compound

    if not firsts or not seconds:
        compound = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(compound)
        for shape in firsts or seconds:
            builder.Add(compound, shape)
        return {FIRST_ONLY if firsts else SECOND_ONLY: compound} if _volume_properties(compound).Mass() > MIN_VOLUME else {}

    filler = BOPAlgo_PaveFiller()
    arguments = List_TopoDS_Shape()
    for shape in firsts + seconds:
        arguments.Append(shape)
    filler.SetArguments(arguments)
    filler.SetRunParallel(True)
    filler.Perform()
    if filler.HasErrors():
        raise RuntimeError("OCCT could not intersect the two versions")

    def boolean(operation, objects, tools):
        bop = BOPAlgo_BOP()
        bop.SetOperation(operation)
        for shape in objects:
            bop.AddArgument(shape)
        for shape in tools:
            bop.AddTool(shape)
        bop.PerformWithFiller(filler)
        if bop.HasErrors():
            raise RuntimeError("an OCCT boolean failed")
        return bop.Shape()

    cut = BOPAlgo_Operation.BOPAlgo_CUT
    pieces = {
        # Grey first, as the prototype draws it: the coloured ones go over it.
        BOTH: boolean(BOPAlgo_Operation.BOPAlgo_COMMON, firsts, seconds),
        FIRST_ONLY: boolean(cut, firsts, seconds),
        SECOND_ONLY: boolean(cut, seconds, firsts),
    }
    return {role: shape for role, shape in pieces.items() if _volume_properties(shape).Mass() > MIN_VOLUME}


def _volume_properties(shape):
    """A shape's volume properties (OCCT's GProp_GProps): its volume is `Mass()`."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return properties


def _box(*shapes):
    """The bounding box of `shapes` where they are: [[xmin, ymin, zmin], [xmax, ymax, zmax]]."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    for shape in shapes:
        BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        return [[0.0] * 3, [0.0] * 3]
    return [list(box.CornerMin().Coord()), list(box.CornerMax().Coord())]


# ==============================================================================
# Classing a pair: the rigid transform that maps one version's part onto the other's
# ==============================================================================

# How far a vertex may land from its counterpart for a transform to map a
# part onto the other (mm), and how far volume and area may differ (share).
MAP_TOLERANCE = 1e-3
INVARIANT_TOLERANCE = 1e-6


def _classify(first, second):
    """(class, 4x4 transform taking `second` to `first`) of a pair of parts.

    A move is a rigid transform, rotation included, that maps the second's
    part onto the first's. The candidates, in this order: the change of the
    part's location (an assembly node's move); a shift of the centre of
    mass (a move baked into the geometry); fits of the principal axes of
    inertia (a baked rotation). One counts when volume and area agree and
    it maps every vertex onto one of the other's. The location change wins
    when it fits; else the smallest turn, then the shortest shift, since a
    symmetric part fits several turns and the smallest is what moved.

    Without a fit, the shape changed. It moved too when its location
    changed, but only if the location change brings the second's part
    closer to the first's (by their bounding boxes' overlap) than leaving
    it: a show sends a plain primitive with its location at a corner of
    its box, so a box that a boolean changed shows a location change of
    the size of that corner, which is no move.
    """
    import numpy as np

    first_properties, second_properties = _properties(first), _properties(second)
    location = _matrix(first.Location()) @ np.linalg.inv(_matrix(second.Location()))
    fits = [
        transform
        for transform in [location, *_baked_candidates(first_properties, second_properties)]
        if _same_invariants(first_properties, second_properties) and _maps_onto(transform, second_properties, first_properties)
    ]
    if fits:
        if fits[0] is location:
            best = location
        else:
            best = min(fits, key=lambda m: (round(_motion(m, second_properties["centre"]).angle, 3), np.linalg.norm(m[:3, 3])))
        return (PartClass.IDENTICAL if _is_identity(best) else PartClass.MOVED), best
    if not _is_identity(location):
        first_box = _box(first)
        if _overlap(first_box, _moved_box(_box(second), location)) > _overlap(first_box, _box(second)):
            return PartClass.MOVED_AND_CHANGED, location
    return PartClass.CHANGED, np.eye(4)


def _properties(shape):
    """Volume, area, centre of mass, inertia matrix about it, and the distinct vertices of a shape."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    volume = _volume_properties(shape)
    area = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, area)
    centre = volume.CentreOfMass()
    inertia = volume.MatrixOfInertia()
    # The explorer meets a vertex once per edge it bounds; the same point
    # counts once.
    points = []
    explorer = TopExp_Explorer(shape, TopAbs_VERTEX)
    while explorer.More():
        # OCP 8 names the downcast `Vertex`; its stubs still say `Vertex_s`.
        vertex = TopoDS.Vertex(explorer.Current())  # ty: ignore[unresolved-attribute]
        points.append(BRep_Tool.Pnt_s(vertex).Coord())
        explorer.Next()
    vertices = np.unique(np.round(np.array(points, dtype=float).reshape(-1, 3), 9), axis=0)
    return {
        "volume": volume.Mass(),
        "area": area.Mass(),
        "centre": np.array([centre.X(), centre.Y(), centre.Z()]),
        "inertia": np.array([[inertia.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)]),
        "vertices": vertices,
    }


def _baked_candidates(first, second):
    """Transforms that may map the second part onto the first when the move is in the geometry.

    The shift of the centre of mass; and when the principal moments are
    the same on both sides and distinct, the four proper rotations that
    take the second's principal axes onto the first's (an axis is defined
    up to its sign), about the centres of mass.
    """
    import numpy as np

    shift = np.eye(4)
    shift[:3, 3] = first["centre"] - second["centre"]
    candidates = [shift]
    second_moments, second_axes = np.linalg.eigh(second["inertia"])
    first_moments, first_axes = np.linalg.eigh(first["inertia"])
    gaps = np.diff(first_moments) / max(first_moments.max(), 1e-9)
    # TODO: a part with two equal moments (a turned part) has one defined
    # axis; a baked tilt of it could still be found from that axis alone.
    if np.allclose(second_moments, first_moments, rtol=1e-6) and gaps.min() > 1e-4:
        for signs in ((1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)):
            rotation = first_axes @ np.diag(signs) @ second_axes.T
            if np.linalg.det(rotation) < 0:
                rotation = first_axes @ np.diag((-signs[0], signs[1], signs[2])) @ second_axes.T
            transform = np.eye(4)
            transform[:3, :3] = rotation
            transform[:3, 3] = first["centre"] - rotation @ second["centre"]
            candidates.append(transform)
    return candidates


def _same_invariants(first, second):
    def close(a, b):
        return abs(a - b) <= INVARIANT_TOLERANCE * max(abs(a), abs(b), 1.0)

    return close(first["volume"], second["volume"]) and close(first["area"], second["area"])


def _maps_onto(transform, second, first):
    """Whether `transform` maps the second's vertices onto the first's, each near one of the other's."""
    moved = second["vertices"] @ transform[:3, :3].T + transform[:3, 3]
    target = first["vertices"]
    if len(moved) != len(target) or len(moved) == 0:
        return False
    return _all_near(moved, target) and _all_near(target, moved)


def _all_near(points, targets):
    """Whether every point is within about MAP_TOLERANCE of some target.

    By a grid of cells MAP_TOLERANCE wide: a target that near is in the
    point's cell or a neighbouring one, so 27 lookups per point, all at
    once in numpy, instead of a k-d tree (scipy is not a dependency). A
    target in a neighbouring cell may be up to 2√3 times the tolerance
    away, which is still far closer than two vertices of a real part.
    """
    import numpy as np

    low = np.minimum(points.min(0), targets.min(0))
    span = np.maximum(points.max(0), targets.max(0)) - low
    # Cells no smaller than needed to number them in one int64.
    cell = max(MAP_TOLERANCE, float(span.max()) / 2e6)
    point_cells = np.floor((points - low) / cell).astype(np.int64) + 1
    target_cells = np.floor((targets - low) / cell).astype(np.int64) + 1
    size = int(max(point_cells.max(), target_cells.max())) + 2

    def numbered(cells):
        return (cells[:, 0] * size + cells[:, 1]) * size + cells[:, 2]

    known = np.unique(numbered(target_cells))
    near = np.zeros(len(points), dtype=bool)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                near |= np.isin(numbered(point_cells + np.array([dx, dy, dz])), known)
    return bool(near.all())


def _overlap(box, other):
    """How much two bounding boxes overlap: their common volume over their joined volume, 0 to 1.

    A box flat in one direction (a plate's face) counts as thick by a
    thousandth of its size there, so that two flat boxes still compare.
    """
    import numpy as np

    low, high = np.array(box[0]), np.array(box[1])
    other_low, other_high = np.array(other[0]), np.array(other[1])
    pad = 1e-3 * max(float((high - low).max()), float((other_high - other_low).max()), 1e-9)

    def volume(lo, hi):
        return float(np.prod(np.maximum(hi - lo, 0.0) + pad))

    common = volume(np.maximum(low, other_low), np.minimum(high, other_high)) if np.all(np.minimum(high, other_high) >= np.maximum(low, other_low)) else 0.0
    joined = volume(low, high) + volume(other_low, other_high) - common
    return common / joined


def _moved_box(box, transform):
    """The bounding box of `box`'s corners moved by `transform`."""
    import numpy as np

    corners = np.array([[box[i][0], box[j][1], box[k][2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    moved = corners @ transform[:3, :3].T + transform[:3, 3]
    return [moved.min(0).tolist(), moved.max(0).tolist()]


# ==============================================================================
# Transforms: 4x4 numpy matrices in the worker, [translation, quaternion] for the page
# ==============================================================================


def _matrix(location):
    """A TopLoc_Location as a 4x4 matrix."""
    import numpy as np

    trsf = location.Transformation()
    matrix = np.eye(4)
    for i in range(3):
        for j in range(4):
            matrix[i, j] = trsf.Value(i + 1, j + 1)
    return matrix


def _is_identity(transform):
    """Whether a 4x4 transform leaves a part where it is, but for rounding.

    The location of an unmoved part comes back through JSON, quaternions and
    a matrix product, whose rounding stays far below these bounds, which in
    turn are far below a move anyone makes: a rotation entry off by 1e-6
    moves a point 1 m from the axis by 1 µm, MAP_TOLERANCE, and 1e-5 mm is a
    hundredth of that.
    """
    import numpy as np

    return bool(np.abs(transform[:3, :3] - np.eye(3)).max() < 1e-6 and np.abs(transform[:3, 3]).max() < 1e-5)


def _quaternion(rotation):
    """The unit quaternion (x, y, z, w) of a rotation matrix (Shepperd's method, stable at any angle)."""
    import numpy as np

    trace = float(np.trace(rotation))
    r = rotation
    if trace > 0:
        s = 2.0 * math.sqrt(trace + 1.0)
        q = [(r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s, s / 4]
    else:
        i = int(np.argmax(np.diag(r)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = 2.0 * math.sqrt(1.0 + r[i, i] - r[j, j] - r[k, k])
        q = [0.0, 0.0, 0.0, (r[k, j] - r[j, k]) / s]
        q[i] = s / 4
        q[j] = (r[j, i] + r[i, j]) / s
        q[k] = (r[k, i] + r[i, k]) / s
    norm = math.sqrt(sum(value * value for value in q))
    return [float(value) / norm for value in q]


def _placement(transform):
    """A 4x4 transform as [translation, quaternion], as a model's `loc` is."""
    return [[float(value) for value in transform[:3, 3]], _quaternion(transform[:3, :3])]


def _location(transform):
    """A 4x4 rigid transform as a TopLoc_Location, its rotation through a quaternion, so exactly orthogonal."""
    from OCP.gp import gp_Quaternion, gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location

    (translation, (x, y, z, w)) = _placement(transform)
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Quaternion(x, y, z, w))
    trsf.SetTranslationPart(gp_Vec(*translation))
    return TopLoc_Location(trsf)


def _motion(transform, centre):
    """The 4x4 transform as a `Motion`: a turn about `centre` and a shift of it."""
    import numpy as np

    rotation = transform[:3, :3]
    angle = math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(rotation)) - 1) / 2))))
    if angle < 1e-6:
        axis = np.array([0.0, 0.0, 1.0])
    else:
        axis = np.array(
            [rotation[2, 1] - rotation[1, 2], rotation[0, 2] - rotation[2, 0], rotation[1, 0] - rotation[0, 1]]
        )
        if np.linalg.norm(axis) < 1e-9:
            # Half a turn: the axis is the rotation's fixed direction.
            moments, directions = np.linalg.eigh((rotation + np.eye(3)) / 2)
            axis = directions[:, moments.argmax()]
        axis = axis / np.linalg.norm(axis)
    shift = (rotation @ centre + transform[:3, 3]) - centre
    return Motion(
        centre=tuple(float(value) for value in centre),
        shift=tuple(float(value) for value in shift),
        axis=tuple(float(value) for value in axis),
        angle=angle,
    )
