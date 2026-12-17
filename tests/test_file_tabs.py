"""File tabs: the viewer opens a 3D file itself, reloads it when it changes, and remembers it.

Against the real server, in-process (see conftest.py). The server shows a file
through `show()` sent to itself, so the canned-data stub must be off here.
"""

import json
import subprocess
import time

import build123d as bd
import orjson
import pytest

import ocp_viewer
from ocp_viewer.server.file_tabs import git_project
from ocp_viewer.server.tabs import file_tab_name, tab_id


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
        assert strip["recent"] == [{"path": str(path), "project": None}], "outside Git: no project"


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


def test_open_file_tabs_and_recent_files_come_back_after_a_restart(standalone, tmp_path):
    path_a = step(tmp_path / "a.step", box("a"))
    path_b = step(tmp_path / "b.step", box("b"))
    first = standalone()
    ocp_viewer.open_file(path_a, port=first.port)
    ocp_viewer.open_file(path_b, port=first.port)
    with first.browser() as page:
        assert "b" in part_names(next_message(page)), "the tab on screen, sent on registering"
        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "close", "id": file_tab_name(path_a)}}))
        nothing_arrives(page)

    second = first.restart()
    assert second.viewer.tabs.names() == [file_tab_name(path_b)]
    assert "b" in second.viewer.tabs.get(file_tab_name(path_b)).scene.messages()[0], "back at once, not read again"
    assert second.viewer.recent == [path_b, path_a]
    with second.browser(tabs=True) as page:
        assert next_message(page)["recent"] == [
            {"path": str(path_b), "project": None},
            {"path": str(path_a), "project": None},
        ]


def test_a_file_that_changed_while_the_viewer_was_stopped_is_read_again(standalone, tmp_path):
    path = step(tmp_path / "bracket.step", box("plate"))
    first = standalone()
    ocp_viewer.open_file(path, port=first.port)
    first.stop()
    step(path, box("plate"), box("rib", 5))

    second = standalone(port=first.port)
    tab = second.viewer.tabs.get(file_tab_name(path))
    assert "rib" not in tab.scene.messages()[0], "what it showed when it stopped"
    second.viewer.files.look()  # sees the change
    second.viewer.files.look()  # and that it stayed: reads it
    assert "rib" in second.viewer.tabs.get(file_tab_name(path)).scene.messages()[0]


def test_an_unchanged_file_is_not_read_again_after_a_restart(standalone, tmp_path):
    path = step(tmp_path / "bracket.step", box("plate"))
    first = standalone()
    ocp_viewer.open_file(path, port=first.port)
    second = first.restart()
    shown = second.viewer.tabs.get(file_tab_name(path)).scene
    second.viewer.files.look()
    second.viewer.files.look()
    assert second.viewer.tabs.get(file_tab_name(path)).scene is shown


def test_a_reopened_file_tab_is_read_again_only_if_its_file_changed_while_it_was_closed(standalone, tmp_path):
    path_a = step(tmp_path / "a.step", box("a"))
    path_b = step(tmp_path / "b.step", box("b"))
    r = standalone()
    ocp_viewer.open_file(path_a, port=r.port)
    ocp_viewer.open_file(path_b, port=r.port)
    with r.browser() as page:
        next_message(page)
        for path in (path_a, path_b):
            page.send("U:" + json.dumps({"command": "tab", "text": {"action": "close", "id": file_tab_name(path)}}))
            r.wait(lambda viewer, path=path: file_tab_name(path) not in viewer.tabs)
    step(path_b, box("b"), box("rib", 5))
    # Kept on disk only, across a restart.
    second = r.restart()
    with second.browser() as page:
        for path in (path_a, path_b):
            page.send("U:" + json.dumps({"command": "tab", "text": {"action": "reopen", "id": file_tab_name(path)}}))
            second.wait(lambda viewer, path=path: file_tab_name(path) in viewer.tabs)
    shown_a = second.viewer.tabs.get(file_tab_name(path_a)).scene
    second.viewer.files.look()
    second.viewer.files.look()
    assert second.viewer.tabs.get(file_tab_name(path_a)).scene is shown_a, "unchanged: not read again"
    assert "rib" in second.viewer.tabs.get(file_tab_name(path_b)).scene.messages()[0]


def test_opening_a_closed_file_tab_s_file_makes_a_fresh_tab_and_drops_the_closed_one(standalone, tmp_path):
    path = step(tmp_path / "a.step", box("a"))
    r = standalone()
    ocp_viewer.open_file(path, port=r.port)
    with r.browser(tabs=True) as page:
        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "close", "id": file_tab_name(path)}}))
        r.wait(lambda viewer: file_tab_name(path) not in viewer.tabs)
        ocp_viewer.open_file(path, port=r.port)
        with r.viewer.scene_lock:
            assert r.viewer.store.closed_tabs() == []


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


# --- projects ---------------------------------------------------------------


def git_repo(folder):
    """A Git repository with one commit, as a worktree needs."""
    folder.mkdir(parents=True)
    git = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "start"], check=True)
    return folder


def select(page, name):
    page.send("U:" + json.dumps({"command": "tab", "text": {"action": "select", "id": name}}))


def test_a_files_project_is_its_git_repository_and_a_worktrees_its_main_checkout(tmp_path):
    lamp = git_repo(tmp_path / "lamp")
    (lamp / "cad").mkdir()
    subprocess.run(["git", "-C", str(lamp), "worktree", "add", "-q", str(tmp_path / "lamp-wt")], check=True)
    assert git_project(lamp / "cad" / "assembly.step") == "lamp"
    assert git_project(tmp_path / "lamp-wt" / "assembly.step") == "lamp", "a tab inside its project, not one of its own"
    assert git_project(tmp_path / "loose.step") is None
    assert git_project(tmp_path / "nowhere" / "gone.step") is None


def test_a_file_tab_and_its_recent_entry_carry_the_project(standalone, tmp_path):
    r = standalone()
    path = step(git_repo(tmp_path / "lamp") / "a.step", box("a"))
    with r.browser() as page:
        ocp_viewer.open_file(path, port=r.port)
        next_message(page)
        nothing_arrives(page)
        strip = page.tabs[-1]
        assert strip["tabs"][0]["project"] == "lamp"
        assert strip["projects"][0]["label"] == "lamp"
        assert strip["recent"] == [{"path": str(path), "project": "lamp"}]


def test_a_reload_off_screen_marks_the_tab_changed_until_it_is_shown(standalone, tmp_path):
    r = standalone()
    path = step(tmp_path / "a.step", box("first"))
    with r.browser() as page:
        ocp_viewer.open_file(path, port=r.port)
        next_message(page)
        ocp_viewer.show(box("other"), scene="agent", port=r.port, progress=None)
        next_message(page)
        step(path, box("second"))
        r.viewer.files.look()
        r.viewer.files.look()
        nothing_arrives(page)
        assert r.viewer.tabs.get(file_tab_name(path)).changed
        assert page.tabs[-1]["tabs"][0]["changed"]
        select(page, file_tab_name(path))
        next_message(page)
        assert not r.viewer.tabs.get(file_tab_name(path)).changed


def test_python_opens_a_file_of_another_project_off_screen_and_the_page_on_screen(standalone, tmp_path):
    r = standalone()
    path = step(git_repo(tmp_path / "lamp") / "a.step", box("a"))
    other = step(tmp_path / "lamp" / "b.step", box("b"))
    with r.browser() as page:
        ocp_viewer.show(box("trolley"), scene="main", project="trolley", port=r.port, progress=None)
        next_message(page)
        ocp_viewer.open_file(path, port=r.port)
        nothing_arrives(page)
        assert r.viewer.tabs.active == tab_id("trolley", "main"), "an agent's open does not pull Felix away"
        assert r.viewer.tabs.get(file_tab_name(path)).changed
        ocp_viewer.open_file(path, port=r.port)  # open already: still not switched to
        nothing_arrives(page)
        assert r.viewer.tabs.active == tab_id("trolley", "main")

        page.send("U:" + json.dumps({"command": "tab", "text": {"action": "open", "path": str(other)}}))
        assert "b" in part_names(next_message(page)), "Felix's own open goes on screen"
        assert r.viewer.tabs.active == file_tab_name(other)
        ocp_viewer.open_file(path, port=r.port)  # now within the project on screen
        assert "a" in part_names(next_message(page))


def test_an_older_viewer_s_open_files_are_taken_over_once_and_not_marked_changed(standalone, tmp_path, state_dir):
    """A viewer before tabs were kept on disk kept a list of its open files and recent files per port."""
    path_a = step(tmp_path / "a.step", box("a"))
    path_b = step(tmp_path / "b.step", box("b"))
    path_c = tmp_path / "c.step"
    r = standalone()
    state_dir.mkdir()
    old_state_file = state_dir / f"tabs-{r.port}.json"
    old_state_file.write_text(json.dumps({"open": [str(path_a), str(path_b)], "recent": [str(path_c)]}))
    r.viewer.files.start()
    r.wait(lambda v: file_tab_name(path_b) in v.tabs and v.tabs.get(file_tab_name(path_b)).scene.messages(), 30)
    r.viewer.files.stop()
    assert r.viewer.tabs.active == file_tab_name(path_a)
    assert not r.viewer.tabs.get(file_tab_name(path_b)).changed
    assert not old_state_file.exists(), "taken over once"

    second = r.restart()
    second.viewer.files.start()
    assert second.viewer.tabs.names() == [file_tab_name(path_a), file_tab_name(path_b)]
    assert path_c in second.viewer.recent
    second.viewer.files.stop()
