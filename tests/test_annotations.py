"""Annotations: what `show` sends for dimensions, labels and highlights."""

import inspect
import math

import pytest

import ocp_viewer
from ocp_viewer import Dim, Highlight, Label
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
    assert leaders == [None, [40.0, 40.0], [10.0, -5.0], [1.0, 2.0, 3.0]]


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
