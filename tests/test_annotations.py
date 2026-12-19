"""Annotations: what `show` sends for dimensions, labels and highlights."""

import inspect
import math

import pytest

import ocp_viewer
from ocp_viewer import Dim, Highlight, Hud, Joint, Label
from ocp_viewer.annotations import encode_annotations

build123d = pytest.importorskip("build123d")


def test_nothing_to_draw_is_none():
    assert encode_annotations() is None
    assert encode_annotations(dims=[], labels=[]) is None


def test_a_dimension_is_labelled_with_its_length():
    out = encode_annotations(dims=[((0, 0, 0), (3, 4, 0))])
    assert out == {"dims": [{"a": [0.0, 0.0, 0.0], "b": [3.0, 4.0, 0.0], "text": "5.00"}]}


def test_a_single_dimension_need_not_be_in_a_list():
    out = encode_annotations(dims=((0, 0, 0), (1, 0, 0)), labels=((0, 0, 0), "here"))
    assert len(out["dims"]) == 1 and len(out["labels"]) == 1


def test_dimension_options():
    v = build123d.Vector(1, 2, 3)
    out = encode_annotations(
        dims=[((0, 0, 0), v, "Ø4.5"), Dim((0, 0, 0), (2, 0, 0), color=(1, 0, 0), offset=(0, 0, 5))]
    )
    first, second = out["dims"]
    assert first["b"] == [1.0, 2.0, 3.0] and first["text"] == "Ø4.5"
    assert second == {
        "a": [0.0, 0.0, 0.0],
        "b": [2.0, 0.0, 0.0],
        "text": "2.00",
        "color": "#ff0000",
        "offset": [0.0, 0.0, 5.0],
    }


def test_label_leaders():
    out = encode_annotations(
        labels=[
            ((0, 0, 0), "plain"),
            Label((0, 0, 0), "default", leader=True),
            Label((0, 0, 0), "pixels", leader=(10, -5)),
            Label((0, 0, 0), "point", leader=(1, 2, 3)),
        ]
    )
    leaders = [lb.get("leader") for lb in out["labels"]]
    assert leaders == [None, None, [10.0, -5.0], [1.0, 2.0, 3.0]]
    # the page places the first two itself; a leader by hand is placed by hand
    assert [lb.get("place") for lb in out["labels"]] == ["auto", "auto", None, None]


def test_a_label_says_where_its_plate_would_rather_go():
    out = encode_annotations(
        labels=[
            Label((0, 0, 0), "side", side="up-left", distance=2),
            Label((0, 0, 0), "on its point", leader=False),
        ]
    )
    side, on_point = out["labels"]
    assert side == {"at": [0.0, 0.0, 0.0], "text": "side", "place": "up-left", "distance": 2.0}
    assert on_point == {"at": [0.0, 0.0, 0.0], "text": "on its point"}


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"side": "north"}, "side= is one of"),
        ({"side": "left", "leader": (10, 0)}, "give one"),
        ({"distance": 0}, "distance= is a factor"),
    ],
)
def test_a_label_s_placing_is_checked(kwargs, message):
    with pytest.raises(ValueError, match=message):
        encode_annotations(labels=[Label((0, 0, 0), "x", **kwargs)])


def test_highlighted_edge_is_sent_as_segments_on_the_curve():
    box = build123d.Box(10, 10, 10) - build123d.Cylinder(3, 10)
    circle = box.edges().filter_by(build123d.GeomType.CIRCLE)[0]
    out = encode_annotations(highlight=[(circle, "orange")])
    (edges,) = out["edges"]
    assert edges["color"] == "orange"
    points = edges["segments"]
    assert len(points) % 6 == 0 and len(points) > 6 * 20
    for i in range(0, len(points), 3):
        assert math.hypot(points[i], points[i + 1]) == pytest.approx(3, abs=1e-3)


def test_highlighted_face_is_a_mesh_with_its_edges():
    face = build123d.Box(10, 10, 10).faces().sort_by(build123d.Axis.Z)[-1]
    out = encode_annotations(highlight=Highlight(face, "#00a0ff", width=8, opacity=0.4))
    (faces,) = out["faces"]
    assert faces["opacity"] == 0.4 and faces["color"] == "#00a0ff"
    assert len(faces["triangles"]) == 6  # two triangles
    assert all(z == pytest.approx(5) for z in faces["vertices"][2::3])
    (edges,) = out["edges"]
    assert edges["width"] == 8 and len(edges["segments"]) == 4 * 6


def test_show_takes_the_annotation_keywords_and_sends_them_with_the_model(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")
    box = build123d.Box(1, 1, 1)
    (_instances, shapes, *_), _mapping = ocp_viewer.show(
        box, dims=[((0, 0, 0), (1, 0, 0))], caption="a box", progress=None
    )
    assert shapes["annotations"]["dims"][0]["text"] == "1.00"
    assert shapes["annotations"]["caption"] == "a box"
    # and the next show does not repeat them
    (_instances, shapes, *_), _mapping = ocp_viewer.show(box, progress=None)
    assert "annotations" not in shapes


def test_show_signature_lists_the_annotation_keywords():
    params = inspect.signature(ocp_viewer.show).parameters
    for name in ("dims", "labels", "highlight", "caption", "scale_bar", "text_scale", "colors"):
        assert name in params


def test_a_single_dimension_as_a_list_of_two_points():
    out = encode_annotations(dims=[(0, 0, 0), (2, 0, 0)])
    assert [d["text"] for d in out["dims"]] == ["2.00"]


# ==============================================================================
# Annotations on moving parts: on=
# ==============================================================================


def _wrist_parts():
    return [
        build123d.Box(10, 10, 2),
        build123d.Pos(30, 0, 5) * build123d.Box(4, 4, 4),
        build123d.Pos(48, 0, 5) * build123d.Box(2, 2, 2),
    ]


def _show_wrist(monkeypatch, **kwargs):
    """The shapes tree of a base, an arm on a joint and a head on the arm, shown with `kwargs`."""
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")
    joints = [
        Joint("pitch", parts="arm", axis=(0, 1, 0), origin=(30, 0, 0), at=0, limits=(-90, 90)),
        Joint("yaw", parent="pitch", parts="head", axis=(0, 0, 1), origin=(48, 0, 0), at=0, limits=(-60, 60)),
    ]
    (_instances, shapes, *_), _mapping = ocp_viewer.show(
        *_wrist_parts(), names=["base", "arm", "head"], joints=joints, progress=None, **kwargs
    )
    return shapes


def test_on_is_kept_for_the_tree_until_the_show():
    out = encode_annotations(
        labels=[Label((0, 0, 0), "arm", on="arm")],
        dims=[Dim((0, 0, 0), (1, 0, 0), on=(None, "arm")), Dim((0, 0, 0), (1, 0, 0), "gap", on="arm")],
    )
    assert out["labels"][0]["_on"] == "arm"
    measured, given = out["dims"]
    # the length as built for a page that does not measure, and the flag for one that does
    assert measured["_on"] == [None, "arm"] and measured["measured"] is True and measured["text"] == "1.00"
    assert given["_on"] == ["arm", "arm"] and "measured" not in given


def test_a_label_on_a_part_is_attached_to_its_leaf(monkeypatch):
    shapes = _show_wrist(monkeypatch, labels=[Label((30, 0, 5), "arm", on="arm"), ((0, 0, 0), "base")])
    attached, fixed = shapes["annotations"]["labels"]
    assert attached == {"at": [30.0, 0.0, 5.0], "text": "arm", "place": "auto", "group": "/Group/arm"}
    assert "group" not in fixed and "_on" not in fixed


def test_a_dimension_s_ends_each_ride_on_their_own_part(monkeypatch):
    shapes = _show_wrist(monkeypatch, dims=[Dim((30, 0, 7), (48, 0, 6), on=("arm", "head"))])
    (dim,) = shapes["annotations"]["dims"]
    assert dim["groups"] == ["/Group/arm", "/Group/head"]
    assert dim["measured"] is True and "_on" not in dim


def test_a_highlight_on_a_part_is_attached_with_its_edges_and_faces(monkeypatch):
    face = _wrist_parts()[1].faces().sort_by(build123d.Axis.Z)[-1]
    shapes = _show_wrist(monkeypatch, highlight=Highlight(face, "red", on="arm"))
    annotations = shapes["annotations"]
    assert [e["group"] for e in annotations["edges"]] == ["/Group/arm"]
    assert [f["group"] for f in annotations["faces"]] == ["/Group/arm"]


def test_on_naming_no_part_is_refused(monkeypatch):
    with pytest.raises(ValueError, match=r"label 'arm': on='amr' names no part"):
        _show_wrist(monkeypatch, labels=[Label((0, 0, 0), "arm", on="amr")])


def test_on_naming_parts_that_move_apart_is_refused(monkeypatch):
    with pytest.raises(ValueError, match=r"move apart: /Group/arm \(joint 'pitch'\), /Group/head \(joint 'yaw'\)"):
        _show_wrist(monkeypatch, labels=[Label((0, 0, 0), "tip", on="[ah]*")])


def test_on_without_joints_takes_the_first_part_it_names(monkeypatch):
    monkeypatch.setenv("OCP_VIEWER_PYTEST", "1")
    (_instances, shapes, *_), _mapping = ocp_viewer.show(
        *_wrist_parts(), names=["base", "arm", "head"], labels=[Label((0, 0, 0), "x", on="[ah]*")], progress=None
    )
    assert shapes["annotations"]["labels"][0]["group"] == "/Group/arm"


@pytest.mark.parametrize("on", [3, "", ("a", "b", "c")])
def test_on_takes_a_name_or_a_pair_for_a_dimension(on):
    with pytest.raises(ValueError, match="on="):
        encode_annotations(dims=[Dim((0, 0, 0), (1, 0, 0), on=on)])


# ==============================================================================
# Live texts and the HUD
# ==============================================================================


def test_a_label_s_text_may_be_a_function_of_joints(monkeypatch):
    shapes = _show_wrist(monkeypatch, labels=[Label((30, 0, 5), lambda pitch: f"{pitch:.0f}°", on="arm")])
    (label,) = shapes["annotations"]["labels"]
    assert label["text"] == "0°"  # as built
    table = label["text_table"]
    assert table["joints"] == ["pitch"] and table["axes"] == [[-90, 90, 257]]
    assert table["values"][0] == "-90°" and table["values"][-1] == "90°"


def test_a_live_text_names_joints_that_exist(monkeypatch):
    with pytest.raises(ValueError, match="reads the joint 'roll', which is not one"):
        _show_wrist(monkeypatch, labels=[Label((0, 0, 0), lambda roll: "x")])


def test_a_live_text_needs_joints():
    with pytest.raises(ValueError, match="show\\(joints=\\) is needed"):
        encode_annotations(labels=[Label((0, 0, 0), lambda pitch: "x")])


def test_a_text_hud_goes_to_its_corner():
    out = encode_annotations(hud=Hud(text="line one\nline two", corner="bottom-left"))
    assert out == {"hud": [{"corner": "bottom-left", "text": "line one\nline two"}]}


def test_an_svg_hud_is_sent_with_its_size():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt"/>'
    (hud,) = encode_annotations(hud=[Hud(svg)])["hud"]
    assert hud["src"].startswith("data:image/svg+xml;base64,")
    # 200 pt is 266.7 screen pixels, under the cap; the height in proportion
    assert hud["width"] == pytest.approx(266.67, abs=0.01) and hud["height"] == pytest.approx(133.33, abs=0.01)


def test_a_large_picture_is_shown_at_most_360_pixels_wide():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 500"/>'
    (hud,) = encode_annotations(hud=[Hud(svg)])["hud"]
    assert hud["width"] == 360 and hud["height"] == 180


def test_a_png_hud_reads_its_size(tmp_path):
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 20, 8, 2, 0, 0, 0))
    path = tmp_path / "plot.png"
    path.write_bytes(png)
    (hud,) = encode_annotations(hud=[Hud(path, width=80)])["hud"]
    assert hud["src"].startswith("data:image/png;base64,") and hud["height"] == 40


def test_a_plot_s_cursor_follows_a_joint(monkeypatch):
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axes = plt.subplots(figsize=(4, 2))
    axes.plot([-90, 90], [0, 10])
    axes.set_xlim(-90, 90)
    axes.set_ylim(0, 10)
    shapes = _show_wrist(monkeypatch, hud=Hud(figure, cursor=("pitch", lambda pitch: (pitch + 90) / 18)))
    plt.close(figure)
    (hud,) = shapes["annotations"]["hud"]
    cursor = hud["cursor"]
    box = axes.get_position()
    assert cursor["joint"] == "pitch" and cursor["range"] == [-90, 90]
    assert cursor["x"] == pytest.approx([box.x0, box.x1])
    # the dot at the curve's bottom at -90 and its top at 90, as fractions from the picture's top
    assert cursor["dot"]["values"][0] == pytest.approx(1 - box.y0, abs=1e-6)
    assert cursor["dot"]["values"][-1] == pytest.approx(1 - box.y1, abs=1e-6)


def test_a_hud_points_at_a_part(monkeypatch):
    shapes = _show_wrist(monkeypatch, hud=Hud(text="the arm", at=(30, 0, 7), on="arm"))
    (hud,) = shapes["annotations"]["hud"]
    assert hud["at"] == [30.0, 0.0, 7.0] and hud["group"] == "/Group/arm"
