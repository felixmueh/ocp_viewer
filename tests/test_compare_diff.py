"""Comparing versions by a boolean diff: what only A has green, what only B has red, what both have grey.

Against the real server, in-process (see conftest.py), with real shows: the
diff works on the B-rep each show sends after its model (the `B` message), so
the canned-data stub is off here, as in test_file_tabs.py. The page's side is
spoken as the page speaks it, and the tests read the model the server draws
and the `compare` entry of the `tabs` message.
"""

import base64

import build123d as bd
import numpy as np
import orjson
import pytest
from conftest import measure
from ocp_viewer_core.codec import default
from ocp_viewer_core.comms import MessageType
from ocp_viewer_core.websocket import WebSocketComms

import ocp_viewer
from ocp_viewer.server.tabs import file_tab_name, tab_id

# The booleans run in a worker process the first diff starts, which takes a
# second or so before the booleans themselves.
DIFF_TIMEOUT = 30


@pytest.fixture(autouse=True)
def real_show(monkeypatch):
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)


def show(r, shape, scene="main", project="lamp", **kwargs):
    ocp_viewer.show(shape, port=r.port, scene=scene, project=project, **kwargs)


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def next_scene(page, timeout=10):
    return orjson.loads(page.recv(timeout=timeout))


def nothing_arrives(page, seconds=0.5):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def strip(page):
    """The last tab strip the page was sent, once nothing more arrives; no scene may arrive meanwhile."""
    nothing_arrives(page)
    return page.tabs[-1]


def parts(scene):
    """{name: part} of the drawn model's leaves."""
    found = {}

    def walk(node):
        for part in node.get("parts", []):
            if "parts" in part:
                walk(part)
            else:
                found[part["name"]] = part

    walk(scene["data"]["shapes"])
    return found


def bounds(scene, part):
    """The part's mesh bounds as ((xmin, ymin, zmin), (xmax, ymax, zmax)), rounded to 0.1 mm.

    The mesh is in the part's own coordinates, which its `loc` moves, here
    without a rotation.
    """
    buffer = scene["data"]["instances"][part["shape"]["ref"]]["vertices"]
    vertices = np.frombuffer(base64.b64decode(buffer["buffer"]), dtype=buffer["dtype"]).reshape(-1, 3)
    (move, rotation) = part["loc"]
    assert rotation == [0.0, 0.0, 0.0, 1.0]
    vertices = vertices + np.array(move)
    return tuple(tuple(round(float(v), 1) for v in values) for values in (vertices.min(0), vertices.max(0)))


def plate():
    """The baseline: a 20 x 20 x 10 plate around the origin."""
    return bd.Box(20, 20, 10)


def plate_with_boss_and_notch():
    """The next version, as an assembly of two parts: a notch cut out of the plate's corner, a boss on top."""
    notched = bd.Box(20, 20, 10) - bd.Pos(8, 8, 0) * bd.Box(4, 4, 10)
    notched.label = "plate"
    boss = bd.Pos(0, 0, 7.5) * bd.Box(4, 4, 5)
    boss.label = "boss"
    return bd.Compound(children=[notched, boss])


BOSS = ((-2.0, -2.0, 5.0), (2.0, 2.0, 10.0))
NOTCH = ((6.0, 6.0, -5.0), (10.0, 10.0, 5.0))

LAMP_MAIN = tab_id("lamp", "main")


def scene_names(scene):
    return set(parts(scene))


def b_reps_arrived(r):
    """Wait until the B-reps of what is compared are in: each show's follows its model on a connection of its own."""
    r.wait(lambda viewer: viewer.compare.why_not(viewer.tabs)["diff"] is None)


def test_diff_paints_what_only_a_has_green_what_only_b_has_red_and_both_grey(standalone):
    """A is usually the newest version, so what it added is green and what it removed red."""
    r = standalone()
    with r.browser() as page:
        show(r, plate())
        show(r, plate_with_boss_and_notch(), new_version=True)  # A; the plate is B, its baseline
        next_scene(page), next_scene(page)
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")

        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        assert any(tabs["compare"]["busy"] == ["diff"] for tabs in page.tabs), "the button spins meanwhile"
        drawn = parts(diff)
        assert scene_names(diff) == {"A∩B", "A−B", "B−A"}, "A stays on screen until the diff is there"
        assert (drawn["A−B"]["color"], drawn["A−B"]["alpha"]) == ("#26b340", 1.0)
        assert (drawn["B−A"]["color"], drawn["B−A"]["alpha"]) == ("#d9261f", 1.0)
        assert (drawn["A∩B"]["color"], drawn["A∩B"]["alpha"]) == ("#9e9e9e", 0.18)
        assert bounds(diff, drawn["A−B"]) == BOSS, "the boss is only in A, one whole with the plate"
        assert bounds(diff, drawn["B−A"]) == NOTCH, "the notch's volume is only in B"
        assert diff["config"]["resetCamera"] == "keep", "diff keeps the camera"
        ids = {part["id"] for part in drawn.values()}
        measure(page)
        r.wait(lambda viewer: ids <= set(viewer.backend.model)), "the measure tools work on the diff's parts"

        compare = strip(page)["compare"]
        assert compare["mode"] == "diff"
        assert compare["busy"] == []
        assert compare["modes"]["diff"] is None
        assert compare["legend"] == [
            {"color": "#26b340", "style": "fill", "text": "only in A"},
            {"color": "#d9261f", "style": "fill", "text": "only in B"},
            {"color": "#9e9e9e", "style": "fill", "text": "in both"},
        ], 'nothing moved: no "moved" in the legend'


def held_back(monkeypatch, r, shape, **kwargs):
    """Show `shape`, but keep its model and B-rep messages back: {"D": bytes, "B": bytes}, to send in any order.

    The questions the show asks the server (status, config) still go to it.
    """
    held = {}
    send = WebSocketComms._send

    def hold(self, data, message_type, port=None, timeit=False):
        if message_type in (MessageType.DATA, MessageType.BACKEND):
            held["D" if message_type == MessageType.DATA else "B"] = orjson.dumps(data, default=default)
            return None
        return send(self, data, message_type, port, timeit)

    with monkeypatch.context() as patched:
        patched.setattr(WebSocketComms, "_send", hold)
        show(r, shape, **kwargs)
    return held


def test_a_b_rep_that_overtakes_its_model_still_goes_to_its_version(standalone, monkeypatch):
    """`show()` sends the model and the B-rep on two connections, which the server may take in either order."""
    r = standalone()
    with r.browser() as page:
        show(r, plate())
        next_scene(page)
        held = held_back(monkeypatch, r, plate_with_boss_and_notch(), new_version=True)
        r.python("B", held["B"], reply=True)
        r.python("D", held["D"])
        next_scene(page)
        b_reps_arrived(r)
        measure(page)
        r.wait(lambda viewer: any(path.endswith("/boss") for path in viewer.backend.model)), "the measure tools have it too"
        tab_action(page, "compare", mode="diff")

        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        drawn = parts(diff)
        assert bounds(diff, drawn["A−B"]) == BOSS
        assert bounds(diff, drawn["B−A"]) == NOTCH


def two_versions(r, page):
    """lamp/main: the plate, then the plate with boss and notch on screen, both B-reps in."""
    show(r, plate())
    show(r, plate_with_boss_and_notch(), new_version=True)
    next_scene(page), next_scene(page)
    b_reps_arrived(r)


def until_tabs(page, predicate, timeout=DIFF_TIMEOUT):
    """Read the tab strips the page is sent until one satisfies `predicate`; no scene may arrive meanwhile."""
    seen = len(page.tabs)
    while not any(predicate(tabs) for tabs in page.tabs[seen:]):
        with pytest.raises(TimeoutError):
            page.recv(timeout=0.2)
        timeout -= 0.2
        assert timeout > 0, "the tab strip never got there"


def test_other_modes_work_while_the_diff_is_computed_and_coming_back_finds_it(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="diff")
        tab_action(page, "compare", mode="side")
        row = next_scene(page)
        assert {group["name"] for group in row["data"]["shapes"]["parts"]} == {"A main 2∕2", "B main 1∕2"}
        assert page.tabs[-1]["compare"]["busy"] == ["diff"], "switching away does not cancel the diff"

        until_tabs(page, lambda tabs: tabs["compare"]["busy"] == [])
        tab_action(page, "compare", mode="diff")
        diff = next_scene(page, timeout=1)
        assert scene_names(diff) == {"A∩B", "A−B", "B−A"}, "computed while side by side was on screen"
        assert strip(page)["compare"]["busy"] == []


CAMERA = {"position": [10, 0, 0], "quaternion": [0, 0, 0, 1], "target": [0, 0, 0], "zoom": 1.5}
ROW_CAMERA = {"position": [0, 50, 0], "quaternion": [0.5, 0.5, 0.5, 0.5], "target": [9, 0, 0], "zoom": 0.4}


def report_camera(r, page, camera):
    page.send("U:" + orjson.dumps({"command": "status", "text": camera}).decode())
    r.wait(lambda v: v.status.get("position") == camera["position"])


def test_diff_after_side_by_side_goes_back_to_the_camera_from_before_and_keeps_it(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        report_camera(r, page, CAMERA)
        tab_action(page, "compare", mode="side")
        assert next_scene(page)["config"]["resetCamera"] == "reset", "side by side fits the view to its row"
        report_camera(r, page, ROW_CAMERA)

        tab_action(page, "compare", mode="diff")
        a = next_scene(page)
        assert scene_names(a) == {"plate", "boss"}, "A, while the diff is computed"
        assert {key: a["config"][key] for key in CAMERA} == CAMERA
        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        assert diff["config"]["resetCamera"] == "keep"
        assert not set(CAMERA) & set(diff["config"]), "A's camera is not the diff's"

        tab_action(page, "compare", mode=None)
        back = next_scene(page)
        assert scene_names(back) == {"plate", "boss"}
        assert back["config"]["resetCamera"] == "keep", "leaving diff keeps the camera"


def test_a_show_into_a_draws_the_new_model_then_its_diff(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="diff")
        next_scene(page, timeout=DIFF_TIMEOUT)

        taller = bd.Box(20, 20, 10) + bd.Pos(0, 0, 8) * bd.Box(4, 4, 6)
        taller.label = "taller"
        show(r, taller)  # replaces A, the newest version
        assert scene_names(next_scene(page)) == {"taller"}, "the new A, while its diff is computed"
        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        assert scene_names(diff) == {"A∩B", "A−B"}, "never the old A's B-rep with the new model"
        assert bounds(diff, parts(diff)["A−B"]) == ((-2.0, -2.0, 5.0), (2.0, 2.0, 11.0))
        assert diff["config"]["resetCamera"] == "keep"


def test_diff_of_two_step_file_tabs(standalone, tmp_path):
    r = standalone()
    before, after = tmp_path / "before.step", tmp_path / "after.step"
    bd.export_step(plate(), str(before))
    bd.export_step(plate_with_boss_and_notch(), str(after))
    with r.browser() as page:
        ocp_viewer.open_file(before, port=r.port)
        ocp_viewer.open_file(after, port=r.port)
        next_scene(page, timeout=20), next_scene(page, timeout=20)
        tab_action(page, "pin", id=file_tab_name(before))
        b_reps_arrived(r)
        tab_action(page, "compare", mode="diff")

        diff = next_scene(page, timeout=DIFF_TIMEOUT)
        drawn = parts(diff)
        assert bounds(diff, drawn["A−B"]) == BOSS
        assert bounds(diff, drawn["B−A"]) == NOTCH


def test_diff_is_greyed_for_a_mesh_file_and_the_other_modes_are_not(standalone, tmp_path):
    r = standalone()
    mesh = tmp_path / "before.stl"
    bd.export_stl(plate(), str(mesh))
    with r.browser() as page:
        ocp_viewer.open_file(mesh, port=r.port)
        next_scene(page, timeout=20)
        show(r, plate_with_boss_and_notch(), project=None)
        next_scene(page)
        tab_action(page, "pin", id=file_tab_name(mesh))
        r.wait(lambda viewer: viewer.tabs.active_tab().backend is not None)

        compare = strip(page)["compare"]
        assert compare["modes"]["diff"] == "diff needs B-rep (STEP or a shown model)"
        assert compare["modes"]["side"] is None
        tab_action(page, "compare", mode="diff")
        nothing_arrives(page)
        assert r.viewer.compare.mode is None


def test_swap_reads_the_diff_the_other_way_without_computing_it_again(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="diff")
        next_scene(page, timeout=DIFF_TIMEOUT)

        tab_action(page, "swap")
        diff = next_scene(page, timeout=1)
        drawn = parts(diff)
        assert scene_names(diff) == {"A∩B", "A−B", "B−A"}, "the same pieces, the same names"
        assert (drawn["B−A"]["color"], bounds(diff, drawn["B−A"])) == ("#26b340", NOTCH), "green: only in B"
        assert (drawn["A−B"]["color"], bounds(diff, drawn["A−B"])) == ("#d9261f", BOSS), "red: only in A"
        assert diff["config"]["resetCamera"] == "keep"
        compare = strip(page)["compare"]
        assert compare["swapped"] is True
        assert compare["busy"] == [], "the swap only recoloured the cuts"
        assert [(entry["color"], entry["text"]) for entry in compare["legend"]] == [
            ("#26b340", "only in B"),
            ("#d9261f", "only in A"),
            ("#9e9e9e", "in both"),
        ]

        tab_action(page, "swap")
        drawn = parts(next_scene(page, timeout=1))
        assert (drawn["A−B"]["color"], drawn["B−A"]["color"]) == ("#26b340", "#d9261f"), "and back"


def test_the_diff_of_a_pair_is_found_whichever_of_the_two_is_on_screen(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="diff")
        next_scene(page, timeout=DIFF_TIMEOUT)

        # The plate on screen, the boss and notch pinned: the same two versions, A and B the other way.
        tab_action(page, "pin", id=LAMP_MAIN)
        next_scene(page)  # the same diff again: a pin on A's own version is left out
        tab_action(page, "version", id=LAMP_MAIN, index=0)
        diff = next_scene(page, timeout=1)
        drawn = parts(diff)
        assert (drawn["A−B"]["color"], bounds(diff, drawn["A−B"])) == ("#26b340", NOTCH), "only in A, the plate"
        assert (drawn["B−A"]["color"], bounds(diff, drawn["B−A"])) == ("#d9261f", BOSS)
        assert strip(page)["compare"]["busy"] == [], "from the cache"


def canned_model(name, new_version=None):
    shapes = {"version": 3, "parts": [{"id": f"/Group/{name}", "name": name, "shape": {"ref": 0}}], "bb": {}}
    shapes.update(scene="main", project="lamp", **({"new_version": new_version} if new_version else {}))
    return {"data": {"instances": [{}], "shapes": shapes}, "type": "data", "config": {}, "count": 1}


def test_a_diff_that_fails_says_why_and_leaves_a_on_screen(standalone):
    r = standalone()
    broken = {"model": {"id": "/Group", "parts": [{"id": "/Group/x", "shape": {"obj": "bm90IGEgQi1yZXA="}}]}}
    with r.browser() as page:
        r.python("D", canned_model("v1"))
        r.python("B", broken, reply=True)
        r.python("D", canned_model("v2", new_version=True))
        r.python("B", broken, reply=True)
        next_scene(page), next_scene(page)
        tab_action(page, "compare", mode="diff")

        until_tabs(page, lambda tabs: (tabs["compare"]["modes"]["diff"] or "").startswith("diff failed"))
        compare = strip(page)["compare"]
        assert compare["busy"] == []
        assert compare["mode"] == "diff", "on, to come back with versions that can be diffed"
