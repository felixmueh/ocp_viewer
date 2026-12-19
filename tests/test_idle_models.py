"""Models on disk leave the server's memory while unused, and come back when needed (scene.py, tab_store.py).

Against the real server, in-process (see conftest.py). The sweep runs every
minute; the tests call it with an idle time of their own.
"""

import orjson
import pytest
from ocp_viewer_core.backend import ViewerBackend

from ocp_viewer.server.scene import OnDisk, Scene
from ocp_viewer.server.tabs import tab_id

LAMP_MAIN = tab_id("lamp", "main")


def model(name, new_version=None):
    shapes = {"parts": [{"name": name}], "bb": {}, "scene": "main", "project": "lamp"}
    if new_version is not None:
        shapes["new_version"] = new_version
    return {"data": {"instances": [], "shapes": shapes}, "type": "data", "config": {"resetCamera": "reset"}}


@pytest.fixture(autouse=True)
def backend_loads(monkeypatch):
    monkeypatch.setattr(ViewerBackend, "handle_event", lambda _backend, _message, _kind: None)


def recv(page):
    return orjson.loads(page.recv(timeout=5))


def two_versions(r):
    r.python("D", model("A"))
    r.python("D", model("B", new_version="v2"))
    r.viewer.store.flush()


def scenes(r):
    with r.viewer.scene_lock:
        return [version.scene for version in r.viewer.tabs.get(LAMP_MAIN).versions]


def unloaded(r):
    return [isinstance(scene.stored()[0], OnDisk) for scene in scenes(r)]


def test_a_model_on_disk_and_unused_leaves_memory(standalone):
    r = standalone()
    two_versions(r)
    assert r.viewer.store.unload_idle(idle_s=0) == 2
    assert unloaded(r) == [True, True]
    r.viewer.store.flush()
    held = [message for message, _digest in r.viewer.store._digests.values()]
    assert not any('"name":"A"' in message or '"name":"B"' in message for message in held), (
        "the writer's map lets go of them too"
    )


def test_a_model_needed_lately_stays(standalone):
    r = standalone()
    two_versions(r)
    assert r.viewer.store.unload_idle(idle_s=3600) == 0
    assert unloaded(r) == [False, False]


def test_a_model_not_written_yet_stays():
    scene = Scene()
    payload = orjson.dumps(model("A")).decode()
    scene.take_data(payload, orjson.loads(payload))
    assert scene.unload(idle_since=float("inf")) is False


def test_an_unloaded_model_is_read_back_for_a_step_to_it(standalone):
    r = standalone()
    two_versions(r)
    r.viewer.store.unload_idle(idle_s=0)
    with r.browser() as page:
        assert recv(page)["data"]["shapes"]["parts"][0]["name"] == "B"
        page.send(
            "U:" + orjson.dumps({"command": "tab", "text": {"action": "version", "id": LAMP_MAIN, "index": 0}}).decode()
        )
        assert recv(page)["data"]["shapes"]["parts"][0]["name"] == "A"
    assert unloaded(r) == [False, False], "both read back (B for the page that registered), in memory until idle"


def test_a_page_that_keeps_models_gets_an_unloaded_one_by_its_key(standalone):
    r = standalone()
    two_versions(r)
    r.viewer.store.unload_idle(idle_s=0)
    with r.browser(model_refs=True) as page:
        ref = recv(page)
        assert ref["type"] == "model_ref"
        page.send("U:" + orjson.dumps({"command": "model", "text": {"key": ref["key"]}}).decode())
        assert recv(page) == {"type": "model_key", "key": ref["key"]}
        assert recv(page)["data"]["shapes"]["parts"][0]["name"] == "B"


def test_a_restarted_viewer_leaves_its_models_on_disk_until_needed(standalone):
    first = standalone()
    two_versions(first)
    second = first.restart()
    assert unloaded(second) == [True, True]
    with second.viewer.scene_lock:
        assert second.viewer.tabs.get(LAMP_MAIN).scene.model()["data"]["shapes"]["parts"][0]["name"] == "B"
    assert unloaded(second) == [True, False]


def test_an_unloaded_model_is_kept_on_disk_by_the_next_save(standalone, state_dir):
    r = standalone()
    two_versions(r)
    r.viewer.store.unload_idle(idle_s=0)
    r.python("D", model("C", new_version="v3"))
    r.viewer.store.flush()
    second = r.restart()
    with second.viewer.scene_lock:
        names = [
            v.scene.model()["data"]["shapes"]["parts"][0]["name"] for v in second.viewer.tabs.get(LAMP_MAIN).versions
        ]
    assert names == ["A", "B", "C"]


def test_a_kept_model_with_characters_beyond_ascii_is_read_back_escaped(standalone):
    first = standalone()
    first.python("D", model("A"))
    first.viewer.store.flush()
    second = first.restart()
    # As an older viewer kept it: raw.
    with second.viewer.scene_lock:
        scene = second.viewer.tabs.get(LAMP_MAIN).scene
        _digest, path = scene._file
    path.write_text(orjson.dumps(model("Lüfter")).decode(), "utf-8")
    with second.viewer.scene_lock:
        text = scene.messages()[0]
    assert text.isascii()
    assert orjson.loads(text)["data"]["shapes"]["parts"][0]["name"] == "Lüfter"
