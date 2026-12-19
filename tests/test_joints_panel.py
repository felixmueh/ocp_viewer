"""The Joints panel (static/js/joints-panel.js) on the real page, with the real renderer.

Unlike test_compare_bar.py, which imports one module, these tests open the
page a real server (conftest.py) serves, show the demo gimbal into it with a
real `show()` (examples/joints_demo.py: two joints, a follower, a cable that is
right only as built), and drive the panel as Felix would: its sliders,
configurations and buttons. The renderer draws through SwiftShader, so the
collision check runs on the real triangles. What the panel holds is read
through `window.ocpViewerPage` (viewer.html), what the renderer draws through
`Viewer.getGroupPoses`.

Skipped where Playwright or a Chromium is missing, as the other page tests.
"""

import importlib.util
import shutil
from pathlib import Path

import pytest

import ocp_viewer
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
    """The demo gimbal into the tab "gimbal" of "joints-demo", as `examples/joints_demo.py` shows it."""
    parts = demo.gimbal(head_length=kwargs.pop("head_length", 40))
    ocp_viewer.show(
        *parts,
        names=[part.label for part in parts],
        joints=kwargs.pop("joints", demo.JOINTS),
        poses=kwargs.pop("poses", demo.POSES),
        pose_dependent=["cable"],
        project="joints-demo",
        scene="gimbal",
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
    assert state(page)["values"] == {"pitch": 35, "yaw": 45, "idler": -70}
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
    assert r.viewer.tabs.get(GIMBAL).saved_poses[0]["values"] == {"pitch": 42.5, "yaw": 0.0}

    page.reload()
    wait_for(page, 'state().tab !== null && document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    assert ["too close", True, False] in configurations(page)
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
    assert state(page)["values"] == {"pitch": 30, "yaw": 15, "idler": -60}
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
    assert copied().endswith(" | pose: pitch=12.5 yaw=0")
    click_configuration(page, "reach")
    wait_for(page, 'state().current === "reach"')
    assert copied().endswith(' | pose "reach": pitch=35 yaw=45')


def test_a_page_that_opens_draws_the_shows_pose_at_once(standalone, browser):
    """A page opened after the show (a reload, a page only for screenshots) gets the model as a replay: pose= applies."""
    r = standalone()
    show(r, pose="reach")
    context = browser.new_context(viewport={"width": 1300, "height": 800})
    page = context.new_page()
    page.goto(r.http + "/viewer?tabs=0")
    wait_for(page, "state().tab !== null")
    # Applied with the model, not glided to: a screenshot right after sees it.
    assert state(page)["values"] == {"pitch": 35, "yaw": 45, "idler": -70}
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
