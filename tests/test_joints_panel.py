"""The Joints panel (static/js/joints-panel.js) on the real page, with the real renderer.

Unlike test_compare_bar.py, which imports one module, these tests open the
page a real server (conftest.py) serves, show the demo gimbal into it with a
real `show()` (examples/joints_demo.py: two joints, a follower, a cable that is
right only as built), and drive the panel as Felix would: its sliders,
configurations, choices and buttons, and read what the page tells the server
of it (`ocp_viewer.current_pose`). The renderer draws through SwiftShader, so the
collision check runs on the real triangles. What the panel holds is read
through `window.ocpViewerPage` (viewer.html), what the renderer draws through
`Viewer.getGroupPoses`.

Skipped where Playwright or a Chromium is missing, as the other page tests.
"""

import dataclasses
import importlib.util
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ocp_viewer
from ocp_viewer import Choice, Joint, Pose
from ocp_viewer.mechanism import check_mechanism
from ocp_viewer.server.tabs import tab_id

sync_api = pytest.importorskip("playwright.sync_api")

CHROMIUM = shutil.which("chromium-browser") or shutil.which("chromium")
# WebGL without a GPU: the flags SESSION.md found to draw a three.js page headless.
GL_FLAGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
GIMBAL = tab_id("joints-demo", "gimbal")

_spec = importlib.util.spec_from_file_location(
    "joints_demo", Path(__file__).parent.parent / "examples" / "joints_demo.py"
)
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


@pytest.fixture(autouse=True)
def real_show(monkeypatch):
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)


@pytest.fixture(scope="module")
def browser():
    if CHROMIUM is None:
        pytest.skip("no Chromium on PATH")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROMIUM, args=GL_FLAGS)
        yield browser
        browser.close()


def show(r, **kwargs):
    """The demo gimbal into the tab "gimbal" of "joints-demo" (or `scene=`, `project=`), as `examples/joints_demo.py` shows it."""
    parts = demo.gimbal(head_length=kwargs.pop("head_length", 40))
    ocp_viewer.show(
        *parts,
        names=[part.label for part in parts],
        joints=kwargs.pop("joints", demo.JOINTS),
        poses=kwargs.pop("poses", demo.POSES),
        pose_dependent=["cable"],
        project=kwargs.pop("project", "joints-demo"),
        scene=kwargs.pop("scene", "gimbal"),
        port=r.port,
        **kwargs,
    )


@pytest.fixture
def gimbal(standalone, browser):
    """A viewer showing the gimbal and a page open on it, the panel drawn: (running viewer, page)."""
    r = standalone()
    show(r)
    context = browser.new_context(viewport={"width": 1300, "height": 800})
    page = context.new_page()
    page.goto(r.http + "/viewer")
    wait_for(page, "state().tab !== null")
    yield r, page
    context.close()


def wait_for(page, condition, timeout=10000):
    """Wait until `condition`, a JS expression over the panel (`state()`, `viewer()`), holds."""
    page.wait_for_function(
        f"""() => {{
            const hook = window.ocpViewerPage;
            if (hook === undefined) return false;
            const state = () => hook.joints.state();
            const viewer = () => hook.viewer();
            return {condition};
        }}""",
        timeout=timeout,
    )


def state(page):
    return page.evaluate("window.ocpViewerPage.joints.state()")


def moves(page):
    """{leaf path: [(angle, offset), …]} of the moves the renderer draws."""
    poses = page.evaluate("window.ocpViewerPage.viewer().getGroupPoses() ?? []")
    found = {}
    for move in poses:
        found.setdefault(move["path"], []).append((round(move["angle"], 6), move["offset"]))
    return found


def slide(page, joint, value):
    """Drag the slider of `joint` to `value`, as an input event."""
    page.evaluate(
        """([joint, value]) => {
            const row = [...document.querySelectorAll("#ocp_joints .ocp-joint")]
                .find((row) => row.querySelector(".ocp-joint-name").textContent === joint);
            const slider = row.querySelector(".ocp-joint-slider");
            slider.value = String(value);
            slider.dispatchEvent(new Event("input"));
        }""",
        [joint, value],
    )


def configurations(page):
    """The configurations list: (name, saved, current) per entry."""
    return page.evaluate(
        """() => [...document.querySelectorAll("#ocp_joints .ocp-config")].map((item) => [
            item.querySelector(".ocp-config-name")?.textContent ?? null,
            item.classList.contains("ocp-config-saved"),
            item.classList.contains("ocp-config-current"),
        ])"""
    )


def click_configuration(page, name):
    page.locator("#ocp_joints .ocp-config-name", has_text=name).first.click()


# ==============================================================================
# Sliders and the placement rule
# ==============================================================================


def test_the_panel_lists_the_joints_child_indented_and_the_follower_read_only(gimbal):
    _r, page = gimbal
    rows = page.evaluate(
        """() => [...document.querySelectorAll("#ocp_joints .ocp-joint")].map((row) => [
            row.querySelector(".ocp-joint-name").textContent,
            row.style.paddingLeft,
            row.querySelector(".ocp-joint-slider") !== null,
            row.querySelector(".ocp-joint-limits")?.textContent ?? null,
        ])"""
    )
    assert rows == [
        ["pitch", "0px", True, "-60° beam × pillarcable wrap 60°"],
        ["yaw", "14px", True, "-120°120°"],
        ["shade", "28px", True, "-4mm necklamp's end 8mm"],
        ["idler", "0px", False, None],
    ]
    assert state(page)["current"] == "as built"


def test_a_slider_moves_its_parts_and_a_child_joints_parts_with_them(gimbal):
    _r, page = gimbal
    slide(page, "pitch", 30)
    slide(page, "yaw", -20)
    drawn = moves(page)
    assert drawn["/Group/pitch arm/beam"] == [(30, [0, 0, 0])]
    # The child's motion first, then the parent's: [M_yaw, M_pitch].
    assert drawn["/Group/head/lamp"] == [(-20, [0, 0, 0]), (30, [0, 0, 0])]
    assert "/Group/base plate" not in drawn
    assert state(page)["values"]["pitch"] == 30


def _two_way_shade():
    """The demo's joints with the shade sliding two ways on the lamp: along it on "shade", which has no part of
    its own, and across it on "shade across", which hangs on "shade" and holds the part."""
    along = next(joint for joint in demo.JOINTS if joint.name == "shade")
    return [
        *(joint for joint in demo.JOINTS if joint.name != "shade"),
        dataclasses.replace(along, parts=[]),
        Joint("shade across", kind="prismatic", parent="shade", parts=["shade"], axis=(0, 1, 0), origin=None, at=0,
              limits=(-3, 3)),
    ]


def test_a_joint_without_parts_moves_the_parts_of_the_joints_on_it(gimbal):
    r, page = gimbal
    show(r, joints=_two_way_shade(), poses=[Pose("aside", yaw=30, shade=6, **{"shade across": -2})])
    wait_for(page, "'shade across' in state().values")
    slide(page, "shade", 5)
    slide(page, "shade across", 3)
    # The part's own slide first, then the one that carries it.
    assert moves(page)["/Group/shade"] == [(0, [0, 3, 0]), (0, [5, 0, 0])]
    # A configuration sets both, and the yaw above them.
    click_configuration(page, "aside")
    wait_for(page, "state().values.yaw === 30")
    assert moves(page)["/Group/shade"] == [(0, [0, -2, 0]), (0, [6, 0, 0]), (30, [0, 0, 0])]


def test_a_joint_without_parts_has_its_handle_on_the_parts_it_carries(gimbal):
    r, page = gimbal
    show(r, joints=_two_way_shade())
    wait_for(page, "'shade across' in state().values")
    unlock(page)
    page.locator("#ocp_joints .ocp-joint-name", has_text="shade").first.click()
    wait_for(page, "viewer().getSelectedJointGizmo() === 'shade'")
    found = handles(page)
    assert found["shade"]["handle"] is not None
    assert found["shade"]["anchor"] == found["shade across"]["anchor"]  # on the shade, not at the origin
    # Dragging its handle slides the part along the lamp.
    drag(page, found["shade"]["handle"], [(40, 0)])
    assert state(page)["values"]["shade"] > 0.5
    assert state(page)["values"]["shade across"] == 0


def _shade_by_function():
    """The demo's joints with the shade's place a function of pitch and yaw: no slider, set by both."""
    along = next(joint for joint in demo.JOINTS if joint.name == "shade")
    place = lambda pitch, yaw: 6 * math.sin(math.radians(pitch)) * math.cos(math.radians(yaw))
    return [
        *(joint for joint in demo.JOINTS if joint.name != "shade"),
        dataclasses.replace(along, follows=(("pitch", "yaw"), place), limits=(-6, 6), limit_notes=None),
    ], place


def test_a_follower_by_a_function_follows_both_its_leaders(gimbal):
    r, page = gimbal
    joints, place = _shade_by_function()
    show(r, joints=joints, poses=[Pose("reach", pitch=35, yaw=45)])
    wait_for(page, "document.querySelectorAll('#ocp_joints .ocp-joint-follows').length === 2")
    slide(page, "pitch", 30)
    slide(page, "yaw", -20)
    # Between the table's samples, to a hundredth of a millimetre.
    assert state(page)["values"]["shade"] == pytest.approx(place(30, -20), abs=0.01)
    (offset, _yaw, _pitch) = moves(page)["/Group/shade"]
    assert offset[1][0] == pytest.approx(place(30, -20), abs=0.01)
    # The row says what it follows; it has no slider.
    row = page.locator("#ocp_joints .ocp-joint", has_text="shade")
    assert "follows pitch, yaw" in row.text_content()
    assert row.locator(".ocp-joint-slider").count() == 0
    # A configuration glides the leaders, and the follower with them.
    click_configuration(page, "reach")
    wait_for(page, "state().values.pitch === 35 && state().values.yaw === 45")
    assert state(page)["values"]["shade"] == pytest.approx(place(35, 45), abs=0.01)
    # Dragging its part drives nothing: no one leader to turn.
    unlock(page)
    before = state(page)["values"]
    drag(page, handles(page)["shade"]["anchor"], [(20, 10), (60, 30)])
    assert state(page)["values"] == before


def test_a_follower_follows_its_leader_by_its_ratio(gimbal):
    _r, page = gimbal
    slide(page, "pitch", 25)
    assert state(page)["values"]["idler"] == -50
    assert moves(page)["/Group/idler/idler tab"] == [(-50, [0, 0, 0])]
    shown = page.locator("#ocp_joints .ocp-joint-follower").text_content()
    assert shown == "-50"


def test_the_number_field_sets_the_joint_clamped_to_its_limits(gimbal):
    _r, page = gimbal
    field = page.locator("#ocp_joints .ocp-joint-value").first
    field.fill("500")
    field.press("Enter")
    assert state(page)["values"]["pitch"] == 60


def test_pose_dependent_parts_are_ghosted_off_the_as_built_pose(gimbal):
    _r, page = gimbal
    assert state(page)["ghosted"] is False
    slide(page, "pitch", 10)
    assert state(page)["ghosted"] is True
    assert page.locator("#ocp_joints .ocp-joints-hint").text_content() == "1 pose-dependent part ghosted"
    slide(page, "pitch", 0)
    assert state(page)["ghosted"] is False


# ==============================================================================
# Configurations
# ==============================================================================


def test_a_configuration_click_glides_there(gimbal):
    _r, page = gimbal
    assert [name for name, _saved, _current in configurations(page)] == ["as built", "reach", "stowed", "low"]
    click_configuration(page, "reach")
    # A glide, not a jump: on its way first.
    assert state(page)["values"]["pitch"] < 35
    wait_for(page, "state().values.pitch === 35")
    assert state(page)["values"] == {"pitch": 35, "yaw": 45, "shade": 0, "idler": -70}
    assert ["reach", False, True] in configurations(page)
    click_configuration(page, "as built")
    wait_for(page, "(viewer().getGroupPoses() ?? []).length === 0")
    assert state(page)["current"] == "as built"


def test_play_loops_through_the_configurations(gimbal):
    _r, page = gimbal
    page.locator("#ocp_joints .ocp-joints-play").click()
    wait_for(page, 'state().current === "reach"')
    wait_for(page, 'state().current === "stowed"')
    assert state(page)["playing"] is True
    page.locator("#ocp_joints .ocp-joints-play").click()
    assert state(page)["playing"] is False


def test_a_saved_configuration_comes_back_after_a_reload(gimbal):
    r, page = gimbal
    slide(page, "pitch", 42.5)
    page.locator("#ocp_joints .ocp-joints-save-button").click()
    field = page.locator("#ocp_joints .ocp-config-field")
    field.fill("too close")
    field.press("Enter")
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    assert ["too close", True, True] in configurations(page)
    assert r.viewer.tabs.get(GIMBAL).saved_poses[0]["values"] == {"pitch": 42.5, "yaw": 0.0, "shade": 0.0}

    page.reload()
    wait_for(page, 'state().tab !== null && document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    assert ["too close", True, True] in configurations(page), "the tab's pose survived the reload too"
    click_configuration(page, "reach")
    wait_for(page, 'state().current === "reach"')
    click_configuration(page, "too close")
    wait_for(page, "state().values.pitch === 42.5")
    assert state(page)["values"]["pitch"] == 42.5


def test_saving_under_an_agents_name_or_as_built_is_refused(gimbal):
    r, page = gimbal
    for name in ["reach", "As Built"]:
        page.locator("#ocp_joints .ocp-joints-save-button").click()
        field = page.locator("#ocp_joints .ocp-config-field")
        field.fill(name)
        field.press("Enter")
        assert "pick another name" in page.locator("#ocp_joints .ocp-joints-notice").text_content()
        field.press("Escape")
    assert r.viewer.tabs.get(GIMBAL).saved_poses == []


def test_a_saved_configuration_is_renamed_and_deleted(gimbal):
    r, page = gimbal
    page.evaluate(
        """(id) => window.ocpViewerPage.send({command: "tab", text: {action: "save_pose", id, name: "dip",
            values: {pitch: 20, yaw: 0}, note: null}})""",
        GIMBAL,
    )
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    # Shown on hover only (CSS), so clicked by event.
    page.locator("#ocp_joints .ocp-config-saved .ocp-config-tool", has_text="✎").dispatch_event("click")
    field = page.locator("#ocp_joints .ocp-config-field")
    field.fill("lower")
    field.press("Enter")
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved .ocp-config-name")?.textContent === "lower"')
    page.locator("#ocp_joints .ocp-config-saved .ocp-config-tool", has_text="×").dispatch_event("click")
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved") === null')
    assert r.viewer.tabs.get(GIMBAL).saved_poses == []


# ==============================================================================
# The pose across models
# ==============================================================================


def test_the_pose_is_kept_across_a_version_step_and_a_shows_pose_wins(gimbal):
    r, page = gimbal
    show(r, new_version="longer head", head_length=48)
    wait_for(page, "state().arrivals === 2")
    slide(page, "pitch", 30)
    slide(page, "yaw", 15)
    # A step back to the first version: drawn again (from memory), pose kept.
    page.evaluate(
        """(id) => window.ocpViewerPage.send({command: "tab", text: {action: "version", id, index: 0}})""",
        GIMBAL,
    )
    wait_for(page, "state().arrivals === 3")
    assert r.viewer.tabs.get(GIMBAL).version_index == 0
    assert state(page)["values"] == {"pitch": 30, "yaw": 15, "shade": 0, "idler": -60}
    assert moves(page)["/Group/pitch arm/beam"] == [(30, [0, 0, 0])]
    # Back to the newest version (a show while Felix looks back is kept, not
    # drawn), then a new show that asks for a pose: it wins over the pose kept.
    page.evaluate(
        """(id) => window.ocpViewerPage.send({command: "tab", text: {action: "version", id, index: 1}})""",
        GIMBAL,
    )
    wait_for(page, "state().arrivals === 4")
    assert state(page)["values"]["pitch"] == 30
    show(r, pose="stowed")
    wait_for(page, "state().arrivals === 5")
    assert state(page)["current"] == "stowed"
    assert state(page)["values"]["pitch"] == -55


def test_a_new_show_without_a_pose_keeps_the_pose_clamped_to_the_new_limits(gimbal):
    r, page = gimbal
    slide(page, "pitch", 58)
    narrower = ocp_viewer.Joint("pitch", parts=["pitch arm"], axis=(0, 1, 0), origin=(0, 0, 90), at=0, limits=(-60, 50))
    show(r, joints=[narrower, *demo.JOINTS[1:]], poses=[])
    wait_for(page, "state().values.pitch === 50")


def test_a_joint_rebuilt_with_another_at_takes_it_and_the_others_keep_their_pose(gimbal):
    """A script that rebuilds for where the joints were left (or for a choice) moves `at`: the kept value is stale."""
    r, page = gimbal
    slide(page, "pitch", 30)
    slide(page, "yaw", 20)
    moved = dataclasses.replace(demo.JOINTS[0], at=12)
    assert moved.name == "pitch"
    show(r, joints=[moved, *demo.JOINTS[1:]], poses=[])
    wait_for(page, "state().values.pitch === 12 && state().values.yaw === 20")


def test_a_saved_name_the_page_does_not_know_yet_waits_for_the_strip(gimbal):
    """A show into a closed tab's name takes over its saved poses; the strip saying so comes after the model."""
    _r, page = gimbal
    result = page.evaluate(
        """async () => {
            const { joints } = window.ocpViewerPage;
            const shapes = { project: "joints-demo", scene: "gimbal", mechanism: {
                joints: [{ name: "pitch", kind: "revolute", parent: null, axis: [0, 1, 0], origin: [0, 0, 64],
                           at: 0, limits: [-60, 80], limit_notes: null, parts: ["/Group/pitch arm/beam"],
                           follows: null, note: null }],
                poses: [], pose_dependent: [], pose: "carried" } };
            joints.modelArrived(shapes, { replay: false });
            const shots = [];
            joints.whenSettled(() => shots.push(joints.state().values.pitch));
            const before = [joints.state().pending, shots.length];
            joints.handleTabs({ tabs: [{ id: "joints-demo\\x1fgimbal",
                saved_poses: [{ name: "carried", values: { pitch: 12 }, note: null, time: 0 }] }] });
            return { before, shots, after: joints.state() };
        }"""
    )
    assert result["before"] == ["carried", 0]
    assert result["shots"] == [12]
    assert result["after"]["pending"] is None


# ==============================================================================
# Collisions and Copy for agent
# ==============================================================================


def test_collisions_are_listed_and_a_pair_click_isolates_it(gimbal):
    _r, page = gimbal
    page.locator("#ocp_joints .ocp-joints-toggle input").check()
    assert state(page)["pairs"] == []
    assert page.locator("#ocp_joints .ocp-joints-count").text_content() == "none"
    slide(page, "pitch", 55)
    wait_for(page, "state().pairs.length > 0")
    pairs = state(page)["pairs"]
    assert ["/Group/base plate", "/Group/head/lamp"] in pairs
    # The cable is pose-dependent: never checked.
    assert not any("cable" in path for pair in pairs for path in pair)
    page.locator("#ocp_joints .ocp-joints-pair", has_text="base plate × lamp").click()
    visible = page.evaluate(
        "Object.entries(window.ocpViewerPage.viewer().getStates()).filter(([, s]) => s[0] === 1).map(([p]) => p)"
    )
    assert sorted(visible) == ["/Group/base plate", "/Group/head/lamp"]
    page.locator("#ocp_joints .ocp-joints-toggle input").uncheck()
    assert state(page)["pairs"] == []


def test_copy_for_agent_gains_the_pose_when_not_as_built(gimbal):
    _r, page = gimbal
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])

    def copied():
        page.evaluate("window.ocpViewerPage.viewer()._copyForAgent(null)")
        return page.evaluate("navigator.clipboard.readText()")

    assert " | pose" not in copied()
    slide(page, "pitch", 12.5)
    assert copied().endswith(" | pose: pitch=12.5 yaw=0 shade=0")
    click_configuration(page, "reach")
    wait_for(page, 'state().current === "reach"')
    assert copied().endswith(' | pose "reach": pitch=35 yaw=45 shade=0')


def test_a_page_that_opens_draws_the_shows_pose_at_once(standalone, browser):
    """A page opened after the show (a reload, a page only for screenshots) gets the model as a replay: pose= applies."""
    r = standalone()
    show(r, pose="reach")
    context = browser.new_context(viewport={"width": 1300, "height": 800})
    page = context.new_page()
    page.goto(r.http + "/viewer?tabs=0")
    wait_for(page, "state().tab !== null")
    # Applied with the model, not glided to: a screenshot right after sees it.
    assert state(page)["values"] == {"pitch": 35, "yaw": 45, "shade": 0, "idler": -70}
    assert moves(page)["/Group/pitch arm/beam"] == [(35, [0, 0, 0])]
    context.close()


def test_the_sliders_pause_while_explode_moves_the_parts(gimbal):
    _r, page = gimbal
    slide(page, "pitch", 30)
    page.evaluate("window.ocpViewerPage.viewer().setExplode(true)")
    wait_for(page, 'state().pausedBy === "explode"')
    assert page.locator("#ocp_joints .ocp-joints-paused").text_content() == "paused: explode"
    assert page.locator("#ocp_joints .ocp-joint-slider").first.is_disabled()
    page.evaluate("window.ocpViewerPage.viewer().setExplode(false)")
    wait_for(page, "state().pausedBy === null")
    assert not page.locator("#ocp_joints .ocp-joint-slider").first.is_disabled()


# ==============================================================================
# Each tab's own pose and view, and Ctrl+click
# ==============================================================================

OTHER = tab_id("joints-demo", "other")


def select(page, tab):
    page.evaluate(
        """(id) => window.ocpViewerPage.send({command: "tab", text: {action: "select", id}})""",
        tab,
    )


def camera(page):
    return page.evaluate(
        """() => {
            const v = window.ocpViewerPage.viewer();
            return {position: v.getCameraPosition(), quaternion: v.getCameraQuaternion(),
                    target: v.getCameraTarget(), zoom: v.getCameraZoom()};
        }"""
    )


def aim(r, page, position, target, zoom):
    """Put the page's camera at `position`, looking at `target`, and wait until the server has it; the camera as read back."""
    page.evaluate(
        """([position, target, zoom]) => {
            const v = window.ocpViewerPage.viewer();
            v.setCameraTarget(target);
            v.setCameraPosition(position, false);
            v.setCameraZoom(zoom);
        }""",
        [position, target, zoom],
    )
    now = camera(page)
    r.wait(lambda viewer: same_camera(viewer.status, now))
    return now


def same_camera(one, other, tolerance=1e-3):
    if not all(key in one for key in ("position", "quaternion", "target", "zoom")):
        return False
    flat = lambda c: [*c["position"], *c["quaternion"], *c["target"], c["zoom"]]  # noqa: E731
    return all(abs(a - b) <= tolerance * max(1.0, abs(b)) for a, b in zip(flat(one), flat(other)))


def notice(page):
    return page.locator("#ocp_tabs .ocp-tab-notice").text_content()


def test_a_tab_switch_never_carries_the_pose_over_and_each_tab_keeps_its_own(gimbal):
    r, page = gimbal
    slide(page, "pitch", 30)
    show(r, scene="other")
    wait_for(page, "state().arrivals === 2")
    assert r.viewer.tabs.active == OTHER
    assert state(page)["values"]["pitch"] == 0, "a tab first seen starts as built (its show asked for no pose)"
    slide(page, "pitch", -20)

    select(page, GIMBAL)
    wait_for(page, "state().arrivals === 3")
    assert state(page)["values"]["pitch"] == 30, "gimbal's own pose, not other's"
    select(page, OTHER)
    wait_for(page, "state().arrivals === 4")
    assert state(page)["values"]["pitch"] == -20


def test_a_tab_first_seen_starts_at_its_shows_pose(gimbal):
    r, page = gimbal
    slide(page, "pitch", 30)
    show(r, scene="other", pose="reach")
    wait_for(page, "state().arrivals === 2")
    assert state(page)["current"] == "reach"


def test_each_tabs_pose_survives_a_reload(gimbal):
    r, page = gimbal
    slide(page, "pitch", 30)
    show(r, scene="other")
    wait_for(page, "state().arrivals === 2")
    page.reload()
    wait_for(page, "state().tab !== null")
    assert state(page)["values"]["pitch"] == 0, "other's pose, as built"
    select(page, GIMBAL)
    wait_for(page, "state().arrivals === 2")
    assert state(page)["values"]["pitch"] == 30


def test_each_tab_gets_back_its_own_camera(gimbal):
    r, page = gimbal
    gimbal_view = aim(r, page, [300, -200, 150], [0, 0, 40], 1.5)
    show(r, scene="other")
    wait_for(page, "state().arrivals === 2")
    other_view = aim(r, page, [-50, -400, 60], [10, 0, 30], 0.8)

    select(page, GIMBAL)
    wait_for(page, "state().arrivals === 3")
    assert same_camera(camera(page), gimbal_view)
    select(page, OTHER)
    wait_for(page, "state().arrivals === 4")
    assert same_camera(camera(page), other_view)


def test_a_version_step_keeps_the_camera(gimbal):
    r, page = gimbal
    show(r, new_version="longer head", head_length=48)
    wait_for(page, "state().arrivals === 2")
    view = aim(r, page, [300, -200, 150], [0, 0, 40], 1.5)
    page.evaluate(
        """(id) => window.ocpViewerPage.send({command: "tab", text: {action: "version", id, index: 0}})""",
        GIMBAL,
    )
    wait_for(page, "state().arrivals === 3")
    # The renderer's "keep": same target and direction, the distance and zoom
    # fitted to the model's size (ocp-viewer-core render.js), as before.
    now = camera(page)
    assert same_camera({**now, "position": view["position"], "zoom": view["zoom"]}, view)


def test_ctrl_click_on_a_tab_copies_its_pose_and_view_onto_the_tab_on_screen(gimbal):
    r, page = gimbal
    slide(page, "pitch", 45)
    slide(page, "yaw", 15)
    gimbal_view = aim(r, page, [300, -200, 150], [0, 0, 40], 1.5)
    # The other tab's pitch ends at 20, so the copied 45 is clamped.
    narrower = ocp_viewer.Joint("pitch", parts=["pitch arm"], axis=(0, 1, 0), origin=(0, 0, 90), at=0, limits=(-60, 20))
    show(r, scene="other", joints=[narrower, *demo.JOINTS[1:]], poses=[])
    wait_for(page, "state().arrivals === 2")
    aim(r, page, [-50, -400, 60], [10, 0, 30], 0.8)

    page.locator("#ocp_tabs .ocp-tab", has_text="gimbal").click(modifiers=["ControlOrMeta"])
    wait_for(page, "state().values.pitch === 20")
    assert state(page)["values"] == {"pitch": 20, "yaw": 15, "shade": 0, "idler": -40}, "clamped, follower recomputed"
    assert same_camera(camera(page), gimbal_view)
    assert notice(page) == 'pose and view from "joints-demo: gimbal"'
    assert r.viewer.tabs.active == OTHER, "no switch"
    r.wait(lambda viewer: same_camera(viewer.status, gimbal_view))
    assert state(page)["poses"][GIMBAL]["pitch"] == 45, "the source keeps its own pose"


def test_ctrl_click_on_a_project_copies_from_its_tab(gimbal):
    r, page = gimbal
    slide(page, "pitch", 30)
    gimbal_view = aim(r, page, [300, -200, 150], [0, 0, 40], 1.5)
    show(r, project="lamp", scene="main")
    # A show into another project stays off screen: go there.
    page.wait_for_selector("#ocp_tabs .ocp-project:text('lamp')")
    select(page, tab_id("lamp", "main"))
    wait_for(page, "state().arrivals === 2")
    page.locator("#ocp_tabs .ocp-project", has_text="joints-demo").click(modifiers=["ControlOrMeta"])
    wait_for(page, "state().values.pitch === 30")
    assert same_camera(camera(page), gimbal_view)
    assert r.viewer.tabs.active == tab_id("lamp", "main")


def test_ctrl_click_says_what_it_could_not_copy(gimbal):
    r, page = gimbal
    page.locator("#ocp_tabs .ocp-tab", has_text="gimbal").click(modifiers=["ControlOrMeta"])
    assert notice(page) == '"joints-demo: gimbal" is the tab on screen'
    # A tab never on screen: no pose drawn, no camera left behind.
    show(r, project="lamp", scene="main")
    page.wait_for_selector("#ocp_tabs .ocp-project:text('lamp')")
    page.locator("#ocp_tabs .ocp-project", has_text="lamp").click(modifiers=["ControlOrMeta"])
    assert notice(page) == (
        'nothing to copy from "lamp: main" (no pose seen for it yet; no view kept for it yet: visit it once)'
    )
    assert r.viewer.tabs.active == GIMBAL


def test_shift_click_still_pins_a_tab_for_compare(gimbal):
    r, page = gimbal
    show(r, scene="other")
    wait_for(page, "state().arrivals === 2")
    page.locator("#ocp_tabs .ocp-tab", has_text="gimbal").click(modifiers=["Shift"])
    r.wait(lambda viewer: viewer.tabs.pin_letter(GIMBAL) == "B")
    assert r.viewer.tabs.active == OTHER
    page.wait_for_selector("#ocp_tabs .ocp-tab-pin")


# ==============================================================================
# The lock: gizmos on the joints, dragging joints in the view (ticket 05)
# ==============================================================================


def handles(page):
    """{joint: {"selected": bool, "handle": [x, y] | None, "anchor": [x, y] | None}} in page coordinates (three-cad-viewer `jointGizmoHandles`); only the selected joint has a handle."""
    found = page.evaluate("window.ocpViewerPage.viewer().jointGizmoHandles()")
    return {entry["name"]: entry for entry in found}


def unlock(page):
    page.locator("#ocp_joints .ocp-joints-lock").click()
    wait_for(page, "state().unlocked && viewer().getJointGizmos() !== null")


def drag(page, start, moves, release=True):
    """Press the left button at `start`, move by each (dx, dy) in turn (from `start`), release."""
    x, y = start
    page.mouse.move(x, y)
    page.mouse.down()
    for dx, dy in moves:
        page.mouse.move(x + dx, y + dy, steps=4)
    if release:
        page.mouse.up()


def select_joint(page, joint):
    """Click the middle of `joint`'s parts in the view, as Felix does to show its handle."""
    page.mouse.click(*handles(page)[joint]["anchor"])
    wait_for(page, f"viewer().getSelectedJointGizmo() === {joint!r}")


def selected_rows(page):
    return page.evaluate(
        """[...document.querySelectorAll("#ocp_joints .ocp-joint.ocp-joint-selected .ocp-joint-name")]
            .map((name) => name.textContent)"""
    )


# A spot of the view with nothing drawn: right of the model, under the view cube.
EMPTY = (1000, 220)


def slider_value(page, joint):
    return page.evaluate(
        """(joint) => [...document.querySelectorAll("#ocp_joints .ocp-joint")]
            .find((row) => row.querySelector(".ocp-joint-name").textContent === joint)
            .querySelector(".ocp-joint-slider").value""",
        joint,
    )


def camera_position(page):
    return page.evaluate("window.ocpViewerPage.viewer().getCameraPosition()")


def status_line(page):
    return page.evaluate("window.ocpViewerPage.viewer().display.statusLine.textContent")


def test_locked_by_default_the_lock_and_j_show_and_hide_the_gizmos(gimbal):
    _r, page = gimbal
    assert state(page)["unlocked"] is False
    assert page.evaluate("window.ocpViewerPage.viewer().getJointGizmos()") is None
    unlock(page)
    gizmos = page.evaluate("window.ocpViewerPage.viewer().getJointGizmos()")
    assert {gizmo["name"]: gizmo["handle"] for gizmo in gizmos} == {
        "pitch": True,
        "yaw": True,
        "shade": True,
        "idler": False,  # a follower: no handle, but its parts can be dragged
    }
    assert {gizmo["name"]: gizmo.get("leader") for gizmo in gizmos}["idler"] == "pitch"
    # No handle until a part is clicked.
    assert all(entry["handle"] is None for entry in handles(page).values())
    # The IK button is there, kept for ticket 06, and off.
    assert page.locator("#ocp_joints .ocp-joints-ik").is_disabled()
    page.keyboard.press("j")
    wait_for(page, "!state().unlocked && viewer().getJointGizmos() === null")
    page.keyboard.press("j")
    wait_for(page, "state().unlocked")


def test_a_childs_gizmo_turns_with_its_parent(gimbal):
    _r, page = gimbal
    unlock(page)
    yaw = lambda: next(g for g in page.evaluate("window.ocpViewerPage.viewer().getJointGizmos()") if g["name"] == "yaw")
    assert [round(a, 6) for a in yaw()["axis"]] == [0, 0, 1]
    slide(page, "pitch", 90 - 30)  # the slider clamps to 60
    axis = yaw()["axis"]
    # Turned by 60° about +y: (0, 0, 1) → (sin 60°, 0, cos 60°).
    assert [round(a, 4) for a in axis] == [0.866, 0, 0.5]


def test_a_click_on_a_part_shows_only_its_joints_handle(gimbal):
    _r, page = gimbal
    unlock(page)
    select_joint(page, "pitch")
    shown = {name: entry["handle"] is not None for name, entry in handles(page).items()}
    assert shown == {"pitch": True, "yaw": False, "shade": False, "idler": False}
    assert selected_rows(page) == ["pitch"]
    assert state(page)["selectedJoint"] == "pitch"
    # Another jointed part switches; the follower's part selects its leader.
    select_joint(page, "shade")
    assert selected_rows(page) == ["shade"]
    page.mouse.click(*handles(page)["idler"]["anchor"])
    wait_for(page, "viewer().getSelectedJointGizmo() === 'pitch'")
    # A click on empty space selects none; nothing moved.
    page.mouse.click(*EMPTY)
    wait_for(page, "viewer().getSelectedJointGizmo() === null")
    assert selected_rows(page) == []
    assert all(entry["handle"] is None for entry in handles(page).values())
    assert state(page)["values"] == {"pitch": 0, "yaw": 0, "shade": 0, "idler": 0}


def test_a_click_on_a_joints_name_selects_it_in_the_view(gimbal):
    _r, page = gimbal
    name = lambda joint: page.locator("#ocp_joints .ocp-joint-name", has_text=joint)
    name("yaw").click()  # locked: nothing to select
    assert page.evaluate("window.ocpViewerPage.viewer().getSelectedJointGizmo()") is None
    unlock(page)
    name("yaw").click()
    wait_for(page, "viewer().getSelectedJointGizmo() === 'yaw'")
    assert handles(page)["yaw"]["handle"] is not None
    assert selected_rows(page) == ["yaw"]
    name("yaw").click()  # again: none
    wait_for(page, "viewer().getSelectedJointGizmo() === null")
    name("idler").click()  # a follower: its leader
    wait_for(page, "viewer().getSelectedJointGizmo() === 'pitch'")
    # Locking drops the selection.
    page.locator("#ocp_joints .ocp-joints-lock").click()
    wait_for(page, "!state().unlocked && state().selectedJoint === null")
    assert selected_rows(page) == []


def test_dragging_the_revolute_handle_turns_its_joint_and_the_slider_follows(gimbal):
    _r, page = gimbal
    unlock(page)
    select_joint(page, "pitch")
    before = camera_position(page)
    drag(page, handles(page)["pitch"]["handle"], [(20, 20), (40, 50)])
    pitch = state(page)["values"]["pitch"]
    assert pitch != 0 and -60 <= pitch <= 60
    assert float(slider_value(page, "pitch")) == pytest.approx(pitch, abs=0.5)
    assert state(page)["values"]["idler"] == pytest.approx(-2 * pitch)
    assert moves(page)["/Group/pitch arm/beam"][0][0] == pytest.approx(pitch, abs=1e-4)
    assert camera_position(page) == before, "the camera did not orbit"


def test_dragging_the_prismatic_handle_slides_its_joint(gimbal):
    _r, page = gimbal
    unlock(page)
    select_joint(page, "shade")
    # The arrow points along +x, lower right on screen in the demo's view.
    drag(page, handles(page)["shade"]["handle"], [(20, 10), (300, 150)])
    assert state(page)["values"]["shade"] == 8
    drag(page, handles(page)["shade"]["handle"], [(-20, -10), (-300, -150)])
    assert state(page)["values"]["shade"] == -4
    assert state(page)["values"]["pitch"] == 0 and state(page)["values"]["yaw"] == 0
    assert state(page)["selectedJoint"] == "shade"


def test_dragging_a_part_drives_its_own_joint_clamped_to_the_limits(gimbal):
    _r, page = gimbal
    unlock(page)
    # The shade, on a prismatic joint under yaw under pitch: dragged far either
    # way, it stops at its limits.
    drag(page, handles(page)["shade"]["anchor"], [(150, 60), (400, 160)])
    first = state(page)["values"]["shade"]
    drag(page, handles(page)["shade"]["anchor"], [(-150, -60), (-400, -160)])
    second = state(page)["values"]["shade"]
    assert {first, second} == {-4, 8}
    assert state(page)["values"]["pitch"] == 0 and state(page)["values"]["yaw"] == 0, "only its own joint"
    # The pitch arm (a revolute joint), grabbed on the beam.
    drag(page, handles(page)["pitch"]["anchor"], [(0, 40), (0, 90)])
    assert state(page)["values"]["pitch"] != 0
    assert state(page)["values"]["shade"] == second
    # A part drag selects its joint too.
    assert state(page)["selectedJoint"] == "pitch"


def test_dragging_a_followers_part_drives_its_leader(gimbal):
    _r, page = gimbal
    unlock(page)
    drag(page, handles(page)["idler"]["anchor"], [(0, 30), (0, 60)])
    values = state(page)["values"]
    assert values["pitch"] != 0
    assert values["idler"] == pytest.approx(-2 * values["pitch"])


def test_escape_during_a_drag_puts_the_pose_back(gimbal):
    _r, page = gimbal
    slide(page, "pitch", 20)
    unlock(page)
    select_joint(page, "pitch")
    drag(page, handles(page)["pitch"]["handle"], [(30, 30), (60, 60)], release=False)
    assert state(page)["values"]["pitch"] != 20
    page.keyboard.press("Escape")
    assert state(page)["values"]["pitch"] == 20
    page.mouse.move(10, 10)
    page.mouse.up()
    assert state(page)["values"]["pitch"] == 20


def test_locking_gives_the_view_back_to_the_camera_and_the_picking(gimbal):
    _r, page = gimbal
    unlock(page)
    beam = handles(page)["pitch"]["anchor"]
    page.locator("#ocp_joints .ocp-joints-lock").click()
    wait_for(page, "!state().unlocked && viewer().getJointGizmos() === null")
    assert page.evaluate("window.ocpViewerPage.viewer().jointGizmoHandles()") == []
    # A click on the beam picks it again: the point in the status line.
    page.mouse.click(*beam)
    page.wait_for_function("window.ocpViewerPage.viewer().display.statusLine.textContent.startsWith('Point')")
    # And a drag on it orbits, the joint stays.
    before = camera_position(page)
    drag(page, beam, [(40, 30), (80, 60)])
    assert camera_position(page) != before
    assert state(page)["values"]["pitch"] == 0


def test_unlocked_a_click_on_a_part_does_not_pick(gimbal):
    _r, page = gimbal
    unlock(page)
    page.mouse.click(*handles(page)["pitch"]["anchor"])
    page.wait_for_timeout(200)
    assert not status_line(page).startswith("Point")


def _slides(**flip):
    """A part on two slides, x then height, the height dragged with x; `flip` adds a joint under them."""
    joints = [
        Joint("x", parts="base", axis=(1, 0, 0), origin=None, at=0, limits=(-10, 10), kind="prismatic"),
        Joint("height", parent="x", parts="head", axis=(0, 0, 1), origin=None, at=0, limits=(0, 10),
              kind="prismatic", drag_with="x"),
    ]
    if flip:
        joints.append(Joint("flip", parent="height", parts="motor", axis=(0, 0, 1), origin=(0, 0, 0), at=0,
                            limits=(0, 180), **flip))
    return joints


def renderer_gizmos(page, joints):
    """{name: gizmo} the panel hands the renderer for `joints` as built, through the page's own module."""
    mechanism = check_mechanism(joints)
    values = {joint["name"]: joint["at"] for joint in mechanism["joints"]}
    gizmos = page.evaluate(
        """async ([mechanism, values]) => {
            const { jointGizmos } = await import("./static/js/joints-panel.js");
            return jointGizmos(mechanism, values);
        }""",
        [mechanism, values],
    )
    return {gizmo["name"]: gizmo for gizmo in gizmos}


def test_a_slide_dragged_with_its_parent_tells_the_renderer(gimbal):
    _r, page = gimbal
    assert renderer_gizmos(page, _slides())["height"]["dragWith"] == "x"


def test_a_joint_dragged_as_an_ancestor_tells_the_renderer(gimbal):
    _r, page = gimbal
    assert renderer_gizmos(page, _slides(drag_as="height"))["flip"]["dragAs"] == "height"


# ==============================================================================
# The pose the server is told: when Felix lets go, never for a model that arrives
# ==============================================================================


def record_sent(page):
    """Keep every pose the page sends the server from now on, for `sent(page)`: what did not go is then known at once."""
    page.evaluate(
        """() => {
            window.sentPoses = [];
            const send = WebSocket.prototype.send;
            WebSocket.prototype.send = function (data) {
                if (typeof data === "string" && data.startsWith("U:")) {
                    const text = JSON.parse(data.slice(2)).text;
                    if (text?.action === "pose") window.sentPoses.push(text);
                }
                return send.call(this, data);
            };
        }"""
    )


def sent(page, count=None):
    """The poses the page sent since `record_sent`, once there are `count` of them."""
    if count is not None:
        page.wait_for_function("(count) => window.sentPoses.length >= count", arg=count)
    return page.evaluate("window.sentPoses")


def release(page, joint):
    """Let go of the slider of `joint`: the `change` a browser fires after the last `input`."""
    page.evaluate(
        """(joint) => [...document.querySelectorAll("#ocp_joints .ocp-joint")]
            .find((row) => row.querySelector(".ocp-joint-name").textContent === joint)
            .querySelector(".ocp-joint-slider").dispatchEvent(new Event("change"))""",
        joint,
    )


def current_pose(r, scene="gimbal", after=None):
    """The tab's pose as a script reads it, once the server has one (a newer one than `after`)."""
    since = 0.0 if after is None else after["time"]
    r.wait(lambda viewer: (viewer.tabs.get(tab_id("joints-demo", scene)).current_pose or {"time": 0.0})["time"] > since)
    return ocp_viewer.current_pose(project="joints-demo", scene=scene, port=r.port)


def leaders_of(page):
    """The values of the joints with a slider, as the page holds them."""
    values = state(page)["values"]
    return {name: values[name] for name in ("pitch", "yaw", "shade")}


def test_a_drag_released_sends_the_pose_and_current_pose_returns_it(gimbal):
    r, page = gimbal
    record_sent(page)
    assert ocp_viewer.current_pose(project="joints-demo", scene="gimbal", port=r.port) is None
    unlock(page)
    select_joint(page, "pitch")
    drag(page, handles(page)["pitch"]["handle"], [(20, 20), (40, 50)], release=False)
    assert state(page)["values"]["pitch"] != 0
    assert sent(page) == [], "not while dragging"
    page.mouse.up()
    held = leaders_of(page)
    assert sent(page, 1) == [{"action": "pose", "id": GIMBAL, "values": held, "choices": {}}]
    pose = current_pose(r)
    assert pose["values"] == held, "the joints with a slider, as held: not rounded, the follower left out"
    assert pose["choices"] == {}
    # A part dragged, not its handle: sent on release too.
    drag(page, handles(page)["shade"]["anchor"], [(150, 60), (400, 160)])
    assert current_pose(r, after=pose)["values"] == leaders_of(page)
    assert len(sent(page)) == 2


def test_a_click_that_moves_nothing_and_a_drag_undone_send_nothing(gimbal):
    _r, page = gimbal
    record_sent(page)
    unlock(page)
    select_joint(page, "pitch")
    page.mouse.click(*EMPTY)
    drag(page, handles(page)["pitch"]["anchor"], [(0, 40), (0, 90)], release=False)
    assert state(page)["values"]["pitch"] != 0
    page.keyboard.press("Escape")
    page.mouse.up()
    assert state(page)["values"]["pitch"] == 0
    assert sent(page) == []


def test_a_slider_sends_when_let_go_and_a_number_when_committed(gimbal):
    r, page = gimbal
    record_sent(page)
    slide(page, "pitch", 10)
    slide(page, "pitch", 30)
    assert sent(page) == [], "not while it is dragged"
    release(page, "pitch")
    assert sent(page, 1)[0]["values"] == {"pitch": 30, "yaw": 0, "shade": 0}
    first = current_pose(r)
    field = page.locator("#ocp_joints .ocp-joint-value").nth(1)
    field.fill("-15")
    field.press("Enter")
    assert current_pose(r, after=first)["values"] == {"pitch": 30.0, "yaw": -15.0, "shade": 0.0}
    # Let go again without a change: the server has it already.
    release(page, "pitch")
    assert len(sent(page)) == 2


def test_a_configuration_sends_when_its_glide_ends_and_play_only_when_stopped(gimbal):
    r, page = gimbal
    record_sent(page)
    click_configuration(page, "reach")
    assert sent(page) == [], "not on the way"
    wait_for(page, "state().values.pitch === 35")
    assert sent(page, 1)[0]["values"] == {"pitch": 35, "yaw": 45, "shade": 0}
    reach = current_pose(r)
    click_configuration(page, "as built")
    assert current_pose(r, after=reach)["values"] == {"pitch": 0.0, "yaw": 0.0, "shade": 0.0}
    # Play glides through the list without a word; stopping it leaves the pose, which is sent.
    page.locator("#ocp_joints .ocp-joints-play").click()
    wait_for(page, 'state().current === "reach"')
    wait_for(page, 'state().current === "stowed"')
    assert len(sent(page)) == 2
    page.locator("#ocp_joints .ocp-joints-play").click()
    assert sent(page, 3)[2]["values"] == leaders_of(page)


def test_a_model_that_arrives_and_a_tab_switch_send_nothing(gimbal):
    """A script that rebuilds on the pose shows into the tab: that must not look like another change."""
    r, page = gimbal
    record_sent(page)
    slide(page, "pitch", 30)
    release(page, "pitch")
    left = current_pose(r)
    # A rebuild into the tab, one that asks for a pose of its own, another tab, and back.
    show(r)
    wait_for(page, "state().arrivals === 2")
    show(r, pose="reach")
    wait_for(page, "state().arrivals === 3")
    show(r, scene="other", pose="stowed")
    wait_for(page, "state().arrivals === 4")
    select(page, GIMBAL)
    wait_for(page, "state().arrivals === 5")
    assert len(sent(page)) == 1
    assert ocp_viewer.current_pose(project="joints-demo", scene="gimbal", port=r.port) == left
    assert ocp_viewer.current_pose(project="joints-demo", scene="other", port=r.port) is None
    # What Felix changes from the pose that arrived is sent again.
    assert state(page)["current"] == "reach"
    click_configuration(page, "as built")
    assert current_pose(r, after=left)["values"] == {"pitch": 0.0, "yaw": 0.0, "shade": 0.0}


def test_a_pose_copied_from_another_tab_is_sent(gimbal):
    r, page = gimbal
    slide(page, "pitch", 45)
    show(r, scene="other")
    wait_for(page, "state().arrivals === 2")
    record_sent(page)
    page.locator("#ocp_tabs .ocp-tab", has_text="gimbal").click(modifiers=["ControlOrMeta"])
    wait_for(page, "state().values.pitch === 45")
    assert sent(page, 1) == [
        {"action": "pose", "id": OTHER, "values": {"pitch": 45, "yaw": 0, "shade": 0}, "choices": {}}
    ]
    assert current_pose(r, scene="other")["values"]["pitch"] == 45.0


# ==============================================================================
# Choices: options picked in the panel, which the model's own script rebuilds for
# ==============================================================================


def _choices(head="short", mount="desk"):
    """Two choices: the head short or long (buttons), and one of four mounts (a select)."""
    return [
        Choice("head", ["short", "long"], at=head, note="the lamp's length"),
        Choice("mount", ["wall", "desk", "clamp", "rail"], at=mount),
    ]


def choice_rows(page):
    """The panel's choice rows: (name, its buttons or None, its select's options or None, hover text, waiting line)."""
    return page.evaluate(
        """() => [...document.querySelectorAll("#ocp_joints .ocp-choice")].map((row) => [
            row.querySelector(".ocp-choice-name").textContent,
            row.querySelector(".ocp-choice-options") === null ? null
                : [...row.querySelectorAll(".ocp-choice-option")].map((option) => option.textContent),
            row.querySelector("select") === null ? null
                : [...row.querySelectorAll("option")].map((option) => option.value),
            row.title,
            row.querySelector(".ocp-choice-wait")?.textContent ?? null,
        ])"""
    )


def picked(page):
    """What each choice's row shows as picked: the filled button, or the select's value."""
    return page.evaluate(
        """() => Object.fromEntries([...document.querySelectorAll("#ocp_joints .ocp-choice")].map((row) => [
            row.querySelector(".ocp-choice-name").textContent,
            row.querySelector("select")?.value ?? row.querySelector(".ocp-choice-option.ocp-joints-on").textContent,
        ]))"""
    )


@pytest.fixture
def with_choices(gimbal):
    """The gimbal shown again with two choices, the page's sent poses recorded: (running viewer, page)."""
    r, page = gimbal
    show(r, choices=_choices())
    wait_for(page, "state().arrivals === 2")
    record_sent(page)
    return r, page


def test_the_panel_lists_the_choices_above_the_joints(with_choices):
    _r, page = with_choices
    assert choice_rows(page) == [
        ["head", ["short", "long"], None, "the lamp's length", None],
        ["mount", None, ["wall", "desk", "clamp", "rail"], "mount", None],
    ]
    assert picked(page) == {"head": "short", "mount": "desk"}
    above = page.evaluate(
        'document.querySelector("#ocp_joints .ocp-choices").nextElementSibling.classList.contains("ocp-joints-list")'
    )
    assert above
    assert state(page)["choices"] == {"head": "short", "mount": "desk"}
    assert state(page)["current"] == "as built"


def test_picking_an_option_marks_the_row_ghosts_and_tells_the_server(with_choices):
    r, page = with_choices
    slide(page, "pitch", 30)
    release(page, "pitch")
    moved = current_pose(r)
    slide(page, "pitch", 0)
    release(page, "pitch")
    back = current_pose(r, after=moved)
    assert state(page)["ghosted"] is False

    page.locator("#ocp_joints .ocp-choice-option", has_text="long").click()
    assert state(page)["choices"] == {"head": "long", "mount": "desk"}
    assert state(page)["waiting"] == ["head"]
    assert picked(page)["head"] == "long"
    head, mount = choice_rows(page)
    assert head[4] == 'waiting for a rebuild: the model shows "short"'
    assert mount[4] is None
    # No geometry changed: the joints are where they were, the model is as it was built.
    assert state(page)["values"] == {"pitch": 0, "yaw": 0, "shade": 0, "idler": 0}
    assert moves(page) == {}
    # But it is no longer as built: the pose-dependent parts are ghosted, as off the as-built pose.
    assert state(page)["ghosted"] is True
    assert state(page)["current"] is None
    assert page.locator("#ocp_joints .ocp-joints-hint").text_content() == "1 pose-dependent part ghosted"
    # The pick goes with the pose.
    pose = current_pose(r, after=back)
    assert pose["choices"] == {"head": "long", "mount": "desk"}
    assert pose["values"] == {"pitch": 0.0, "yaw": 0.0, "shade": 0.0}

    # The select, and back to the built option: nothing waits any more.
    page.locator("#ocp_joints .ocp-choice-select").select_option("rail")
    assert state(page)["waiting"] == ["head", "mount"]
    assert current_pose(r, after=pose)["choices"] == {"head": "long", "mount": "rail"}
    page.locator("#ocp_joints .ocp-choice-option", has_text="short").click()
    page.locator("#ocp_joints .ocp-choice-select").select_option("desk")
    assert state(page)["waiting"] == []
    assert state(page)["ghosted"] is False
    assert state(page)["current"] == "as built"
    assert sent(page, 6)[5]["choices"] == {"head": "short", "mount": "desk"}
    # The option picked already: nothing to send.
    page.locator("#ocp_joints .ocp-choice-option", has_text="short").click()
    assert len(sent(page)) == 6


def test_a_model_that_arrives_starts_every_choice_at_its_at(with_choices):
    """A choice defines the model: the tab keeps the joints' values across models, not what was picked."""
    r, page = with_choices
    slide(page, "pitch", 30)
    release(page, "pitch")
    page.locator("#ocp_joints .ocp-choice-option", has_text="long").click()
    assert len(sent(page, 2)) == 2
    # The rebuild the pick asked for: built long, so nothing waits.
    show(r, choices=_choices(head="long"), head_length=48)
    wait_for(page, "state().arrivals === 3")
    assert state(page)["choices"] == {"head": "long", "mount": "desk"}
    assert state(page)["waiting"] == []
    assert state(page)["values"]["pitch"] == 30, "the joints stay where they were"
    # A show built short again: the pick is not held against it.
    page.locator("#ocp_joints .ocp-choice-select").select_option("rail")
    show(r, choices=_choices())
    wait_for(page, "state().arrivals === 4")
    assert state(page)["choices"] == {"head": "short", "mount": "desk"}
    assert picked(page) == {"head": "short", "mount": "desk"}
    assert state(page)["waiting"] == []
    assert len(sent(page)) == 3, "the picks, and nothing for the two models"


def test_a_saved_configuration_holds_the_choices_and_a_click_picks_them(with_choices):
    r, page = with_choices
    slide(page, "pitch", 42.5)
    release(page, "pitch")
    page.locator("#ocp_joints .ocp-choice-option", has_text="long").click()
    page.locator("#ocp_joints .ocp-joints-save-button").click()
    field = page.locator("#ocp_joints .ocp-config-field")
    field.fill("long reach")
    field.press("Enter")
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    saved = ocp_viewer.saved_poses(project="joints-demo", scene="gimbal", port=r.port)
    assert [(p["name"], p["values"], p["choices"]) for p in saved] == [
        ("long reach", {"pitch": 42.5, "yaw": 0.0, "shade": 0.0}, {"head": "long", "mount": "desk"})
    ]
    assert ["long reach", True, True] in configurations(page)

    # "As built" is the model as modelled: its choices too.
    before = current_pose(r)
    click_configuration(page, "as built")
    wait_for(page, 'state().current === "as built"')
    assert state(page)["waiting"] == []
    built = current_pose(r, after=before)
    assert (built["values"]["pitch"], built["choices"]["head"]) == (0.0, "short")
    # The saved one picks its choices again, marking the row that differs from the model's.
    click_configuration(page, "long reach")
    assert state(page)["waiting"] == ["head"], "picked at the click, before the glide ends"
    wait_for(page, "state().values.pitch === 42.5")
    assert state(page)["current"] == "long reach"
    again = current_pose(r, after=built)
    assert (again["values"]["pitch"], again["choices"]) == (42.5, {"head": "long", "mount": "desk"})
    # An agent's pose is joint values only: the pick stays.
    click_configuration(page, "reach")
    wait_for(page, 'state().current === "reach"')
    assert state(page)["choices"]["head"] == "long"


def test_a_saved_configuration_picks_only_what_the_model_still_offers(with_choices):
    _r, page = with_choices
    page.evaluate(
        """(id) => window.ocpViewerPage.send({command: "tab", text: {action: "save_pose", id, name: "older",
            values: {pitch: 20}, choices: {head: "medium", mount: "clamp", gone: "x"}, note: null}})""",
        GIMBAL,
    )
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    click_configuration(page, "older")
    wait_for(page, "state().values.pitch === 20")
    assert state(page)["choices"] == {"head": "short", "mount": "clamp"}
    assert state(page)["current"] == "older"


def test_copy_for_agent_gains_the_choices_when_one_waits(with_choices):
    _r, page = with_choices
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])

    def copied():
        page.evaluate("window.ocpViewerPage.viewer()._copyForAgent(null)")
        return page.evaluate("navigator.clipboard.readText()")

    assert " | choices" not in copied()
    page.locator("#ocp_joints .ocp-choice-option", has_text="long").click()
    assert copied().endswith(" | choices: head=long mount=desk")
    assert " | pose" not in copied()
    slide(page, "pitch", 12.5)
    assert copied().endswith(" | pose: pitch=12.5 yaw=0 shade=0 | choices: head=long mount=desk")
    # Every option as built: the pose alone, as before.
    page.locator("#ocp_joints .ocp-choice-option", has_text="short").click()
    assert copied().endswith(" | pose: pitch=12.5 yaw=0 shade=0")


def test_a_model_with_choices_and_no_joints_has_a_panel_of_choices_only(gimbal):
    r, page = gimbal
    show(r, joints=None, poses=None, choices=_choices())
    wait_for(page, "state().arrivals === 2")
    record_sent(page)
    assert page.locator("#ocp_joints .ocp-joints-title").text_content().endswith("Choices")
    assert [row[0] for row in choice_rows(page)] == ["head", "mount"]
    for joints_only in (".ocp-joint", ".ocp-joints-lock", ".ocp-config", ".ocp-joints-play", ".ocp-joints-toggle"):
        assert page.locator(f"#ocp_joints {joints_only}").count() == 0, joints_only
    # J unlocks dragging joints: there are none.
    page.keyboard.press("j")
    assert state(page)["unlocked"] is False
    page.locator("#ocp_joints .ocp-choice-option", has_text="long").click()
    assert state(page)["waiting"] == ["head"]
    assert state(page)["ghosted"] is True, "the cable, right only as built"
    assert sent(page, 1) == [
        {"action": "pose", "id": GIMBAL, "values": {}, "choices": {"head": "long", "mount": "desk"}}
    ]
    assert current_pose(r) == {**current_pose(r), "values": {}, "choices": {"head": "long", "mount": "desk"}}
    # A model without either closes the panel.
    parts = demo.gimbal()
    ocp_viewer.show(*parts, names=[part.label for part in parts], project="joints-demo", scene="gimbal", port=r.port)
    wait_for(page, "state().arrivals === 3")
    assert page.locator("#ocp_joints").inner_html() == ""


def test_the_demo_declares_its_head_as_a_choice():
    mechanism = check_mechanism(demo.JOINTS, demo.POSES, choices=demo.choices("long"))
    assert mechanism["choices"] == [
        {"name": "head", "options": ["short", "long"], "at": "long", "note": "the lamp's length; --watch rebuilds for it"}
    ]


def test_the_demo_s_watch_rebuilds_for_the_head_picked(standalone, browser):
    """The loop the pose is sent for, end to end: a script of its own polls `current_pose` and shows the tab again.

    `examples/joints_demo.py --watch` as a process, against a real page. Its
    own show arrives as a model, for which the page sends nothing: the pose
    the server holds, and its time, stay those of the pick.
    """
    r = standalone()
    root = Path(__file__).parent.parent
    watcher = subprocess.Popen(
        [sys.executable, str(root / "examples" / "joints_demo.py"), "--port", str(r.port), "--watch"],
        env={**os.environ, "PYTHONPATH": str(root)},  # this checkout's ocp_viewer, not an installed one
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    context = browser.new_context(viewport={"width": 1300, "height": 800})
    try:
        # Its first show is in, and it has read the time to count picks from.
        output = ""
        while "watching the tab" not in output:
            line = watcher.stdout.readline()
            assert line, f"the demo ended early:\n{output}"
            output += line
        page = context.new_page()
        page.goto(r.http + "/viewer")
        wait_for(page, "state().tab !== null")
        assert state(page)["choices"] == {"head": "short"}
        # The lamp's end is the model's: the bounding box's far side in x.
        lamp_end = lambda: page.evaluate("window.ocpViewerPage.viewer().shapes.bb.xmax")  # noqa: E731
        short = lamp_end()

        page.locator("#ocp_joints .ocp-choice-option", has_text="long").click()
        assert state(page)["waiting"] == ["head"]
        picked_at = current_pose(r)
        wait_for(page, "state().arrivals === 2", timeout=60000)
        assert state(page)["choices"] == {"head": "long"}
        assert state(page)["waiting"] == [], "built for what was picked"
        assert lamp_end() == pytest.approx(short + 8), "the head is the long one"
        # The rebuild was not a change of Felix's: nothing newer reached the server.
        page.wait_for_timeout(1500)
        assert state(page)["arrivals"] == 2
        assert ocp_viewer.current_pose(project="joints-demo", scene="gimbal", port=r.port) == picked_at
    finally:
        watcher.kill()
        watcher.wait()
        context.close()


# ==============================================================================
# Annotations on moving parts (.scratch/viewer-explain in cad_viewer)
# ==============================================================================

# The lamp's underside and the base plate's top below it, 47.5 mm apart as built.
LAMP_UNDERSIDE, PLATE_TOP = (67, 0, 57.5), (67, 0, 10)


def overlay_texts(page):
    """The texts the annotation overlay draws from now on, read by `drawn_texts`."""
    page.evaluate(
        """() => {
            const overlay = window.ocpViewerPage.viewer().rendered.scene.getObjectByName("annotationOverlay");
            const ctx = overlay.ctx;
            window.__drawnTexts = [];
            if (!ctx.__recording) {
                const fillText = ctx.fillText.bind(ctx);
                ctx.fillText = (text, x, y) => {
                    window.__drawnTexts.push([text, x, y]);
                    fillText(text, x, y);
                };
                ctx.__recording = true;
            }
        }"""
    )


def drawn_texts(page):
    return page.evaluate("window.__drawnTexts.map(([text, x, y]) => [text, Math.round(x), Math.round(y)])")


def test_annotations_on_a_jointed_part_follow_the_slider(gimbal):
    r, page = gimbal
    show(
        r,
        labels=[ocp_viewer.Label(LAMP_UNDERSIDE, "lamp", on="head")],
        dims=[ocp_viewer.Dim(LAMP_UNDERSIDE, PLATE_TOP, on=("head", None))],
    )
    wait_for(page, "viewer().rendered.scene.getObjectByName('annotationOverlay') !== undefined")
    overlay_texts(page)
    slide(page, "pitch", 30)
    page.wait_for_function("window.__drawnTexts.length >= 2")
    texts = {text: (x, y) for text, x, y in drawn_texts(page)}
    # Turned 30° down about the pitch axis (y through (0, 0, 90)), the lamp's
    # underside comes nearer the plate: the gap is measured where it is drawn.
    a = [LAMP_UNDERSIDE[0], LAMP_UNDERSIDE[2] - 90]
    turned = (a[0] * math.cos(math.radians(30)) + a[1] * math.sin(math.radians(30)),
              -a[0] * math.sin(math.radians(30)) + a[1] * math.cos(math.radians(30)) + 90)
    gap = math.dist((turned[0], 0, turned[1]), PLATE_TOP)
    assert f"{gap:.2f}" in texts, texts
    assert "lamp" in texts

    overlay_texts(page)
    slide(page, "pitch", 0)
    page.wait_for_function("window.__drawnTexts.length >= 2")
    back = {text: (x, y) for text, x, y in drawn_texts(page)}
    assert "47.50" in back
    assert back["lamp"] != texts["lamp"]


def test_a_live_label_and_a_plot_s_cursor_follow_the_slider(gimbal):
    r, page = gimbal
    show(r, labels=demo.LABELS, dims=demo.DIMS, hud=demo.hud())
    wait_for(page, "viewer().rendered.scene.getObjectByName('annotationOverlay') !== undefined")
    page.evaluate(
        """() => {
            const ctx = window.ocpViewerPage.viewer().rendered.scene.getObjectByName("annotationOverlay").ctx;
            window.__images = [];
            const drawImage = ctx.drawImage.bind(ctx);
            ctx.drawImage = (...args) => { window.__images.push(args.slice(1)); drawImage(...args); };
        }"""
    )
    overlay_texts(page)
    slide(page, "pitch", 30)
    page.wait_for_function("window.__drawnTexts.some(([text]) => text === 'pitch arm, 30°')")
    # the plot is drawn, its picture loaded
    page.wait_for_function("window.__images.length > 0")
    overlay_texts(page)
    slide(page, "pitch", -20)
    page.wait_for_function("window.__drawnTexts.some(([text]) => text === 'pitch arm, -20°')")


def test_an_agent_replaces_a_tab_s_annotations_and_keeps_its_model(gimbal):
    r, page = gimbal
    show(r, labels=[ocp_viewer.Label(LAMP_UNDERSIDE, "as shown", on="head")])
    wait_for(page, "viewer().rendered.scene.getObjectByName('annotationOverlay') !== undefined")
    slide(page, "pitch", 30)
    groups = page.evaluate("window.__groups = window.ocpViewerPage.viewer().rendered.nestedGroup; true")
    ocp_viewer.annotate(
        project="joints-demo",
        scene="gimbal",
        labels=[ocp_viewer.Label(LAMP_UNDERSIDE, lambda pitch: f"lamp at {pitch:.0f}°", on="head")],
        port=r.port,
    )
    overlay_texts_when = "(() => { const o = window.ocpViewerPage.viewer().rendered.scene.getObjectByName('annotationOverlay'); return o !== undefined && o.data.labels?.[0]?.text_table !== undefined; })()"
    page.wait_for_function(overlay_texts_when)
    # the model is the one drawn before, at the pose Felix left it in
    assert groups and page.evaluate("window.__groups === window.ocpViewerPage.viewer().rendered.nestedGroup")
    assert state(page)["values"]["pitch"] == 30
    overlay_texts(page)
    slide(page, "pitch", 20)
    page.wait_for_function("window.__drawnTexts.some(([text]) => text === 'lamp at 20°')")

    # Kept with the tab: a page that opens later draws them too.
    scene = r.viewer.tabs.get(GIMBAL).versions[-1].scene
    assert scene.annotations is not None
    # A new model brings its own and drops them.
    show(r)
    assert r.viewer.tabs.get(GIMBAL).versions[-1].scene.annotations is None


def test_annotate_names_what_is_wrong(gimbal):
    r, _page = gimbal
    with pytest.raises(RuntimeError, match="no tab"):
        ocp_viewer.annotate(project="joints-demo", scene="nope", caption="x", port=r.port)
    with pytest.raises(RuntimeError, match="names no part"):
        ocp_viewer.annotate(
            project="joints-demo", scene="gimbal", labels=[ocp_viewer.Label((0, 0, 0), "x", on="nope")], port=r.port
        )
