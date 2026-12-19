"""Projects: tabs grouped by project, and a show into another project does not take the screen.

Against the real server, in-process (see conftest.py), with the page's side
spoken as the page speaks it. The file tabs' projects, from Git, are in
test_file_tabs.py.
"""

import build123d
import orjson
import pytest

import ocp_viewer
from ocp_viewer.server.tabs import tab_id


def model(name, scene=None, project=None, reset_camera="reset", **config):
    """A model message as `show()` sends it, into the tab `scene` of `project`."""
    shapes = {"parts": [{"name": name}], "bb": {}}
    if scene is not None:
        shapes["scene"] = scene
    if project is not None:
        shapes["project"] = project
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": reset_camera, "_splash": False, **config},
        "count": 1,
    }


def part_name(message):
    return message["data"]["shapes"]["parts"][0]["name"]


def select(page, name):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": "select", "id": name}}).decode())


def close(page, name):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": "close", "id": name}}).decode())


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


def project(strip, name):
    return next(p for p in strip["projects"] if p["id"] == name)


LAMP_MAIN = tab_id("lamp", "main")
LAMP_B = tab_id("lamp", "option B")
TROLLEY_MAIN = tab_id("trolley", "main")

# Two cameras the page could report, as three-cad-viewer does on every render.
CAMERA_1 = {"position": [10, 0, 0], "quaternion": [0, 0, 0, 1], "target": [0, 0, 0], "zoom": 1.5}
CAMERA_2 = {"position": [0, 10, 0], "quaternion": [0.5, 0.5, 0.5, 0.5], "target": [1, 1, 1], "zoom": 0.5}


def report_camera(r, page, camera):
    page.send("U:" + orjson.dumps({"command": "status", "text": camera}).decode())
    r.wait(lambda v: v.status.get("position") == camera["position"])


def test_show_names_its_project_next_to_the_scene(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")
    box = build123d.Box(1, 1, 1)
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, scene="main", project="lamp", progress=None)
    assert (shapes["scene"], shapes["project"]) == ("main", "lamp")
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, progress=None)
    assert "project" not in shapes, "the next show has none again"
    with pytest.raises(ValueError, match="project="):
        ocp_viewer.show(box, project="")


def test_two_projects_each_have_a_tab_of_the_same_name(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("lamp", scene="main", project="lamp"))
        r.python("D", model("trolley", scene="main", project="trolley"))
        assert part_name(next_scene(page)) == "lamp"
        tabs = strip(page)
        assert [t["id"] for t in tabs["tabs"]] == [LAMP_MAIN, TROLLEY_MAIN]
        assert [(t["label"], t["project"]) for t in tabs["tabs"]] == [("main", "lamp"), ("main", "trolley")]
        assert tabs["title"] == "lamp: main", "the page title names the project too, for Copy for agent"
        assert [(p["id"], p["label"], p["active"]) for p in tabs["projects"]] == [
            ("lamp", "lamp", True),
            ("trolley", "trolley", False),
        ]


def test_a_show_into_another_project_stays_off_screen_and_marks_it_changed(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("lamp", scene="main", project="lamp"))
        next_scene(page)
        r.python("D", model("trolley", scene="main", project="trolley"))
        tabs = strip(page)  # no scene arrives: the lamp stays on screen
        assert tabs["active"] == LAMP_MAIN
        assert tab(tabs, TROLLEY_MAIN)["changed"] and project(tabs, "trolley")["changed"]
        assert not project(tabs, "lamp")["changed"]

        r.python("D", model("trolley again", scene="main", project="trolley"))
        nothing_arrives(page)
        select(page, project(page.tabs[-1], "trolley")["tab"])
        assert part_name(next_scene(page)) == "trolley again"
        tabs = strip(page)
        assert not tab(tabs, TROLLEY_MAIN)["changed"], "seen, so the mark is gone"
        assert not project(tabs, "trolley")["changed"]


def test_a_show_into_the_project_on_screen_goes_on_screen(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        r.python("D", model("B", scene="option B", project="lamp"))
        assert part_name(next_scene(page)) == "A"
        assert part_name(next_scene(page)) == "B"
        tabs = strip(page)
        assert tabs["active"] == LAMP_B
        assert not any(t["changed"] for t in tabs["tabs"])


def test_a_show_without_a_project_is_in_other_listed_last(standalone):
    r = standalone(title="caro")
    with r.browser() as page:
        r.python("D", model("plain"))
        next_scene(page)
        r.python("D", model("lamp", scene="main", project="lamp"))
        tabs = strip(page)
        assert [(p["id"], p["label"]) for p in tabs["projects"]] == [("lamp", "lamp"), (None, "other")]
        assert tab(tabs, "show")["project"] is None
        assert tabs["title"] == "caro", "the plain show's tab is titled like the viewer, as before"
        assert tab(tabs, LAMP_MAIN)["changed"], "other is a project like any: a show elsewhere stays off screen"


def test_a_project_returns_to_its_last_tab_and_offers_its_newest_before_that(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        r.python("D", model("B", scene="option B", project="lamp"))
        next_scene(page), next_scene(page)
        select(page, LAMP_MAIN)
        next_scene(page)
        r.python("D", model("T", scene="main", project="trolley"))
        r.python("D", model("T2", scene="side", project="trolley"))
        tabs = strip(page)
        assert project(tabs, "trolley")["tab"] == tab_id("trolley", "side"), "never on screen: its newest scene"
        select(page, TROLLEY_MAIN)
        next_scene(page)
        tabs = strip(page)
        assert project(tabs, "lamp")["tab"] == LAMP_MAIN, "the tab it had on screen, not its newest"
        assert project(tabs, "trolley")["tab"] == TROLLEY_MAIN


def test_the_camera_is_restored_per_tab_within_a_project_and_across_projects(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        r.python("D", model("B", scene="option B", project="lamp", position=[7, 7, 7]))
        r.python("D", model("T", scene="main", project="trolley", position=[5, 5, 5]))
        next_scene(page), next_scene(page)
        report_camera(r, page, CAMERA_1)

        select(page, LAMP_MAIN)
        within = next_scene(page)
        assert within["config"]["resetCamera"] != "keep", "option B's camera stays with option B"
        assert "position" not in within["config"], "main was never left: the camera its show asked for"
        report_camera(r, page, CAMERA_2)

        select(page, TROLLEY_MAIN)
        first_visit = next_scene(page)
        assert first_visit["config"]["resetCamera"] == "reset", "a tab not seen before gets its fitted view"
        assert first_visit["config"]["position"] == [5, 5, 5], "with the camera its show asked for"

        select(page, LAMP_B)
        back = next_scene(page)
        assert part_name(back) == "B"
        assert back["config"]["resetCamera"] == "reset"
        assert {key: back["config"][key] for key in CAMERA_1} == CAMERA_1, "the camera option B had when it was left"

        select(page, LAMP_MAIN)
        again = next_scene(page)
        assert {key: again["config"][key] for key in CAMERA_2} == CAMERA_2, "and main its own"


def test_closing_the_tab_on_screen_restores_the_camera_of_the_tab_that_takes_its_place(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        next_scene(page)
        report_camera(r, page, CAMERA_1)
        r.python("D", model("B", scene="option B", project="lamp"))
        next_scene(page)
        report_camera(r, page, CAMERA_2)
        close(page, LAMP_B)
        back = next_scene(page)
        assert part_name(back) == "A"
        assert {key: back["config"][key] for key in CAMERA_1} == CAMERA_1, "main's camera when option B's show left it"


def test_closing_the_tab_on_screen_prefers_a_tab_of_its_project(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        r.python("D", model("T", scene="main", project="trolley"))  # off screen, between the two
        r.python("D", model("B", scene="option B", project="lamp"))
        next_scene(page), next_scene(page)
        close(page, LAMP_B)
        assert part_name(next_scene(page)) == "A", "lamp's other tab, not the trolley next to it"
        assert strip(page)["active"] == LAMP_MAIN


def test_closing_a_projects_last_tab_puts_the_neighbouring_project_on_screen(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A", scene="main", project="lamp"))
        r.python("D", model("T", scene="main", project="trolley"))
        r.python("D", model("R", scene="main", project="repair_cafe"))
        next_scene(page)
        report_camera(r, page, CAMERA_1)
        select(page, TROLLEY_MAIN)
        next_scene(page)
        close(page, TROLLEY_MAIN)
        assert part_name(next_scene(page)) == "R", "the project that took its place in the row"
        tabs = strip(page)
        assert [p["id"] for p in tabs["projects"]] == ["lamp", "repair_cafe"]
        close(page, tab_id("repair_cafe", "main"))
        back = next_scene(page)
        assert part_name(back) == "A"
        assert back["config"]["position"] == CAMERA_1["position"], "lamp's own camera"
