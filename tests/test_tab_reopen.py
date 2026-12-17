"""Reopening closed tabs: the `+` menu's "Recently closed" and the `u` key bring a closed tab back.

Against the real server, in-process (see conftest.py), as the page talks to
it: the strip reads the closed tabs from the `tabs` message and asks with
`{"action": "reopen"}`.
"""

import threading

import orjson
import pytest
from ocp_viewer_core.backend import ViewerBackend

from ocp_viewer.server import tab_store
from ocp_viewer.server.tabs import tab_id


@pytest.fixture(autouse=True)
def backend_loads(monkeypatch):
    """The models every viewer's backend is given, recorded instead of loaded."""
    loads = []
    monkeypatch.setattr(ViewerBackend, "handle_event", lambda _backend, message, _kind: loads.append(message))
    return loads


def model(name, scene=None, project=None, new_version=None):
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
        "config": {"resetCamera": "reset", "_splash": False},
        "count": 1,
    }


def part_name(message):
    return message["data"]["shapes"]["parts"][0]["name"]


def show(r, name, backend=None, **shapes):
    """A show as `show()` makes it: the model, then its backend model."""
    r.python("D", model(name, **shapes))
    if backend is not None:
        r.python("B", {"model": backend}, reply=True)


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def next_tabs(page):
    """The next `tabs` message, skipping scenes."""
    while True:
        message = orjson.loads(page.recv(timeout=5))
        if message.get("type") == "tabs":
            return message


def next_scene(page):
    """The next scene message, skipping `tabs` messages."""
    while True:
        message = orjson.loads(page.recv(timeout=5))
        if message.get("type") != "tabs":
            return message


def drain(page, seconds=0.2):
    """Whatever the page has been sent and not read yet, decoded, once nothing more arrives."""
    messages = []
    while True:
        try:
            messages.append(orjson.loads(page.recv(timeout=seconds)))
        except TimeoutError:
            return messages


def closed_ids(tabs_message):
    return [entry["id"] for entry in tabs_message["closed"]]


def row(tabs_message, project):
    return [tab["id"] for tab in tabs_message["tabs"] if tab["project"] == project]


LAMP_MAIN = tab_id("lamp", "main")
LAMP_SHADE = tab_id("lamp", "shade")
LAMP_BASE = tab_id("lamp", "base")
TROLLEY_BASE = tab_id("trolley", "base")


def test_a_closed_tab_is_listed_and_comes_back_at_its_place_on_screen(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    show(r, "B", scene="base", project="lamp")
    with r.browser(tabs=True) as page:
        next_tabs(page)
        tab_action(page, "close", id=LAMP_SHADE)
        tabs = next_tabs(page)
        assert closed_ids(tabs) == [LAMP_SHADE]
        assert tabs["closed"][0]["label"] == "shade"
        assert tabs["closed"][0]["project_label"] == "lamp"

        tab_action(page, "reopen", id=LAMP_SHADE)
        assert part_name(next_scene(page)) == "S"
        tabs = next_tabs(page)
        assert row(tabs, "lamp") == [LAMP_MAIN, LAMP_SHADE, LAMP_BASE]
        assert tabs["active"] == LAMP_SHADE
        assert closed_ids(tabs) == []


def test_a_reopened_tab_has_all_its_versions_the_one_on_screen_and_no_pin(standalone):
    r = standalone()
    show(r, "M1", "m1", scene="main", project="lamp")
    show(r, "M2", "m2", scene="main", project="lamp", new_version="thicker wall")
    show(r, "M3", "m3", scene="main", project="lamp", new_version=True)
    show(r, "S", scene="shade", project="lamp")
    with r.browser(tabs=True) as page:
        assert part_name(next_scene(page)) == "S", "the tab on screen, replayed"
        tab_action(page, "version", id=LAMP_MAIN, index=1)
        assert part_name(next_scene(page)) == "M2"
        next_tabs(page)
        tab_action(page, "pin", id=LAMP_MAIN)
        assert next_tabs(page)["tabs"][0]["pin"] == "B"
        tab_action(page, "close", id=LAMP_MAIN)
        next_tabs(page)
        assert part_name(next_scene(page)) == "S", "its neighbour took its place"
        # Only on disk from now on: the reopen reads it back.
        r.viewer.store.flush()
        with r.viewer.scene_lock:
            assert r.viewer.store.closed_tabs()[0].entry is not None

        tab_action(page, "reopen", id=LAMP_MAIN)
        assert part_name(next_scene(page)) == "M2", "the version that was on screen"
        tabs = next_tabs(page)
    main = next(tab for tab in tabs["tabs"] if tab["id"] == LAMP_MAIN)
    assert [version["name"] for version in main["versions"]] == [None, "thicker wall", None]
    assert main["version"] == 1
    assert main["pin"] is None
    assert r.viewer.tabs.pins == []
    assert r.viewer.tabs.get(LAMP_MAIN).version.backend_model() == "m2", "the measure tools work on it"


def test_the_strip_lists_the_last_ten_closed_and_a_reopen_without_a_name_takes_the_last(standalone):
    r = standalone()
    names = [f"t{number}" for number in range(12)]
    for name in names:
        show(r, name.upper(), scene=name, project="lamp")
    with r.browser(tabs=True) as page:
        next_tabs(page)
        for name in names:
            tab_action(page, "close", id=tab_id("lamp", name))
            tabs = next_tabs(page)
        drain(page)
        assert closed_ids(tabs) == [tab_id("lamp", name) for name in reversed(names)][:10]

        tab_action(page, "reopen")
        assert part_name(next_scene(page)) == "T11"
        tabs = next_tabs(page)
        assert tabs["active"] == tab_id("lamp", "t11")
        assert closed_ids(tabs)[0] == tab_id("lamp", "t10")
        assert len(closed_ids(tabs)) == 10, "the eleventh most recent moves up"


def test_a_tab_whose_place_is_gone_comes_back_at_the_end_of_its_row(standalone):
    r = standalone()
    for name in ("a", "b", "c"):
        show(r, name.upper(), scene=name, project="lamp")
    with r.browser(tabs=True) as page:
        next_tabs(page)
        tab_action(page, "close", id=tab_id("lamp", "c"))
        next_tabs(page)
        tab_action(page, "close", id=tab_id("lamp", "b"))
        next_tabs(page)
        tab_action(page, "reopen", id=tab_id("lamp", "c"))
        tabs = next_tabs(page)
        assert row(tabs, "lamp") == [tab_id("lamp", "a"), tab_id("lamp", "c")]


def test_a_tab_of_a_project_gone_from_the_strip_brings_its_project_back(standalone):
    r = standalone()
    show(r, "T", scene="base", project="trolley")
    show(r, "M", scene="main", project="lamp")
    with r.browser(tabs=True) as page:
        next_tabs(page)
        tab_action(page, "close", id=TROLLEY_BASE)
        drain(page)
        tab_action(page, "reopen", id=TROLLEY_BASE)
        assert part_name(next_scene(page)) == "T"
        tabs = next_tabs(page)
    assert [project["id"] for project in tabs["projects"]] == ["lamp", "trolley"]
    assert tabs["active"] == TROLLEY_BASE


def test_a_tab_that_is_not_kept_is_not_reopened(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    with r.browser(tabs=True) as page:
        next_tabs(page)
        next_scene(page)
        tab_action(page, "reopen", id=LAMP_SHADE)
        tab_action(page, "reopen")
        with pytest.raises(TimeoutError):
            page.recv(timeout=0.3)
    assert r.viewer.tabs.names() == [LAMP_MAIN]


def test_a_show_into_a_closed_tab_s_name_makes_a_fresh_tab_and_drops_the_closed_one(standalone):
    r = standalone()
    show(r, "OLD1", scene="main", project="lamp")
    show(r, "OLD2", scene="main", project="lamp", new_version=True)
    show(r, "S", scene="shade", project="lamp")
    with r.browser(tabs=True) as page:
        drain(page)
        tab_action(page, "close", id=LAMP_MAIN)
        assert closed_ids(next_tabs(page)) == [LAMP_MAIN]
        drain(page)

        show(r, "NEW", scene="main", project="lamp")
        tabs = next_tabs(page)
        assert closed_ids(tabs) == []
        main = next(tab for tab in tabs["tabs"] if tab["id"] == LAMP_MAIN)
        assert len(main["versions"]) == 1, "a fresh tab, not the closed one's versions"

        # Closed again, the fresh tab is the one kept, once.
        tab_action(page, "close", id=LAMP_MAIN)
        assert closed_ids(next_tabs(page)) == [LAMP_MAIN]
        drain(page)
        tab_action(page, "reopen")
        assert part_name(next_scene(page)) == "NEW"
    r.viewer.store.flush()
    second = r.restart()
    with second.viewer.scene_lock:
        assert second.viewer.store.closed_tabs() == []
    assert len(second.viewer.tabs.get(LAMP_MAIN).versions) == 1


def test_a_show_closed_again_before_the_disk_caught_up_is_listed_once(standalone, monkeypatch):
    disk = threading.Event()
    write_file = tab_store._write_file

    def stuck_disk(path, data):
        disk.wait(20)
        write_file(path, data)

    monkeypatch.setattr(tab_store, "_write_file", stuck_disk)
    r = standalone()
    show(r, "OLD", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    with r.browser(tabs=True) as page:
        drain(page)
        tab_action(page, "close", id=LAMP_MAIN)
        r.wait(lambda viewer: LAMP_MAIN not in viewer.tabs)
        show(r, "NEW", scene="main", project="lamp")
        tab_action(page, "close", id=LAMP_MAIN)
        r.wait(lambda viewer: LAMP_MAIN not in viewer.tabs)
        with r.viewer.scene_lock:
            assert [tab.name for tab in r.viewer.store.closed_tabs()] == [LAMP_MAIN]
            tab, _row = r.viewer.store.take_closed(LAMP_MAIN)
    disk.set()
    r.viewer.store.flush()
    assert part_name(orjson.loads(tab.scene.messages()[0])) == "NEW"
