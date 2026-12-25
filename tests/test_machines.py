"""The viewers on other machines (server/machines.py, js/machines.js).

The other machine is a second real viewer in this process, and `ssh` a small
program that takes its place: it copies its standard input and output to a port
of this machine, as `ssh -W` does to one of the other's, or fails the way `ssh`
was seen to fail.
"""

import shutil
import socket
import sys
import urllib.request

import build123d
import orjson
import pytest
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request
from websockets.sync.client import connect

import ocp_viewer
from ocp_viewer.server import machines, pages
from ocp_viewer.server.machines import GIVE_UP, TRY_AGAIN

PIPE = """
import os, socket, sys, threading
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
def back():
    while data := s.recv(65536):
        while data:
            data = data[os.write(1, data):]
    os._exit(0)
threading.Thread(target=back, daemon=True).start()
while data := os.read(0, 65536):
    s.sendall(data)
"""

# What `ssh` printed for each (OpenSSH 10, 2026-12-24).
FAILURES = {
    "asleep": "ssh: connect to host 192.168.178.250 port 22: No route to host",
    "idle": "Stdio forwarding request failed: Session open refused by peer",
    "stranger": "Host key verification failed.",
}


@pytest.fixture(autouse=True)
def ssh(monkeypatch):
    def command(host, port):
        if host in FAILURES:
            return [sys.executable, "-c", f"import sys; sys.exit({FAILURES[host]!r})"]
        return [sys.executable, "-c", PIPE, str(port)]

    monkeypatch.setattr(machines, "ssh_command", command)


@pytest.fixture
def two(standalone, machines_file):
    """This machine's viewer and the one on `desk`, and the name the first has for the second."""
    here, desk = standalone(), standalone()
    name = f"desk:{desk.port}"
    machines_file.parent.mkdir(parents=True)
    machines_file.write_text(f"# mine\n{name}\n")
    return here, desk, name


def show(r, scene, project="lamp", **more):
    """A model message as `show()` sends it, into the tab `scene` of `project`."""
    shapes = {"parts": [{"name": scene}], "bb": {}, "scene": scene, "project": project, **more}
    config = {"resetCamera": "reset", "_splash": False}
    r.python("D", {"type": "data", "data": {"instances": [], "shapes": shapes}, "config": config, "count": 1})


def switch(r):
    return connect(r.url + "/machines")


def told(ws, until):
    """The machine switch's messages until one satisfies `until`."""
    while True:
        message = orjson.loads(ws.recv(timeout=10))
        if until(message):
            return message


def state(message, name):
    return next((m["state"] for m in message["machines"] if m["name"] == name), None)


# --- the relay ---------------------------------------------------------------


def test_a_page_shows_the_tabs_of_the_other_machine_and_acts_on_them(two):
    here, desk, name = two
    show(here, "here")
    show(desk, "neck")
    show(desk, "head")
    with connect(f"{here.url}/?machine={name}", max_size=None) as page:
        page.send("L:{}")
        tabs = orjson.loads(page.recv(timeout=10))
        assert [tab["label"] for tab in tabs["tabs"]] == ["neck", "head"]
        # A model that arrives there arrives here.
        show(desk, "arm")
        while "arm" not in page.recv(timeout=10):
            pass
        first = tabs["tabs"][0]["id"]
        page.send("U:" + orjson.dumps({"command": "tab", "text": {"action": "select", "id": first}}).decode())
        desk.wait(lambda viewer: viewer.tabs.active == first)
    # This machine's viewer had no part in it, and the other forgets the page.
    assert here.viewer.browser is None
    desk.wait(lambda viewer: viewer.browser is None)


def test_a_message_larger_than_any_buffer_comes_through_whole(two):
    here, desk, name = two
    with connect(f"{here.url}/?machine={name}", max_size=None) as page:
        page.send("L:{}")
        page.recv(timeout=10)
        big = "x" * 20_000_000
        show(desk, "big", big=big)
        while big not in page.recv(timeout=20):
            pass


@pytest.mark.parametrize(
    "name, code, reason",
    [
        ("asleep", TRY_AGAIN, "asleep is not reachable: connect to host 192.168.178.250 port 22: No route to host"),
        ("idle", TRY_AGAIN, "no viewer is running on idle"),
        ("stranger", GIVE_UP, "stranger: Host key verification failed. Run `ssh stranger` in a terminal once"),
        ("unlisted", GIVE_UP, "unlisted is not among your machines"),
    ],
)
def test_the_page_is_told_why_a_machine_cannot_be_shown(standalone, machines_file, name, code, reason):
    r = standalone()
    machines_file.parent.mkdir(parents=True)
    machines_file.write_text("asleep\nidle\nstranger\n")
    with connect(f"{r.url}/?machine={name}") as page, pytest.raises(ConnectionClosed) as closed:
        page.recv(timeout=10)
    assert (closed.value.rcvd.code, closed.value.rcvd.reason) == (code, reason)


def test_the_page_is_told_when_the_other_viewer_stops(two):
    here, desk, name = two
    with connect(f"{here.url}/?machine={name}", max_size=None) as page:
        page.send("L:{}")
        page.recv(timeout=10)
        desk.wait(lambda viewer: viewer.browser is not None)
        desk.viewer.browser.close()
        with pytest.raises(ConnectionClosed) as closed:
            while True:
                page.recv(timeout=10)
    assert closed.value.rcvd.code == TRY_AGAIN


def test_stopping_the_viewer_closes_the_pages_it_relays(two):
    here, _desk, name = two
    with connect(f"{here.url}/?machine={name}", max_size=None) as page, switch(here) as other:
        page.send("L:{}")
        page.recv(timeout=10)
        other.recv(timeout=10)
        here.viewer.machines.stop()
        for ws in (page, other):
            with pytest.raises(ConnectionClosed):
                while True:
                    ws.recv(timeout=10)


# --- the switch ----------------------------------------------------------------


def test_the_switch_says_which_viewers_answer(two, machines_file):
    here, _desk, name = two
    machines_file.write_text(f"{name}\nasleep\nidle\nstranger\n")
    with switch(here) as ws:
        first = orjson.loads(ws.recv(timeout=10))
        assert {m["state"] for m in first["machines"]} == {"checking"}
        last = told(ws, lambda m: all(entry["state"] != "checking" for entry in m["machines"]))
    assert [m["state"] for m in last["machines"]] == ["ready", "unreachable", "no_viewer", "refused"]


def test_the_switch_adds_and_removes_machines_and_keeps_the_rest_of_the_file(two, machines_file):
    here, _desk, name = two
    machines.SSH_CONFIG.write_text("Host idle\n  User me\nHost *.example !not\nHost=asleep idle\n")
    with switch(here) as ws:
        assert orjson.loads(ws.recv(timeout=10))["offered"] == ["idle", "asleep"]
        ws.send(orjson.dumps({"action": "add", "name": "idle"}))
        assert told(ws, lambda m: state(m, "idle") == "no_viewer")["offered"] == ["asleep"]
        ws.send(orjson.dumps({"action": "remove", "name": name}))
        told(ws, lambda m: state(m, name) is None)
    assert machines_file.read_text() == "# mine\nidle\n"


@pytest.mark.parametrize("name", ["-oProxyCommand=touch x", "a b", "", "a;b", "a\nb"])
def test_only_an_ssh_name_is_added(two, machines_file, name):
    here, _desk, _name = two
    before = machines_file.read_text()
    with switch(here) as ws:
        ws.send(orjson.dumps({"action": "add", "name": name}))
        assert "not an SSH name" in told(ws, lambda m: m["notice"])["notice"]
    assert machines_file.read_text() == before


# --- who may ask ---------------------------------------------------------------


@pytest.mark.parametrize("path", ["/machines", "/?machine=desk"])
def test_a_viewer_open_to_its_network_serves_machines_to_its_own_only(standalone, machines_file, path):
    machines_file.parent.mkdir(parents=True)
    machines_file.write_text("desk\n")
    r = standalone(host="0.0.0.0")
    # As a page of a foreign name that resolves here (DNS rebinding).
    foreign = f"evil.example:{r.port}"
    sock = socket.create_connection(("127.0.0.1", r.port))
    with connect(f"ws://{foreign}{path}", sock=sock, origin=f"http://{foreign}") as ws:
        with pytest.raises(ConnectionClosed) as closed:
            ws.recv(timeout=10)
    assert closed.value.rcvd.code == 1008


def test_a_peer_from_the_network_is_not_served_machines():
    class Stranger:
        remote_address = ("192.168.178.20", 50000)
        request = Request("/?machine=desk", Headers({"Host": "192.168.178.82:3940"}))
        closed = None

        def close(self, code, _reason):
            self.closed = code

    stranger = Stranger()
    assert pages.asks_for_machines(stranger) == ""
    assert stranger.closed == 1008


# --- links ---------------------------------------------------------------------


def test_a_link_to_another_machine_s_tab_leads_to_its_page_and_leaves_this_viewer_alone(two):
    here, _desk, name = two
    show(here, "neck")
    show(here, "head")
    with urllib.request.urlopen(f"{here.http}/go?machine={name}&project=lamp&tab=neck") as response:
        assert response.url == f"{here.http}/viewer?machine={name}&project=lamp&tab=neck"
    assert here.viewer.tabs.active_tab().shown_as == "head"


# --- the page, in a browser ------------------------------------------------------

CHROMIUM = shutil.which("chromium-browser") or shutil.which("chromium")
GL_FLAGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    if CHROMIUM is None:
        pytest.skip("no Chromium on PATH")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROMIUM, args=GL_FLAGS)
        yield browser
        browser.close()


def test_a_link_puts_the_other_machine_s_tab_on_screen_or_says_it_has_none(browser, two, monkeypatch):
    here, desk, name = two
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)
    for scene in ("neck", "head"):
        ocp_viewer.show(build123d.Box(1, 2, 3), scene=scene, project="lamp", port=desk.port)
    page = browser.new_page()
    page.goto(f"{here.http}/go?machine={name}&project=lamp&tab=neck")
    page.locator(".ocp-tab-active", has_text="neck").wait_for()
    assert "tab=" not in page.url and "machine=" in page.url
    page.goto(f"{here.http}/go?machine={name}&project=lamp&tab=elbow")
    page.locator(".ocp-tab-notice", has_text='has no tab "elbow"').wait_for()
    page.close()


def test_a_click_switches_to_the_other_machine_and_back(browser, two):
    here, desk, name = two
    page = browser.new_page()
    page.goto(f"{here.http}/viewer?spacemouse=0")
    page.locator(".ocp-machine", has_text=name).locator(".ocp-machine-ready").wait_for()
    desk.viewer.recent = ["/there/desk.step"]
    here.viewer.recent = ["/here/lap.step"]

    def recent():
        page.locator(".ocp-tab-add").click()
        texts = page.locator(".ocp-tab-recent-item").all_text_contents()
        page.keyboard.press("Escape")
        return texts

    page.locator(".ocp-machine", has_text=name).click()
    page.wait_for_url("**/viewer?*machine=*")
    page.locator(".ocp-machine-shown", has_text=name).wait_for()
    page.locator(".ocp-tab-add").wait_for()
    assert "spacemouse=0" in page.url
    assert recent() == ["desk.step/there/"]
    assert page.title().endswith(f"(on {name})")

    page.locator(".ocp-machine").first.click()
    page.wait_for_url(lambda url: "machine=" not in url)
    page.locator(".ocp-tab-add").wait_for()
    assert recent() == ["lap.step/here/"]
    page.close()


def test_a_machine_that_does_not_answer_says_so_and_leaves_the_way_back(browser, two, machines_file):
    here, _desk, _name = two
    machines_file.write_text("idle\n")
    page = browser.new_page()
    page.goto(f"{here.http}/viewer?spacemouse=0&machine=idle")
    warning = page.locator("#connection-warning")
    warning.wait_for()
    assert "no viewer is running on idle" in warning.text_content()
    page.locator(".ocp-machine").first.click()
    page.wait_for_url(lambda url: "machine=" not in url)
    page.close()


def test_without_the_strip_there_is_no_switch(browser, two):
    here, _desk, _name = two
    page = browser.new_page()
    asked = []
    page.on("websocket", lambda ws: asked.append(ws.url))
    page.goto(f"{here.http}/viewer?spacemouse=0&tabs=0")
    here.wait(lambda viewer: viewer.browser is not None)
    assert not any("machines" in url for url in asked)
    page.close()
