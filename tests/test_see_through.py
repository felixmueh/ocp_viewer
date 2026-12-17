"""Parts that start see-through: what `show(see_through=)` sends.

The leaves it names carry `see_through: True`, which three-cad-viewer renders
as its context menu's "Make transparent" leaves a part, so the user can switch
it back; the toolbar's `transparent=` stays as it is.
"""

import pytest

import ocp_viewer

build123d = pytest.importorskip("build123d")


@pytest.fixture(autouse=True)
def _no_sending(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")


def _assembly():
    carriage = build123d.Box(1, 1, 1)
    carriage.label = "carriage"
    rail = build123d.Cylinder(1, 2)
    rail.label = "rail"
    return build123d.Compound(children=[carriage, rail], label="axis")


def _see_through(**kwargs):
    """The leaf paths that `show(...)` marks see-through."""
    (_instances, shapes, *_), _mapping = ocp_viewer.show(
        _assembly(), build123d.Box(2, 2, 2), names=["axis", "plate"], progress=None, **kwargs
    )
    marked = []

    def walk(node):
        for part in node.get("parts") or []:
            if "parts" in part:
                walk(part)
            elif part.get("see_through"):
                marked.append(part["id"])

    walk(shapes)
    return marked


def test_a_part_named_starts_see_through_and_the_others_not():
    assert _see_through(see_through="carriage") == ["/Group/axis/carriage"]


def test_names_are_globs_and_may_be_a_list():
    assert _see_through(see_through=["car*", "plate"]) == ["/Group/axis/carriage", "/Group/plate"]


def test_a_path_or_its_end_names_a_part():
    assert _see_through(see_through="/Group/axis/rail") == ["/Group/axis/rail"]
    assert _see_through(see_through="axis/rail") == ["/Group/axis/rail"]


def test_a_group_named_makes_its_whole_subtree_see_through():
    assert _see_through(see_through="axis") == ["/Group/axis/carriage", "/Group/axis/rail"]


def test_the_toolbar_s_transparency_is_left_alone():
    (_i, _shapes, params, *_), _m = ocp_viewer.show(
        build123d.Box(1, 1, 1), see_through="*", progress=None
    )
    assert params.get("transparent") in (None, False)


def test_the_next_show_does_not_repeat_it():
    _see_through(see_through="carriage")
    assert _see_through() == []


def test_a_pattern_that_names_no_part_warns():
    with pytest.warns(UserWarning, match="carirage"):
        assert _see_through(see_through="carirage") == []


def test_see_through_takes_names_not_a_bool():
    with pytest.raises(ValueError, match="see_through"):
        _see_through(see_through=True)


def test_show_signature_and_help_list_see_through():
    import inspect

    assert "see_through" in inspect.signature(ocp_viewer.show).parameters
    assert "see_through:" in ocp_viewer.show.__doc__
