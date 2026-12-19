"""A page that keeps models is sent a `model_ref` for a model it may have (scene.py, sockets.py).

A version step, a tab switch and a reload send the key of the model and the
config to draw it with; the page draws it from memory, or asks for it by key.
A show sends the model whole, after the key the page keeps it under. Against
the real server, in-process (see conftest.py).
"""

import orjson
import pytest

from ocp_viewer.server.tabs import tab_id

LAMP_MAIN = tab_id("lamp", "main")


def model(name, scene="main", project="lamp", new_version=None):
    shapes = {"parts": [{"name": name}], "bb": {}, "scene": scene, "project": project}
    if new_version is not None:
        shapes["new_version"] = new_version
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": "reset", "_splash": False, "position": [1, 2, 3]},
        "count": 1,
    }


def recv(page):
    return orjson.loads(page.recv(timeout=5))


def nothing_arrives(page, seconds=0.3):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def send(page, command, **text):
    page.send("U:" + orjson.dumps({"command": command, "text": text}).decode())


def shown_whole(page):
    """A show as the page gets it: the key, then the model; (key, part name)."""
    header = recv(page)
    assert header["type"] == "model_key"
    message = recv(page)
    assert message["type"] == "data"
    return header["key"], message["data"]["shapes"]["parts"][0]["name"]


def two_versions(r, page):
    r.python("D", model("A"))
    first, _ = shown_whole(page)
    r.python("D", model("B", new_version="up-light -70°"))
    second, _ = shown_whole(page)
    nothing_arrives(page)
    return first, second


def test_a_show_goes_whole_after_the_key_the_page_keeps_it_under(standalone):
    r = standalone()
    with r.browser(model_refs=True) as page:
        first, second = two_versions(r, page)
    assert first != second


def test_a_version_step_sends_the_key_and_a_config_that_keeps_the_camera(standalone):
    r = standalone()
    with r.browser(model_refs=True) as page:
        first, second = two_versions(r, page)
        send(page, "tab", action="version", id=LAMP_MAIN, index=0)
        ref = recv(page)
        assert ref["type"] == "model_ref"
        assert ref["key"] == first, "the key the show gave it, so the page has it"
        assert ref["config"]["resetCamera"] == "keep"
        assert "position" not in ref["config"]
        send(page, "tab", action="version", id=LAMP_MAIN, index=1)
        assert recv(page)["key"] == second


def test_a_page_asks_for_a_model_it_lacks_by_its_key(standalone):
    r = standalone()
    r.python("D", model("A"))
    with r.browser(model_refs=True) as page:
        ref = recv(page)
        assert ref["type"] == "model_ref"
        assert ref["config"]["resetCamera"] == "reset", "a new page gets the view the show asked for"
        send(page, "model", key=ref["key"])
        assert shown_whole(page) == (ref["key"], "A")


def test_a_key_no_scene_has_any_more_is_answered_as_gone(standalone):
    r = standalone()
    with r.browser(model_refs=True) as page:
        two_versions(r, page)
        send(page, "model", key="no-such-key")
        assert recv(page) == {"type": "model_gone", "key": "no-such-key"}


def test_a_plain_show_into_the_version_on_screen_gives_it_a_new_key(standalone):
    r = standalone()
    with r.browser(model_refs=True) as page:
        first, _ = two_versions(r, page)
        r.python("D", model("C"))
        third, name = shown_whole(page)
    assert name == "C"
    assert third != first


def test_a_page_that_does_not_keep_models_is_sent_them_whole(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("A"))
        assert recv(page)["type"] == "data"
        r.python("D", model("B", new_version="v2"))
        assert recv(page)["type"] == "data"
        send(page, "tab", action="version", id=LAMP_MAIN, index=0)
        back = recv(page)
    assert back["type"] == "data"
    assert back["config"]["resetCamera"] == "keep"


@pytest.mark.parametrize("model_refs", [True, False])
def test_names_beyond_ascii_reach_the_page_escaped(standalone, model_refs):
    """The same JSON, but a browser decodes an all-ASCII message much faster."""
    r = standalone()
    with r.browser(model_refs=model_refs) as page:
        r.python("D", model("Lüfter °", new_version="rest -100°"))
        messages = [page.recv(timeout=5) for _ in range(2 if model_refs else 1)]
    assert all(m.isascii() for m in messages)
    assert orjson.loads(messages[-1])["data"]["shapes"]["parts"][0]["name"] == "Lüfter °"
