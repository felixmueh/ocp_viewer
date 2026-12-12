"""File tabs: 3D files the server reads itself, reloaded when they change.

Opening a file reads it (`ocp_viewer.files`) and shows it into its own tab
through `show()`, sent to this very server: the model is tessellated and sent
exactly as a script's would be, and arrives as any other model does. The tab is
named after the path (`tabs.file_tab_name`), registered before the show so that
the model finds a file tab waiting for it.

A watcher looks at the open files once a second and reloads one whose size or
modification time changed, once it has stayed the same for one look: a file
being written is read when it is complete, not halfway. A reload does not put
its tab on screen; a file that has gone or cannot be read keeps its last scene
and says why in the tab strip.

The open file tabs and the recent files are kept per port in
`$XDG_STATE_HOME/ocp_viewer/tabs-<port>.json`, and opened again when the viewer
starts (`start`). Shown tabs are not kept: they are what some script showed,
and only that script can show them again.
"""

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

import json
import os
import threading
from pathlib import Path

from .sockets import send_tabs, show_active
from .tabs import FILE, file_tab_name

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ocp_viewer"
RECENT = 20
WATCH_S = 1.0


def _signature(path):
    """What tells a changed file: (mtime_ns, size), or None while there is no file."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


class FileTabs:
    """Opening, reloading and remembering the viewer's file tabs."""

    def __init__(self, viewer):
        self.viewer = viewer
        # One read and show at a time: two files tessellating at once only
        # makes both slower, and a reload must not overtake the open before it.
        self._loading = threading.Lock()
        # path -> signature of the last load, and the one seen at the last look
        # while it differed (a file still being written).
        self._loaded = {}
        self._seen = {}
        self._stop = threading.Event()
        self._watcher = None

    @property
    def state_file(self):
        return STATE_DIR / f"tabs-{self.viewer.port}.json"

    # -- opening -------------------------------------------------------------

    def open(self, path):
        """Open `path` in a tab and put it on screen; None, or why it could not be opened.

        A file that is open already is put on screen, and read again if it
        changed meanwhile.
        """
        path = Path(os.path.expanduser(str(path))).absolute()
        name = file_tab_name(path)
        viewer = self.viewer
        with viewer.scene_lock:
            tab = viewer.tabs.get(name)
            if tab is not None and tab.scene.messages():
                switched = viewer.tabs.select(name)
                if switched:
                    show_active(viewer)
                    send_tabs(viewer)
                fresh = _signature(path) == self._loaded.get(path)
                if fresh:
                    self._remember(path)
                    return None
        error = self._load(path, opening=True)
        if error is None:
            self._remember(path)
        return error

    def open_in_background(self, path):
        """`open` on a thread of its own, for the page, whose connection must not wait on a read."""

        def run():
            error = self.open(path)
            if error is not None:
                send_tabs(self.viewer, notice=error)

        threading.Thread(target=run, name="ocp-viewer-open", daemon=True).start()

    def _load(self, path, opening):
        """Read `path` and show it into its tab; None, or why not.

        On failure a tab being opened goes again, and an open one keeps its
        last scene with the error on it.
        """
        name = file_tab_name(path)
        viewer = self.viewer
        with self._loading:
            signature = _signature(path)
            with viewer.scene_lock:
                created = name not in viewer.tabs
                tab = viewer.tabs.add(name, kind=FILE, path=path)
                tab.opening = opening
            error = self._read_and_show(path, name) if signature is not None else f"{path}: no such file"
            if error is None:
                self._loaded[path] = signature
                self._seen.pop(path, None)
                return None
            print(f"Warning: {error}")
            with viewer.scene_lock:
                tab = viewer.tabs.get(name)
                if tab is not None:
                    tab.opening = False
                    if created and not tab.scene.messages():
                        viewer.tabs.close(name)
                    else:
                        tab.error = error
                send_tabs(viewer)
            if signature is not None:
                # Not tried again until the file changes once more.
                self._loaded[path] = signature
            return error

    def _read_and_show(self, path, name):
        from build123d import Color

        import ocp_viewer
        from ocp_viewer.files import read

        try:
            shapes = []
            for label, shape, color in read(path):
                if shape is None:
                    continue
                shape.label = label
                if color is not None:
                    shape.color = Color(*color)
                shapes.append(shape)
            if not shapes:
                return f"{path}: holds nothing to show"
            ocp_viewer.show(*shapes, scene=name, port=self.viewer.port, progress=None)
        except Exception as ex:  # noqa: BLE001 - any failure to read is reported, not raised
            return f"{path}: {type(ex).__name__}: {ex}"
        return None

    # -- remembering -----------------------------------------------------------

    def _remember(self, path):
        with self.viewer.scene_lock:
            recent = [p for p in self.viewer.recent if p != path]
            self.viewer.recent = [path, *recent][:RECENT]
        self.save()
        send_tabs(self.viewer)

    def save(self):
        """Write the open file tabs and the recent files to the state file."""
        with self.viewer.scene_lock:
            tabs = self.viewer.tabs
            state = {
                "open": [str(tabs.get(n).path) for n in tabs.names() if tabs.get(n).kind == FILE],
                "recent": [str(p) for p in self.viewer.recent],
            }
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, indent=1))
            tmp.replace(self.state_file)
        except OSError as ex:
            print(f"Warning: could not keep the open files in {self.state_file}: {ex}")

    def closed(self, tab):
        """A tab was closed in the page: forget a file tab's file."""
        if tab.kind == FILE:
            self._loaded.pop(tab.path, None)
            self._seen.pop(tab.path, None)
            self.save()

    # -- starting and watching ---------------------------------------------------

    def start(self, restore=True):
        """Open the files of the last run (on a thread, the server must be running), and start watching."""
        if restore:
            threading.Thread(target=self._restore, name="ocp-viewer-restore", daemon=True).start()
        self._watcher = threading.Thread(target=self._watch, name="ocp-viewer-watch", daemon=True)
        self._watcher.start()

    def stop(self):
        self._stop.set()

    def _restore(self):
        try:
            state = json.loads(self.state_file.read_text())
        except (OSError, ValueError):
            return
        with self.viewer.scene_lock:
            self.viewer.recent = [Path(p) for p in state.get("recent", [])][:RECENT]
        for path in state.get("open", []):
            self._load(Path(path), opening=False)
        send_tabs(self.viewer)

    def _watch(self):
        while not self._stop.wait(WATCH_S):
            self.look()

    def look(self):
        """Reload every file tab whose file changed and has stayed the same since the last look."""
        with self.viewer.scene_lock:
            tabs = self.viewer.tabs
            paths = [tabs.get(n).path for n in tabs.names() if tabs.get(n).kind == FILE]
        for path in paths:
            signature = _signature(path)
            if signature == self._loaded.get(path):
                self._seen.pop(path, None)
                continue
            if signature is None:
                self._gone(path)
                continue
            if self._seen.get(path) != signature:
                self._seen[path] = signature
                continue
            self._load(path, opening=False)

    def _gone(self, path):
        with self.viewer.scene_lock:
            tab = self.viewer.tabs.get(file_tab_name(path))
            if tab is None or tab.error is not None:
                return
            tab.error = f"{path}: the file is gone"
        self._loaded[path] = None
        send_tabs(self.viewer)
