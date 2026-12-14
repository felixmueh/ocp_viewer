"""The boolean diff of two versions' B-reps, computed in a worker process.

The comparison's `diff` mode (compare.py) draws what only one version has
in green, what only the other has in red, and what both have in grey. That
takes three booleans on the B-rep, which the server already holds: each show
sends its parts as OCCT binary BReps in the backend message (`B`) after its
model, and a STEP file tab is shown the same way.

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
import multiprocessing
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass

import orjson

# The diff's colours, from the prototype (variant 5): what only the version
# the diff reads to has ("added"), what only the one it reads from has
# ("removed"), and what both have, which is drawn faint so that the red and
# green inside it show through.
REMOVED_COLOR = "#d9261f"
ADDED_COLOR = "#26b340"
COMMON_COLOR = "#9e9e9e"
COMMON_ALPHA = 0.18

# The pieces of a diff as the worker names them: what both versions have, what
# only the first has, what only the second has. Which version is A and which
# way the diff reads is the comparison's (`DiffResult.drawn`), so one result
# serves a pair of versions both ways round.
BOTH = "both"
FIRST_ONLY = "first only"
SECOND_ONLY = "second only"

# A result with less volume than this (mm³) is empty: two versions that agree
# on a face leave slivers of rounding there.
MIN_VOLUME = 1e-6


@dataclass(frozen=True)
class DiffResult:
    """A finished diff of a pair of versions: its pieces, or why it failed."""

    # The backend message the worker read as the first of the pair.
    first: str
    # The pieces' model `data` and the measure tools' model for them, named
    # BOTH, FIRST_ONLY and SECOND_ONLY; None when it failed.
    data: dict | None = None
    measured: dict | None = None
    error: str | None = None

    def drawn(self, a_backend, a_letter, b_letter, swapped):
        """(model `data`, measure model) of the pieces as A and B read them.

        `a_backend` says which of the pair is A. The pieces are named for what
        they are, so a swap leaves the names: `A∩B`, `A−B` (only in A) and
        `B−A`. The colours read the diff from B to A, A usually being the
        newest version, or from A to B when `swapped`: green what only the
        one read to has (added), red what only the one read from has
        (removed); so unswapped, only in A is green and only in B red.
        Each piece's id is its group's and its name, as the tree finds it.
        """
        a_first = a_backend == self.first
        only = {True: f"{a_letter}\u2212{b_letter}", False: f"{b_letter}\u2212{a_letter}"}
        looks = {BOTH: (f"{a_letter}\u2229{b_letter}", COMMON_COLOR, COMMON_ALPHA)}
        for role, in_a in ((FIRST_ONLY, a_first), (SECOND_ONLY, not a_first)):
            looks[role] = (only[in_a], ADDED_COLOR if in_a != swapped else REMOVED_COLOR, 1.0)

        def renamed(part):
            name, color, alpha = looks[part["id"].rsplit("/", 1)[1]]
            return {**part, "id": f"{part['id'].rsplit('/', 1)[0]}/{name}", "name": name}, color, alpha

        assert self.data is not None and self.measured is not None, "drawn only when it did not fail"
        parts = []
        for part in self.data["shapes"]["parts"]:
            leaf, color, alpha = renamed(part)
            parts.append({**leaf, "color": color, "alpha": alpha})
        data = {**self.data, "shapes": {**self.data["shapes"], "parts": parts}}
        measured = {**self.measured, "parts": [renamed(part)[0] for part in self.measured["parts"]]}
        return data, measured


def legend(a_letter, b_letter, swapped):
    """The toolbar's legend for the diff as `DiffResult.drawn` colours it: [{"color", "style", "text"}]."""
    read_to, read_from = (b_letter, a_letter) if swapped else (a_letter, b_letter)
    return [
        {"color": ADDED_COLOR, "style": "fill", "text": f"only in {read_to}"},
        {"color": REMOVED_COLOR, "style": "fill", "text": f"only in {read_from}"},
        {"color": COMMON_COLOR, "style": "fill", "text": "in both"},
    ]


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
    """The diff of two backend messages, both, first−second and second−first: (model `data`, backend model).

    The backend model is what the measure tools work on while the diff is on
    screen, with the ids of the parts the model draws.

    Each side is one whole, however many parts it has, so an assembly is
    compared with an assembly. The parts of a side are one group of the
    booleans, not one compound: OCCT takes interfering shapes within a group,
    and an assembly's parts often touch or overlap.

    The three are named BOTH, FIRST_ONLY and SECOND_ONLY (left out when
    empty), and coloured as a diff from the second to the first; the
    comparison renames and recolours them (`DiffResult.drawn`).

    Imports here: the worker is spawned and imports only what the diff needs,
    and the server process does not import OCP for this module.
    """
    from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_Operation, BOPAlgo_PaveFiller
    from OCP.BRepGProp import BRepGProp
    from OCP.collections import List_TopoDS_Shape
    from OCP.GProp import GProp_GProps
    from ocp_tessellate.convert import combined_bb, tessellate_group, to_ocpgroup
    from ocp_tessellate.kernels import encode_kernel_shapes
    from ocp_tessellate.utils import numpy_to_buffer_json
    from ocp_viewer_core.codec import default

    first, second = _solids(first_backend), _solids(second_backend)

    # One intersection for all three booleans: it is most of their cost
    # (measured: 24 s for three separate booleans, 11.5 s with one shared).
    filler = BOPAlgo_PaveFiller()
    arguments = List_TopoDS_Shape()
    for shape in first + second:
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
        result = bop.Shape()
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(result, properties)
        return result if properties.Mass() > MIN_VOLUME else None

    cut = BOPAlgo_Operation.BOPAlgo_CUT
    pieces = [
        # Grey first, as the prototype draws it: the coloured ones go over it.
        (BOTH, boolean(BOPAlgo_Operation.BOPAlgo_COMMON, first, second), COMMON_COLOR, COMMON_ALPHA),
        (FIRST_ONLY, boolean(cut, first, second), ADDED_COLOR, 1.0),
        (SECOND_ONLY, boolean(cut, second, first), REMOVED_COLOR, 1.0),
    ]
    pieces = [piece for piece in pieces if piece[1] is not None]
    if not pieces:
        raise RuntimeError("neither version has any volume")

    group, instances = to_ocpgroup(
        *(shape for _, shape, _, _ in pieces),
        names=[name for name, _, _, _ in pieces],
        colors=[color for _, _, color, _ in pieces],
        alphas=[alpha for _, _, _, alpha in pieces],
        modes=[None] * len(pieces),
    )
    # The tolerances left to ocp_tessellate's presets, which a show uses too
    # unless it is given others, so the diff is as fine as A was drawn.
    instances, shapes, mapping = tessellate_group(
        group, instances, {"render_edges": True, "render_normals": False, "timeit": False}
    )
    shapes["bb"] = combined_bb(shapes).to_dict()
    # Through JSON, as a show sends it, to plain values the pool can pickle.
    measured = orjson.loads(orjson.dumps(encode_kernel_shapes(mapping), default=default))
    return numpy_to_buffer_json({"instances": instances, "shapes": shapes}), measured


def _solids(backend):
    """The OCCT shapes of a backend message's parts, each placed where the model shows it.

    A part's `loc` is already the whole way down the tree, as the backend
    itself reads it (ocp_viewer_core backend.py `load_model`). Edges,
    vertices and other kernels' parts have no volume to compare and are
    left out.
    """
    from ocp_tessellate.ocp_utils.location import tq_to_loc
    from ocp_tessellate.ocp_utils.serialize import deserialize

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
            shapes.append(solid)

    walk(orjson.loads(backend)["model"])
    return shapes
