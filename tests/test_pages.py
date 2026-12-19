"""`respond`: the page, the files it loads, the redirect - and nothing else."""

import json
import re

import pytest
from websockets.datastructures import Headers
from websockets.http11 import Request

from ocp_viewer.server import pages
from ocp_viewer.server.viewer import Viewer


def request(path, **headers):
    return Request(path, Headers(list({"Host": "127.0.0.1:3939", **headers}.items())))


def rendered(viewer, **headers):
    response = pages.respond(viewer, request("/viewer", **headers))
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/html; charset=utf-8"
    return response.body.decode("utf-8")


def test_a_websocket_upgrade_is_not_answered_here():
    assert pages.respond(Viewer({}), request("/", Upgrade="websocket")) is None


# --- who may open the websocket ------------------------------------------


def upgrade(viewer, **headers):
    return pages.respond(viewer, request("/", Upgrade="websocket", **headers))


def test_an_upgrade_without_an_origin_runs():
    # Python's clients send no Origin; only a browser does.
    assert upgrade(Viewer({})) is None


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:3939", "localhost:3939", "[::1]:3939", "localhost:4000", "localhost"],
)
def test_the_page_may_upgrade_from_where_it_was_loaded(host):
    # localhost:4000 is the page behind `ssh -L 4000:localhost:3939`; a Host
    # without a port is the page on the scheme's default port.
    assert upgrade(Viewer({}), Host=host, Origin=f"http://{host}") is None


@pytest.mark.parametrize(
    "origin",
    ["https://evil.example", "http://127.0.0.1:3940", "http://localhost:3939", "null"],
)
def test_a_page_from_another_origin_may_not_upgrade(origin):
    response = upgrade(Viewer({}), Origin=origin)
    assert response.status_code == 403


def test_a_loopback_server_refuses_a_page_that_reached_it_by_another_name():
    # DNS rebinding: evil.example answered with 127.0.0.1, so its page is
    # same-origin with itself and only the name gives it away.
    response = upgrade(
        Viewer({}), Host="evil.example:3939", Origin="http://evil.example:3939"
    )
    assert response.status_code == 403


def test_a_server_the_user_exposed_takes_any_name_but_not_another_origin():
    exposed = Viewer({"host": "0.0.0.0"})
    assert upgrade(exposed, Host="cad.local:3939", Origin="http://cad.local:3939") is None
    assert upgrade(exposed, Host="cad.local:3939", Origin="https://evil.example").status_code == 403


def test_root_redirects_to_the_page():
    response = pages.respond(Viewer({}), request("/"))
    assert (response.status_code, response.headers["Location"]) == (302, "/viewer")


def test_the_page_carries_the_settings_as_json_literals(config_file):
    viewer = Viewer({"theme": "dark", "tree_width": 333, "no_glass": True, "no_tools": True, "up": "Y", "control": "orbit"})
    page = rendered(viewer)
    assert 'theme: "dark"' in page
    assert "treeWidth: 333" in page
    assert "glass: false" in page
    assert "tools: false" in page
    assert 'up: "Y"' in page
    assert 'control: "orbit"' in page
    keymap = re.search(r"keymap: (\{.*\})", page).group(1)
    assert json.loads(keymap) == viewer.config["modifier_keys"]
    assert "$" not in page, "every placeholder was filled"


def test_the_page_dials_back_where_the_browser_reached_the_server():
    assert 'new Comms("cad.local", "8080", undefined, ' in rendered(Viewer({}), Host="cad.local:8080")
    # Behind a proxy or on port 80 the Host header has no port; comms.js reads
    # an empty port as the scheme's default.
    assert 'new Comms("cad.local", "", undefined, ' in rendered(Viewer({}), Host="cad.local")


def test_the_reconnect_limit_is_rendered_when_given_and_left_to_the_page_otherwise():
    assert 'new Comms("127.0.0.1", "3939", 7, ' in rendered(Viewer({"max_reconnect_attempts": 7}))
    assert 'new Comms("127.0.0.1", "3939", -1, ' in rendered(Viewer({"max_reconnect_attempts": -1}))
    assert 'new Comms("127.0.0.1", "3939", undefined, ' in rendered(Viewer({}))


def test_the_tab_title_is_the_given_one_escaped_or_the_default():
    assert "<title>OCP Viewer</title>" in rendered(Viewer({}))
    assert "<title>caro_tisch</title>" in rendered(Viewer({"title": "caro_tisch"}))
    assert "<title>a &lt;b&gt; &amp; c</title>" in rendered(Viewer({"title": "a <b> & c"}))


def test_a_query_string_does_not_change_the_route():
    assert pages.respond(Viewer({}), request("/viewer?x=1")).status_code == 200


@pytest.mark.parametrize(
    "name, content_type, start",
    [
        ("js/comms.js", "text/javascript", b"/*\n * The page's websocket"),
        ("js/ocp-viewer-core/index.js", "text/javascript", None),
        ("js/three-cad-viewer.esm.js", "text/javascript", None),
        ("css/three-cad-viewer.css", "text/css", None),
        ("icon/ocp-eye.png", "image/png", b"\x89PNG"),
    ],
)
def test_the_files_the_page_loads_are_served_with_their_types(name, content_type, start):
    response = pages.respond(Viewer({}), request(f"/static/{name}"))
    assert response.status_code == 200
    assert response.headers["Content-Type"] == content_type
    assert response.headers["Content-Length"] == str(len(response.body))
    assert response.headers["Cache-Control"] == "no-cache"
    assert response.body == (pages.STATIC / name).read_bytes()
    if start is not None:
        assert response.body.startswith(start)


@pytest.mark.parametrize(
    "path",
    ["/static/../pyproject.toml", "/static/../../README.md", "/static/js/missing.js", "/static/", "/nope", "/viewer/extra"],
)
def test_anything_else_is_not_found(path):
    response = pages.respond(Viewer({}), request(path))
    assert response.status_code == 404
    assert response.headers["Connection"] == "close"


def test_a_placeholder_the_page_names_and_the_server_does_not_fill_is_an_error(monkeypatch, tmp_path):
    broken = tmp_path / "viewer.html"
    broken.write_text("<script>const x = $no_such_value;</script>")
    monkeypatch.setattr(pages, "TEMPLATE", broken)
    with pytest.raises(KeyError):
        pages.respond(Viewer({}), request("/viewer"))


def test_the_copied_in_files_are_named_when_absent(monkeypatch, tmp_path):
    assert pages.missing_assets() == []
    monkeypatch.setattr(pages, "STATIC", tmp_path)
    assert pages.missing_assets() == list(pages.COPIED_IN)


def test_a_server_without_them_says_so_at_start(monkeypatch, tmp_path, capsys):
    from ocp_viewer.server import create_server

    monkeypatch.setattr(pages, "STATIC", tmp_path)
    _viewer, server = create_server({"host": "127.0.0.1", "port": 0})
    # The server is bound but never run, and since websockets 17 `shutdown()`
    # waits for `serve_forever` to return - which it never entered. Closing the
    # listening socket is all a server that never served needs.
    server.socket.close()
    out = capsys.readouterr().out
    assert "cannot load" in out
    assert "js/three-cad-viewer.esm.js" in out
    assert "make assets" in out
