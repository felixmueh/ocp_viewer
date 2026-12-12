"""File tabs: the viewer opens a 3D file itself, reloads it when it changes, and remembers it.

Against the real server, in-process (see conftest.py). The server shows a file
through `show()` sent to itself, so the canned-data stub must be off here.
"""

import json
import time

import build123d as bd
import orjson
import pytest

import ocp_viewer
from ocp_viewer.server.tabs import file_tab_name


@pytest.fixture(autouse=True)
def real_show(monkeypatch):
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)


def step(path, *shapes):
    for i, shape in enumerate(shapes):
        shape.label = shape.label or f"part{i}"
    bd.export_step(bd.Compound(children=list(shapes), label=path.stem), str(path))
    return path


def box(name, size=10):
    b = bd.Box(size, size, size)
    b.label = name
    b.color = bd.Color("orange")
    return b


def next_message(page, timeout=20):
    return orjson.loads(page.recv(timeout=timeout))


def part_names(message):
    names = []

    def walk(node):
        names.append(node["name"])
        for child in node.get("parts", []):
            walk(child)

    walk(message["data"]["shapes"])
    return names


def nothing_arrives(page, seconds=0.5):
    with pytest.raises(TimeoutError):
        page.recv(timeout=seconds)


def test_open_file_shows_a_step_in_a_tab_titled_with_its_path(standalone, tmp_path):
    r = standalone()
    path = step(tmp_path / "bracket.step", box("plate"), box("rib", 5))
    with r.browser() as page:
        ocp_viewer.open_file(path, port=r.port)
        names = part_names(next_message(page))
        assert "plate" in names and "rib" in names
        nothing_arrives(page)
        strip = page.tabs[-1]
        assert strip["active"] == file_tab_name(path)
        assert strip["tabs"][0]["kind"] == "file"
        assert strip["tabs"][0]["label"] == "bracket.step"
        assert strip["title"] == str(path), "the full path, for Copy for agent"
        assert strip["recent"] == [str(path)]


def test_a_file_that_cannot_be_read_says_why_and_opens_no_tab(standalone, tmp_path):
    r = standalone()
    with pytest.raises(RuntimeError, match="no such file"):
        ocp_viewer.open_file(tmp_path / "missing.step", port=r.port)
    (tmp_path / "notes.txt").write_text("hello")
    with pytest.raises(RuntimeError, match="not a 3D file"):
        ocp_viewer.open_file(tmp_path / "notes.txt", port=r.port)
    assert len(r.viewer.tabs) == 0


def test_the_page_opens_a_file_and_hears_why_one_does_not_open(standalone, tmp_path):
    r = standalone()
    path = step(tmp_path / "a.step", box("a"))
    with r.browser() as page:
        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "open", "path": str(path)}}))
        assert "a" in part_names(next_message(page))
        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "open", "path": "/nowhere.step"}}))
        nothing_arrives(page, 2)
        # Any strip after the failure; the first open's own strip may come later.
        assert any("no such file" in (strip["notice"] or "") for strip in page.tabs)


def test_a_changed_file_is_reloaded_without_switching_to_its_tab(standalone, tmp_path):
    r = standalone()
    path = step(tmp_path / "a.step", box("first"))
    with r.browser() as page:
        ocp_viewer.open_file(path, port=r.port)
        next_message(page)
        ocp_viewer.show(box("other"), scene="agent", port=r.port, progress=None)
        next_message(page)
        step(path, box("second"))
        r.viewer.files.look()  # seen changed
        nothing_arrives(page)
        r.viewer.files.look()  # unchanged since: complete, reloaded
        nothing_arrives(page)
        assert r.viewer.tabs.active == "agent", "the reload stays off screen"
        tab = r.viewer.tabs.get(file_tab_name(path))
        assert "second" in tab.scene.messages()[0]
        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "select", "id": file_tab_name(path)}}))
        assert "second" in part_names(next_message(page))


def test_a_file_that_goes_away_keeps_its_scene_and_says_so(standalone, tmp_path):
    r = standalone()
    path = step(tmp_path / "a.step", box("first"))
    ocp_viewer.open_file(path, port=r.port)
    path.unlink()
    r.viewer.files.look()
    tab = r.viewer.tabs.get(file_tab_name(path))
    assert "gone" in tab.error
    assert tab.scene.messages(), "the last scene stays"
    step(path, box("back"))
    r.viewer.files.look()
    r.viewer.files.look()
    assert tab.error is None
    assert "back" in tab.scene.messages()[0]


def test_open_file_tabs_and_recent_files_come_back_after_a_restart(standalone, tmp_path, state_dir):
    path_a = step(tmp_path / "a.step", box("a"))
    path_b = step(tmp_path / "b.step", box("b"))
    first = standalone(port=0)
    ocp_viewer.open_file(path_a, port=first.port)
    ocp_viewer.open_file(path_b, port=first.port)
    with first.browser() as page:
        assert "b" in part_names(next_message(page)), "the tab on screen, sent on registering"
        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "close", "id": file_tab_name(path_a)}}))
        nothing_arrives(page)
    saved = json.loads((state_dir / f"tabs-{first.port}.json").read_text())
    assert saved == {"open": [str(path_b)], "recent": [str(path_b), str(path_a)]}

    # A restarted viewer is on the same port as before; this one is on
    # another, so it is handed the first one's state under its own port.
    second = standalone()
    (state_dir / f"tabs-{second.port}.json").write_text(json.dumps(saved))
    second.viewer.files.start()
    second.wait(lambda v: file_tab_name(path_b) in v.tabs and v.tabs.get(file_tab_name(path_b)).scene.messages(), 30)
    assert second.viewer.tabs.names() == [file_tab_name(path_b)]
    assert second.viewer.recent == [path_b, path_a]
    second.viewer.files.stop()


@pytest.mark.parametrize("suffix", [".stl", ".glb"])
def test_mesh_files_open_too(standalone, tmp_path, suffix):
    r = standalone()
    path = tmp_path / f"part{suffix}"
    if suffix == ".stl":
        bd.export_stl(box("part"), str(path))
    else:
        bd.export_gltf(box("part"), str(path), binary=True)
    with r.browser() as page:
        ocp_viewer.open_file(path, port=r.port)
        assert "part" in part_names(next_message(page))


def test_the_command_line_opens_a_file_in_a_running_viewer(standalone, tmp_path):
    from click.testing import CliRunner

    from ocp_viewer import __main__ as cli

    r = standalone()
    path = step(tmp_path / "a.step", box("a"))
    result = CliRunner().invoke(cli.main, ["--open", str(path), "--port", str(r.port)])
    assert result.exit_code == 0, result.output
    assert r.viewer.tabs.active == file_tab_name(path)
    result = CliRunner().invoke(cli.main, ["--open", str(tmp_path / "gone.step"), "--port", str(r.port)])
    assert result.exit_code != 0
    assert "no such file" in result.output
