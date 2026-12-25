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

import math
import time
from contextlib import contextmanager
from types import SimpleNamespace

import orjson
from ocp_viewer_core.comms import MessageType
from websockets.exceptions import ConnectionClosed

from .compare import MODES
from .scene import CAMERA_KEYS, KEEP, ascii_json, keyed, model_by_key
from .screenshot import save_png_data_url
from .tab_store import CLOSED_KEPT_DAYS
from .tabs import BY_PAGE, DEFAULT, copy_of_saved_pose, project_name, scene_name, tab_id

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
                _register(viewer, ws, payload)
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
        viewer.browser.send(ascii_json(payload))
    except ConnectionClosed:
        viewer.browser = None
        if warn:
            viewer.no_browser()
        return False
    return True


def takes_model_refs(ws):
    """Whether the page on `ws` keeps models and is sent `model_ref`s for them (`Scene.page_messages`).

    A page says so when it registers; any other client (an older page, a
    test's socket) is sent every model whole, as before.
    """
    return getattr(ws, "takes_model_refs", False)


def _scene_messages(ws, scene, camera=None):
    return scene.page_messages(camera) if takes_model_refs(ws) else scene.messages(camera=camera)


def _say_unrelayed(viewer, kept):
    if kept:
        print("Info: No browser registered; the scene is kept for the next page that opens")
    else:
        viewer.no_browser()


def screen_scene(viewer):
    """The scene the page draws: the active tab's, or the comparison's while compare is on; None with no tab."""
    tab = viewer.tabs.active_tab()
    if tab is None:
        return None
    if viewer.compare.mode is not None:
        return viewer.compare.scene(viewer.tabs, ready=lambda apply: _computed(viewer, apply))
    return tab.scene


@contextmanager
def _redrawn_if_changed(viewer):
    """Send the page the scene on screen again if what happens in the block changed it.

    For what changes the comparison's state (a mode, a swap, a finished
    diff), which the scene on screen may or may not depend on: the Scene
    objects are kept while what they draw stays (compare.py), so an
    unchanged one means there is nothing new to draw. The block may set
    `.camera` on what it is given to where the page's camera goes (KEEP
    unless it does); a camera that moves is sent with the scene, changed or
    not. After the block, `.sent` says whether the scene was sent. Under the
    scene lock.
    """
    redraw = SimpleNamespace(camera=KEEP, sent=False)
    before = screen_scene(viewer)
    yield redraw
    if redraw.camera != KEEP or screen_scene(viewer) is not before:
        show_active(viewer, redraw.camera)
        redraw.sent = True


def _computed(viewer, apply):
    """A comparison computed in the background (a diff) is done: `apply()` keeps it; draw it if it is on screen.

    Called on the worker's thread; the toolbar is sent either way, since its
    button stops spinning.
    """
    with viewer.scene_lock:
        with _redrawn_if_changed(viewer):
            apply()
        send_tabs(viewer)


def show_active(viewer, camera=KEEP):
    """Send the page the active tab's scene and load its model into the backend.

    `camera` is where the page's camera goes (`Scene.messages`), as the switch
    that put the tab on screen decided. Closing the last tab leaves an empty
    view. While compare is on, the scene is the comparison's, and so is the
    backend's model.
    """
    with viewer.scene_lock:
        tab = viewer.tabs.active_tab()
        if tab is None:
            _to_browser(viewer, orjson.dumps({"type": "clear"}).decode("utf-8"), warn=False)
            return
        for message in _scene_messages(viewer.browser, screen_scene(viewer), camera):
            _to_browser(viewer, message, warn=False)
        # Not loaded now: a large assembly takes half a second, in which the
        # next click would wait, and most tabs are only looked at.
        viewer.measure_due = True
        viewer.status.pop("lastPick", None)


def screen_backend(viewer):
    """The measure tools' model for what the page draws: the comparison's while compare composes one, else the active tab's."""
    if viewer.compare.mode is not None:
        model = viewer.compare.backend(viewer.tabs)
        if model is not None:
            return model
    tab = viewer.tabs.active_tab()
    return tab.version.backend_model() if tab is not None else None


def reopen(viewer, name=None):
    """Bring the closed tab `name` back, the most recently closed with None, and put it on screen; whether it did.

    It goes back to its place in its project's row (`Tabs.insert`) with all
    its versions and the version it had on screen, unpinned (closing dropped
    its pin). False when no such tab is kept: it was never closed, it expired
    (tab_store.py), or a show made a fresh tab of its name since. A tab that
    is open is not this function's: select it.
    """
    with viewer.scene_lock:
        store = viewer.store
        if name is None:
            closed = store.closed_tabs()
            if not closed:
                return False
            name = closed[0].name
        if name in viewer.tabs:
            return False
        taken = store.take_closed(name)
        if taken is None:
            return False
        tab, row = taken
        viewer.tabs.insert(tab, row)
        _select(viewer, name)
        return True


def _select(viewer, name):
    """Put the open tab `name` on screen as a click in the strip does, and tell the page; under the scene lock.

    A tab just reopened is never the one on screen, so selecting it always
    changes the screen, and the save keeps its place in the strip too.
    """
    changed, camera = viewer.tabs.select(name, page_camera(viewer), comparing(viewer))
    if changed:
        show_active(viewer, camera)
        viewer.store.save()
    send_tabs(viewer)


def go_to(viewer, name, path=None):
    """Put the tab `name` on screen, open or closed, for a tab link (pages.py, `/go`); None, or why not.

    An open tab is selected as the strip selects it, a closed one reopened
    (`reopen`). A file tab that is neither is opened from `path`, its file,
    as the page opens one (`FileTabs.open`, `BY_PAGE`: on screen whatever its
    project), which reads the file before this returns. A shown tab that is
    neither is gone: expired, or never shown.
    """
    with viewer.scene_lock:
        if name in viewer.tabs:
            _select(viewer, name)
            return None
        if reopen(viewer, name):
            return None
    if path is None:
        return f"this viewer does not keep it: it was closed more than {CLOSED_KEPT_DAYS} days ago, or never shown"
    # Outside the scene lock: the file is shown through `show()` into this
    # server, on other connections, which take it.
    return viewer.files.open(path, by=BY_PAGE)


def page_camera(viewer):
    """The page's camera now, from its status reports (it reports the camera on every render), or None."""
    camera = {key: viewer.status[key] for key in CAMERA_KEYS if key in viewer.status}
    return camera if len(camera) == len(CAMERA_KEYS) else None


def comparing(viewer):
    """Whether compare is on, so a tab switch keeps the camera, the comparison's (tabs.py, `_camera_for`)."""
    return viewer.compare.mode is not None


def send_tabs(viewer, notice=None):
    """Send the page the tab strip; `notice` is a message for the user, such as why a file did not open."""
    with viewer.scene_lock:
        _to_browser(viewer, viewer.tabs_message(notice), warn=False)


def _load_backend(viewer, model):
    viewer.measure_due = False
    viewer.backend.handle_event(model, MessageType.DATA)


def _load_if_measuring(viewer, changes):
    """Load the measure tools' model that a switch left due (`show_active`), once the page has such a tool on."""
    if not viewer.measure_due:
        return
    if changes.get("activeTool", "None") == "None" and viewer.backend.activated_tool is None:
        return
    with viewer.scene_lock:
        model = screen_backend(viewer)
        if model is not None:
            _load_backend(viewer, model)
        viewer.measure_due = False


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

    elif isinstance(cmd, dict) and cmd.get("type") == "poses":
        viewer.log("Received poses command")
        ws.send(orjson.dumps(_poses(viewer, cmd.get("project"), cmd.get("scene"))))

    elif isinstance(cmd, dict) and cmd.get("type") == "annotations":
        viewer.log("Received annotations command")
        ws.send(orjson.dumps(_annotate(viewer, cmd)))

    elif isinstance(cmd, dict) and cmd.get("type") == "mechanism":
        viewer.log("Received mechanism command")
        ws.send(orjson.dumps(_mechanism_of(viewer, cmd.get("project"), cmd.get("scene"))))

    elif isinstance(cmd, dict) and cmd.get("type") == "set_relative_time":
        viewer.log("Received set_relative_time command")
        _to_browser(viewer, payload)


def _poses(viewer, project, scene):
    """The answer to an agent asking for a tab's saved configurations (`ocp_viewer.saved_poses`) and for the pose
    Felix left it in (`ocp_viewer.current_pose`, as `current`: null until the page has sent one).

    The tab is `scene` in `project`; with neither, the tab on screen; with a
    project alone, the tab it last had on screen (`Tabs.project_tab`). A
    closed tab still kept answers from its record, marked `closed`; its
    current pose went with it.
    """
    with viewer.scene_lock:
        tabs = viewer.tabs
        if scene is None and project is None:
            name = tabs.active
        elif scene is None:
            name = tabs.project_tab(project)
        else:
            name = tab_id(project, scene)
        tab = tabs.get(name) if name is not None else None
        if tab is not None:
            poses, closed = tab.saved_poses, False
        else:
            poses, closed = (None if name is None else viewer.store.saved_poses_of_closed(name)), True
        if poses is None:
            if scene is None:
                where = "on screen" if project is None else f"in the project {project!r}"
            else:
                where = f"{scene!r} in the project {project!r}"
            return {"command": "poses", "ok": False, "tab_exists": False, "error": f"the viewer has no tab {where}"}
        return {
            "command": "poses",
            "ok": True,
            "tab": name,
            "project": tab.project if tab is not None else project,
            "scene": tab.shown_as if tab is not None else scene,
            "closed": closed,
            "poses": poses,
            "current": tab.current_pose if tab is not None else None,
        }


def _named_tab(viewer, project, scene):
    """The open tab `scene` of `project` (`DEFAULT` for no scene), or None; under the scene lock."""
    return viewer.tabs.get(tab_id(project, scene or DEFAULT))


def _shown_model(viewer, project, scene, command):
    """(tab, its newest version's model decoded) for an agent's question about a tab, or (None, the error answer)."""
    tab = _named_tab(viewer, project, scene)
    where = f"{scene or DEFAULT!r} in the project {project!r}" if project else repr(scene or DEFAULT)
    if tab is None:
        return None, {"command": command, "ok": False, "error": f"the viewer has no tab {where}"}
    model = tab.versions[-1].scene.model()
    if model is None:
        return None, {"command": command, "ok": False, "error": f"the tab {where} shows no model"}
    return tab, model


def _mechanism_of(viewer, project, scene):
    """The joints of the model in a tab's newest version, for `ocp_viewer.annotate`'s live functions."""
    with viewer.scene_lock:
        tab, model = _shown_model(viewer, project, scene, "mechanism")
        if tab is None:
            return model
        return {"command": "mechanism", "ok": True, "mechanism": model["data"]["shapes"].get("mechanism")}


def _annotate(viewer, cmd):
    """Put an agent's annotations in place of those of a tab's newest version, leaving its model (`ocp_viewer.annotate`).

    The `on=` globs are resolved here, against the model the tab holds,
    which the agent did not send again. Kept after the model (`Scene`), so a
    page that comes later or steps back to the version gets them too, and
    relayed when the page shows that version now. A new model in the tab
    brings its own annotations and drops these.
    """
    # The client's module, which a server that is never told this need not load.
    from ..annotations import resolve_attachments

    with viewer.scene_lock:
        tab, model = _shown_model(viewer, cmd.get("project"), cmd.get("scene"), "annotations")
        if tab is None:
            return model
        shapes = model["data"]["shapes"]
        try:
            annotations = resolve_attachments(shapes, cmd.get("annotations") or {}, shapes.get("mechanism"))
        except ValueError as error:
            return {"command": "annotations", "ok": False, "error": str(error)}
        message = ascii_json(orjson.dumps({"type": "annotations", "annotations": annotations}).decode("utf-8"))
        version = tab.versions[-1]
        version.scene.take_data(message, {"type": "annotations"})
        on_screen = viewer.compare.mode is None and viewer.tabs.active == tab.name and tab.newest()
        if on_screen:
            _to_browser(viewer, message, warn=False)
        viewer.store.save()
    return {"command": "annotations", "ok": True, "relayed": bool(on_screen)}


def _register(viewer, ws, payload="{}"):
    """Make `ws` the browser, and send it the scene the last `show()` left.

    `payload` is what the page says of itself: `{"model_refs": true}` from a
    page that keeps models (`takes_model_refs`).

    A first open, a reload and a second tab all register like this, and each
    would otherwise draw the logo until the next `show()`.

    The replay relies on the page drawing its logo first: the template draws it
    on `load`, which fires right after the module that opens the websocket has
    run, and so before the socket can open (measured with a local page: the
    first message ~100 ms after `load`). A scene that arrived earlier would be
    drawn over by the logo.
    """
    about = _decode(payload)
    ws.takes_model_refs = isinstance(about, dict) and about.get("model_refs") is True
    with viewer.scene_lock:
        viewer.browser = ws
        print("Info: Browser as viewer client registered")
        ws.send(ascii_json(viewer.tabs_message()))
        scene = screen_scene(viewer)
        for message in _scene_messages(ws, scene) if scene is not None else []:
            ws.send(ascii_json(message))


def _model(viewer, ws, payload):
    """A model, a clear or an animation: into its tab, and to the page if that tab is on screen.

    One step under the scene lock, so a page registering meanwhile gets the
    scene before or after this message, never the older scene after it.
    """
    viewer.python = ws
    viewer.log("Received a new model")
    # Kept as the page is sent it (`ascii_json`), so that is done once.
    payload = ascii_json(payload)
    message = _decode(payload)
    with viewer.scene_lock:
        comparing = viewer.compare.mode is not None and isinstance(message, dict) and message.get("type") == "data"
        compared = viewer.compare.drawn_identity(viewer.tabs) if comparing else None
        # What the toolbar says, which a show into a compared tab may change
        # without changing the strip: a plain show forgets the B-rep the
        # diff needs until the new one arrives.
        toolbar = viewer.compare.describe(viewer.tabs) if comparing else None
        tab = viewer.tabs.active_tab()
        measured = tab.backend if tab is not None else None
        # A show into the name of a closed tab makes a fresh tab (tab_store.py,
        # `_prune`), which takes over what Felix saved in the closed one:
        # closing a tab to tidy the strip must not lose his configurations.
        carried = None
        if isinstance(message, dict) and message.get("type") == "data":
            target = tab_id(project_name(message), scene_name(message) or DEFAULT)
            if target not in viewer.tabs:
                carried = viewer.store.saved_poses_of_closed(target)
        relay, kept, changed = viewer.tabs.take_data(
            payload, message, None if viewer.compare.mode is not None else page_camera(viewer)
        )
        if carried:
            fresh = viewer.tabs.get(target)
            if fresh is not None and not fresh.saved_poses:
                fresh.saved_poses = [copy_of_saved_pose(pose) for pose in carried]
                changed = True
        tab = viewer.tabs.active_tab()
        if not comparing and tab is not None and tab.backend is not None and tab.backend is not measured:
            # The model's backend model arrived first (`Tabs.take_backend`).
            _load_backend(viewer, tab.version.backend_model())
        if comparing:
            # The page draws the comparison, not the tab: it is drawn again
            # when the model went into A or a pinned version, keeping the
            # camera, and the model itself is never relayed.
            relay = viewer.compare.drawn_identity(viewer.tabs) != compared
            relayed = relay and viewer.browser is not None
            if relay:
                show_active(viewer, KEEP)
        else:
            key = tab.scene.key if tab is not None and isinstance(message, dict) and message.get("type") == "data" else None
            if relay and key is not None and takes_model_refs(viewer.browser):
                # The page keeps the model under its key, for a step back to it.
                _to_browser(viewer, keyed(key), warn=False)
            relayed = relay and _to_browser(viewer, payload, warn=False)
        # A model kept has a new key, which the strip names (`preload all`).
        new_model = kept and isinstance(message, dict) and message.get("type") == "data"
        if changed or new_model or (comparing and viewer.compare.describe(viewer.tabs) != toolbar):
            _to_browser(viewer, viewer.tabs_message(), warn=False)
        if kept or changed:
            viewer.store.save()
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
        if kept:
            viewer.store.save()
    if relayed:
        viewer.log("Posted config to view")
    else:
        _say_unrelayed(viewer, kept)


def _backend(viewer, ws, payload):
    """The model the measure tools work on, which `show()` sends after its model message.

    Loaded now when its tab is on screen, and kept with the tab for when the
    page switches to it. While compare is on and its version is compared, the
    comparison's model is loaded again, with it. The comparison's diff needs
    the B-rep: it starts now, or is drawn now when it is cached.
    """
    with viewer.scene_lock:
        compared = viewer.compare.describe(viewer.tabs)
        with _redrawn_if_changed(viewer) as redraw:
            on_screen = viewer.tabs.take_backend(payload)
        viewer.store.save()
        if redraw.sent:
            # The B-rep started or finished the diff on screen: drawn, and
            # its measure model loaded, by show_active.
            pass
        elif viewer.compare.draws_backend(viewer.tabs, payload):
            _load_backend(viewer, screen_backend(viewer))
        elif on_screen and (viewer.compare.mode is None or viewer.compare.backend(viewer.tabs) is None):
            # The page draws the tab's own scene (or compare has nothing
            # composed): its backend model as it came.
            _load_backend(viewer, orjson.loads(payload)["model"])
        if viewer.compare.describe(viewer.tabs) != compared:
            send_tabs(viewer)
    ws.send(orjson.dumps({"ok": True}))


def _send_model(viewer, key):
    """The model a `model_ref` named, which the page does not have: after `keyed`, or that it is gone.

    Gone when the scene was dropped meanwhile (a version beyond the last ten,
    a new show into the tab); the messages that replaced it are on their way.
    """
    with viewer.scene_lock:
        model = model_by_key(key)
        if model is None:
            _to_browser(viewer, orjson.dumps({"type": "model_gone", "key": key}).decode("utf-8"), warn=False)
            return
        _to_browser(viewer, keyed(key), warn=False)
        _to_browser(viewer, model, warn=False)


def _tab(viewer, request):
    """The page's tab strip: `{"action": "select" | "close", "id": name}`, `{"action": "open", "path": path}`,
    `{"action": "version", "id": name, "index": index}`, a step to one of the tab's versions, or
    `{"action": "move", "id": name, "index": index}`, a tab dragged to another place in its project's row,
    or `{"action": "move_project", "project": id, "index": index}`, a project dragged in the project row,
    or `{"action": "pin", "id": name}`, a shift-click that pins the tab at its version on screen into the
    comparison or unpins it, or `{"action": "compare", "mode": mode}`, compare on in a mode (`compare.MODES`)
    or off with None, or `{"action": "swap"}`, A and B swapped in the mode on screen, or
    `{"action": "split", "position": share}`, where Felix left split's divider (0 to 1 from the left),
    or `{"action": "changes", "shown": bool}`, the diff's shape changes drawn red and green, or grey,
    or `{"action": "animate", "on": bool}`, the diff's moves animated on every page, or not,
    or `{"action": "reopen", "id": name}`, a closed tab brought back, the most recently closed without an id,
    or a saved configuration of the tab `id` changed from the Joints panel (`_saved_pose`):
    `{"action": "save_pose", "id": name, "name": pose, "values": {joint: number}, "choices": {choice: option},
    "note": text | null}`,
    `{"action": "rename_pose", "id": name, "name": pose, "new_name": pose}`,
    `{"action": "delete_pose", "id": name, "name": pose}`,
    or the pose Felix left the tab `id` in, a moment after he let go (`_current_pose`):
    `{"action": "pose", "id": name, "values": {joint: number}, "choices": {choice: option}}`.

    A project in the strip's top row is selected by its tab: the strip sends
    the id the `tabs` message gave the project.
    """
    action = request.get("action") if isinstance(request, dict) else None
    if action == "open":
        viewer.files.open_in_background(str(request.get("path", "")))
        return
    if action in ("save_pose", "rename_pose", "delete_pose"):
        _saved_pose(viewer, action, request)
        return
    if action == "pose":
        _current_pose(viewer, request)
        return
    if action == "reopen":
        # The menu names the tab; the `u` key leaves it to the server.
        name = request.get("id")
        reopen(viewer, name if isinstance(name, str) else None)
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
        # A tab left before its model was there: the page still showed the
        # one before it, whose camera is not this tab's.
        left = None if request.get("undrawn") else page_camera(viewer)
        if action == "select":
            changed, camera = viewer.tabs.select(name, left, comparing(viewer))
        elif action == "version":
            changed, camera = viewer.tabs.select_version(name, index, left, comparing(viewer))
        elif action == "close":
            tab = viewer.tabs.get(name)
            pinned = viewer.tabs.pin_letter(name) is not None
            row = viewer.tabs.row_index(name)
            changed, camera = viewer.tabs.close(name, comparing(viewer))
            if tab is not None:
                # On disk from now on, and in memory no more (tab_store.py);
                # before the file tabs forget its file's signature, which it keeps.
                viewer.store.keep_closed(tab, row)
                viewer.files.closed(tab)
            if pinned and not changed:
                # A pinned tab off screen took its pin with it.
                _follow_compare(viewer)
            # The strip loses a tab even when the one on screen stays.
            send_tabs(viewer)
        elif action == "move":
            moved = viewer.tabs.move(name, index)
        elif action == "move_project":
            moved = viewer.tabs.move_project(request.get("project"), index)
        elif action == "pin":
            if viewer.tabs.toggle_pin(name):
                _follow_compare(viewer)
                send_tabs(viewer)
            return
        elif action == "compare":
            _compare(viewer, request.get("mode"))
            return
        elif action == "swap":
            _swap(viewer)
            return
        elif action == "changes":
            _compare_switch(viewer, "shape changes", request.get("shown"), viewer.compare.show_changes)
            return
        elif action == "animate":
            _compare_switch(viewer, "animate", request.get("on"), viewer.compare.animate)
            return
        elif action == "split":
            position = request.get("position")
            if not isinstance(position, (int, float)) or isinstance(position, bool):
                print(f"Warning: the split divider needs a number as its position, not {position!r}")
                return
            # The page has the divider there already; the others draw it
            # from the `tabs` message, and nothing is drawn again.
            viewer.compare.move_divider(position)
            send_tabs(viewer)
            return
        else:
            print(f"Warning: unknown tab action {action!r}")
            return
        if moved:
            send_tabs(viewer)
        if changed:
            show_active(viewer, camera)
            if action in ("select", "version"):
                send_tabs(viewer)
        # The order, the tab and version on screen and the tabs' cameras
        # are kept for a restart.
        viewer.store.save()


def _joint_values(values):
    """`values` as joint values by name, every one a float; None when it is anything else."""
    if not isinstance(values, dict) or not all(
        isinstance(joint, str) and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        for joint, value in values.items()
    ):
        return None
    return {joint: float(value) for joint, value in values.items()}


def _choice_options(choices):
    """`choices` as options by choice name, none for a message without; None when it is anything else."""
    if choices is None:
        return {}
    if not isinstance(choices, dict) or not all(
        isinstance(name, str) and isinstance(option, str) for name, option in choices.items()
    ):
        return None
    return dict(choices)


def _current_pose(viewer, request):
    """Keep the pose Felix left the tab `request["id"]` in, for `ocp_viewer.current_pose` to read.

    The page sends it when he lets go, not while he drags, and never for a
    model that arrives. Neither checked against the model's joints and
    choices (the server does not read the mechanism) nor sent on to the
    pages: only a script asks for it. The tab is named, as for a saved
    configuration, so a switch that crosses the message keeps it apart.
    """
    values, choices = _joint_values(request.get("values")), _choice_options(request.get("choices"))
    if values is None or choices is None:
        print(f"Warning: a tab's pose needs joint values and choices by name, not {request!r}")
        return
    with viewer.scene_lock:
        tab = viewer.tabs.get(request.get("id"))
        if tab is None:
            print(f"Warning: the pose names no open tab: {request.get('id')!r}")
            return
        tab.keep_current_pose(values, choices, time.time())


def _saved_pose(viewer, action, request):
    """Save, rename or delete a configuration of the tab `request["id"]`, and send every page the strip.

    The tab is named, not taken as the one on screen, so a switch that
    crosses the message does not save into the wrong tab. A malformed request
    is dropped with a warning, as other tab actions are; one that cannot be
    done (a rename onto a taken name, a name that is not there) comes back to
    the page as the `tabs` message's notice.
    """
    name = request.get("name")
    if not isinstance(name, str) or name.strip() == "":
        print(f"Warning: {action} needs the configuration's name, not {name!r}")
        return
    if action == "save_pose":
        values = _joint_values(request.get("values"))
        if values is None:
            print(f"Warning: save_pose needs joint values by name, not {request.get('values')!r}")
            return
        choices = _choice_options(request.get("choices"))
        if choices is None:
            print(f"Warning: save_pose needs the choices' options by name, not {request.get('choices')!r}")
            return
        note = request.get("note")
        if note is not None and not isinstance(note, str):
            print(f"Warning: save_pose takes a text as its note, not {note!r}")
            return
    if action == "rename_pose":
        new_name = request.get("new_name")
        if not isinstance(new_name, str) or new_name.strip() == "":
            print(f"Warning: rename_pose needs the new name, not {new_name!r}")
            return
    with viewer.scene_lock:
        tab = viewer.tabs.get(request.get("id"))
        if tab is None:
            print(f"Warning: {action} names no open tab: {request.get('id')!r}")
            return
        if action == "save_pose":
            why_not = tab.save_pose(name, values, note, time.time(), choices)
        elif action == "rename_pose":
            why_not = tab.rename_pose(name, new_name)
        else:
            why_not = tab.delete_pose(name)
        if why_not is None:
            viewer.store.save()
        send_tabs(viewer, why_not)


def _follow_compare(viewer):
    """Draw the comparison again after what is compared changed; the camera stays."""
    if viewer.compare.mode is not None:
        show_active(viewer, KEEP)


def _compare(viewer, mode):
    """Turn compare on in `mode`, or off with None: the page draws the comparison, or A again.

    The camera goes where the mode says (`Comparison.switch`). A mode that
    cannot be drawn (no baseline) is not turned on; the toolbar is greyed for
    it anyway. A switch that keeps the camera and draws the same scene sends
    none: A stays on screen while its diff is computed.
    """
    compare = viewer.compare
    if mode == compare.mode:
        return
    if mode is not None and (mode not in MODES or compare.why_not(viewer.tabs)[mode] is not None):
        print(f"Warning: the compare mode {mode!r} cannot be drawn now")
        return
    with _redrawn_if_changed(viewer) as redraw:
        redraw.camera = compare.switch(mode, page_camera(viewer))
    send_tabs(viewer)


def _swap(viewer):
    """Swap A and B in the comparison, or swap them back; nothing with compare off.

    The page reads the swap from the `tabs` message; a mode whose scene
    depends on it (`compare.Swap.IN_SCENE`) is drawn again, keeping the camera.
    """
    if viewer.compare.mode is None:
        return
    with _redrawn_if_changed(viewer):
        viewer.compare.swap()
    send_tabs(viewer)


def _compare_switch(viewer, name, on, apply):
    """Set a switch of the comparison, `apply(on)`, to the state the page asks for.

    The state, not a toggle, so that two pages pressing at once agree. The
    scene is sent again if the switch changes it (shape changes); animate
    changes none: each page moves the groups of the diff it has.
    """
    if not isinstance(on, bool):
        print(f"Warning: the {name} switch needs true or false, not {on!r}")
        return
    with _redrawn_if_changed(viewer):
        apply(on)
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
    elif command == "model":
        _send_model(viewer, (message.get("text") or {}).get("key"))
    else:
        changes = message["text"]
        viewer.record(changes)
        _load_if_measuring(viewer, changes)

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
