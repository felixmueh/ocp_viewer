"""Tab links: `/go?project=…&tab=…` and `/go?file=…` get Felix to a tab, open or closed.

Against the real server, in-process (see conftest.py), over plain HTTP as a
browser following the link asks, with a fake page registered as the viewer
page registers itself.
"""

import http.client
import json
import re
from urllib.parse import urlencode

import orjson
import pytest
from ocp_viewer_core.backend import ViewerBackend

from ocp_viewer.server.tabs import file_tab_name, tab_id


@pytest.fixture(autouse=True)
def backend_loads(monkeypatch):
    """The models every viewer's backend is given, recorded instead of loaded."""
    loads = []
    monkeypatch.setattr(ViewerBackend, "handle_event", lambda _backend, message, _kind: loads.append(message))
    return loads


def model(name, scene=None, project=None):
    """A model message as `show()` sends it, into the tab `scene` of `project`."""
    shapes = {"parts": [{"name": name}], "bb": {}}
    if scene is not None:
        shapes["scene"] = scene
    if project is not None:
        shapes["project"] = project
    return {
        "data": {"instances": [], "shapes": shapes},
        "type": "data",
        "config": {"resetCamera": "reset", "_splash": False},
        "count": 1,
    }


def part_name(message):
    return message["data"]["shapes"]["parts"][0]["name"]


def show(r, name, **shapes):
    r.python("D", model(name, **shapes))


def tab_action(page, action, **fields):
    page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": action, **fields}}).decode())


def next_tabs(page):
    """The next `tabs` message, skipping scenes."""
    while True:
        message = orjson.loads(page.recv(timeout=5))
        if message.get("type") == "tabs":
            return message


def next_scene(page):
    """The next scene message, skipping `tabs` messages."""
    while True:
        message = orjson.loads(page.recv(timeout=5))
        if message.get("type") != "tabs":
            return message


def drain(page, seconds=0.2):
    """Whatever the page has been sent and not read yet, decoded, once nothing more arrives."""
    messages = []
    while True:
        try:
            messages.append(orjson.loads(page.recv(timeout=seconds)))
        except TimeoutError:
            return messages


def get(r, path, **query):
    """A GET as a browser sends it for a link: (status, headers, body text); redirects are not followed."""
    connection = http.client.HTTPConnection("127.0.0.1", r.port, timeout=30)
    try:
        connection.request("GET", f"{path}?{urlencode(query)}" if query else path, headers={"Host": f"127.0.0.1:{r.port}"})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode("utf-8")
    finally:
        connection.close()


LAMP_MAIN = tab_id("lamp", "main")
LAMP_SHADE = tab_id("lamp", "shade")


def test_go_puts_an_open_tab_on_screen_and_answers_with_a_page_that_closes_itself(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    with r.browser(tabs=True) as page:
        drain(page)
        status, _headers, body = get(r, "/go", project="lamp", tab="main")
        assert part_name(next_scene(page)) == "M"
        assert next_tabs(page)["active"] == LAMP_MAIN
    assert status == 200
    assert "window.close()" in body
    assert "shown in your viewer; you can close this tab" in body.lower()


def test_go_reopens_a_closed_tab(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    with r.browser(tabs=True) as page:
        drain(page)
        tab_action(page, "close", id=LAMP_MAIN)
        r.wait(lambda viewer: LAMP_MAIN not in viewer.tabs)
        drain(page)
        status, _headers, _body = get(r, "/go", project="lamp", tab="main")
        assert part_name(next_scene(page)) == "M"
        tabs = next_tabs(page)
    assert status == 200
    assert tabs["active"] == LAMP_MAIN
    assert tabs["closed"] == []


def test_a_link_without_a_project_is_for_the_project_none(standalone):
    r = standalone()
    show(r, "A", scene="a")
    show(r, "B", scene="b")
    with r.browser(tabs=True) as page:
        drain(page)
        get(r, "/go", tab="a")
        assert part_name(next_scene(page)) == "A"
    assert r.viewer.tabs.active == tab_id(None, "a")


def test_a_tab_that_is_gone_is_named_and_nothing_changes_on_screen(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    with r.browser(tabs=True) as page:
        drain(page)
        status, _headers, body = get(r, "/go", project="lamp", tab="lid")
        assert drain(page) == [], "the page is sent nothing"
    assert status == 404
    assert "window.close" not in body
    assert "“lid” in project lamp" in body
    assert r.viewer.tabs.active == LAMP_SHADE


def test_a_link_naming_no_tab_is_a_bad_request(standalone):
    r = standalone()
    status, _headers, body = get(r, "/go", project="lamp")
    assert status == 400
    assert "?project=…&amp;tab=…" in body


def test_with_no_page_go_redirects_to_the_viewer_page_which_shows_the_tab(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    status, headers, _body = get(r, "/go", project="lamp", tab="main")
    assert (status, headers["Location"]) == (302, "/viewer")
    with r.browser(tabs=True) as page:
        assert next_tabs(page)["active"] == LAMP_MAIN
        assert part_name(next_scene(page)) == "M"


# --- the viewer page, opened with a link's query ------------------------------


def test_the_viewer_page_opened_with_a_tab_s_query_shows_the_tab(standalone):
    r = standalone()
    show(r, "M", scene="main", project="lamp")
    show(r, "S", scene="shade", project="lamp")
    status, _headers, body = get(r, "/viewer", project="lamp", tab="main")
    assert status == 200
    assert "let linkNotice = null;" in body
    with r.browser(tabs=True) as page:
        assert next_tabs(page)["active"] == LAMP_MAIN
        assert part_name(next_scene(page)) == "M"


def test_the_viewer_page_opened_with_a_gone_tab_s_query_says_so(standalone):
    r = standalone()
    show(r, "S", scene="shade", project="lamp")
    status, _headers, body = get(r, "/viewer", project="lamp", tab="</script>lid")
    assert status == 200
    notice = re.search(r"let linkNotice = (.*);", body).group(1)
    assert "</" not in notice, "a name from the address cannot end the script"
    assert "“</script>lid” in project lamp" in json.loads(notice)
    assert r.viewer.tabs.active == LAMP_SHADE


# --- file tabs ----------------------------------------------------------------
#
# The server shows a file through `show()` sent to itself, so the canned-data
# stub must be off for these.


@pytest.fixture
def real_show(monkeypatch):
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)


def step(path, name):
    import build123d as bd

    box = bd.Box(10, 10, 10)
    box.label = name
    bd.export_step(bd.Compound(children=[box], label=path.stem), str(path))
    return path


def shows_part(message, name):
    return name in orjson.dumps(message["data"]["shapes"]).decode()


@pytest.mark.usefixtures("real_show")
def test_go_puts_a_file_tab_on_screen_reopens_it_and_opens_its_file_if_neither(standalone, tmp_path):
    import ocp_viewer

    path_a = step(tmp_path / "a.step", "part_a")
    path_b = step(tmp_path / "b.step", "part_b")
    r = standalone()
    ocp_viewer.open_file(path_a, port=r.port)
    show(r, "S", scene="shade")
    with r.browser(tabs=True) as page:
        drain(page)
        # Open, off screen.
        assert get(r, "/go", file=str(path_a))[0] == 200
        assert shows_part(next_scene(page), "part_a")

        # Closed.
        tab_action(page, "close", id=file_tab_name(path_a))
        r.wait(lambda viewer: file_tab_name(path_a) not in viewer.tabs)
        drain(page)
        assert get(r, "/go", file=str(path_a))[0] == 200
        assert shows_part(next_scene(page), "part_a")
        with r.viewer.scene_lock:
            assert r.viewer.store.closed_tabs() == []

        # Neither: read from its path.
        assert get(r, "/go", file=str(path_b))[0] == 200
        assert shows_part(next_scene(page), "part_b")
    assert r.viewer.tabs.active == file_tab_name(path_b)


@pytest.mark.usefixtures("real_show")
def test_a_file_that_cannot_be_opened_is_named_and_nothing_changes_on_screen(standalone, tmp_path):
    r = standalone()
    show(r, "S", scene="shade")
    missing = tmp_path / "missing.step"
    with r.browser(tabs=True) as page:
        drain(page)
        status, _headers, body = get(r, "/go", file=str(missing))
        assert [message for message in drain(page) if message.get("type") != "tabs"] == []
    assert status == 404
    assert str(missing) in body
    assert r.viewer.tabs.names() == [tab_id(None, "shade")]


def test_a_file_link_names_its_file_by_an_absolute_path(standalone):
    r = standalone()
    status, _headers, body = get(r, "/go", file="parts/a.step")
    assert status == 400
    assert "absolute path" in body
