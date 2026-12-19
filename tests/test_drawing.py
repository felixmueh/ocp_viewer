"""Drawings on a plane (drawing.py): items in the plane's (u, v) turned into the paths and texts the page draws."""

import math

import pytest

from ocp_viewer import (
    Angle,
    Arc,
    Arrow,
    CentreMark,
    Circle,
    Distance,
    Drawing,
    Hatch,
    Joint,
    Line,
    Polyline,
    Text,
)
from ocp_viewer.annotations import encode_annotations, resolve_attachments
from ocp_viewer.drawing import plane_frame
from ocp_viewer.mechanism import check_mechanism

# The plane y = 0 seen from the front: u along x, v up along z.
FRONT = ((0, 0, 0), (0, -1, 0), (1, 0, 0))


def items(*given, plane=FRONT, **drawing):
    return encode_annotations(drawings=[Drawing(plane, list(given), **drawing)])["drawings"][0]["items"]


def test_a_point_of_the_plane_is_origin_plus_u_x_dir_plus_v_y_dir():
    (line,) = items(Line((1, 2), (3, 4)), plane=((10, 5, 0), (0, -1, 0), (1, 0, 0)))
    assert line["points"] == [[11, 5, 2], [13, 5, 4]]


def test_a_build123d_plane_works_as_its_frame():
    from build123d import Plane

    origin, x_dir, y_dir = plane_frame(Plane.XZ)
    assert (origin, x_dir, y_dir) == ((0, 0, 0), (1, 0, 0), (0, 0, 1))


def test_a_plane_by_its_normal_alone_gets_a_square_frame():
    _origin, x_dir, y_dir = plane_frame(((0, 0, 0), (0, 0, 1)))
    assert sum(a * b for a, b in zip(x_dir, y_dir)) == pytest.approx(0)
    assert x_dir[2] == pytest.approx(0) and y_dir[2] == pytest.approx(0)


def test_items_take_the_drawing_s_colour_and_width_unless_they_name_their_own():
    first, second = items(Line((0, 0), (1, 0)), Line((0, 0), (0, 1), color="red", width=3, dash=True), color="blue")
    assert (first["color"], first["width"]) == ("blue", 1.6)
    assert (second["color"], second["width"], second["dash"]) == ("red", 3.0, [4.0, 3.0])
    assert "dash" not in first


def test_an_arrow_has_its_head_at_the_end_or_both():
    one, two = items(Arrow((0, 0), (0, -30)), Arrow((0, 0), (5, 0), both=True))
    assert one["arrow"] == "end" and two["arrow"] == "both"


def test_a_distance_says_its_length_unless_given_a_text():
    path, text = items(Distance((0, 0), (3, 4)))
    assert path["arrow"] == "both"
    assert text == {"at": [1.5, 0, 2], "text": "5.0", "color": "#1d3557"}
    assert items(Distance((0, 0), (3, 4), "lever arm"))[1]["text"] == "lever arm"


def test_an_angle_is_an_arc_with_its_value_outside_its_middle():
    arc, text = items(Angle((0, 0), 10, 0, 90))
    assert arc["arrow"] == "both"
    assert arc["points"][0] == [10, 0, 0] and arc["points"][-1] == pytest.approx([0, 0, 10], abs=1e-9)
    assert text["text"] == "90°"
    assert text["at"] == pytest.approx([12.5 * math.cos(math.pi / 4), 0, 12.5 * math.sin(math.pi / 4)], abs=1e-3)


def test_circles_arcs_and_centre_marks_lie_on_their_radius():
    (circle,) = items(Circle((0, 0), 5, fill="orange"))
    assert circle["closed"] and circle["fill"] == "orange"
    assert all(math.hypot(x, z) == pytest.approx(5, abs=1e-3) for x, _y, z in circle["points"])
    (arc,) = items(Arc((0, 0), 2, 0, 180, arrow="end"))
    assert arc["arrow"] == "end" and arc["points"][-1] == pytest.approx([-2, 0, 0], abs=1e-9)
    cross_u, cross_v, ring = items(CentreMark((0, 0), 6))
    assert cross_u["points"] == [[-6, 0, 0], [6, 0, 0]] and cross_v["points"] == [[0, 0, -6], [0, 0, 6]]
    assert ring["closed"]


def test_a_hatch_is_its_outline_and_lines_inside_it():
    outline, *lines = items(Hatch([(0, 0), (10, 0), (10, 10), (0, 10)], spacing=2, angle=0))
    assert outline["closed"] and len(outline["points"]) == 4
    assert len(lines) == 5
    for line in lines:
        (x0, _, z0), (x1, _, z1) = line["points"]
        assert z0 == pytest.approx(z1) and 0 < z0 < 10
        assert sorted([x0, x1]) == pytest.approx([0, 10])


def test_text_and_polyline():
    polyline, text = items(Polyline([(0, 0), (1, 0), (1, 1)], closed=True), Text((2, 3), "note"))
    assert polyline["closed"] and len(polyline["points"]) == 3
    assert text["at"] == [2, 0, 3] and text["text"] == "note"


def test_a_wrong_item_or_plane_is_named():
    with pytest.raises(TypeError, match="an item is one of Line"):
        items("a line")
    with pytest.raises(ValueError, match="plane is a build123d Plane"):
        items(Line((0, 0), (1, 0)), plane="XZ")
    with pytest.raises(ValueError, match=r"is \(u, v\)"):
        items(Line((0, 0, 0), (1, 0)))
    with pytest.raises(ValueError, match="arrow is"):
        items(Arc((0, 0), 1, 0, 90, arrow="tip"))


PITCH = [Joint("pitch", parts=["arm"], axis=(0, 1, 0), origin=(0, 0, 0), at=10, limits=(-60, 60))]


def test_a_drawing_over_a_joint_is_a_table_of_frames_drawn_as_built_too():
    mechanism = check_mechanism(PITCH, None, None, None, None)
    drawing = Drawing(FRONT, lambda pitch: [Text((0, 0), f"{pitch:.0f}°")])
    (entry,) = encode_annotations(drawings=[drawing], mechanism=mechanism)["drawings"]
    assert entry["items"] == [{"at": [0, 0, 0], "text": "10°", "color": "#1d3557"}]
    table = entry["table"]
    assert table["joints"] == ["pitch"] and table["axes"] == [[-60, 60, 61]]
    assert table["frames"][0][0]["text"] == "-60°" and table["frames"][-1][0]["text"] == "60°"


def test_a_drawing_rides_on_a_part():
    shapes = {"id": "/Group", "name": "Group", "parts": [{"id": "/Group/arm", "name": "arm"}]}
    annotations = encode_annotations(drawings=[Drawing(FRONT, [Line((0, 0), (1, 0))], on="arm")])
    (entry,) = resolve_attachments(shapes, annotations)["drawings"]
    assert entry["group"] == "/Group/arm"


def test_compare_moves_a_side_s_drawing_with_it_frames_and_all():
    from ocp_viewer.server.compare import _move_annotations

    path = {"points": [[0, 0, 0], [1, 0, 0]], "color": "#000", "width": 1.0}
    text = {"at": [2, 0, 0], "text": "t", "color": "#000"}
    source = {"drawings": [{"items": [path, text], "table": {"joints": ["j"], "axes": [[0, 1, 1]], "frames": [[path]]}}]}
    into = {"labels": []}
    _move_annotations(source, 100, into, first=False)
    (moved,) = into["drawings"]
    assert moved["items"][0]["points"] == [[100, 0, 0], [101, 0, 0]]
    assert moved["items"][1]["at"] == [102, 0, 0]
    assert moved["table"]["frames"][0][0]["points"] == [[100, 0, 0], [101, 0, 0]]
    assert source["drawings"][0]["items"][0]["points"] == [[0, 0, 0], [1, 0, 0]], "the side's own is left as it was"
