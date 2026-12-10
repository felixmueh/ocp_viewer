"""A page that registers late is sent the scene the last `show()` left.

The regression this guards: a model shown while no page was connected was
dropped, and a page opened afterwards - or reloaded, or a second tab - drew the
OCP logo until the model was shown again. Against the real server, in-process
(see conftest.py), with the browser registering as the page does.
"""

import time
from threading import Thread

import orjson
import pytest


def model(name, reset_camera="reset", **config):
    """A model message as `show()` sends it: parts, and a config in the page's names."""
    return {
        "data": {"instances": [], "shapes": {"parts": [{"name": name}], "bb": {}}},
        "type": "data",
        "config": {"resetCamera": reset_camera, "_splash": False, **config},
        "count": 1,
    }


def ui(**config):
    return {"type": "ui", "config": config}


def received(ws, count):
    return [orjson.loads(ws.recv(timeout=5)) for _ in range(count)]


def nothing_arrives(ws, seconds=0.3):
    with pytest.raises(TimeoutError):
        ws.recv(timeout=seconds)


# --- a model nobody saw -----------------------------------------------------


def test_a_model_shown_with_no_page_open_is_sent_to_the_page_that_opens(standalone, capsys):
    r = standalone()
    sent = orjson.dumps(model("box", position=[60, -80, 50]))
    r.python("D", sent)
    time.sleep(0.2)
    out = capsys.readouterr().out
    assert "the scene is kept for the next page" in out
    assert "Please open the viewer" not in out, "nothing was lost, so no warning"
    with r.browser() as page:
        assert page.recv(timeout=5) == sent.decode("utf-8"), "byte for byte, as Python sent it"
        nothing_arrives(page)
    assert r.viewer.splash is False, "every page from now on shows the model, not the logo"


def test_a_reloaded_page_and_a_second_tab_get_the_model_again(standalone):
    r = standalone()
    with r.browser() as first:
        r.python("D", model("box"))
        assert received(first, 1)[0]["data"]["shapes"]["parts"] == [{"name": "box"}]
        with r.browser() as second_tab:
            assert received(second_tab, 1)[0]["data"]["shapes"]["parts"] == [{"name": "box"}]
    r.wait(lambda v: v.browser is None)
    with r.browser() as reloaded:
        assert received(reloaded, 1)[0]["data"]["shapes"]["parts"] == [{"name": "box"}]


def test_a_page_registering_with_nothing_shown_yet_gets_nothing(standalone):
    r = standalone()
    with r.browser() as page:
        nothing_arrives(page)
    assert r.viewer.splash is True


# --- only the last scene ----------------------------------------------------


def test_only_the_last_model_is_kept(standalone):
    r = standalone()
    r.python("D", model("first"))
    r.python("D", model("second"))
    with r.browser() as page:
        assert received(page, 1)[0]["data"]["shapes"]["parts"] == [{"name": "second"}]
        nothing_arrives(page)


def test_a_data_message_without_parts_leaves_the_model_kept(standalone):
    # The page draws a `data` message only when it has parts, so the model
    # before it is still what a page shows.
    r = standalone()
    r.python("D", model("box"))
    r.python("D", {"type": "data", "data": {"shapes": {"parts": []}}, "config": {}})
    with r.browser() as page:
        assert received(page, 1)[0]["data"]["shapes"]["parts"] == [{"name": "box"}]


def test_a_cleared_viewer_stays_cleared_on_reload(standalone):
    r = standalone()
    r.python("D", model("box"))
    r.python("S", ui(tab="clip"))
    r.python("D", {"type": "clear"})
    r.python("S", ui(tab="tree"))  # refused by a page with nothing on screen
    with r.browser() as page:
        assert received(page, 1) == [{"type": "clear"}]
        nothing_arrives(page)


# --- what changes the scene after the model --------------------------------


def test_configs_after_the_model_are_replayed_after_it_with_their_last_values(standalone):
    r = standalone()
    r.python("D", model("box"))
    r.python("S", ui(tab="clip", clip_slider_0=5.0))
    r.python("S", ui(selection=["/box"]))
    r.python("S", ui(clearSelection=True))
    r.python("S", ui(clip_slider_0=2.5, selection=["/box/faces/faces_1"]))
    with r.browser() as page:
        first, config = received(page, 2)
        nothing_arrives(page)
    assert first["type"] == "data"
    assert config == ui(tab="clip", clearSelection=True, clip_slider_0=2.5, selection=["/box/faces/faces_1"])
    assert list(config["config"]) == ["tab", "clearSelection", "clip_slider_0", "selection"], (
        "in the order each key was last set: the selection after the clear"
    )


def test_a_config_before_any_model_is_not_kept(standalone):
    # Refused by a page that shows the logo, so not part of any scene.
    r = standalone()
    r.python("S", ui(tab="clip"))
    r.python("D", model("box"))
    with r.browser() as page:
        assert received(page, 1)[0]["type"] == "data"
        nothing_arrives(page)


def test_a_new_model_drops_the_configs_and_the_animation_of_the_last(standalone):
    r = standalone()
    r.python("D", model("first"))
    r.python("S", ui(tab="clip"))
    r.python("D", {"type": "animation", "data": [], "config": {"speed": 1}})
    r.python("D", model("second"))
    with r.browser() as page:
        assert received(page, 1)[0]["data"]["shapes"]["parts"] == [{"name": "second"}]
        nothing_arrives(page)


def test_an_animation_is_replayed_after_the_model_and_its_configs(standalone):
    r = standalone()
    animation = {"type": "animation", "data": [["/box", "rz", [0, 1], [0, 90]]], "config": {"speed": 1}}
    r.python("D", model("box"))
    r.python("D", animation)
    r.python("S", ui(tab="tree"))
    with r.browser() as page:
        assert [m["type"] for m in received(page, 3)[:2]] == ["data", "ui"]
    with r.browser() as page:
        assert received(page, 3)[2] == animation


# --- the camera -------------------------------------------------------------


@pytest.mark.parametrize("mode", ["keep", "center"])
def test_a_model_that_keeps_the_camera_resets_it_on_a_new_page(standalone, mode):
    # Keeping means the camera of the page it was sent to; a page that opens
    # later has only the logo's, at the logo's angle.
    r = standalone()
    r.python("D", model("box", reset_camera=mode, target=[1, 2, 3]))
    with r.browser() as page:
        config = received(page, 1)[0]["config"]
    assert config["resetCamera"] == "reset"
    assert config["target"] == [1, 2, 3], "a camera the show set explicitly still applies"


def test_a_page_open_while_a_model_arrives_gets_it_as_sent(standalone):
    r = standalone()
    sent = orjson.dumps(model("box", reset_camera="keep"))
    with r.browser() as page:
        r.python("D", sent)
        assert page.recv(timeout=5) == sent.decode("utf-8"), "only a late page gets the reset"


# --- order ------------------------------------------------------------------


def test_a_page_registering_while_models_arrive_ends_on_the_last_one(standalone):
    # The scene lock: a page gets the kept scene and then every newer model,
    # never the kept one after a newer one.
    r = standalone()
    r.python("D", model("m0"))

    def show_many():
        for i in range(1, 30):
            r.python("D", model(f"m{i}"))

    shows = Thread(target=show_many)
    shows.start()
    time.sleep(0.01)
    with r.browser() as page:
        shows.join()
        names = []
        while True:
            try:
                names.append(orjson.loads(page.recv(timeout=0.5))["data"]["shapes"]["parts"][0]["name"])
            except TimeoutError:
                break
    assert names[-1] == "m29"
    numbers = [int(n[1:]) for n in names]
    assert numbers == sorted(numbers), f"out of order: {names}"
