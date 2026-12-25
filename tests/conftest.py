"""The real server, in this process, on a port of its own.

`create_server` is the seam: the same viewer, the same handlers and the same
server `python -m ocp_viewer` runs, minus the port registry and the banner.
Running it in a thread rather than a subprocess is what lets a test look at the
viewer object while messages are in flight - which browser is registered, what
the status holds - instead of inferring it through the wire.

`~/.ocpvscode_standalone` is redirected to a temporary path for every test, so
the developer's own file never reaches a test's config. So is the state folder
where a viewer keeps its tabs: per test for a server in this process, and for
the whole session through `XDG_STATE_HOME` for the viewers tests start as
processes of their own (test_cli.py, test_relay.py, test_shutdown.py), which
would otherwise keep their tabs in the developer's `~/.local/state`.
"""

import threading
import time

import orjson
import pytest
from websockets.sync.client import connect

from ocp_viewer.server import create_server
from ocp_viewer.server import machines as machines_module
from ocp_viewer.server import settings as settings_module
from ocp_viewer.server import tab_store as tab_store_module


@pytest.fixture(autouse=True, scope="session")
def session_state_home(tmp_path_factory):
    """`XDG_STATE_HOME` for every viewer process a test starts: a temporary folder."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state-home")))
        yield


@pytest.fixture(autouse=True)
def config_file(tmp_path, monkeypatch):
    """Where the settings module reads the user's file from: nowhere, unless a test writes one."""
    path = tmp_path / "ocpvscode_standalone"
    monkeypatch.setattr(settings_module, "CONFIG_FILE", path)
    return path


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    """Where the viewer keeps its tabs: a temporary folder, never the developer's own."""
    path = tmp_path / "state"
    monkeypatch.setattr(tab_store_module, "STATE_DIR", path)
    return path


@pytest.fixture(autouse=True)
def machines_file(tmp_path, monkeypatch):
    """The user's list of other machines, and his SSH config: none, unless a test writes one."""
    path = tmp_path / "config" / "machines"
    monkeypatch.setattr(machines_module, "MACHINES_FILE", path)
    monkeypatch.setattr(machines_module, "SSH_CONFIG", tmp_path / "ssh_config")
    monkeypatch.setattr(machines_module, "MODELS_DIR", tmp_path / "models")
    return path


class Running:
    """A running standalone: its viewer, its port, and the two ways to talk to it."""

    def __init__(self, viewer, server, start):
        self.viewer = viewer
        self.server = server
        self._start = start
        self.port = server.socket.getsockname()[1]
        self.url = f"ws://127.0.0.1:{self.port}"
        self.http = f"http://127.0.0.1:{self.port}"

    def python(self, kind, payload, reply=False):
        """One message the way the core's client sends it: a connection per message.

        `payload` is bytes or an object to encode; `reply` reads one answer
        before closing, as a command does.
        """
        body = payload if isinstance(payload, bytes) else orjson.dumps(payload)
        with connect(self.url, close_timeout=0.05, max_size=None) as ws:
            ws.send(kind.encode("ascii") + b":" + body)
            if reply:
                return orjson.loads(ws.recv(timeout=10))
        return None

    def browser(self, tabs=False, model_refs=False):
        """A connection registered as the page registers itself, once the server has it.

        The `tabs` messages that draw the page's tab strip are set aside in the
        page's `.tabs`, so a test about the scene reads only the scene; with
        `tabs=True` it reads them too. `model_refs=True` registers as the page
        does, which keeps models and is sent `model_ref`s (scene.py); without,
        it is sent every model whole.
        """
        ws = Page(connect(self.url, max_size=None), tabs)
        ws.send("L:" + orjson.dumps({"model_refs": True} if model_refs else {}).decode())
        deadline = time.time() + 5
        while self.viewer.browser is None:
            assert time.time() < deadline, "the server never registered the browser"
            time.sleep(0.01)
        return ws

    def stop(self):
        """Stop this viewer as `serve` stops it: what it keeps on disk is written."""
        self.server.shutdown()
        self.viewer.files.stop()
        self.viewer.store.flush()

    def restart(self, **params):
        """Stop this viewer and start another on the same port, as a restart does."""
        self.stop()
        return self._start(port=self.port, **params)

    def wait(self, predicate, timeout=5):
        """Block until the viewer satisfies `predicate` - a message handled on another thread."""
        deadline = time.time() + timeout
        while not predicate(self.viewer):
            assert time.time() < deadline, "timed out waiting on the viewer"
            time.sleep(0.01)


def measure(page):
    """Turn a measure tool on, as the page says it: the tab on screen's model is loaded for it."""
    page.send("U:" + orjson.dumps({"command": "status", "text": {"activeTool": "DistanceMeasurement"}}).decode())


class Page:
    """A browser's connection, with the `tabs` messages kept apart unless asked for."""

    def __init__(self, ws, tabs):
        self._ws = ws
        self._read_tabs = tabs
        self.tabs = []

    def recv(self, timeout=None):
        deadline = None if timeout is None else time.time() + timeout
        while True:
            left = None if deadline is None else max(0.0, deadline - time.time())
            message = self._ws.recv(timeout=left)
            if self._read_tabs or not message.startswith('{"type":"tabs"'):
                return message
            self.tabs.append(orjson.loads(message))

    def __getattr__(self, name):
        return getattr(self._ws, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._ws.close()


@pytest.fixture
def standalone():
    """`start(**params)` runs a server and returns a `Running`; all are stopped afterwards."""
    started = []

    def start(**params):
        viewer, server = create_server({"host": "127.0.0.1", "port": 0, **params})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        started.append((server, thread))
        return Running(viewer, server, start)

    yield start

    for server, thread in started:
        server.shutdown()
        thread.join(timeout=5)
