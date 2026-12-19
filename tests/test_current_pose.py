"""The pose Felix left a tab in: sent by the page when he lets go, kept per tab, read by scripts.

Against the real server in this process (conftest.py), the page played by a
websocket as in test_saved_poses.py; the real page's side (when it sends, and
that a model arriving sends nothing) is in test_joints_panel.py. The page
sends the tab action `pose` (`sockets._current_pose`); the server keeps the
latest per tab with the time it arrived (`Tab.current_pose`), in memory only;
scripts read it with `ocp_viewer.current_pose` and `python -m ocp_viewer poses
--current`, addressed as the saved configurations are.
"""

import sys
import time

import orjson
import pytest
from click.testing import CliRunner

import ocp_viewer
from ocp_viewer import __main__ as cli
from ocp_viewer.server.tabs import tab_id
from test_saved_poses import (  # noqa: F401 - wrist is a fixture
    LAMP_WRIST,
    ask,
    model,
    next_tabs,
    tab_action,
    wrist,
)

LAMP_SHADE = tab_id("lamp", "shade")


def left_at(r, page, tab=LAMP_WRIST, **fields):
    """The page says where Felix left `tab`; back once the server has it."""
    before = r.viewer.tabs.get(tab).current_pose
    tab_action(page, "pose", id=tab, **fields)
    r.wait(lambda viewer: viewer.tabs.get(tab).current_pose is not before)


# ==============================================================================
# Kept per tab
# ==============================================================================


def test_none_until_the_page_has_sent_one(wrist):
    r, _page = wrist
    assert ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port) is None
    assert ask(r, "lamp", "wrist")["current"] is None


def test_the_pose_the_page_sent_comes_back_with_the_time_it_arrived(wrist):
    r, page = wrist
    started = time.time()
    left_at(r, page, values={"pitch": 31.4159, "yaw": -5}, choices={"drum": "inside"})
    pose = ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)
    assert pose["values"] == {"pitch": 31.4159, "yaw": -5.0}, "as sent, not rounded"
    assert pose["choices"] == {"drum": "inside"}
    assert started <= pose["time"] <= time.time()
    assert set(pose) == {"values", "choices", "time"}


def test_the_latest_replaces_the_one_before(wrist):
    r, page = wrist
    left_at(r, page, values={"pitch": 10}, choices={})
    first = ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)
    left_at(r, page, values={"pitch": 20}, choices={})
    second = ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)
    assert second["values"] == {"pitch": 20.0}
    assert second["time"] >= first["time"]


def test_a_message_without_choices_has_none(wrist):
    r, page = wrist
    left_at(r, page, values={"pitch": 10})
    assert ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)["choices"] == {}


def test_each_tab_has_its_own_and_the_tab_is_named_as_for_saved_poses(wrist):
    r, page = wrist
    r.python("D", model("other", scene="shade"))
    next_tabs(page)
    left_at(r, page, values={"pitch": 10})
    left_at(r, page, tab=LAMP_SHADE, values={"tilt": 3})
    current = lambda **where: ocp_viewer.current_pose(port=r.port, **where)["values"]  # noqa: E731
    assert current(project="lamp", scene="wrist") == {"pitch": 10.0}
    assert current(project="lamp", scene="shade") == {"tilt": 3.0}
    # With neither, the tab on screen; with a project alone, the tab it last had on screen.
    assert r.viewer.tabs.active == LAMP_SHADE
    assert current() == {"tilt": 3.0}
    assert current(project="lamp") == {"tilt": 3.0}
    with pytest.raises(RuntimeError, match="no tab"):
        ocp_viewer.current_pose(project="lamp", scene="nope", port=r.port)


def test_no_viewer_is_an_error_as_for_saved_poses(wrist):
    r, _page = wrist
    r.stop()
    with pytest.raises(RuntimeError, match="No viewer answered"):
        ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)


def test_a_viewer_from_before_the_feature_is_told_apart(wrist, monkeypatch):
    r, _page = wrist
    older = {"command": "poses", "ok": True, "tab": LAMP_WRIST, "closed": False, "poses": []}
    # The module: `ocp_viewer.show` is the function it binds.
    monkeypatch.setattr(sys.modules["ocp_viewer.show"], "ask_saved_poses", lambda *where: older)
    with pytest.raises(RuntimeError, match="older than this ocp_viewer"):
        ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)


@pytest.mark.parametrize(
    "fields",
    [
        {"id": LAMP_WRIST, "values": {"pitch": "1"}},
        {"id": LAMP_WRIST, "values": {"pitch": True}},
        {"id": LAMP_WRIST, "values": {"pitch": float("inf")}},
        {"id": LAMP_WRIST, "values": [1]},
        {"id": LAMP_WRIST},
        {"id": LAMP_WRIST, "values": {"pitch": 1}, "choices": {"drum": 2}},
        {"id": LAMP_WRIST, "values": {"pitch": 1}, "choices": ["inside"]},
        {"id": "no such tab", "values": {"pitch": 1}},
    ],
)
def test_a_malformed_message_is_dropped(wrist, fields):
    r, page = wrist
    left_at(r, page, values={"pitch": 5})
    kept = r.viewer.tabs.get(LAMP_WRIST).current_pose
    tab_action(page, "pose", **fields)
    # Handled in order on the page's connection: the save after it is the mark.
    tab_action(page, "save_pose", id=LAMP_WRIST, name="mark", values={})
    next_tabs(page)
    assert r.viewer.tabs.get(LAMP_WRIST).current_pose is kept


# ==============================================================================
# What does not touch it, and what forgets it
# ==============================================================================


def test_the_page_is_sent_nothing_for_it(wrist):
    r, page = wrist
    left_at(r, page, values={"pitch": 10})
    with pytest.raises(TimeoutError):
        page.recv(timeout=0.3)


def test_a_new_show_into_the_tab_keeps_it(wrist):
    """A script that rebuilds for the pose shows into the tab: the pose it read, and its time, stay."""
    r, page = wrist
    left_at(r, page, values={"pitch": 10}, choices={"drum": "inside"})
    before = ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)
    r.python("D", model("A rebuilt"))
    newer = model("A v2")
    newer["data"]["shapes"]["new_version"] = True
    r.python("D", newer)
    assert ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port) == before


def test_a_restart_forgets_it(wrist):
    r, page = wrist
    left_at(r, page, values={"pitch": 10})
    page.close()
    again = r.restart()
    assert again.viewer.tabs.get(LAMP_WRIST).current_pose is None
    assert ocp_viewer.current_pose(project="lamp", scene="wrist", port=again.port) is None


def test_a_closed_tab_has_none_and_a_show_into_its_name_starts_without(wrist):
    r, page = wrist
    r.python("D", model("other", scene="shade"))
    next_tabs(page)
    left_at(r, page, values={"pitch": 10})
    tab_action(page, "close", id=LAMP_WRIST)
    r.wait(lambda viewer: LAMP_WRIST not in viewer.tabs)
    answer = ask(r, "lamp", "wrist")
    assert (answer["closed"], answer["current"]) == (True, None)
    r.python("D", model("A anew"))
    r.wait(lambda viewer: LAMP_WRIST in viewer.tabs)
    assert ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port) is None


# ==============================================================================
# The command line
# ==============================================================================


def test_poses_current_prints_what_current_pose_returns(wrist):
    r, page = wrist
    where = ["--project", "lamp", "--scene", "wrist", "--port", str(r.port)]
    result = CliRunner().invoke(cli.main, ["poses", "--current", *where])
    assert result.exit_code == 0, result.output
    assert orjson.loads(result.output) is None

    left_at(r, page, values={"pitch": 10}, choices={"drum": "inside"})
    result = CliRunner().invoke(cli.main, ["poses", "--current", *where])
    assert result.exit_code == 0, result.output
    printed = orjson.loads(result.output)
    assert printed == ocp_viewer.current_pose(project="lamp", scene="wrist", port=r.port)
    assert (printed["values"], printed["choices"]) == ({"pitch": 10.0}, {"drum": "inside"})

    # Without --current, the saved configurations as before, the current pose left out.
    result = CliRunner().invoke(cli.main, ["poses", *where])
    assert set(orjson.loads(result.output)) == {"tab", "project", "scene", "closed", "poses"}

    result = CliRunner().invoke(cli.main, ["poses", "--current", "--scene", "nope", "--port", str(r.port)])
    assert result.exit_code != 0
    assert "no tab" in result.output
