"""Recipe links: a tab link that says where its scene comes from is built when the viewer does not hold the tab.

Against the real server, in-process (see conftest.py), over plain HTTP as a
browser following the link asks. The builder is a stand-in for ocpview.py: a
script that records how it was run and shows a model in this viewer, in the
tab ocpview would name.
"""

import http.client
import json
import os
import time
from urllib.parse import urlencode

import pytest
from ocp_viewer_core.backend import ViewerBackend

from ocp_viewer.server.tabs import tab_id

BUILDER = '''
import json, os, re, sys
from websockets.sync.client import connect

args = sys.argv[1:]
cwd = os.getcwd()
with open(os.environ["RECIPE_TEST_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "cwd": cwd, "port": os.environ.get("OCPVIEW_LIVE_PORT")}) + "\\n")
if os.environ.get("RECIPE_TEST_FAILS"):
    print("ocpview: no function exploded in shade")
    sys.exit(1)

# The tab as ocpview names it: the worktree's name in front, "main" without --tab in the main checkout.
tab = next((a[len("--tab="):] for a in args if a.startswith("--tab=")), None)
worktree = re.search(r"/\\.worktrees/([^/]+)", cwd)
if worktree:
    scene = f"{worktree.group(1)}: {tab}" if tab else worktree.group(1)
else:
    scene = tab or "main"
scene = os.environ.get("RECIPE_TEST_SHOWS", scene)
model = {
    "data": {"instances": [], "shapes": {"parts": [{"name": args[0]}], "bb": {}, "scene": scene, "project": "lamp"}},
    "type": "data",
    "config": {"resetCamera": "reset", "_splash": False},
    "count": 1,
}
with connect(f"ws://127.0.0.1:{os.environ['OCPVIEW_LIVE_PORT']}", close_timeout=0.05, max_size=None) as ws:
    ws.send(b"D:" + json.dumps(model).encode())
print("live viewer, tab", scene)
'''


@pytest.fixture(autouse=True)
def backend_loads(monkeypatch):
    """The models every viewer's backend is given, recorded instead of loaded."""
    monkeypatch.setattr(ViewerBackend, "handle_event", lambda _backend, _message, _kind: None)


@pytest.fixture
def projects(tmp_path):
    """A projects folder with the project `lamp`: a main checkout and the worktree `wide`, each with cad/shade.py."""
    root = tmp_path / "projects"
    for checkout in (root / "lamp", root / "lamp" / ".worktrees" / "wide"):
        (checkout / "cad").mkdir(parents=True)
        (checkout / "cad" / "shade.py").write_text("def exploded():\n    return []\n")
    return root


@pytest.fixture
def builds(tmp_path, monkeypatch):
    """The runs of the stand-in builder so far, as a function: [{"args", "cwd", "port"}]."""
    log = tmp_path / "builds.jsonl"
    monkeypatch.setenv("RECIPE_TEST_LOG", str(log))
    return lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


@pytest.fixture
def lamp_viewer(standalone, projects, tmp_path, builds):
    """A viewer that builds from `projects` with the stand-in builder."""
    builder = tmp_path / "ocpview.py"
    builder.write_text(BUILDER)
    return standalone(projects=str(projects), ocpview=str(builder))


def get(r, path="/go", headers=None, **query):
    """A GET as a browser sends it for a link: (status, headers, body text); redirects are not followed."""
    connection = http.client.HTTPConnection("127.0.0.1", r.port, timeout=30)
    try:
        connection.request("GET", f"{path}?{urlencode(query)}", headers={"Host": f"127.0.0.1:{r.port}", **(headers or {})})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode("utf-8")
    finally:
        connection.close()


def follow(r, timeout=10, **query):
    """Follow a link as its waiting page does: ask again until the answer is no longer "building"."""
    deadline = time.time() + timeout
    while True:
        status, headers, body = get(r, **query)
        if status != 202:
            return status, headers, body
        assert time.time() < deadline, "the build never finished"
        time.sleep(0.05)


SHADE = {"project": "lamp", "tab": "shade", "from": "cad/shade:exploded"}


def test_a_tab_the_viewer_holds_is_shown_without_building(lamp_viewer, builds):
    r = lamp_viewer
    r.python("D", {"data": {"instances": [], "shapes": {"parts": [{"name": "S"}], "bb": {}, "scene": "shade", "project": "lamp"}},
                   "type": "data", "config": {"resetCamera": "reset", "_splash": False}, "count": 1})
    r.wait(lambda viewer: tab_id("lamp", "shade") in viewer.tabs)
    with r.browser():
        status, _headers, body = get(r, **SHADE)
    assert status == 200
    assert "shown in your viewer" in body
    assert builds() == []


def test_a_tab_the_viewer_does_not_hold_is_built_from_its_recipe(lamp_viewer, builds, projects):
    r = lamp_viewer
    with r.browser():
        status, headers, body = get(r, **SHADE, transparent="glass*")
        assert status == 202
        assert "Building “shade” in project lamp from cad/shade:exploded" in body
        assert headers["Refresh"].startswith("1"), "the page asks again by itself"

        status, _headers, body = follow(r, **SHADE, transparent="glass*")
    assert status == 200
    assert "shown in your viewer" in body
    assert r.viewer.tabs.active == tab_id("lamp", "shade")
    assert builds() == [
        {
            "args": ["shade:exploded", "--live", "--tab=shade", "--transparent=glass*"],
            "cwd": str(projects / "lamp" / "cad"),
            "port": str(r.port),
        }
    ]


def test_a_link_followed_twice_while_it_builds_builds_once(lamp_viewer, builds):
    r = lamp_viewer
    with r.browser():
        assert get(r, **SHADE)[0] == 202
        get(r, **SHADE)
        assert follow(r, **SHADE)[0] == 200
    assert len(builds()) == 1


def test_a_worktree_s_scene_is_built_in_the_worktree_under_its_own_tab_name(lamp_viewer, builds, projects):
    r = lamp_viewer
    link = {"project": "lamp", "worktree": "wide", "tab": "wide: shade", "from": "cad/shade"}
    with r.browser():
        assert follow(r, **link)[0] == 200
    assert r.viewer.tabs.active == tab_id("lamp", "wide: shade")
    assert builds()[0]["cwd"] == str(projects / "lamp" / ".worktrees" / "wide" / "cad")
    assert builds()[0]["args"] == ["shade", "--live", "--tab=shade"]


def test_the_default_tabs_take_no_tab_option(lamp_viewer, builds):
    r = lamp_viewer
    with r.browser():
        assert follow(r, project="lamp", tab="main", **{"from": "cad/shade"})[0] == 200
        assert follow(r, project="lamp", worktree="wide", tab="wide", **{"from": "cad/shade"})[0] == 200
    assert [build["args"] for build in builds()] == [["shade", "--live"], ["shade", "--live"]]


def test_a_3d_file_is_a_scene_too(lamp_viewer, builds, projects):
    r = lamp_viewer
    (projects / "lamp" / "cad" / "out").mkdir()
    (projects / "lamp" / "cad" / "out" / "body.glb").write_bytes(b"glTF")
    with r.browser():
        assert follow(r, project="lamp", tab="body", **{"from": "cad/out/body.glb"})[0] == 200
    assert builds()[0]["cwd"] == str(projects / "lamp" / "cad" / "out")
    assert builds()[0]["args"] == ["body.glb", "--live", "--tab=body"]


def test_only_scene_options_reach_the_builder(lamp_viewer, builds):
    r = lamp_viewer
    with r.browser():
        follow(r, **SHADE, cut="y=0", pose="pitch=30,yaw=-20", out="/tmp/x.png", o="/tmp/x.png", **{"stop-live": "1"})
    assert builds()[0]["args"] == ["shade:exploded", "--live", "--tab=shade", "--cut=y=0", "--pose=pitch=30,yaw=-20"]


def test_a_failed_build_says_why_and_the_next_click_tries_again(lamp_viewer, builds, monkeypatch):
    r = lamp_viewer
    monkeypatch.setenv("RECIPE_TEST_FAILS", "1")
    with r.browser():
        status, headers, body = follow(r, **SHADE)
        assert status == 500
        assert "no function exploded in shade" in body
        assert "Refresh" not in headers, "a failure is not retried by the page itself"
        assert get(r, **SHADE)[0] == 202
        follow(r, **SHADE)
    assert len(builds()) == 2
    assert r.viewer.tabs.names() == []


def test_a_build_that_shows_another_tab_is_a_failure(lamp_viewer, monkeypatch):
    r = lamp_viewer
    monkeypatch.setenv("RECIPE_TEST_SHOWS", "lid")
    with r.browser():
        status, _headers, body = follow(r, **SHADE)
    assert status == 500
    assert "“shade” in project lamp" in body


@pytest.mark.parametrize(
    ("link", "status", "says"),
    [
        ({"project": "lamp", "tab": "shade", "from": "../lamp/cad/shade"}, 400, "from the checkout"),
        ({"project": "lamp", "tab": "shade", "from": "cad/.hidden/shade"}, 400, "from the checkout"),
        ({"project": "lamp", "tab": "shade", "from": "/etc/shade"}, 400, "from the checkout"),
        ({"project": "lamp", "tab": "shade", "from": "cad/shade;rm"}, 400, "a module"),
        ({"project": "lamp", "tab": "shade", "from": "cad/--stop-live"}, 400, "a module"),
        ({"project": "../lamp", "tab": "shade", "from": "cad/shade"}, 400, "project"),
        ({"tab": "shade", "from": "cad/shade"}, 400, "project"),
        ({"project": "lamp", "worktree": "wide", "tab": "shade", "from": "cad/shade"}, 400, "wide: "),
        ({"project": "desk", "tab": "shade", "from": "cad/shade"}, 404, "no project desk"),
        ({"project": "lamp", "worktree": "tall", "tab": "tall: shade", "from": "cad/shade"}, 404, "no worktree tall"),
        ({"project": "lamp", "tab": "shade", "from": "cad/lid:exploded"}, 404, "cad/lid.py"),
        ({"project": "lamp", "tab": "shade", "from": "cad/out/body.glb"}, 404, "cad/out/body.glb"),
    ],
)
def test_a_recipe_that_cannot_be_built_says_why_and_runs_nothing(lamp_viewer, builds, link, status, says):
    r = lamp_viewer
    answer, _headers, body = get(r, **link)
    assert answer == status
    assert says in body
    assert builds() == []


def test_a_symlink_out_of_the_checkout_is_not_followed(lamp_viewer, builds, projects, tmp_path):
    r = lamp_viewer
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "shade.py").write_text("")
    os.symlink(outside, projects / "lamp" / "elsewhere")
    status, _headers, body = get(r, project="lamp", tab="shade", **{"from": "elsewhere/shade"})
    assert status == 400
    assert "from the checkout" in body
    assert builds() == []


def test_a_viewer_started_without_projects_says_it_cannot_build(standalone, builds):
    r = standalone()
    status, _headers, body = get(r, **SHADE)
    assert status == 404
    assert "“shade” in project lamp" in body
    assert "--projects" in body
    assert builds() == []


def test_a_link_on_another_site_s_page_asks_before_it_builds(lamp_viewer, builds):
    r = lamp_viewer
    with r.browser():
        status, headers, body = get(r, headers={"Sec-Fetch-Site": "cross-site"}, **SHADE)
        assert status == 200
        assert "Build it" in body
        assert "from=cad/shade%3Aexploded" in body or "from=cad%2Fshade%3Aexploded" in body, "the button is the link again"
        assert headers["X-Frame-Options"] == "DENY", "another page cannot frame the button"
        assert "Refresh" not in headers
        assert builds() == []

        # The button is a link on the viewer's own page.
        assert get(r, headers={"Sec-Fetch-Site": "same-origin"}, **SHADE)[0] == 202
        assert follow(r, headers={"Sec-Fetch-Site": "cross-site"}, **SHADE)[0] == 200
    assert len(builds()) == 1


def test_a_request_under_another_host_name_builds_nothing(lamp_viewer, builds):
    r = lamp_viewer
    status, _headers, _body = get(r, headers={"Host": f"evil.example:{r.port}", "Sec-Fetch-Site": "same-origin"}, **SHADE)
    assert status == 403
    assert builds() == []
