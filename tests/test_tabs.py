"""Tabs: each `show(scene=...)` goes to a tab of its own, and the page switches between them.

Against the real server, in-process (see conftest.py), with the page's side
spoken as the page speaks it: `U` messages with `command: "tab"`.
"""

import time

import build123d
import orjson
import pytest
from conftest import measure
from ocp_viewer_core.comms import MessageType

import ocp_viewer


def model(name, scene=None, reset_camera="reset", **config):
    """A model message as `show()` sends it, into the tab `scene`."""
    shapes = {"parts": [{"name": name}], "bb": {}}
    if scene is not None:
        shapes["scene"] = scene
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": reset_camera, "_splash": False, **config},
        "count": 1,
    }


def part_name(message):
    return message["data"]["shapes"]["parts"][0]["name"]


def tab_action(page, action, name):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, "id": name}}).decode())


def next_scene(page):
    return orjson.loads(page.recv(timeout=5))


def nothing_arrives(page, seconds=0.3):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def strip(page):
    """The last tab strip the page was sent, once nothing more arrives; no scene may arrive meanwhile."""
    nothing_arrives(page)
    return page.tabs[-1]


def wait_for(predicate, timeout=5):
    deadline = time.time() + timeout
    while not predicate():
        assert time.time() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def backend_loads(standalone, monkeypatch):
    """A running viewer whose backend records the model of every load instead of loading it."""
    r = standalone(title="caro")
    loads = []
    monkeypatch.setattr(r.viewer.backend, "handle_event", lambda message, kind: loads.append(message) if kind == MessageType.DATA else None)
    return r, loads


def test_show_names_its_tab_next_to_the_annotations(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")
    box = build123d.Box(1, 1, 1)
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, scene="option B", progress=None)
    assert shapes["scene"] == "option B"
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, progress=None)
    assert "scene" not in shapes, "the next show goes to the default tab again"


def test_show_refuses_a_scene_that_is_not_a_name():
    with pytest.raises(ValueError, match="scene="):
        ocp_viewer.show(build123d.Box(1, 1, 1), scene="")


def test_each_scene_gets_a_tab_and_the_last_show_is_on_screen(standalone):
    r = standalone(title="caro")
    with r.browser() as page:
        r.python("D", model("box", scene="A"))
        r.python("D", model("cyl", scene="B"))
        assert part_name(next_scene(page)) == "box"
        assert part_name(next_scene(page)) == "cyl"
        tabs = strip(page)
        assert [t["id"] for t in tabs["tabs"]] == ["A", "B"]
        assert tabs["active"] == "B"
        assert tabs["title"] == "B", "the page title names the tab, for Copy for agent"


# A camera the page could report, as three-cad-viewer does on every render.
CAMERA = {"position": [10, 0, 0], "quaternion": [0, 0, 0, 1], "target": [0, 0, 0], "zoom": 1.5}


def test_selecting_a_tab_sends_its_model_again_with_the_camera_its_show_asked_for(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("box", scene="A", position=[1, 2, 3], zoom=2))
        r.python("D", model("cyl", scene="B"))
        next_scene(page), next_scene(page)
        tab_action(page, "select", "A")
        again = next_scene(page)
        assert part_name(again) == "box"
        assert again["config"]["resetCamera"] == "reset"
        assert (again["config"]["position"], again["config"]["zoom"]) == ([1, 2, 3], 2), (
            "a tab not left since its show gets the camera the show asked for, not B's"
        )
        assert strip(page)["active"] == "A"


def test_each_tab_gets_back_the_camera_it_had_when_it_was_left(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("box", scene="A"))
        next_scene(page)
        page.send("U:" + orjson.dumps({"command": "status", "text": CAMERA}).decode())
        r.wait(lambda v: v.status.get("position") == CAMERA["position"])
        r.python("D", model("cyl", scene="B", position=[0, 9, 0]))
        assert part_name(next_scene(page)) == "cyl", "a show puts its tab on screen with its own camera"
        assert strip(page)["tabs"][0]["camera"] == CAMERA, "the strip says A's camera, for a Ctrl+click on A"
        tab_action(page, "select", "A")
        back = next_scene(page)
        assert back["config"]["resetCamera"] == "reset"
        assert {key: back["config"][key] for key in CAMERA} == CAMERA, "A's camera when the show left it"


def test_a_show_without_a_scene_goes_to_the_default_tab_titled_like_the_viewer(standalone):
    r = standalone(title="caro")
    with r.browser() as page:
        r.python("D", model("box"))
        next_scene(page)
        tabs = strip(page)
        assert tabs["tabs"][0]["id"] == "show"
        assert tabs["title"] == "caro"


def test_the_backend_measures_the_model_of_the_tab_on_screen(backend_loads):
    r, loads = backend_loads
    with r.browser() as page:
        r.python("D", model("box", scene="A"))
        r.python("B", {"model": "box-shapes"}, reply=True)
        r.python("D", model("cyl", scene="B"))
        r.python("B", {"model": "cyl-shapes"}, reply=True)
        assert loads == ["box-shapes", "cyl-shapes"]
        tab_action(page, "select", "A")
        wait_for(lambda: r.viewer.tabs.active == "A")
        assert len(loads) == 2, "a tab only looked at is not loaded: the next click would wait for it"
        measure(page)
        wait_for(lambda: len(loads) == 3)
        assert loads[-1] == "box-shapes"


def test_a_backend_model_that_overtakes_its_model_waits_for_it(backend_loads):
    """`show()` sends the model and its backend model on two connections, which the server may take in either order."""
    r, loads = backend_loads
    with r.browser() as page:
        r.python("D", model("box", scene="A"))
        r.python("B", {"model": "box-shapes"}, reply=True)
        next_scene(page)
        r.python("B", {"model": "cyl-shapes"}, reply=True)
        assert loads == ["box-shapes"], "not measured as the box"
        r.python("D", model("cyl", scene="A"))
        next_scene(page)
        wait_for(lambda: loads == ["box-shapes", "cyl-shapes"])
        assert orjson.loads(r.viewer.tabs.get("A").backend) == {"model": "cyl-shapes"}


def test_a_plain_show_forgets_the_backend_model_of_the_model_it_replaces(backend_loads):
    r, _loads = backend_loads
    with r.browser() as page:
        r.python("D", model("box", scene="A"))
        r.python("B", {"model": "box-shapes"}, reply=True)
        r.python("D", model("cyl", scene="A"))
        next_scene(page), next_scene(page)
        assert r.viewer.tabs.get("A").backend is None, "the box's B-rep is not the cylinder's"
        r.python("B", {"model": "cyl-shapes"}, reply=True)
        assert orjson.loads(r.viewer.tabs.get("A").backend) == {"model": "cyl-shapes"}


def test_a_backend_model_for_a_tab_off_screen_waits_for_the_switch(backend_loads):
    r, loads = backend_loads
    with r.browser() as page:
        r.python("D", model("box", scene="A"))
        r.python("B", {"model": "box-shapes"}, reply=True)
        tab_action(page, "select", "A")  # already on screen: nothing to do
        r.viewer.tabs.add("file:/x.step", kind="file")
        r.viewer.tabs.get("file:/x.step").scene.take_data(orjson.dumps(model("x")).decode())
        # A file tab reloading: its model and backend model arrive while A is on screen.
        r.python("D", model("x2", scene="file:/x.step"))
        r.python("B", {"model": "x-shapes"}, reply=True)
        assert loads == ["box-shapes"], "A stays measurable"
        assert part_name(next_scene(page)) == "box"
        nothing_arrives(page)
        assert r.viewer.tabs.active == "A", "a reload does not switch to its tab"
        tab_action(page, "select", "file:/x.step")
        assert part_name(next_scene(page)) == "x2"
        measure(page)
        wait_for(lambda: loads[-1] == "x-shapes")


def test_closing_the_tab_on_screen_puts_its_neighbour_there(standalone):
    r = standalone()
    with r.browser() as page:
        for name in ("A", "B", "C"):
            r.python("D", model(name, scene=name))
            next_scene(page)
        tab_action(page, "select", "B")
        assert part_name(next_scene(page)) == "B"
        tab_action(page, "close", "B")
        assert part_name(next_scene(page)) == "C", "the next one, as in a browser"
        tab_action(page, "close", "A")
        nothing_arrives(page)  # off screen: only the strip changes
        tab_action(page, "close", "C")
        assert next_scene(page) == {"type": "clear"}
        assert strip(page)["tabs"] == []
        assert r.viewer.tabs.active is None


def test_a_page_that_registers_gets_the_strip_and_the_tab_on_screen(standalone):
    r = standalone()
    r.python("D", model("box", scene="A"))
    r.python("D", model("cyl", scene="B"))
    with r.browser(tabs=True) as page:
        strip = next_scene(page)
        assert strip["type"] == "tabs"
        assert [t["id"] for t in strip["tabs"]] == ["A", "B"]
        assert part_name(next_scene(page)) == "cyl"
        nothing_arrives(page)


def test_a_config_goes_with_the_tab_on_screen(standalone):
    r = standalone()
    r.python("D", model("box", scene="A"))
    r.python("S", {"type": "ui", "config": {"axes": True}})
    r.python("D", model("cyl", scene="B"))
    with r.browser() as page:
        assert part_name(next_scene(page)) == "cyl"
        nothing_arrives(page)
        tab_action(page, "select", "A")
        assert part_name(next_scene(page)) == "box"
        assert next_scene(page) == {"type": "ui", "config": {"axes": True}}
