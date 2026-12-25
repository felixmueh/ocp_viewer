"""Tabs kept on disk: a restarted viewer comes back with its tabs, open and closed.

Against the real server, in-process (see conftest.py); a restart is the server
stopped as `serve` stops it and another started on the same port, with the
state folder of the test.
"""

import gc
import threading
import time
import weakref

import orjson
import pytest
from conftest import measure
from ocp_viewer_core.comms import MessageType
from ocp_viewer_core.backend import ViewerBackend

from ocp_viewer.server import tab_store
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


def nothing_arrives(page, seconds=0.3):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def show(r, name, backend=None, **shapes):
    """A show as `show()` makes it: the model, then its backend model."""
    r.python("D", model(name, **shapes))
    if backend is not None:
        r.python("B", {"model": backend}, reply=True)


LAMP_MAIN = tab_id("lamp", "main")
LAMP_SHADE = tab_id("lamp", "shade")
TROLLEY_BASE = tab_id("trolley", "base")


@pytest.fixture
def backend_loads(monkeypatch):
    """The models every viewer's backend is given from now on, recorded instead of loaded."""
    loads = []
    monkeypatch.setattr(ViewerBackend, "handle_event", lambda _backend, message, kind: loads.append(message) if kind == MessageType.DATA else None)
    return loads


def test_a_restarted_viewer_comes_back_with_its_shown_tabs(standalone, backend_loads):
    first = standalone()
    show(first, "A1", "a1", scene="main", project="lamp")
    show(first, "A2", "a2", scene="main", project="lamp", new_version="thicker wall")
    show(first, "S", "s", scene="shade", project="lamp")
    show(first, "T", "t", scene="base", project="trolley")
    with first.browser() as page:
        page.recv(timeout=5)
        tab_action(page, "version", id=LAMP_MAIN, index=0)
        page.recv(timeout=5)
        nothing_arrives(page)
    before = first.viewer.tabs
    times = [version.time for version in before.get(LAMP_MAIN).versions]

    backend_loads.clear()
    second = first.restart()
    tabs = second.viewer.tabs
    assert tabs.names() == [LAMP_MAIN, LAMP_SHADE, TROLLEY_BASE]
    assert tabs.projects() == ["lamp", "trolley"]
    assert tabs.active == LAMP_MAIN
    lamp = tabs.get(LAMP_MAIN)
    assert [version.name for version in lamp.versions] == [None, "thicker wall"]
    assert [version.time for version in lamp.versions] == times
    assert lamp.version_index == 0, "the version that was on screen"
    assert lamp.shown_as == "main" and lamp.project == "lamp"
    assert tabs.get(TROLLEY_BASE).changed, "shown while another project was on screen, and not looked at"
    assert backend_loads == ["a1"], "the measure tools work on the version on screen"
    with second.browser() as page:
        assert part_name(orjson.loads(page.recv(timeout=5))) == "A1"
        tab_action(page, "version", id=LAMP_MAIN, index=1)
        assert part_name(orjson.loads(page.recv(timeout=5))) == "A2"
        measure(page)
        second.wait(lambda _viewer: backend_loads[-1] == "a2")


CAMERA = {"position": [10, 0, 0], "quaternion": [0, 0, 0, 1], "target": [0, 0, 0], "zoom": 1.5}


def test_each_tab_s_camera_config_and_animation_come_back_too(standalone):
    first = standalone()
    with first.browser() as page:
        show(first, "A", scene="main", project="lamp")
        page.recv(timeout=5)
        first.python("S", {"type": "ui", "config": {"axes": True}})
        first.python("D", {"type": "animation", "data": {"tracks": ["spin"]}})
        page.recv(timeout=5), page.recv(timeout=5)
        show(first, "T", scene="base", project="trolley")
        page.send("U:" + orjson.dumps({"command": "status", "text": CAMERA}).decode())
        first.wait(lambda viewer: viewer.status.get("position") == CAMERA["position"])
        tab_action(page, "select", id=TROLLEY_BASE)
        assert part_name(orjson.loads(page.recv(timeout=5))) == "T"
        nothing_arrives(page)

    second = first.restart()
    with second.browser() as page:
        assert part_name(orjson.loads(page.recv(timeout=5))) == "T"
        tab_action(page, "select", id=LAMP_MAIN)
        back = orjson.loads(page.recv(timeout=5))
        assert part_name(back) == "A"
        assert {key: back["config"][key] for key in CAMERA} == CAMERA, "the camera lamp: main had when it was left"
        assert orjson.loads(page.recv(timeout=5)) == {"type": "ui", "config": {"axes": True}}
        assert orjson.loads(page.recv(timeout=5)) == {"type": "animation", "data": {"tracks": ["spin"]}}


def test_annotations_an_agent_put_in_place_come_back_after_the_model(standalone):
    first = standalone()
    with first.browser() as page:
        show(first, "A", scene="main", project="lamp")
        page.recv(timeout=5)
        answer = first.python(
            "C", {"type": "annotations", "project": "lamp", "scene": "main", "annotations": {"caption": "why"}}, reply=True
        )
        assert answer == {"command": "annotations", "ok": True, "relayed": True}
        assert orjson.loads(page.recv(timeout=5)) == {"type": "annotations", "annotations": {"caption": "why"}}

    second = first.restart()
    with second.browser() as page:
        assert part_name(orjson.loads(page.recv(timeout=5))) == "A"
        assert orjson.loads(page.recv(timeout=5)) == {"type": "annotations", "annotations": {"caption": "why"}}
        show(second, "A2", scene="main", project="lamp")
        assert part_name(orjson.loads(page.recv(timeout=5))) == "A2"
        nothing_arrives(page)
    assert second.viewer.tabs.get(LAMP_MAIN).version.scene.annotations is None, "a new model brings its own"


def test_a_closed_tab_leaves_memory_and_stays_on_disk(standalone):
    first = standalone()
    show(first, "A", "a", scene="main", project="lamp")
    show(first, "S", "s", scene="shade", project="lamp")
    version = weakref.ref(first.viewer.tabs.get(LAMP_MAIN).version)
    with first.browser() as page:
        page.recv(timeout=5)
        tab_action(page, "close", id=LAMP_MAIN)
        first.wait(lambda viewer: LAMP_MAIN not in viewer.tabs)
    first.viewer.store.flush()
    gc.collect()
    assert version() is None, "the closed tab's models are let go once on disk"
    with first.viewer.scene_lock:
        closed = first.viewer.store.closed_tabs()
    assert [(record.name, record.tab.label(), record.tab.project, record.row) for record in closed] == [
        (LAMP_MAIN, "main", "lamp", 0)
    ]

    second = first.restart()
    assert second.viewer.tabs.names() == [LAMP_SHADE]
    with second.viewer.scene_lock:
        assert [tab.name for tab in second.viewer.store.closed_tabs()] == [LAMP_MAIN]
        tab, row = second.viewer.store.take_closed(LAMP_MAIN)
        assert second.viewer.store.closed_tabs() == []
    assert (tab.name, tab.shown_as, tab.project, row) == (LAMP_MAIN, "main", "lamp", 0)
    assert part_name(orjson.loads(tab.scene.messages()[0])) == "A"
    assert tab.version.backend_model() == "a"


DAY = 24 * 3600


def test_a_closed_tab_is_deleted_14_days_after_it_closed(standalone, state_dir):
    r = standalone()
    show(r, "A", "a", scene="main", project="lamp")
    show(r, "S", "s", scene="shade", project="lamp")
    closed_at = time.time()
    with r.browser() as page:
        page.recv(timeout=5)
        tab_action(page, "close", id=LAMP_MAIN)
        r.wait(lambda viewer: LAMP_MAIN not in viewer.tabs)
    store = r.viewer.store
    store.flush()
    messages = state_dir / f"tabs-{r.port}" / "messages"
    assert len(list(messages.iterdir())) == 4, "the model and backend model of both tabs"

    store.clock = lambda: closed_at + 13 * DAY
    store.save()
    store.flush()
    with r.viewer.scene_lock:
        assert [tab.name for tab in store.closed_tabs()] == [LAMP_MAIN]

    store.clock = lambda: closed_at + 15 * DAY
    store.save()
    store.flush()
    with r.viewer.scene_lock:
        assert store.closed_tabs() == []
    assert len(list(messages.iterdir())) == 2, "the closed tab's files are gone, the open one's stay"
    second = r.restart()
    with second.viewer.scene_lock:
        assert second.viewer.store.closed_tabs() == []


def test_an_idle_viewer_deletes_a_closed_tab_when_its_14_days_are_up(standalone, state_dir, backend_loads):
    r = standalone()
    show(r, "A", "a", scene="main", project="lamp")
    show(r, "S", "s", scene="shade", project="lamp")
    store = r.viewer.store
    # Closed so long ago that its 14 days are up a second from now.
    store.clock = lambda: time.time() - tab_store.CLOSED_KEPT_S + 1
    with r.browser() as page:
        page.recv(timeout=5)
        tab_action(page, "close", id=LAMP_MAIN)
        r.wait(lambda viewer: LAMP_MAIN not in viewer.tabs)
    store.flush()
    store.clock = time.time
    # The last change before the viewer goes idle.
    store.save()
    store.flush()
    folder = state_dir / f"tabs-{r.port}"
    assert len(orjson.loads((folder / "index.json").read_bytes())["closed"]) == 1

    deadline = time.time() + 5
    while orjson.loads((folder / "index.json").read_bytes())["closed"]:
        assert time.time() < deadline, "the expired tab stayed on disk"
        time.sleep(0.05)
    store.flush()
    assert len(list((folder / "messages").iterdir())) == 2, "the closed tab's files are gone, the open one's stay"


def test_a_version_dropped_by_the_cap_is_deleted_from_disk(standalone, state_dir):
    r = standalone()
    for number in range(12):
        show(r, f"V{number}", scene="main", project="lamp", new_version=True)
    r.viewer.store.flush()
    assert len(r.viewer.tabs.get(LAMP_MAIN).versions) == 10
    assert len(list((state_dir / f"tabs-{r.port}" / "messages").iterdir())) == 10


def test_a_kept_tab_of_another_format_is_dropped_not_shown_broken(standalone, state_dir):
    first = standalone()
    show(first, "A", scene="main", project="lamp")
    show(first, "T", scene="base", project="trolley")
    first.stop()
    index_file = state_dir / f"tabs-{first.port}" / "index.json"
    index = orjson.loads(index_file.read_bytes())
    lamp = next(entry for entry in index["tabs"] if entry["id"] == LAMP_MAIN)
    lamp["format"] += 1
    lamp["versions"] = "what a later viewer keeps"
    index_file.write_bytes(orjson.dumps(index))

    second = standalone(port=first.port)
    assert second.viewer.tabs.names() == [TROLLEY_BASE]
    assert second.viewer.tabs.active == TROLLEY_BASE, "the tab on screen was dropped: another one is"
    with second.browser() as page:
        assert part_name(orjson.loads(page.recv(timeout=5))) == "T"


def test_a_show_does_not_wait_for_the_disk(standalone, monkeypatch):
    disk = threading.Event()
    write_file = tab_store._write_file

    def stuck_disk(path, data):
        disk.wait(20)
        write_file(path, data)

    monkeypatch.setattr(tab_store, "_write_file", stuck_disk)
    r = standalone()
    with r.browser() as page:
        started = time.monotonic()
        show(r, "A", "a", scene="main")
        show(r, "B", "b", scene="main", new_version=True)
        assert part_name(orjson.loads(page.recv(timeout=5))) == "A"
        assert part_name(orjson.loads(page.recv(timeout=5))) == "B"
        assert time.monotonic() - started < 2
    disk.set()
    r.viewer.store.flush()


def test_each_message_is_written_once_however_often_the_tabs_are_saved(standalone, monkeypatch, state_dir):
    written = []
    write_file = tab_store._write_file

    def recording(path, data):
        written.append(path.name)
        write_file(path, data)

    monkeypatch.setattr(tab_store, "_write_file", recording)
    r = standalone()
    show(r, "A", "a", scene="main", project="lamp")
    show(r, "S", "s", scene="shade", project="lamp")
    with r.browser() as page:
        page.recv(timeout=5)
        for name in (LAMP_MAIN, LAMP_SHADE, LAMP_MAIN):
            tab_action(page, "select", id=name)
            page.recv(timeout=5)
            r.viewer.store.flush()
    messages = [name for name in written if name != "index.json"]
    assert len(messages) == len(set(messages)) == 4
    assert written.count("index.json") >= 3


def test_annotate_says_so_when_the_viewer_does_not_answer(monkeypatch):
    """A viewer from before `annotations` ignores the command: the script is told, not left waiting."""
    from websockets.sync.server import serve

    import importlib

    import ocp_viewer

    show_module = importlib.import_module("ocp_viewer.show")  # the package's `show` is the function

    def silent(ws):
        for _message in ws:
            pass

    monkeypatch.setattr(show_module, "ANSWER_TIMEOUT_S", 0.3)
    with serve(silent, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="older than this ocp_viewer"):
            ocp_viewer.annotate(project="lamp", scene="main", caption="why", port=port)
        assert time.monotonic() - started < 5
