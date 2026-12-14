"""Rearranging tabs: the page drags a tab within its project's row, or a project in the project row.

Against the real server, in-process (see conftest.py), with the page's side
spoken as the page speaks it. The server keeps the order, so every page and a
reload see it; file tabs keep theirs across a restart, through the state file.
"""

import json

import build123d as bd
import orjson
import pytest

import ocp_viewer
from ocp_viewer.server.tabs import file_tab_name, tab_id


def model(name, scene=None, project=None):
    """A model message as `show()` sends it, into the tab `scene` of `project`."""
    shapes = {"parts": [{"name": name}], "bb": {}}
    if scene is not None:
        shapes["scene"] = scene
    if project is not None:
        shapes["project"] = project
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": "reset", "_splash": False},
        "count": 1,
    }


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def nothing_arrives(page, seconds=0.3):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def strip(page):
    """The last tab strip the page was sent, once nothing more arrives; no scene may arrive meanwhile."""
    nothing_arrives(page)
    return page.tabs[-1]


def row(strip, project):
    """The ids of `project`'s tabs, in the order the strip draws them."""
    return [t["id"] for t in strip["tabs"] if t["project"] == project]


LAMP_MAIN = tab_id("lamp", "main")
LAMP_A = tab_id("lamp", "option A")
LAMP_B = tab_id("lamp", "option B")
TROLLEY_MAIN = tab_id("trolley", "main")


def lamp_and_trolley(r, page):
    """Three lamp tabs with a trolley tab among them, the lamp's main on screen."""
    r.python("D", model("main", scene="main", project="lamp"))
    r.python("D", model("T", scene="main", project="trolley"))
    r.python("D", model("A", scene="option A", project="lamp"))
    r.python("D", model("B", scene="option B", project="lamp"))
    for _ in range(3):  # main, A and B went on screen; the trolley stayed off
        page.recv(timeout=5)
    tab_action(page, "select", id=LAMP_MAIN)
    page.recv(timeout=5)


def test_dragging_a_tab_moves_it_within_its_projects_row(standalone):
    r = standalone()
    with r.browser() as page:
        lamp_and_trolley(r, page)
        assert row(strip(page), "lamp") == [LAMP_MAIN, LAMP_A, LAMP_B]

        tab_action(page, "move", id=LAMP_B, index=0)
        tabs = strip(page)  # the order changed, the scene on screen did not
        assert row(tabs, "lamp") == [LAMP_B, LAMP_MAIN, LAMP_A]
        assert tabs["active"] == LAMP_MAIN

        tab_action(page, "move", id=LAMP_B, index=99)
        assert row(strip(page), "lamp") == [LAMP_MAIN, LAMP_A, LAMP_B], "past the end is the end"
        assert row(page.tabs[-1], "trolley") == [TROLLEY_MAIN], "another project's row is untouched"


def test_dragging_a_project_moves_it_and_other_stays_last(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("plain"))  # the tab "show", in no project: "other"
        r.python("D", model("L", scene="main", project="lamp"))
        r.python("D", model("T", scene="main", project="trolley"))
        r.python("D", model("R", scene="main", project="repair_cafe"))
        r.python("D", model("L2", scene="option A", project="lamp"))
        page.recv(timeout=5)  # the plain show on screen; the others stay off
        assert [p["id"] for p in strip(page)["projects"]] == ["lamp", "trolley", "repair_cafe", None]

        tab_action(page, "move_project", project="repair_cafe", index=0)
        tabs = strip(page)
        assert [p["id"] for p in tabs["projects"]] == ["repair_cafe", "lamp", "trolley", None]
        assert row(tabs, "lamp") == [LAMP_MAIN, LAMP_A], "a project's tabs move with it, in their order"
        assert tabs["active"] == "show"

        tab_action(page, "move_project", project="lamp", index=99)
        tabs = strip(page)
        assert [p["id"] for p in tabs["projects"]] == ["repair_cafe", "trolley", "lamp", None], "never after other"

        tab_action(page, "move_project", project=None, index=0)
        nothing_arrives(page)
        assert [p["id"] for p in page.tabs[-1]["projects"]] == ["repair_cafe", "trolley", "lamp", None]

        r.python("D", model("C", scene="main", project="caro"))
        tabs = strip(page)
        assert [p["id"] for p in tabs["projects"]] == ["repair_cafe", "trolley", "lamp", "caro", None], (
            "a show's new project goes to the end, before other"
        )


def test_a_page_that_opens_or_reloads_gets_the_order(standalone):
    r = standalone()
    with r.browser() as page:
        lamp_and_trolley(r, page)
        tab_action(page, "move", id=LAMP_A, index=0)
        tab_action(page, "move_project", project="trolley", index=0)
        strip(page)
    with r.browser() as reloaded:
        reloaded.recv(timeout=5)  # the scene on screen
        tabs = strip(reloaded)
        assert [p["id"] for p in tabs["projects"]] == ["trolley", "lamp"]
        assert row(tabs, "lamp") == [LAMP_A, LAMP_MAIN, LAMP_B]


def test_file_tabs_keep_their_order_across_a_restart(standalone, tmp_path, state_dir, monkeypatch):
    # The server reads the files and shows them to itself (file_tabs.py), so
    # the canned-data stub must be off.
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)
    paths = []
    for name in ("a", "b", "c"):
        path = tmp_path / f"{name}.step"
        bd.export_step(bd.Box(1, 1, 1), str(path))
        paths.append(path)
    path_a, path_b, path_c = paths

    first = standalone(port=0)
    for path in paths:
        ocp_viewer.open_file(path, port=first.port)
    with first.browser() as page:
        page.recv(timeout=10)
        tab_action(page, "move", id=file_tab_name(path_c), index=0)
        strip(page)
    saved = json.loads((state_dir / f"tabs-{first.port}.json").read_text())
    assert saved["open"] == [str(path_c), str(path_a), str(path_b)]

    # A restarted viewer is on the same port as before; this one is on
    # another, so it is handed the first one's state under its own port.
    second = standalone()
    (state_dir / f"tabs-{second.port}.json").write_text(json.dumps(saved))
    second.viewer.files.start()
    last = file_tab_name(path_b)
    second.wait(lambda v: last in v.tabs and v.tabs.get(last).scene.messages(), 30)
    second.viewer.files.stop()
    assert second.viewer.tabs.names() == [file_tab_name(p) for p in (path_c, path_a, path_b)]
