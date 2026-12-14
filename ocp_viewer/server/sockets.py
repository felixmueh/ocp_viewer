"""The one websocket, and the six kinds of message that arrive on it.

Both ends of the viewer meet here. A user's Python process sends models,
config and commands; the browser sends back what the user did to the viewer.
The first byte says which, and this is the only place that knows the encoding -
everything above it works in objects.

Relaying is deliberately done without re-encoding: a model is large, and the
browser wants exactly the bytes Python sent. Models and configs are decoded
only after they are relayed, by the `Scene` that keeps the last one for a page
that registers later (`scene.py`).
"""

#
# Copyright 2026 Bernhard Walter
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

import orjson
from ocp_viewer_core.comms import MessageType
from websockets.exceptions import ConnectionClosed

from .scene import CAMERA_KEYS, KEEP
from .screenshot import save_png_data_url

# The first byte of every message. `MessageType` is the shared vocabulary; this
# is how it is spelled on this wire.
COMMAND = "C"
DATA = "D"
UPDATE = "U"
CONFIG = "S"
LISTEN = "L"
BACKEND = "B"


def handle(viewer, ws):
    """Serve one connection until it closes.

    One thread per connection, which is how `websockets`' threaded server runs
    handlers, and the browser's socket is written from several of them - every
    Python message is relayed by the thread that received it. That is safe
    because `websockets` holds a lock for the whole of `send`: the model that is
    still going out and the config arriving behind it cannot interleave on the
    wire. The server this replaced had no such lock, and a config sent while a
    large model was being compressed reached the browser first, unreadable.
    """
    try:
        for raw in ws:
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")

            kind, payload = raw[0], raw[2:]

            if kind == COMMAND:
                _command(viewer, ws, payload)
            elif kind == DATA:
                _model(viewer, ws, payload)
            elif kind == CONFIG:
                _config(viewer, ws, payload)
            elif kind == UPDATE:
                _update(viewer, ws, payload)
            elif kind == LISTEN:
                _register(viewer, ws)
            elif kind == BACKEND:
                _backend(viewer, ws, payload)
    finally:
        # A browser that went away is forgotten, so the next model says so
        # instead of failing on a dead socket. A reconnecting page registers
        # itself again with L.
        if viewer.browser is ws:
            viewer.browser = None


def _to_browser(viewer, payload, warn=True):
    """Relay a message from Python to the browser, exactly as it arrived.

    `warn=False` leaves saying that no browser is registered to the caller.
    """
    if viewer.browser is None:
        if warn:
            viewer.no_browser()
        return False
    try:
        viewer.browser.send(payload)
    except ConnectionClosed:
        viewer.browser = None
        if warn:
            viewer.no_browser()
        return False
    return True


def _say_unrelayed(viewer, kept):
    if kept:
        print("Info: No browser registered; the scene is kept for the next page that opens")
    else:
        viewer.no_browser()


def show_active(viewer, camera=KEEP):
    """Send the page the active tab's scene and load its model into the backend.

    `camera` is where the page's camera goes (`Scene.messages`), as the switch
    that put the tab on screen decided. Closing the last tab leaves an empty
    view.
    """
    with viewer.scene_lock:
        tab = viewer.tabs.active_tab()
        if tab is None:
            _to_browser(viewer, orjson.dumps({"type": "clear"}).decode("utf-8"), warn=False)
            return
        for message in tab.scene.messages(camera=camera):
            _to_browser(viewer, message, warn=False)
        if tab.backend is not None:
            _load_backend(viewer, tab.backend)
        viewer.status.pop("lastPick", None)


def page_camera(viewer):
    """The page's camera now, from its status reports (it reports the camera on every render), or None."""
    camera = {key: viewer.status[key] for key in CAMERA_KEYS if key in viewer.status}
    return camera if len(camera) == len(CAMERA_KEYS) else None


def send_tabs(viewer, notice=None):
    """Send the page the tab strip; `notice` is a message for the user, such as why a file did not open."""
    with viewer.scene_lock:
        _to_browser(viewer, viewer.tabs_message(notice), warn=False)


def _load_backend(viewer, payload):
    viewer.backend.handle_event(orjson.loads(payload)["model"], MessageType.DATA)


def _command(viewer, ws, payload):
    viewer.python = ws
    cmd = orjson.loads(payload)

    if cmd == "status":
        viewer.log("Received status command")
        ws.send(orjson.dumps({"command": "status", "text": viewer.status}))

    elif cmd == "config":
        viewer.log("Received config command")
        ws.send(orjson.dumps(viewer.reconfigure()))

    elif isinstance(cmd, dict) and cmd.get("type") == "screenshot":
        viewer.log("Received screenshot command")
        # Recorded before the relay, so a fast answer finds it.
        filename = cmd.get("filename")
        viewer.ask_screenshot(filename)
        if not _to_browser(viewer, payload):
            viewer.take_screenshot(filename)

    elif isinstance(cmd, dict) and cmd.get("type") == "open":
        # A 3D file in a tab of its own (file_tabs.py); answered once it is
        # read and in its tab, or with why not.
        viewer.log("Received open command")
        error = viewer.files.open(str(cmd.get("path", "")))
        ws.send(orjson.dumps({"command": "open", "ok": error is None, "error": error}))

    elif isinstance(cmd, dict) and cmd.get("type") == "set_relative_time":
        viewer.log("Received set_relative_time command")
        _to_browser(viewer, payload)


def _register(viewer, ws):
    """Make `ws` the browser, and send it the scene the last `show()` left.

    A first open, a reload and a second tab all register like this, and each
    would otherwise draw the logo until the next `show()`.

    The replay relies on the page drawing its logo first: the template draws it
    on `load`, which fires right after the module that opens the websocket has
    run, and so before the socket can open (measured with a local page: the
    first message ~100 ms after `load`). A scene that arrived earlier would be
    drawn over by the logo.
    """
    with viewer.scene_lock:
        viewer.browser = ws
        print("Info: Browser as viewer client registered")
        ws.send(viewer.tabs_message())
        tab = viewer.tabs.active_tab()
        for message in tab.scene.messages() if tab is not None else []:
            ws.send(message)


def _model(viewer, ws, payload):
    """A model, a clear or an animation: into its tab, and to the page if that tab is on screen.

    One step under the scene lock, so a page registering meanwhile gets the
    scene before or after this message, never the older scene after it.
    """
    viewer.python = ws
    viewer.log("Received a new model")
    message = _decode(payload)
    with viewer.scene_lock:
        relay, kept, changed = viewer.tabs.take_data(payload, message)
        relayed = relay and _to_browser(viewer, payload, warn=False)
        if changed:
            _to_browser(viewer, viewer.tabs_message(), warn=False)
    if relay and not relayed:
        _say_unrelayed(viewer, kept)
    if relayed or kept:
        # The logo is on screen until the first model that is not it. A model
        # or clear kept with no page open counts too: it is what every page
        # that opens from now on is sent, over the logo.
        viewer.splash = False
        # The page forgets the last pick with a new model (ocp-viewer-core
        # js/src/page.js, `delete status.lastPick`), and its next report simply
        # lacks the key. `record` merges reports, so the old pick would stay
        # here and be answered to `status()` as a pick on the new model.
        viewer.status.pop("lastPick", None)


def _config(viewer, ws, payload):
    viewer.python = ws
    viewer.log("Received a config")
    with viewer.scene_lock:
        relayed = _to_browser(viewer, payload, warn=False)
        kept = viewer.tabs.take_config(payload, _decode(payload))
    if relayed:
        viewer.log("Posted config to view")
    else:
        _say_unrelayed(viewer, kept)


def _backend(viewer, ws, payload):
    """The model the measure tools work on, which `show()` sends after its model message.

    Loaded now when its tab is on screen, and kept with the tab for when the
    page switches to it.
    """
    with viewer.scene_lock:
        if viewer.tabs.take_backend(payload):
            _load_backend(viewer, payload)
    ws.send(orjson.dumps({"ok": True}))


def _tab(viewer, request):
    """The page's tab strip: `{"action": "select" | "close", "id": name}`, `{"action": "open", "path": path}`,
    `{"action": "version", "id": name, "index": index}`, a step to one of the tab's versions, or
    `{"action": "move", "id": name, "index": index}`, a tab dragged to another place in its project's row,
    or `{"action": "move_project", "project": id, "index": index}`, a project dragged in the project row.

    A project in the strip's top row is selected by its tab: the strip sends
    the id the `tabs` message gave the project.
    """
    action = request.get("action") if isinstance(request, dict) else None
    if action == "open":
        viewer.files.open_in_background(str(request.get("path", "")))
        return
    index = request.get("index")
    if action in ("version", "move", "move_project") and not isinstance(index, int):
        print(f"Warning: the tab action {action!r} needs a number as its index, not {index!r}")
        return
    name = request.get("id")
    # What changed on screen, and whether the strip was rearranged, which
    # changes nothing on screen.
    changed, camera, moved = False, None, False
    with viewer.scene_lock:
        if action == "select":
            changed, camera = viewer.tabs.select(name, page_camera(viewer))
        elif action == "version":
            changed, camera = viewer.tabs.select_version(name, index, page_camera(viewer))
        elif action == "close":
            tab = viewer.tabs.get(name)
            changed, camera = viewer.tabs.close(name)
            if tab is not None:
                viewer.files.closed(tab)
            # The strip loses a tab even when the one on screen stays.
            send_tabs(viewer)
        elif action == "move":
            moved = viewer.tabs.move(name, index)
        elif action == "move_project":
            moved = viewer.tabs.move_project(request.get("project"), index)
        else:
            print(f"Warning: unknown tab action {action!r}")
            return
        if moved:
            send_tabs(viewer)
            # The open file tabs are kept in the strip's order, which a
            # restart restores.
            viewer.files.save()
        if changed:
            show_active(viewer, camera)
            if action in ("select", "version"):
                send_tabs(viewer)


def _decode(payload):
    try:
        return orjson.loads(payload)
    except orjson.JSONDecodeError:
        return None


def _update(viewer, ws, payload):
    viewer.browser = ws
    message = orjson.loads(payload)
    command = message.get("command")

    if command == "screenshot":
        filename = message["text"]["filename"]
        # Only the answer to a screenshot Python asked for is written: the page
        # names the file, and without the request on record a client that only
        # answers could choose both the path and the bytes. A client that sends
        # the request too still can; only a page is kept out, by the Origin
        # check in `pages.py`. On loopback such a client runs as the user
        # anyway; a server started with another `--host` trusts its network.
        if viewer.take_screenshot(filename):
            save_png_data_url(message["text"]["data"], filename)
        else:
            print(f"Warning: a screenshot Python has not asked for was dropped: {filename!r}")
    elif command == "log":
        viewer.log("[log]", message["text"])
    elif command == "started":
        viewer.log("Viewer has started")
    elif command == "tab":
        _tab(viewer, message.get("text"))
    else:
        changes = message["text"]
        viewer.record(changes)

        # The backend answers by returning, and this is the half of the
        # conversation holding the browser's socket - so delivering is here.
        # None is the common case: any change set with no active tool, no
        # selection, or a selection the active tool cannot use.
        response = viewer.backend.handle_event(changes, MessageType.UPDATES)
        if response is not None:
            # Decoded, because a browser is on the other end: bytes go out as a
            # binary frame and arrive as a Blob, and the page reads what it is
            # given as text. Every other message here is relayed as the string
            # it arrived as, so this is the only one that has to be encoded.
            _to_browser(viewer, orjson.dumps(response).decode("utf-8"))
