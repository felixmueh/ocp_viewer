"""The Joints panel over a comparison: one slider moves the joint of its name on both sides.

On the real page with the real renderer, as test_joints_panel.py, whose
helpers these tests use: the demo gimbal in two versions whose joints differ
as two iterations of a design do (another limit, built at another angle), and
compare turned on as the toolbar does. What the server composes is tested in
test_compare.py.
"""

import dataclasses

import pytest
from test_joints_panel import (  # noqa: F401 - browser, gimbal and real_show are fixtures
    GIMBAL,
    browser,
    click_configuration,
    configurations,
    current_pose,
    demo,
    drag,
    gimbal,
    handles,
    moves,
    real_show,
    release,
    show,
    slide,
    state,
    unlock,
    wait_for,
)

A, B = "/compare/A gimbal 2\u22152", "/compare/B gimbal 1\u22152"


def compare(page, mode):
    """Compare on in `mode`, or off with None, and the model it draws on screen."""
    before = state(page)["arrivals"]
    page.evaluate(
        "(mode) => window.ocpViewerPage.send({ command: 'tab', text: { action: 'compare', mode } })", mode
    )
    wait_for(page, f"state().arrivals > {before}")


def other_joints():
    """The demo's joints for a newer version: the head turns less far, and the arm further down."""
    changes = {"yaw": {"limits": (-50, 50)}, "pitch": {"limits": (-60, 80), "limit_notes": ("beam × pillar", "stop")}}
    return [dataclasses.replace(joint, **changes.get(joint.name, {})) for joint in demo.JOINTS]


@pytest.fixture
def versions(gimbal):  # noqa: F811
    """The gimbal as the demo has it (B) and a newer version with a longer head and other limits (A) on screen."""
    r, page = gimbal
    show(r, head_length=48, joints=other_joints(), new_version=True)
    wait_for(page, "state().arrivals >= 2")
    return r, page


@pytest.mark.parametrize("mode", ["side", "split", "overlay"])
def test_a_slider_moves_the_joint_on_both_sides(versions, mode):  # noqa: F811
    _r, page = versions
    compare(page, mode)
    slide(page, "pitch", 25)
    drawn = moves(page)
    for side in (A, B):
        assert drawn[f"{side}/pitch arm/beam"] == [(25, [0, 0, 0])]
        assert drawn[f"{side}/idler/idler tab"] == [(-50, [0, 0, 0])]
        assert f"{side}/base plate" not in drawn


def test_b_turns_about_its_own_axis_where_it_stands_in_the_row(versions):  # noqa: F811
    _r, page = versions
    compare(page, "side")
    slide(page, "pitch", 25)
    poses = page.evaluate("window.ocpViewerPage.viewer().getGroupPoses()")
    centre = {move["path"]: move["center"] for move in poses}
    b_shift = page.evaluate(
        "(path) => window.ocpViewerPage.viewer().rendered.nestedGroup.groups[path].position.x", B
    )
    assert b_shift > 100
    assert centre[f"{A}/pitch arm/beam"] == [0, 0, 90]
    assert centre[f"{B}/pitch arm/beam"] == pytest.approx([b_shift, 0, 90])


def test_each_side_stops_at_its_own_limit(versions):  # noqa: F811
    r, page = versions
    compare(page, "side")
    slide(page, "yaw", 100)
    drawn = moves(page)
    assert drawn[f"{A}/head/lamp"][0][0] == 50
    assert drawn[f"{B}/head/lamp"][0][0] == 100
    name = page.locator("#ocp_joints .ocp-joint-name", has_text="yaw")
    assert "A -50\u00b0 to 50\u00b0, B -120\u00b0 to 120\u00b0" in name.get_attribute("title")
    # What a script reads is A's tab's pose, which A can take.
    release(page, "yaw")
    assert current_pose(r)["values"]["yaw"] == 50


def test_a_side_built_at_another_angle_is_shown_at_the_same_one(gimbal):  # noqa: F811
    r, page = gimbal
    joints = [dataclasses.replace(j, at=20) if j.name == "pitch" else j for j in demo.JOINTS]
    show(r, joints=joints, new_version=True)
    wait_for(page, "state().arrivals >= 2")
    compare(page, "side")
    # A as built, at 20; B, built at 0, turned to it, its cable no longer right.
    drawn = moves(page)
    assert f"{A}/pitch arm/beam" not in drawn
    assert drawn[f"{B}/pitch arm/beam"] == [(20, [0, 0, 0])]
    hint = page.locator("#ocp_joints .ocp-joints-hint")
    assert hint.text_content() == "1 pose-dependent part ghosted"
    slide(page, "pitch", 0)
    drawn = moves(page)
    assert drawn[f"{A}/pitch arm/beam"] == [(-20, [0, 0, 0])]
    assert f"{B}/pitch arm/beam" not in drawn
    slide(page, "pitch", 10)
    assert hint.text_content() == "2 pose-dependent parts ghosted"


def test_the_pose_goes_with_the_tab_into_the_comparison_and_out_of_it(versions):  # noqa: F811
    r, page = versions
    slide(page, "pitch", 15)
    compare(page, "side")
    assert state(page)["tab"] == GIMBAL
    assert state(page)["values"]["pitch"] == 15
    slide(page, "pitch", 40)
    compare(page, "split")
    assert state(page)["values"]["pitch"] == 40
    compare(page, None)
    assert state(page)["values"]["pitch"] == 40
    assert moves(page)["/Group/pitch arm/beam"] == [(40, [0, 0, 0])]


def test_a_configuration_poses_both_sides_and_one_saved_belongs_to_as_tab(versions):  # noqa: F811
    r, page = versions
    compare(page, "side")
    click_configuration(page, "stowed")
    wait_for(page, "state().values.pitch === -55")
    assert moves(page)[f"{A}/pitch arm/beam"] == moves(page)[f"{B}/pitch arm/beam"] == [(-55, [0, 0, 0])]
    page.locator("#ocp_joints .ocp-joints-save-button").click()
    page.locator("#ocp_joints .ocp-config-field").fill("both up")
    page.locator("#ocp_joints .ocp-config-field").press("Enter")
    wait_for(page, 'document.querySelector("#ocp_joints .ocp-config-saved") !== null')
    assert ["both up", True, False] in configurations(page) or ["both up", True, True] in configurations(page)
    assert r.viewer.tabs.get(GIMBAL).saved_poses[0]["values"] == {"pitch": -55.0, "yaw": 0.0, "shade": 0.0}


def test_dragging_a_part_of_either_side_moves_both(versions):  # noqa: F811
    _r, page = versions
    compare(page, "side")
    unlock(page)
    found = handles(page)
    assert {"pitch (A)", "pitch (B)"} <= set(found)
    drag(page, found["yaw (B)"]["anchor"], [(10, 5), (30, 15)])
    yaw = state(page)["values"]["yaw"]
    assert abs(yaw) > 1
    assert state(page)["selectedJoint"] == "yaw"
    drawn = moves(page)
    assert drawn[f"{B}/head/lamp"][0][0] == pytest.approx(yaw, abs=1e-5)
    assert drawn[f"{A}/head/lamp"][0][0] == pytest.approx(max(-50, min(50, yaw)), abs=1e-5)


def test_collisions_are_found_within_a_side_never_between_the_two(versions):  # noqa: F811
    _r, page = versions
    compare(page, "split")
    page.locator("#ocp_joints .ocp-joints-toggle input").check()
    # The lamps run into the base plates. Drawn at one place, each lamp is in
    # the other side's plate as well, which is no collision.
    slide(page, "pitch", 55)
    wait_for(page, "state().pairs.length > 0")
    page.wait_for_timeout(200)
    pairs = state(page)["pairs"]
    assert {pair[0].split("/")[2] for pair in pairs} == {"A gimbal 2\u22152", "B gimbal 1\u22152"}
    assert all(one.split("/")[2] == other.split("/")[2] for one, other in pairs)
    assert page.locator("#ocp_joints .ocp-joints-pair").first.text_content().startswith(("A: ", "B: "))
