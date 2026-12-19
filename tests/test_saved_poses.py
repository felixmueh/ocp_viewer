"""Configurations Felix saves in a tab's Joints panel: kept by the server, sent with the strip, read by agents.

Against the real server in this process (conftest.py). The page saves,
renames and deletes with tab actions (`sockets._saved_pose`); every page is
sent the strip again, whose tab entries carry `saved_poses`. They belong to
the tab: a new show into it keeps them, a restart keeps them, and a show into
the name of a closed tab takes them over. Agents read them with
`ocp_viewer.saved_poses` and `python -m ocp_viewer poses`. A configuration
holds the model's choices too (`choices`, the option by choice name).
"""

import orjson
import pytest
from click.testing import CliRunner

import ocp_viewer
from ocp_viewer import Joint
from ocp_viewer import __main__ as cli
from ocp_viewer.server.tabs import tab_id

LAMP_WRIST = tab_id("lamp", "wrist")


def model(name, scene="wrist", project="lamp"):
    """A model message as `show()` sends it, into the tab `scene` of `project`."""
    shapes = {"parts": [{"name": name}], "bb": {}, "scene": scene, "project": project}
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": "reset", "_splash": False},
        "count": 1,
    }


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def next_tabs(page, timeout=5):
    """The next `tabs` message the page is sent."""
    while True:
        message = orjson.loads(page.recv(timeout=timeout))
        if message.get("type") == "tabs":
            return message


def saved_in(tabs_message, name=LAMP_WRIST):
    """The saved configurations of the tab `name` in a `tabs` message, as (name, values, note)."""
    tab = next(tab for tab in tabs_message["tabs"] if tab["id"] == name)
    return [(pose["name"], pose["values"], pose["note"]) for pose in tab["saved_poses"]]


def ask(r, project=None, scene=None):
    """The server's answer to an agent's question, as `ocp_viewer.saved_poses` asks it."""
    return r.python("C", {"type": "poses", "project": project, "scene": scene}, reply=True)


@pytest.fixture
def wrist(standalone):
    """A viewer with the tab "wrist" of "lamp" on screen, and a page reading every message."""
    r = standalone()
    r.python("D", model("A"))
    page = r.browser(tabs=True)
    next_tabs(page)
    page.recv(timeout=5)  # the scene
    yield r, page
    page.close()


# ==============================================================================
# The page's messages
# ==============================================================================


def test_a_saved_configuration_comes_back_with_the_strip(wrist):
    r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120, "yaw": -5.5}, note=None)
    tabs = next_tabs(page)
    assert saved_in(tabs) == [("too close", {"pitch": 120.0, "yaw": -5.5}, None)]
    assert tabs["notice"] is None
    pose = r.viewer.tabs.get(LAMP_WRIST).saved_poses[0]
    assert isinstance(pose["time"], float)


def test_a_saved_configuration_holds_the_choices(wrist):
    r, page = wrist
    tab_action(
        page, "save_pose", id=LAMP_WRIST, name="inside", values={"pitch": 20}, choices={"drum": "inside"}, note=None
    )
    tab = next(tab for tab in next_tabs(page)["tabs"] if tab["id"] == LAMP_WRIST)
    assert tab["saved_poses"][0]["choices"] == {"drum": "inside"}
    # One saved without (a model with no choices) has none, under the same key.
    tab_action(page, "save_pose", id=LAMP_WRIST, name="plain", values={"pitch": 1})
    tab = next(tab for tab in next_tabs(page)["tabs"] if tab["id"] == LAMP_WRIST)
    assert [pose["choices"] for pose in tab["saved_poses"]] == [{"drum": "inside"}, {}]
    poses = ocp_viewer.saved_poses(project="lamp", scene="wrist", port=r.port)
    assert [(pose["name"], pose["choices"]) for pose in poses] == [("inside", {"drum": "inside"}), ("plain", {})]


def test_saving_under_a_name_again_replaces_it_in_its_place(wrist):
    _r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="a", values={"pitch": 1})
    next_tabs(page)
    tab_action(page, "save_pose", id=LAMP_WRIST, name="b", values={"pitch": 2})
    next_tabs(page)
    tab_action(page, "save_pose", id=LAMP_WRIST, name="a", values={"pitch": 3}, note="moved")
    assert saved_in(next_tabs(page)) == [("a", {"pitch": 3.0}, "moved"), ("b", {"pitch": 2.0}, None)]


def test_rename_and_delete(wrist):
    _r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="a", values={"pitch": 1})
    next_tabs(page)
    tab_action(page, "save_pose", id=LAMP_WRIST, name="b", values={"pitch": 2})
    next_tabs(page)
    tab_action(page, "rename_pose", id=LAMP_WRIST, name="a", new_name="reach")
    assert saved_in(next_tabs(page)) == [("reach", {"pitch": 1.0}, None), ("b", {"pitch": 2.0}, None)]
    tab_action(page, "delete_pose", id=LAMP_WRIST, name="b")
    assert saved_in(next_tabs(page)) == [("reach", {"pitch": 1.0}, None)]


def test_what_cannot_be_done_comes_back_as_the_notice(wrist):
    _r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="a", values={"pitch": 1})
    next_tabs(page)
    tab_action(page, "save_pose", id=LAMP_WRIST, name="b", values={"pitch": 2})
    next_tabs(page)
    tab_action(page, "rename_pose", id=LAMP_WRIST, name="a", new_name="b")
    tabs = next_tabs(page)
    assert tabs["notice"] == "a configuration is already named 'b'"
    assert [name for name, *_ in saved_in(tabs)] == ["a", "b"]
    tab_action(page, "delete_pose", id=LAMP_WRIST, name="gone")
    assert next_tabs(page)["notice"] == "no configuration is named 'gone'"


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "save_pose", "id": LAMP_WRIST, "name": "", "values": {"pitch": 1}},
        {"action": "save_pose", "id": LAMP_WRIST, "name": "a", "values": {"pitch": "1"}},
        {"action": "save_pose", "id": LAMP_WRIST, "name": "a", "values": {"pitch": True}},
        {"action": "save_pose", "id": LAMP_WRIST, "name": "a", "values": [1]},
        {"action": "save_pose", "id": LAMP_WRIST, "name": "a", "values": {"pitch": 1}, "note": 3},
        {"action": "save_pose", "id": LAMP_WRIST, "name": "a", "values": {"pitch": 1}, "choices": {"drum": 2}},
        {"action": "save_pose", "id": LAMP_WRIST, "name": "a", "values": {"pitch": 1}, "choices": ["inside"]},
        {"action": "save_pose", "id": "no such tab", "name": "a", "values": {"pitch": 1}},
        {"action": "rename_pose", "id": LAMP_WRIST, "name": "a", "new_name": ""},
    ],
)
def test_a_malformed_message_is_dropped(wrist, fields):
    r, page = wrist
    tab_action(page, **fields)
    with pytest.raises(TimeoutError):
        page.recv(timeout=0.3)
    assert r.viewer.tabs.get(LAMP_WRIST).saved_poses == []


# ==============================================================================
# Kept with the tab
# ==============================================================================


def test_a_new_show_into_the_tab_keeps_them(wrist):
    r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120})
    next_tabs(page)
    r.python("D", model("A again"))
    newer = model("A v2")
    newer["data"]["shapes"]["new_version"] = True
    r.python("D", newer)
    assert len(r.viewer.tabs.get(LAMP_WRIST).versions) == 2
    assert [p["name"] for p in r.viewer.tabs.get(LAMP_WRIST).saved_poses] == ["too close"]


def test_a_restart_keeps_them(wrist):
    r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120}, note="rim hits")
    next_tabs(page)
    page.close()
    again = r.restart()
    poses = again.viewer.tabs.get(LAMP_WRIST).saved_poses
    assert [(p["name"], p["values"], p["note"]) for p in poses] == [("too close", {"pitch": 120.0}, "rim hits")]
    with again.browser(tabs=True) as fresh:
        assert saved_in(next_tabs(fresh)) == [("too close", {"pitch": 120.0}, "rim hits")]


def test_a_restart_keeps_the_choices_and_one_saved_before_there_were_choices_still_loads(wrist):
    r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="old", values={"pitch": 120})
    next_tabs(page)
    tab_action(page, "save_pose", id=LAMP_WRIST, name="inside", values={"pitch": 20}, choices={"drum": "inside"})
    next_tabs(page)
    # As a viewer from before choices wrote it: the entry without the key.
    del r.viewer.tabs.get(LAMP_WRIST).saved_poses[0]["choices"]
    r.viewer.store.save()
    page.close()
    again = r.restart()
    poses = again.viewer.tabs.get(LAMP_WRIST).saved_poses
    assert [(p["name"], p["values"], p["choices"]) for p in poses] == [
        ("old", {"pitch": 120.0}, {}),
        ("inside", {"pitch": 20.0}, {"drum": "inside"}),
    ]
    assert [p["choices"] for p in ocp_viewer.saved_poses(project="lamp", scene="wrist", port=again.port)] == [
        {},
        {"drum": "inside"},
    ]


def test_a_show_into_a_closed_tab_s_name_takes_them_over(wrist):
    r, page = wrist
    r.python("D", model("other", scene="shade"))
    next_tabs(page)
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120}, choices={"drum": "inside"})
    next_tabs(page)
    tab_action(page, "close", id=LAMP_WRIST)
    r.wait(lambda viewer: LAMP_WRIST not in viewer.tabs)
    # Asked while closed, the record answers.
    answer = ask(r, "lamp", "wrist")
    assert answer["closed"] is True
    assert [p["name"] for p in answer["poses"]] == ["too close"]
    r.viewer.store.flush()  # the closed tab written: its record keeps only what names it
    r.python("D", model("A anew"))
    r.wait(lambda viewer: LAMP_WRIST in viewer.tabs)
    saved = r.viewer.tabs.get(LAMP_WRIST).saved_poses
    assert [(p["name"], p["choices"]) for p in saved] == [("too close", {"drum": "inside"})]


# ==============================================================================
# Agents read them
# ==============================================================================


def test_the_poses_command_names_the_tab_or_takes_the_one_on_screen(wrist):
    r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120})
    next_tabs(page)
    by_name = ask(r, "lamp", "wrist")
    assert by_name["ok"] is True
    assert (by_name["tab"], by_name["project"], by_name["scene"], by_name["closed"]) == (LAMP_WRIST, "lamp", "wrist", False)
    assert [(p["name"], p["values"]) for p in by_name["poses"]] == [("too close", {"pitch": 120.0})]
    assert ask(r)["tab"] == LAMP_WRIST
    assert ask(r, "lamp")["tab"] == LAMP_WRIST
    missing = ask(r, "lamp", "nope")
    assert missing["ok"] is False
    assert missing["tab_exists"] is False
    assert "nope" in missing["error"]


def test_saved_poses_and_the_cli(wrist):
    r, page = wrist
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120})
    next_tabs(page)
    poses = ocp_viewer.saved_poses(project="lamp", scene="wrist", port=r.port)
    assert [p["name"] for p in poses] == ["too close"]
    with pytest.raises(RuntimeError, match="no tab"):
        ocp_viewer.saved_poses(project="lamp", scene="nope", port=r.port)

    result = CliRunner().invoke(cli.main, ["poses", "--project", "lamp", "--scene", "wrist", "--port", str(r.port)])
    assert result.exit_code == 0, result.output
    printed = orjson.loads(result.output)
    assert printed["tab"] == LAMP_WRIST
    assert [p["name"] for p in printed["poses"]] == ["too close"]
    result = CliRunner().invoke(cli.main, ["poses", "--scene", "nope", "--port", str(r.port)])
    assert result.exit_code != 0
    assert "no tab" in result.output


def test_show_checks_a_pose_name_against_the_tab_s_saved_ones(wrist, monkeypatch):
    build123d = pytest.importorskip("build123d")
    r, page = wrist
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")  # the show is not sent; the question is
    tab_action(page, "save_pose", id=LAMP_WRIST, name="too close", values={"pitch": 120})
    next_tabs(page)
    box = build123d.Box(1, 1, 1)
    box.label = "yoke"
    joints = [Joint("pitch", parts="yoke", axis=(0, 1, 0), origin=(0, 0, 0), at=0, limits=(-40, 136))]

    def show(pose, scene="wrist"):
        (_i, shapes, *_), _m = ocp_viewer.show(
            box, joints=joints, pose=pose, scene=scene, project="lamp", port=r.port, progress=None
        )
        return shapes["mechanism"]["pose"]

    assert show("too close") == "too close"
    with pytest.raises(ValueError, match=r"pose='too clsoe' names no pose.*\['too close'\]"):
        show("too clsoe")
    # A tab the show would make has saved nothing.
    with pytest.raises(ValueError, match="names no pose"):
        show("too close", scene="new tab")
