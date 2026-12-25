"""Versions in a tab: kept when the show asks for it, stepped through from the page.

Against the real server, in-process (see conftest.py), with the page's side
spoken as the page speaks it.
"""

import re

import build123d
import orjson
import pytest

from conftest import measure
from ocp_viewer_core.comms import MessageType
import ocp_viewer
from ocp_viewer.server.tabs import tab_id


def model(name, scene=None, project=None, new_version=None, reset_camera="reset"):
    """A model message as `show()` sends it, into the tab `scene` of `project`."""
    shapes = {"parts": [{"name": name}], "bb": {}}
    if scene is not None:
        shapes["scene"] = scene
    if project is not None:
        shapes["project"] = project
    if new_version is not None:
        shapes["new_version"] = new_version
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": reset_camera, "_splash": False},
        "count": 1,
    }


def part_name(message):
    return message["data"]["shapes"]["parts"][0]["name"]


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def step_to(page, name, index):
    tab_action(page, "version", id=name, index=index)


def next_scene(page):
    return orjson.loads(page.recv(timeout=5))


def nothing_arrives(page, seconds=0.3):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def strip(page):
    """The last tab strip the page was sent, once nothing more arrives; no scene may arrive meanwhile."""
    nothing_arrives(page)
    return page.tabs[-1]


def tab(strip, name):
    return next(t for t in strip["tabs"] if t["id"] == name)


LAMP_MAIN = tab_id("lamp", "main")


def test_show_asks_for_a_new_version_next_to_the_scene(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")
    box = build123d.Box(1, 1, 1)
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, scene="main", new_version=True, progress=None)
    assert shapes["new_version"] is True
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, new_version="thicker wall", progress=None)
    assert shapes["new_version"] == "thicker wall"
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, progress=None)
    assert "new_version" not in shapes, "the next show replaces the version again"
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, new_version=False, progress=None)
    assert "new_version" not in shapes
    with pytest.raises(ValueError, match="new_version="):
        ocp_viewer.show(box, new_version="")


def test_a_new_version_keeps_the_one_before_and_a_plain_show_replaces_the_newest(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        assert part_name(next_scene(page)) == "A"
        assert [v["index"] for v in tab(strip(page), LAMP_MAIN)["versions"]] == [0]

        r.python("D", model("B", scene="main", project="lamp", new_version="thicker wall"))
        assert part_name(next_scene(page)) == "B"
        main = tab(strip(page), LAMP_MAIN)
        assert [(v["index"], v["name"]) for v in main["versions"]] == [(0, None), (1, "thicker wall")]
        assert main["version"] == 1, "the new version is on screen"

        r.python("D", model("C", scene="main", project="lamp"))
        assert part_name(next_scene(page)) == "C"
        main = tab(strip(page), LAMP_MAIN)
        assert [(v["index"], v["name"]) for v in main["versions"]] == [(0, None), (1, "thicker wall")], (
            "a plain show replaces the newest version and keeps its name"
        )
        assert main["version"] == 1


CAMERA = {"position": [10, 0, 0], "quaternion": [0, 0, 0, 1], "target": [0, 0, 0], "zoom": 1.5}


def three_versions(r, page):
    """lamp/main with the versions A, B ("thicker wall") and C, C on screen."""
    r.python("D", model("A", scene="main", project="lamp"))
    r.python("D", model("B", scene="main", project="lamp", new_version="thicker wall"))
    r.python("D", model("C", scene="main", project="lamp", new_version=True))
    for _ in range(3):
        next_scene(page)


def test_stepping_to_a_version_shows_it_keeping_the_camera_and_names_it_in_the_title(standalone):
    r = standalone()
    with r.browser() as page:
        three_versions(r, page)
        page.send("U:" + orjson.dumps({"command": "status", "text": CAMERA}).decode())
        r.wait(lambda v: v.status.get("position") == CAMERA["position"])

        step_to(page, LAMP_MAIN, 1)
        back = next_scene(page)
        assert part_name(back) == "B"
        assert back["config"]["resetCamera"] == "keep", "a blink between versions keeps the camera"
        assert "position" not in back["config"]
        tabs = strip(page)
        assert tab(tabs, LAMP_MAIN)["version"] == 1
        assert tabs["title"] == "lamp: main (2/3 thicker wall)"

        step_to(page, LAMP_MAIN, 0)
        assert part_name(next_scene(page)) == "A"
        assert re.fullmatch(r"lamp: main \(1/3 \d\d:\d\d:\d\d\)", strip(page)["title"]), "unnamed: its time"

        step_to(page, LAMP_MAIN, 7)
        nothing_arrives(page)


def test_a_show_while_an_older_version_is_on_screen_marks_the_tab_and_leaves_felix_there(standalone):
    r = standalone()
    with r.browser() as page:
        three_versions(r, page)
        step_to(page, LAMP_MAIN, 0)
        next_scene(page)

        r.python("D", model("D", scene="main", project="lamp", new_version=True))
        main = tab(strip(page), LAMP_MAIN)  # no scene arrives: A stays on screen
        assert (main["version"], len(main["versions"])) == (0, 4)
        assert main["changed"]

        r.python("D", model("D2", scene="main", project="lamp"))
        main = tab(strip(page), LAMP_MAIN)
        assert (main["version"], len(main["versions"])) == (0, 4), "a plain show replaces the newest, not A"

        step_to(page, LAMP_MAIN, 3)
        assert part_name(next_scene(page)) == "D2"
        assert not tab(strip(page), LAMP_MAIN)["changed"], "seen, so the mark is gone"


def test_a_tab_keeps_at_most_ten_versions_dropping_the_oldest(standalone):
    r = standalone()
    with r.browser() as page:
        for number in range(12):
            r.python("D", model(f"v{number}", scene="main", project="lamp", new_version=f"v{number}"))
            next_scene(page)
        main = tab(strip(page), LAMP_MAIN)
        assert [v["name"] for v in main["versions"]] == [f"v{number}" for number in range(2, 12)]
        assert main["version"] == 9

        step_to(page, LAMP_MAIN, 0)
        assert part_name(next_scene(page)) == "v2"
        r.python("D", model("v12", scene="main", project="lamp", new_version="v12"))
        main = tab(strip(page), LAMP_MAIN)
        assert [v["name"] for v in main["versions"]][:2] == ["v2", "v4"], "the version on screen is not dropped"
        assert main["version"] == 0


def test_a_tab_off_screen_drops_its_oldest_version_not_the_one_last_on_screen(standalone):
    r = standalone()
    with r.browser() as page:
        for number in range(10):
            r.python("D", model(f"v{number}", scene="main", project="lamp", new_version=f"v{number}"))
            next_scene(page)
        step_to(page, LAMP_MAIN, 0)
        next_scene(page)
        # Felix leaves main showing v0 for another tab of the project.
        r.python("D", model("other", scene="other", project="lamp"))
        next_scene(page)

        r.python("D", model("v10", scene="main", project="lamp", new_version="v10"))
        next_scene(page)
        main = tab(strip(page), LAMP_MAIN)
        assert [v["name"] for v in main["versions"]] == [f"v{number}" for number in range(1, 11)], (
            "off screen, the tab steps to its newest version, so v0 is no longer protected"
        )
        assert main["version"] == 9

def test_each_version_keeps_its_backend_model_for_the_measure_tools(standalone):
    r = standalone()
    loaded = []
    with r.browser() as page:
        r.viewer.backend.handle_event = lambda model, kind: loaded.append(model) if kind == MessageType.DATA else None
        r.python("D", model("A", scene="main", project="lamp"))
        r.python("B", {"model": "backend A"}, reply=True)
        r.python("D", model("B", scene="main", project="lamp", new_version=True))
        r.python("B", {"model": "backend B"}, reply=True)
        next_scene(page), next_scene(page)
        # A step sends the scene; the model is loaded for the measure tool.
        step_to(page, LAMP_MAIN, 0)
        next_scene(page)
        measure(page)
        r.wait(lambda v: loaded[-1] == "backend A")
        step_to(page, LAMP_MAIN, 1)
        next_scene(page)
        measure(page)
        r.wait(lambda v: loaded[-1] == "backend B")

        step_to(page, LAMP_MAIN, 0)
        next_scene(page)
        measure(page)
        r.wait(lambda v: loaded[-1] == "backend A")
        r.python("D", model("C", scene="main", project="lamp", new_version=True))
        r.python("B", {"model": "backend C"}, reply=True)
        assert loaded[-1] == "backend A", "A is still on screen, so its model stays in the measure tools"
        step_to(page, LAMP_MAIN, 2)
        next_scene(page)
        measure(page)
        r.wait(lambda v: loaded[-1] == "backend C")


def test_versions_are_kept_only_in_shown_tabs_with_a_model(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp", new_version="first"))
        next_scene(page)
        main = tab(strip(page), LAMP_MAIN)
        assert [(v["index"], v["name"]) for v in main["versions"]] == [(0, "first")], "nothing before it to keep"
        assert strip(page)["title"] == "lamp: main", "one version: the title names none"
