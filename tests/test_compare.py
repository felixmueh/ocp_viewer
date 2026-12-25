"""Comparing versions: the tab on screen (A) next to its baseline or pinned versions, in one view.

Against the real server, in-process (see conftest.py), with the page's side
spoken as the page speaks it: the server owns the comparison and draws it as
one model, so these tests read that model and the `compare` entry of the
`tabs` message.
"""

import orjson
import pytest

from conftest import measure
from ocp_viewer_core.comms import MessageType
from ocp_viewer.server.tabs import tab_id


def model(name, scene="main", project="lamp", new_version=None, x=(0.0, 10.0), z=(0.0, 4.0)):
    """A model message as `show()` sends it: one part `name` on one instance, with the bounding box `x` by `z`."""
    shapes = {
        "version": 3,
        "parts": [
            {
                "id": f"/Group/{name}",
                "type": "shapes",
                "name": name,
                "shape": {"ref": 0},
                "loc": [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]],
            }
        ],
        "loc": None,
        "name": "Group",
        "id": "/Group",
        "bb": {"xmin": x[0], "xmax": x[1], "ymin": -1.0, "ymax": 1.0, "zmin": z[0], "zmax": z[1]},
        "scene": scene,
    }
    if project is not None:
        shapes["project"] = project
    if new_version is not None:
        shapes["new_version"] = new_version
    return {
        "data": {"instances": [{"mesh of": name}], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": "keep", "_splash": False},
        "count": 1,
    }


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def next_scene(page):
    return orjson.loads(page.recv(timeout=5))


def nothing_arrives(page, seconds=0.3):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def strip(page):
    """The last tab strip the page was sent, once nothing more arrives; no scene may arrive meanwhile."""
    nothing_arrives(page)
    return page.tabs[-1]


def sides(scene):
    """The composed model's sides: {group name: (its x offset, the names of its parts)}.

    A group's name is its label with the division slash `∕` for `/`, which the
    renderer's tree takes as a path separator; this reads it back with `/`.
    """
    return {
        group["name"].replace("\u2215", "/"): (group["loc"][0][0], [part["name"] for part in group["parts"]])
        for group in scene["data"]["shapes"]["parts"]
    }


def labels(scene):
    return {
        label["text"]: (label["at"], label.get("leader"))
        for label in scene["data"]["shapes"]["annotations"]["labels"]
    }


LAMP_MAIN = tab_id("lamp", "main")


def two_versions(r, page):
    """lamp/main with the versions "v1" and "v2", v2 on screen."""
    r.python("D", model("v1"))
    r.python("D", model("v2", new_version=True))
    next_scene(page), next_scene(page)


def test_side_by_side_puts_the_previous_version_next_to_the_one_on_screen(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="side")

        row = next_scene(page)
        assert sides(row) == {"A main 2/2": (0.0, ["v2"]), "B main 1/2": (12.5, ["v1"])}, (
            "A stays where it is; B starts a quarter of the widest side's width after A ends"
        )
        assert row["data"]["instances"] == [{"mesh of": "v2"}, {"mesh of": "v1"}]
        b_part = row["data"]["shapes"]["parts"][1]["parts"][0]
        assert b_part["shape"] == {"ref": 1}, "B's parts point at B's instances"
        assert labels(row) == {
            "A main 2/2": ([5.0, 0.0, 4.0], [0.0, 40.0]),
            "B main 1/2": ([17.5, 0.0, 4.0], [0.0, 40.0]),
        }, "a label over the middle of each side's top, its plate 40 pixels up"
        assert "/" not in "".join(group["name"] for group in row["data"]["shapes"]["parts"]), (
            "the renderer's tree takes a slash in a name for a path"
        )
        assert row["config"]["resetCamera"] == "reset", "entering fits the view to the row"

        compare = strip(page)["compare"]
        assert compare["mode"] == "side"
        assert compare["a"] == {"id": LAMP_MAIN, "index": 1, "label": "A main 2/2", "path": "/compare/A main 2\u22152"}
        assert compare["sides"] == [
            {"id": LAMP_MAIN, "index": 0, "letter": "B", "label": "B main 1/2", "path": "/compare/B main 1\u22152"}
        ]
        assert compare["modes"]["side"] is None and compare["modes"]["split"] is None


CAMERA = {"position": [10, 0, 0], "quaternion": [0, 0, 0, 1], "target": [0, 0, 0], "zoom": 1.5}
ROW_CAMERA = {"position": [0, 50, 0], "quaternion": [0.5, 0.5, 0.5, 0.5], "target": [9, 0, 0], "zoom": 0.4}


def report_camera(r, page, camera):
    page.send("U:" + orjson.dumps({"command": "status", "text": camera}).decode())
    r.wait(lambda v: v.status.get("position") == camera["position"])


def test_leaving_side_by_side_shows_a_again_with_the_camera_from_before(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        report_camera(r, page, CAMERA)
        tab_action(page, "compare", mode="side")
        next_scene(page)
        report_camera(r, page, ROW_CAMERA)

        tab_action(page, "compare", mode=None)
        back = next_scene(page)
        assert back["data"]["shapes"]["parts"][0]["name"] == "v2"
        assert {key: back["config"][key] for key in CAMERA} == CAMERA
        assert back["config"]["resetCamera"] == "reset", "the renderer takes the camera as given"
        assert strip(page)["compare"]["mode"] is None


def test_a_tab_with_one_version_has_no_baseline_and_compare_stays_off(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("only"))
        next_scene(page)
        compare = strip(page)["compare"]
        assert set(compare["modes"].values()) == {"no baseline: shift-click a tab"}, "for every mode"
        assert compare["sides"] == []

        tab_action(page, "compare", mode="side")
        nothing_arrives(page)
        assert r.viewer.compare.mode is None


LAMP_OPTION = tab_id("lamp", "option")
TROLLEY_MAIN = tab_id("trolley", "main")


def tab(strip, name):
    return next(t for t in strip["tabs"] if t["id"] == name)


def project(strip, name):
    return next(p for p in strip["projects"] if p["id"] == name)


def test_a_pinned_tab_is_compared_in_place_of_the_baseline_and_carries_its_letter(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("option", scene="option"))
        two_versions(r, page)  # main, at v2, on screen
        next_scene(page)
        tab_action(page, "pin", id=LAMP_OPTION)
        tabs = strip(page)
        assert tab(tabs, LAMP_OPTION)["pin"] == "B"
        assert tab(tabs, LAMP_MAIN)["pin"] is None
        assert project(tabs, "lamp")["pin"] == "B"
        assert [(side["id"], side["letter"], side["label"]) for side in tabs["compare"]["sides"]] == [
            (LAMP_OPTION, "B", "B option")
        ]

        tab_action(page, "compare", mode="side")
        assert sides(next_scene(page)) == {"A main 2/2": (0.0, ["v2"]), "B option": (12.5, ["option"])}

        tab_action(page, "pin", id=LAMP_OPTION)
        assert sides(next_scene(page)) == {"A main 2/2": (0.0, ["v2"]), "B main 1/2": (12.5, ["v1"])}, (
            "shift-click again unpins; the baseline is back"
        )
        assert tab(strip(page), LAMP_OPTION)["pin"] is None


def test_pins_stay_across_a_project_switch_and_name_their_project(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("trolley", scene="main", project="trolley"))
        next_scene(page)
        tab_action(page, "pin", id=TROLLEY_MAIN)
        assert tab(strip(page), TROLLEY_MAIN)["pin"] == "B"
        # Another project's shows only mark their tab; Felix switches to it.
        r.python("D", model("v1"))
        r.python("D", model("v2", new_version=True))
        tab_action(page, "select", id=LAMP_MAIN)
        next_scene(page)
        tabs = strip(page)
        assert tabs["active"] == LAMP_MAIN
        assert project(tabs, "trolley")["pin"] == "B"
        assert [side["label"] for side in tabs["compare"]["sides"]] == ["B trolley: main"]

        tab_action(page, "compare", mode="side")
        assert sides(next_scene(page)) == {"A main 2/2": (0.0, ["v2"]), "B trolley: main": (12.5, ["trolley"])}


def test_a_pin_keeps_its_version_through_the_cap_and_follows_plain_shows_into_it(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("option", scene="option"))
        next_scene(page)
        tab_action(page, "pin", id=LAMP_OPTION)
        r.python("D", model("option again", scene="option"))
        next_scene(page)
        for number in range(11):
            r.python("D", model(f"v{number}", new_version=f"v{number}"))
            next_scene(page)
        # Felix steps to main's oldest, pins it, and steps back to the newest.
        tab_action(page, "version", id=LAMP_MAIN, index=0)
        next_scene(page)
        tab_action(page, "pin", id=LAMP_MAIN)
        tab_action(page, "version", id=LAMP_MAIN, index=9)
        next_scene(page)
        for number in range(11, 14):
            r.python("D", model(f"v{number}", new_version=f"v{number}"))
            next_scene(page)

        tabs = strip(page)
        versions = [version["name"] for version in tab(tabs, LAMP_MAIN)["versions"]]
        assert versions[0] == "v1" and len(versions) == 10, "the pinned oldest version stays"
        assert [(side["label"], side["index"]) for side in tabs["compare"]["sides"]] == [
            ("B option", 0),
            ("C main 1/10", 0),
        ]
        tab_action(page, "compare", mode="side")
        assert sides(next_scene(page)) == {
            "A main 10/10": (0.0, ["v13"]),
            "B option": (12.5, ["option again"]),
            "C main 1/10": (25.0, ["v1"]),
        }


def test_closing_a_pinned_tab_drops_its_pin(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("option", scene="option"))
        two_versions(r, page)
        next_scene(page)
        tab_action(page, "pin", id=LAMP_OPTION)
        tab_action(page, "compare", mode="side")
        next_scene(page)

        tab_action(page, "close", id=LAMP_OPTION)
        assert sides(next_scene(page)) == {"A main 2/2": (0.0, ["v2"]), "B main 1/2": (12.5, ["v1"])}
        assert project(strip(page), "lamp")["pin"] is None


def test_the_comparison_follows_a_tab_switch_and_a_version_step_keeping_the_camera(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("o1", scene="option"))
        r.python("D", model("o2", scene="option", new_version=True))
        two_versions(r, page)
        next_scene(page), next_scene(page)
        tab_action(page, "compare", mode="side")
        next_scene(page)

        tab_action(page, "select", id=LAMP_OPTION)
        switched = next_scene(page)
        assert sides(switched) == {"A option 2/2": (0.0, ["o2"]), "B option 1/2": (12.5, ["o1"])}
        assert switched["config"]["resetCamera"] == "keep"

        tab_action(page, "version", id=LAMP_OPTION, index=0)
        alone = next_scene(page)
        assert [part["name"] for part in alone["data"]["shapes"]["parts"]] == ["o1"], (
            "the oldest version has no baseline: A alone"
        )
        assert alone["config"]["resetCamera"] == "keep"
        compare = strip(page)["compare"]
        assert compare["mode"] == "side", "compare stays on, to come back with a baseline"
        assert set(compare["modes"].values()) == {"no baseline: shift-click a tab"}, "for every mode"

        tab_action(page, "version", id=LAMP_OPTION, index=1)
        assert sides(next_scene(page)) == {"A option 2/2": (0.0, ["o2"]), "B option 1/2": (12.5, ["o1"])}


def test_the_comparison_follows_shows_into_a_and_into_a_pinned_tab(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("option", scene="option"))
        r.python("D", model("trolley", scene="main", project="trolley"))
        two_versions(r, page)  # main is A, in lamp; trolley's show only marks its tab
        next_scene(page)
        tab_action(page, "pin", id=LAMP_OPTION)
        tab_action(page, "pin", id=TROLLEY_MAIN)
        tab_action(page, "compare", mode="side")
        next_scene(page)

        r.python("D", model("v2 thicker"))
        row = next_scene(page)
        assert sides(row) == {
            "A main 2/2": (0.0, ["v2 thicker"]),
            "B option": (12.5, ["option"]),
            "C trolley: main": (25.0, ["trolley"]),
        }
        assert row["config"]["resetCamera"] == "keep"

        r.python("D", model("trolley longer", scene="main", project="trolley", x=(0.0, 20.0)))
        row = next_scene(page)
        assert sides(row) == {
            "A main 2/2": (0.0, ["v2 thicker"]),
            "B option": (15.0, ["option"]),
            "C trolley: main": (30.0, ["trolley longer"]),
        }, "a pin on the newest version follows the plain show; the gap grows with the widest side"
        nothing_arrives(page)

        r.python("D", model("unrelated", scene="sketch", project="trolley"))
        nothing_arrives(page)


def test_a_page_that_opens_or_reloads_gets_the_comparison(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="side")
        next_scene(page)
        strip(page)

    with r.browser(tabs=True) as reloaded:
        tabs = next_scene(reloaded)
        assert tabs["compare"]["mode"] == "side"
        row = next_scene(reloaded)
        assert sides(row) == {"A main 2/2": (0.0, ["v2"]), "B main 1/2": (12.5, ["v1"])}
        assert row["config"]["resetCamera"] == "reset", "a new page fits the view to the row"


def test_a_new_version_in_a_pinned_tab_renames_its_side(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", model("trolley", project="trolley"))
        next_scene(page)
        tab_action(page, "pin", id=TROLLEY_MAIN)
        r.python("D", model("v1"))
        r.python("D", model("v2", new_version=True))
        tab_action(page, "select", id=LAMP_MAIN)
        next_scene(page)
        tab_action(page, "compare", mode="side")
        next_scene(page)

        # Into another project: it only marks its tab.
        r.python("D", model("trolley 2", project="trolley", new_version=True))
        assert sides(next_scene(page)) == {
            "A main 2/2": (0.0, ["v2"]),
            "B trolley: main 1/2": (12.5, ["trolley"]),
        }, "the pin stays on its version, which is now the first of two"


# ==============================================================================
# Split: A and B at the same place, either side of the page's divider
# ==============================================================================


def test_split_draws_a_and_b_at_the_same_place_and_keeps_the_camera(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="split")

        both = next_scene(page)
        assert sides(both) == {"A main 2/2": (0.0, ["v2"]), "B main 1/2": (0.0, ["v1"])}, (
            "both where they are, for the page to draw each on its side of the divider"
        )
        assert both["data"]["shapes"]["parts"][1]["parts"][0]["shape"] == {"ref": 1}
        assert both["data"]["shapes"].get("annotations", {}).get("labels", []) == [], (
            "the divider says which side is which"
        )
        assert both["config"]["resetCamera"] == "keep"

        compare = strip(page)["compare"]
        assert compare["mode"] == "split"
        assert compare["legend"] == [], "the divider's labels say which side is which"
        assert compare["a"]["path"] == "/compare/A main 2∕2"
        assert compare["sides"][0]["path"] == "/compare/B main 1∕2"
        assert compare["swapped"] is False


def test_leaving_split_keeps_the_camera_and_leaving_side_by_side_for_split_restores_it(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        report_camera(r, page, CAMERA)
        tab_action(page, "compare", mode="side")
        next_scene(page)
        report_camera(r, page, ROW_CAMERA)

        tab_action(page, "compare", mode="split")
        both = next_scene(page)
        assert {key: both["config"][key] for key in CAMERA} == CAMERA, "back to framing A, as before the row"
        assert both["config"]["resetCamera"] == "reset"

        tab_action(page, "compare", mode=None)
        back = next_scene(page)
        assert back["data"]["shapes"]["parts"][0]["name"] == "v2"
        assert back["config"]["resetCamera"] == "keep"
        assert "position" not in back["config"]


def test_swap_exchanges_the_sides_of_the_split_without_drawing_again(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "swap")
        assert strip(page)["compare"]["swapped"] is False, "nothing to swap with compare off"

        tab_action(page, "compare", mode="split")
        next_scene(page)
        strip(page)
        tab_action(page, "swap")
        compare = strip(page)["compare"]
        assert compare["swapped"] is True, "the page draws B on the left now"
        assert compare["swaps"] == ["split", "overlay", "diff"], "the modes the toolbar offers swap in"

        tab_action(page, "compare", mode="side")
        next_scene(page)
        assert strip(page)["compare"]["swapped"] is True, "swap stays across modes"
        tab_action(page, "compare", mode=None)
        next_scene(page)
        assert strip(page)["compare"]["swapped"] is False, "off forgets it"


def test_the_divider_stays_where_it_was_dragged_for_every_page_while_split_is_on(standalone):
    r = standalone()
    with r.browser() as page:
        two_versions(r, page)
        tab_action(page, "compare", mode="split")
        next_scene(page)
        assert strip(page)["compare"]["divider"] == 0.5, "in the middle to begin with"

        tab_action(page, "split", position=0.3)
        assert strip(page)["compare"]["divider"] == 0.3, "no scene: the page moves the divider"
        tab_action(page, "split", position=1.7)
        assert strip(page)["compare"]["divider"] == 1.0
        tab_action(page, "split", position="left")
        assert strip(page)["compare"]["divider"] == 1.0, "not a place"
        tab_action(page, "split", position=0.3)
        tab_action(page, "swap")
        assert strip(page)["compare"]["divider"] == 0.3, "swap keeps it"

    with r.browser(tabs=True) as reloaded:
        assert next_scene(reloaded)["compare"]["divider"] == 0.3, "a reload shows it where it was"
        next_scene(reloaded)
        tab_action(reloaded, "compare", mode="overlay")
        next_scene(reloaded)
        assert next_scene(reloaded)["compare"]["divider"] == 0.5, "leaving split forgets it"


def backend_model(name):
    """A backend message as `show()` sends it after `model(name)`: the part's B-rep under the model's ids."""
    return {"model": {"id": "/Group", "parts": [{"id": f"/Group/{name}", "shape": {"obj": f"brep of {name}"}, "loc": None}]}}


def test_a_show_that_changes_what_compare_can_draw_sends_the_toolbar_again(standalone):
    """A plain show into a pinned tab of one version, in another project: its B-rep goes with its model."""
    r = standalone()
    with r.browser() as page:
        r.python("D", model("v1"))
        r.python("B", backend_model("v1"), reply=True)
        r.python("D", model("v2", new_version=True))
        r.python("B", backend_model("v2"), reply=True)
        r.python("D", model("trolley", project="trolley"))  # only marks its tab
        r.python("B", backend_model("trolley"), reply=True)
        next_scene(page), next_scene(page)
        tab_action(page, "pin", id=TROLLEY_MAIN)
        tab_action(page, "compare", mode="split")
        next_scene(page)
        assert strip(page)["compare"]["modes"]["diff"] is None

        r.python("D", model("trolley 2", project="trolley"))
        next_scene(page)
        assert strip(page)["compare"]["modes"]["diff"] == "diff needs B-rep (STEP or a shown model)"
        r.python("B", backend_model("trolley 2"), reply=True)
        assert strip(page)["compare"]["modes"]["diff"] is None


def test_the_measure_tools_measure_both_sides_of_the_split_and_the_side_by_side_row(standalone, monkeypatch):
    r = standalone()
    loads = []
    monkeypatch.setattr(r.viewer.backend, "handle_event", lambda message, kind: loads.append(message) if kind == MessageType.DATA else None)
    with r.browser() as page:
        r.python("D", model("v1"))
        r.python("B", backend_model("v1"), reply=True)
        r.python("D", model("v2", new_version=True))
        r.python("B", backend_model("v2"), reply=True)
        next_scene(page), next_scene(page)

        tab_action(page, "compare", mode="split")
        next_scene(page)
        measure(page)
        r.wait(lambda v: loads and loads[-1]["id"] == "/compare")
        assert loads[-1] == {
            "id": "/compare",
            "parts": [
                {
                    "id": "/compare/A main 2∕2",
                    "parts": [{"id": "/compare/A main 2∕2/v2", "shape": {"obj": "brep of v2"}, "loc": None}],
                },
                {
                    "id": "/compare/B main 1∕2",
                    "parts": [{"id": "/compare/B main 1∕2/v1", "shape": {"obj": "brep of v1"}, "loc": None}],
                },
            ],
        }, "the composed scene's ids, which the page's selections carry"

        tab_action(page, "compare", mode="side")
        next_scene(page)
        measure(page)
        r.wait(lambda v: loads[-1]["parts"][1]["parts"][0]["loc"] is not None)
        assert loads[-1]["parts"][1]["parts"][0]["loc"] == [[12.5, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]], (
            "B's B-rep moved along the row with its group"
        )

        # A show into A while compare is on: its backend message goes into the composed one.
        r.python("D", model("v2 thicker"))
        next_scene(page)
        r.python("B", backend_model("v2 thicker"), reply=True)
        assert loads[-1]["parts"][0]["parts"][0]["shape"] == {"obj": "brep of v2 thicker"}


# ==============================================================================
# Edges overlay: B's edges in one colour over solid A
# ==============================================================================


def leaves(scene):
    """The composed model's leaves: {name of their group: [(part name, state, edge colour), ...]}."""
    return {
        group["name"].replace("∕", "/"): [
            (part["name"], part.get("state"), part.get("edge_color")) for part in group["parts"]
        ]
        for group in scene["data"]["shapes"]["parts"]
    }


def with_states(message):
    """The model message with every leaf's state, as `show()` sends it: faces and edges on."""
    for part in message["data"]["shapes"]["parts"]:
        part["state"] = [1, 1]
    return message


def test_overlay_draws_b_as_edges_in_one_colour_over_solid_a_and_keeps_the_camera(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", with_states(model("v1")))
        r.python("D", with_states(model("v2", new_version=True)))
        next_scene(page), next_scene(page)
        tab_action(page, "compare", mode="overlay")

        overlay = next_scene(page)
        assert sides(overlay) == {"A main 2/2": (0.0, ["v2"]), "B main 1/2": (0.0, ["v1"])}, "both where they are"
        assert leaves(overlay) == {
            "A main 2/2": [("v2", [1, 1], None)],
            "B main 1/2": [("v1", [0, 1], "#0073ff")],
        }, "A as it was shown; of B its edges only, in the overlay's colour"
        assert overlay["config"]["states"] == {
            "/compare/A main 2∕2/v2": [1, 1],
            "/compare/B main 1∕2/v1": [0, 1],
        }, "the page applies these over the states it had, which a swap would put back"
        assert overlay["config"]["resetCamera"] == "keep"
        assert overlay["data"]["shapes"].get("annotations", {}).get("labels", []) == []

        compare = strip(page)["compare"]
        assert compare["mode"] == "overlay"
        assert compare["modes"]["overlay"] is None
        assert compare["legend"] == [{"color": "#0073ff", "style": "line", "text": "edges of B"}], (
            "the toolbar says what the blue lines are"
        )


def test_swap_in_the_overlay_draws_b_solid_and_a_as_edges_keeping_the_camera(standalone):
    r = standalone()
    with r.browser() as page:
        r.python("D", with_states(model("v1")))
        r.python("D", with_states(model("v2", new_version=True)))
        next_scene(page), next_scene(page)
        report_camera(r, page, CAMERA)
        tab_action(page, "compare", mode="overlay")
        next_scene(page)
        strip(page)

        tab_action(page, "swap")
        swapped = next_scene(page)
        assert leaves(swapped) == {
            "A main 2/2": [("v2", [0, 1], "#0073ff")],
            "B main 1/2": [("v1", [1, 1], None)],
        }
        assert swapped["config"]["states"]["/compare/B main 1∕2/v1"] == [1, 1]
        assert swapped["config"]["resetCamera"] == "keep"
        assert "position" not in swapped["config"], "the camera stays where Felix has it"
        compare = strip(page)["compare"]
        assert compare["swapped"] is True
        assert compare["legend"] == [{"color": "#0073ff", "style": "line", "text": "edges of A"}]

        tab_action(page, "swap")
        assert leaves(next_scene(page))["B main 1/2"] == [("v1", [0, 1], "#0073ff")], "and back"


# ==============================================================================
# Joints: one set of sliders for both sides
# ==============================================================================


def joint(name, part, **changes):
    """A joint's entry as `show(joints=)` sends it (mechanism.py), turning /Group/<part> about y through x = 5."""
    entry = {
        "name": name, "kind": "revolute", "parent": None, "axis": [0.0, 1.0, 0.0], "origin": [5.0, 0.0, 0.0],
        "at": 0.0, "limits": [-60.0, 60.0], "limit_notes": None, "parts": [f"/Group/{part}"], "follows": None,
        "drag_with": None, "drag_as": None, "note": None,
    }  # fmt: skip
    return {**entry, **changes}


def jointed(name, joints, annotations=None, pose_dependent=(), poses=(), **kwargs):
    message = model(name, **kwargs)
    message["data"]["shapes"]["mechanism"] = {
        "joints": joints, "poses": list(poses), "pose_dependent": list(pose_dependent), "pose": None, "choices": [],
    }  # fmt: skip
    if annotations is not None:
        message["data"]["shapes"]["annotations"] = annotations
    return message


def compared(r, page, old, new, mode="side"):
    """The composed model of `new` (A) and `old` (B), two versions of lamp/main, in `mode`."""
    r.python("D", old)
    r.python("D", new)
    next_scene(page), next_scene(page)
    tab_action(page, "compare", mode=mode)
    return next_scene(page)["data"]["shapes"]


A_PATH, B_PATH = "/compare/A main 2\u22152", "/compare/B main 1\u22152"


def test_side_by_side_has_one_slider_per_joint_and_poses_each_side_by_its_own_joints(standalone):
    r = standalone()
    with r.browser() as page:
        old = jointed("v1", [joint("pitch", "v1", at=20.0)], pose_dependent=["/Group/v1"])
        new = jointed("v2", [joint("pitch", "v2")], poses=[{"name": "up", "values": {"pitch": 30}}], new_version=True)
        shapes = compared(r, page, old, new)

        assert (shapes["scene"], shapes["project"]) == ("main", "lamp"), "the page keeps the pose in A's tab"
        mechanism = shapes["mechanism"]
        assert [entry["name"] for entry in mechanism["joints"]] == ["pitch"]
        assert [pose["name"] for pose in mechanism["poses"]] == ["up"], "A's configurations"
        a, b = mechanism["sides"]
        assert (a["letter"], a["path"], b["letter"], b["path"]) == ("A", A_PATH, "B", B_PATH)
        assert a["joints"][0]["parts"] == [f"{A_PATH}/v2"]
        assert b["joints"][0]["parts"] == [f"{B_PATH}/v1"]
        assert a["joints"][0]["origin"] == [5.0, 0.0, 0.0]
        assert b["joints"][0]["origin"] == [17.5, 0.0, 0.0], "B's axis stands where B does, 12.5 along the row"
        assert b["joints"][0]["at"] == 20.0, "B is built at another angle, which the page poses it from"
        assert mechanism["pose_dependent"] == b["pose_dependent"] == [f"{B_PATH}/v1"]
        assert all("mechanism" not in group for group in shapes["parts"])


def test_a_slider_covers_both_sides_limits_and_a_side_without_the_joint_has_none(standalone):
    r = standalone()
    with r.browser() as page:
        old = jointed("v1", [
            joint("yaw", "v1", limits=[-90.0, 30.0], limit_notes=["wrap", "arm"]),
            joint("roll", "v1", parts=[], parent="yaw"),
        ])  # fmt: skip
        new = jointed("v2", [joint("yaw", "v2", limit_notes=["base", "stop"])], new_version=True)
        mechanism = compared(r, page, old, new, mode="split")["mechanism"]

        yaw, roll = mechanism["joints"]
        assert (yaw["limits"], yaw["limit_notes"]) == ([-90.0, 60.0], ["wrap", "stop"])
        assert roll["name"] == "roll", "a joint only B has gets its slider after A's"
        a, b = mechanism["sides"]
        assert [entry["limits"] for entry in a["joints"]] == [[-60.0, 60.0]], "each side stops at its own limit"
        assert b["joints"][0]["limits"] == [-90.0, 30.0]
        assert b["joints"][0]["origin"] == [5.0, 0.0, 0.0], "split draws both at one place"


def test_a_follower_only_the_other_side_has_gets_no_row_and_still_moves(standalone):
    r = standalone()
    with r.browser() as page:
        coil = {"joint": "arm", "ratio": 0.5}
        old = jointed("v1", [
            joint("tip", "v1", parent="coil"), joint("coil", "v1", parts=[], parent="arm", follows=coil), joint("arm", "v1", parts=[]),
        ])  # fmt: skip
        new = jointed("v2", [joint("arm", "v2")], new_version=True)
        mechanism = compared(r, page, old, new)["mechanism"]
        assert [(entry["name"], entry["parent"]) for entry in mechanism["joints"]] == [("arm", None), ("tip", "arm")]
        assert [entry["name"] for entry in mechanism["sides"][1]["joints"]] == ["tip", "coil", "arm"]


def test_a_joint_of_another_kind_on_the_other_side_stays_as_built(standalone):
    r = standalone()
    with r.browser() as page:
        old = jointed("v1", [joint("lift", "v1", kind="prismatic", origin=None, at=3.0)])
        new = jointed("v2", [joint("lift", "v2")], new_version=True)
        mechanism = compared(r, page, old, new)["mechanism"]
        assert mechanism["joints"][0]["kind"] == "revolute"
        assert mechanism["joints"][0]["limits"] == [-60.0, 60.0]
        assert mechanism["sides"][1]["joints"][0]["limits"] == [3.0, 3.0], "degrees do not become millimetres"


def test_a_side_without_joints_stays_and_two_without_have_no_mechanism(standalone):
    r = standalone()
    with r.browser() as page:
        shapes = compared(r, page, model("v1"), jointed("v2", [joint("pitch", "v2")], new_version=True))
        assert [len(side["joints"]) for side in shapes["mechanism"]["sides"]] == [1, 0]
    r = standalone()
    with r.browser() as page:
        assert "mechanism" not in compared(r, page, model("v1"), model("v2", new_version=True))


@pytest.mark.parametrize("mode", ["side", "split"])
def test_annotations_go_on_riding_on_their_parts_in_a_comparison(standalone, mode):
    r = standalone()
    with r.browser() as page:

        def riding(name):
            part = f"/Group/{name}"
            return {
                "labels": [{"at": [1.0, 0.0, 0.0], "text": name, "group": part}, {"at": [0.0, 0.0, 0.0], "text": "fixed"}],
                "dims": [{"a": [0.0, 0.0, 0.0], "b": [1.0, 0.0, 0.0], "text": "1", "groups": [part, None]}],
            }

        old = jointed("v1", [joint("pitch", "v1")], annotations=riding("v1"))
        new = jointed("v2", [joint("pitch", "v2")], annotations=riding("v2"), new_version=True)
        annotations = compared(r, page, old, new, mode)["annotations"]
        on = {label["text"]: label.get("group") for label in annotations["labels"]}
        assert on["v2"] == f"{A_PATH}/v2" and on["fixed"] is None
        assert annotations["dims"][0]["groups"] == [f"{A_PATH}/v2", None]
        if mode == "side":
            assert on["v1"] == f"{B_PATH}/v1"
            assert annotations["dims"][1]["groups"] == [f"{B_PATH}/v1", None]
