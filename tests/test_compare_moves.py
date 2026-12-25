"""The boolean diff part by part: a part that only moved is blue at its new place, its old place blue edges.

As test_compare_diff.py: the real server in-process, real shows, the page's
side spoken as the page speaks it. The versions are assemblies of plain
boxes and cylinders; each test reads the model the server draws, where each
part is (its group's and its own `loc` applied), and the `compare` entry of
the `tabs` message.
"""

import base64

import build123d as bd
import numpy as np
import pytest
from conftest import measure
from test_compare_diff import (  # noqa: F401 - real_show is an autouse fixture
    DIFF_TIMEOUT,
    b_reps_arrived,
    next_scene,
    real_show,
    show,
    strip,
    tab_action,
)

BLUE = "#1f6fff"
GREY = "#9e9e9e"
GREEN = "#26b340"
RED = "#d9261f"


# ==============================================================================
# Reading the drawn model
# ==============================================================================


def rotated(quaternion, vectors):
    """`vectors` (n x 3) turned by the unit quaternion (x, y, z, w)."""
    x, y, z, w = quaternion
    q = np.array([x, y, z])
    cross = np.cross(q, vectors)
    return vectors + 2 * w * cross + 2 * np.cross(q, cross)


def leaves(scene):
    """{leaf id: (leaf, its vertices in the world)}: each leaf's mesh moved by its `loc` and its groups'."""
    found = {}
    instances = scene["data"]["instances"]

    def placed(vertices, loc):
        if not loc:
            return vertices
        move, quaternion = loc
        return rotated(quaternion, vertices) + np.array(move)

    def walk(node, groups):
        for part in node.get("parts", []):
            if "parts" in part:
                walk(part, [part.get("loc"), *groups])
                continue
            buffer = instances[part["shape"]["ref"]]["vertices"]
            vertices = np.frombuffer(base64.b64decode(buffer["buffer"]), dtype=buffer["dtype"]).reshape(-1, 3)
            vertices = placed(vertices.astype(float), part.get("loc"))
            for loc in groups:
                vertices = placed(vertices, loc)
            found[part["id"]] = (part, vertices)

    walk(scene["data"]["shapes"], [])
    return found


def bounds(vertices):
    return tuple(tuple(round(float(v), 1) for v in values) for values in (vertices.min(0), vertices.max(0)))


def under(drawn, group):
    """{name: leaf} of the leaves right in `group`."""
    return {
        leaf_id.rsplit("/", 1)[1]: leaf
        for leaf_id, leaf in drawn.items()
        if leaf_id.rsplit("/", 1)[0] == group
    }


def look(leaf):
    part = leaf[0]
    return part["color"], part["alpha"]


def labels(scene):
    return sorted(label["text"] for label in scene["data"]["shapes"].get("annotations", {}).get("labels", []))


# ==============================================================================
# The versions: a rig of four parts, one of each kind
# ==============================================================================


def drilled(width, depth, height, hole):
    """A block with a vertical hole through its middle: a boolean result, so its location is where it is put."""
    return bd.Box(width, depth, height) - bd.Cylinder(hole, height)


def labelled(shape, label):
    shape.label = label
    return shape


def rig(version):
    """The rig: a base that stays, a slider that only moves down 1 mm, a clamp that moves 6 mm along y
    and gets a bigger hole, and a cover that gets a notch where it is.

    The cover is a plain box in the first version, which a show sends with
    its location at a corner of the box, and a boolean result in the second:
    a location change that is no move.
    """
    first = version == 1
    cover = bd.Box(10, 10, 2) if first else bd.Box(10, 10, 2) - bd.Pos(3, 3, 0) * bd.Box(4, 4, 2)
    return bd.Compound(
        children=[
            labelled(bd.Pos(0, 0, -2) * bd.Box(60, 40, 4), "base"),
            labelled(bd.Pos(-20, 0, 5 if first else 4) * drilled(10, 10, 10, 2), "slider"),
            labelled(bd.Pos(15, 0 if first else 6, 5) * drilled(8, 8, 10, 1 if first else 2), "clamp"),
            labelled(bd.Pos(0, 14, 1) * cover, "cover"),
        ],
        label="rig",
    )


def rig_diff(r, page, **show_kwargs):
    """lamp/main: rig 1, then rig 2 on screen, diff on: the diff scene as it arrives."""
    show(r, rig(1))
    show(r, rig(2), new_version=True)
    next_scene(page), next_scene(page)
    b_reps_arrived(r)
    tab_action(page, "compare", mode="diff")
    return next_scene(page, timeout=DIFF_TIMEOUT)


SLIDER_AT_A = ((-25.0, -5.0, -1.0), (-15.0, 5.0, 9.0))
SLIDER_AT_B = ((-25.0, -5.0, 0.0), (-15.0, 5.0, 10.0))
CLAMP_AT_A = ((11.0, 2.0, 0.0), (19.0, 10.0, 10.0))
CLAMP_AT_B = ((11.0, -4.0, 0.0), (19.0, 4.0, 10.0))


def test_each_part_is_drawn_as_it_differs_and_the_moved_ones_are_blue(standalone):
    r = standalone()
    with r.browser() as page:
        diff = rig_diff(r, page)
        drawn = leaves(diff)

        base = under(drawn, "/diff/base")
        assert list(base) == ["A∩B"] and look(base["A∩B"]) == (GREY, 0.18), "identical: grey"

        cover = under(drawn, "/diff/cover")
        assert set(cover) == {"A∩B", "B−A"}, "changed where it is, not moved: the notch is only in B"
        assert look(cover["B−A"]) == (RED, 1.0)
        assert bounds(cover["B−A"][1]) == ((1.0, 15.0, 0.0), (5.0, 19.0, 2.0))

        slider = under(drawn, "/diff/slider/moved")
        assert list(slider) == ["A∩B"], "moved only: no red, no green"
        assert look(slider["A∩B"]) == (BLUE, 0.35)
        assert slider["A∩B"][0]["edge_color"] == BLUE
        assert bounds(slider["A∩B"][1]) == SLIDER_AT_A, "at A's place"
        ghost = under(drawn, "/diff/slider")["B"]
        assert bounds(ghost[1]) == SLIDER_AT_B, "B's place"
        assert (ghost[0]["state"], ghost[0]["edge_color"]) == ([0, 1], BLUE), "as blue edges only"
        assert diff["config"]["states"]["/diff/slider/B"] == [0, 1]

        clamp = under(drawn, "/diff/clamp/moved")
        assert set(clamp) == {"A∩B", "B−A"}, "moved and changed: its common piece and its red piece travel"
        assert look(clamp["A∩B"]) == (BLUE, 0.35)
        assert look(clamp["B−A"]) == (RED, 1.0), "the bigger hole in A: B's ring around it is only in B"
        assert bounds(clamp["A∩B"][1]) == CLAMP_AT_A
        assert bounds(clamp["B−A"][1]) == ((13.0, 4.0, 0.0), (17.0, 8.0, 10.0)), "at A's place, with its part"
        assert bounds(under(drawn, "/diff/clamp")["B"][1]) == CLAMP_AT_B

        assert labels(diff) == ["Δy +6.00", "Δz −1.00"]
        assert {label["color"] for label in diff["data"]["shapes"]["annotations"]["labels"]} == {BLUE}

        ids = set(drawn)
        measure(page)
        r.wait(lambda viewer: ids <= set(viewer.backend.model)), "the measure tools work on every piece"

        compare = strip(page)["compare"]
        assert compare["legend"][-1] == {"color": BLUE, "style": "fill", "text": "moved"}
        assert compare["changes"] is True
        moves = {move["path"]: move for move in compare["moves"]}
        assert set(moves) == {"/diff/slider/moved", "/diff/clamp/moved"}
        slider_move = moves["/diff/slider/moved"]
        assert np.allclose(slider_move["centre"], [-20, 0, 5]), "the slider's centre of mass at B's place"
        assert np.allclose(slider_move["shift"], [0, 0, -1])
        assert slider_move["angle"] == pytest.approx(0, abs=1e-6)
        assert slider_move["label"] == "Δz −1.00"
        assert np.allclose(moves["/diff/clamp/moved"]["shift"], [0, 6, 0])


def test_swap_reads_the_moves_from_a_to_b(standalone):
    r = standalone()
    with r.browser() as page:
        rig_diff(r, page)
        tab_action(page, "swap")
        diff = next_scene(page, timeout=1)
        drawn = leaves(diff)

        assert bounds(under(drawn, "/diff/slider/moved")["A∩B"][1]) == SLIDER_AT_B, "at B's place"
        assert bounds(under(drawn, "/diff/slider")["A"][1]) == SLIDER_AT_A, "A's place as edges"
        clamp = under(drawn, "/diff/clamp/moved")
        assert look(clamp["B−A"]) == (GREEN, 1.0)
        assert bounds(clamp["B−A"][1]) == ((13.0, -2.0, 0.0), (17.0, 2.0, 10.0)), "at B's place"
        assert bounds(under(drawn, "/diff/clamp")["A"][1]) == CLAMP_AT_A
        assert labels(diff) == ["Δy −6.00", "Δz +1.00"]

        moves = {move["path"]: move for move in strip(page)["compare"]["moves"]}
        assert np.allclose(moves["/diff/slider/moved"]["centre"], [-20, 0, 4]), "starts at A's place"
        assert np.allclose(moves["/diff/slider/moved"]["shift"], [0, 0, 1])


def test_hiding_shape_changes_greys_changed_parts_for_every_page(standalone):
    r = standalone()
    with r.browser() as page:
        rig_diff(r, page)
        tab_action(page, "changes", shown=False)
        diff = next_scene(page, timeout=1)
        drawn = leaves(diff)

        cover = under(drawn, "/diff/cover")
        assert list(cover) == ["A"] and look(cover["A"]) == (GREY, 0.18), "whole, like an identical part"
        assert bounds(cover["A"][1]) == ((-5.0, 9.0, 0.0), (5.0, 19.0, 2.0))
        assert look(under(drawn, "/diff/clamp/moved")["B−A"]) == (RED, 1.0), "moved and changed keeps its red"
        assert strip(page)["compare"]["changes"] is False

        with r.browser() as reloaded:
            assert "/diff/cover/A" in leaves(next_scene(reloaded)), "a reload draws the same"

        tab_action(page, "compare", mode=None)
        next_scene(page)
        assert strip(page)["compare"]["changes"] is True, "off forgets it"


def test_unpaired_parts_are_diffed_whole_against_whole(standalone):
    """A renamed part that did not change is grey; parts that pair are classed as before."""
    r = standalone()
    with r.browser() as page:
        stay = bd.Pos(-20, 0, 0) * bd.Box(10, 10, 10)
        renamed = bd.Pos(20, 0, 0) * bd.Box(10, 10, 10)
        show(r, bd.Compound(children=[labelled(stay, "stay"), labelled(renamed, "old name")]))
        show(r, bd.Compound(children=[labelled(stay, "stay"), labelled(renamed, "new name")]), new_version=True)
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")
        drawn = leaves(next_scene(page, timeout=DIFF_TIMEOUT))

        assert list(under(drawn, "/diff/stay")) == ["A∩B"]
        top = under(drawn, "/diff")
        assert list(top) == ["A∩B"], "no red, no green: the renamed part is the same"
        assert look(top["A∩B"]) == (GREY, 0.18)
        assert bounds(top["A∩B"][1]) == ((15.0, -5.0, -5.0), (25.0, 5.0, 5.0))


def test_hiding_shape_changes_greys_the_unpaired_parts_too(standalone):
    """A renamed part that changed is in the whole-against-whole diff; hidden, its changes are grey too."""
    r = standalone()
    with r.browser() as page:
        stay = bd.Pos(-20, 0, 0) * bd.Box(10, 10, 10)
        show(r, bd.Compound(children=[labelled(stay, "stay"), labelled(bd.Pos(20, 0, 0) * bd.Box(10, 10, 10), "old")]))
        grown = bd.Pos(20, 0, 2) * bd.Box(10, 10, 14)
        show(r, bd.Compound(children=[labelled(stay, "stay"), labelled(grown, "new")]), new_version=True)
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")
        top = under(leaves(next_scene(page, timeout=DIFF_TIMEOUT)), "/diff")
        assert look(top["A−B"]) == (GREEN, 1.0), "shown: the part grew in A"

        tab_action(page, "changes", shown=False)
        top = under(leaves(next_scene(page, timeout=1)), "/diff")
        assert {look(leaf) for leaf in top.values()} == {(GREY, 0.18)}, "no red, no green"
        drawn = np.concatenate([leaf[1] for leaf in top.values()])
        assert bounds(drawn) == ((15.0, -5.0, -5.0), (25.0, 5.0, 9.0)), "A's part, whole"


def test_one_part_each_side_pairs_whatever_its_name(standalone):
    r = standalone()
    with r.browser() as page:
        show(r, labelled(bd.Box(20, 20, 10), "plate"))
        show(r, labelled(bd.Box(20, 20, 10) + bd.Pos(0, 0, 7.5) * bd.Box(4, 4, 5), "plate with boss"), new_version=True)
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")
        drawn = leaves(next_scene(page, timeout=DIFF_TIMEOUT))

        pieces = {leaf_id.rsplit("/", 1)[1]: leaf for leaf_id, leaf in drawn.items()}
        assert set(pieces) == {"A∩B", "A−B"}, "changed, as the whole-against-whole diff draws it"
        assert look(pieces["A−B"]) == (GREEN, 1.0)
        assert bounds(pieces["A−B"][1]) == ((-2.0, -2.0, 5.0), (2.0, 2.0, 10.0))


# ==============================================================================
# Turned parts: by their location, or with the turn baked into the geometry
# ==============================================================================


def keyed(at=(0, 0, 0), turn=0):
    """A bar with a hole off its middle, so its three principal moments differ; built where it is put,
    turned `turn` degrees about Z, so the placement is in the geometry and its location is none."""
    place = bd.Pos(*at) * bd.Rot(0, 0, turn)
    return place * bd.Box(20, 10, 4) - place * bd.Pos(5, 0, 0) * bd.Cylinder(2, 4)


def turned(version):
    first = version == 1
    return bd.Compound(
        children=[
            labelled(keyed() if first else bd.Rot(0, 0, 15) * keyed(), "by location"),
            labelled(keyed((40, 0, 0)) if first else keyed((70, 3, 0)), "baked shift"),
            labelled(keyed((-50, 0, 0)) if first else keyed((-50, 0, 0), turn=15), "baked turn"),
        ],
        label="turned",
    )


def test_a_turned_part_is_found_and_labelled_with_its_turn(standalone):
    r = standalone()
    with r.browser() as page:
        show(r, turned(1))
        show(r, turned(2), new_version=True)
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")
        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        drawn = leaves(diff)

        for name in ("by location", "baked shift", "baked turn"):
            assert list(under(drawn, f"/diff/{name}/moved")) == ["A∩B"], f"{name}: moved, nothing changed"
        moves = {move["path"].split("/")[2]: move for move in strip(page)["compare"]["moves"]}
        assert moves["baked shift"]["label"] == "Δx +30.00 Δy +3.00"
        # Turned about the bar's middle, so its centre of mass, off the middle, moves a little too.
        assert moves["baked turn"]["label"] == "Δx +0.01 Δy −0.09, turned 15° about Z"
        assert moves["by location"]["label"].endswith("turned 15° about Z")
        assert moves["by location"]["angle"] == pytest.approx(15)
        assert np.allclose(moves["by location"]["axis"], [0, 0, 1])

        # The turned part drawn at A's place, where the second version has it.
        body = under(drawn, "/diff/baked turn/moved")["A∩B"][1]
        expected = keyed((-50, 0, 0), turn=15).bounding_box()
        assert bounds(body) == bounds(np.array([tuple(expected.min), tuple(expected.max)]))


# ==============================================================================
# Animating the moves (ticket 03)
# ==============================================================================


def axis_turn(axis, degrees):
    """The unit quaternion (x, y, z, w) of a turn of `degrees` about `axis`."""
    half = np.radians(degrees) / 2
    return (*(np.sin(half) * np.asarray(axis, dtype=float) / np.linalg.norm(axis)), np.cos(half))


def start_pose(move, vertices):
    """`vertices` at the drawn place taken to where the animation starts, as the renderer's
    `Viewer.startMoves` takes a group (three-cad-viewer `scene/moves.ts`): back by the shift,
    then turned back by the angle about the centre."""
    centre = np.asarray(move["centre"]) + np.asarray(move["shift"])
    return rotated(axis_turn(move["axis"], -move["angle"]), vertices - centre) + np.asarray(move["centre"])


def assert_moves_start_at_the_ghost(diff, moves, ghost_letter):
    drawn = leaves(diff)
    for move in moves:
        part = move["path"].rsplit("/", 1)[0]
        body = under(drawn, move["path"])["A∩B"][1]
        ghost = under(drawn, part)[ghost_letter][1]
        assert np.allclose(start_pose(move, body).min(0), ghost.min(0), atol=1e-3), part
        assert np.allclose(start_pose(move, body).max(0), ghost.max(0), atol=1e-3), part


def test_each_move_starts_at_the_old_place_and_ends_where_the_part_is_drawn(standalone):
    """The renderer's loop goes from the drawn place (the group's rest pose) to where the move came
    from: there the moving body covers the ghost's edges, also for turned parts, and swapped."""
    r = standalone()
    with r.browser() as page:
        show(r, turned(1), project="turned")
        show(r, turned(2), project="turned", new_version=True)
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")
        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        moves = strip(page)["compare"]["moves"]
        assert len(moves) == 3
        assert_moves_start_at_the_ghost(diff, moves, "B")

        tab_action(page, "swap")
        swapped = next_scene(page, timeout=1)
        moves = strip(page)["compare"]["moves"]
        assert_moves_start_at_the_ghost(swapped, moves, "A")


def test_animating_moves_is_the_servers_state_for_every_page(standalone):
    r = standalone()
    with r.browser() as page:
        rig_diff(r, page)
        assert strip(page)["compare"]["animate"] is False

        tab_action(page, "animate", on=True)
        assert strip(page)["compare"]["animate"] is True, "no new scene: the page moves what it has"
        with r.browser() as reloaded:
            next_scene(reloaded)
            assert strip(reloaded)["compare"]["animate"] is True, "a reload animates too"

        tab_action(page, "compare", mode="overlay")
        next_scene(page)
        assert strip(page)["compare"]["animate"] is False, "leaving the diff stops it"
        tab_action(page, "animate", on=True)
        assert strip(page)["compare"]["animate"] is False, "only in the diff"

        tab_action(page, "compare", mode="diff")
        next_scene(page, timeout=DIFF_TIMEOUT)
        tab_action(page, "animate", on=True)
        strip(page)
        tab_action(page, "compare", mode=None)
        next_scene(page)
        assert strip(page)["compare"]["animate"] is False, "compare off stops it"


def nudged(version):
    """A plate that stays, a block that moves 0.1 mm along x, a bar turned 1° about Z, and a block
    that moves 20 mm: the first two are tiny against the 100 mm plate, the last is not."""
    first = version == 1
    return bd.Compound(
        children=[
            labelled(bd.Pos(0, 0, -2) * bd.Box(100, 40, 4), "plate"),
            labelled(bd.Pos(-30 if first else -29.9, 0, 5) * drilled(10, 10, 10, 2), "nudged"),
            labelled(keyed() if first else bd.Rot(0, 0, 1) * keyed(), "tilted"),
            labelled(bd.Pos(30, 0 if first else 20, 5) * drilled(8, 8, 10, 1), "pushed"),
        ],
        label="nudged",
    )


def test_tiny_moves_are_shown_larger_in_the_animation_and_their_labels_say_so(standalone):
    r = standalone()
    with r.browser() as page:
        show(r, nudged(1), project="nudged")
        show(r, nudged(2), project="nudged", new_version=True)
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")
        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        moves = {move["path"].split("/")[2]: move for move in strip(page)["compare"]["moves"]}

        assert moves["nudged"]["shown"] == pytest.approx(10), "0.1 mm is under 1 % of the model"
        assert moves["tilted"]["shown"] == pytest.approx(10), "1° is under 2°"
        assert moves["pushed"]["shown"] == 1, "20 mm is shown as it is"
        assert np.allclose(moves["nudged"]["shift"], [0.1, 0, 0]), "the true move; the page scales it"

        # Each label travels with its part's moving group, which the page moves.
        attached = {label["text"]: label.get("group") for label in diff["data"]["shapes"]["annotations"]["labels"]}
        assert attached["Δx +0.10"] == "/diff/nudged/moved"
        assert attached["Δy +20.00"] == "/diff/pushed/moved"


def test_a_move_too_small_to_print_still_has_a_label():
    """A move under the label's rounding (0.005 mm, 0.05°) says how small it is rather than nothing."""
    from ocp_viewer.server.diff import Motion, delta_text

    tiny = Motion(centre=(0.0, 0.0, 0.0), shift=(0.001, 0.0, 0.0), axis=(0.0, 0.0, 1.0), angle=0.0)
    assert delta_text(tiny) == "moved under 0.005 mm and 0.05°"
    turned = Motion(centre=(0.0, 0.0, 0.0), shift=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0), angle=0.01)
    assert delta_text(turned) == "moved under 0.005 mm and 0.05°"
