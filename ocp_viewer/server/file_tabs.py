"""File tabs: 3D files the server reads itself, reloaded when they change.

Opening a file reads it (`ocp_viewer.files`) and shows it into its own tab
through `show()`, sent to this very server: the model is tessellated and sent
exactly as a script's would be, and arrives as any other model does. The tab is
named after the path (`tabs.file_tab_name`), registered before the show so that
the model finds a file tab waiting for it.

A file tab's project is the folder name of the file's Git repository, the
main checkout's for a file in a worktree, so a worktree's files sit with its
project's; a file outside Git has none (the page's "other"). Opening a file
from the page puts it on screen; opening it from Python does so only within
the project on screen, as a show does, and otherwise marks the tab changed
(tabs.py).

A watcher looks at the open files once a second and reloads one whose size or
modification time changed, once it has stayed the same for one look: a file
being written is read when it is complete, not halfway. A reload does not put
its tab on screen but marks it changed; a file that has gone or cannot be read
keeps its last scene and says why in the tab strip.

File tabs are kept on disk with every other tab, and so are the recent files
(tab_store.py): a restarted viewer has them back as they were, without
reading the files, and the watcher reloads a file that changed meanwhile, as
it would have while the viewer ran (`mark_restored`). They used to be kept as a
list of paths in `$XDG_STATE_HOME/ocp_viewer/tabs-<port>.json`, opened again
at start; the first start that finds such a file opens its files once
(`start`) and deletes it.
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
import subprocess
import threading
from pathlib import Path

from . import tab_store
from .sockets import comparing, page_camera, send_tabs, show_active
from .tabs import BY_PAGE, BY_PYTHON, FILE, FileSignature, file_tab_name

RECENT = 20
WATCH_S = 1.0


def _signature(path):
    """What tells a changed file, or None while there is no file."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return FileSignature(stat.st_mtime_ns, stat.st_size)


def git_project(path):
    """The project `path` belongs to: the folder name of its Git repository, or None outside Git.

    A worktree shares its main checkout's `.git`, which is how its files are
    told to be the main checkout's project. Asked of `git` rather than read
    from `.git` files, which worktrees and submodules spell differently.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(path.parent), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,  # outside Git is an answer, not an error
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != 2:
        return None
    top, common = Path(lines[0]), Path(lines[1])
    main = common.parent if common.name == ".git" else top
    return main.name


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
        # path -> its project (`git_project`), for the tab and the recent files.
        self.projects = {}

    def signature(self, path):
        """What the file at `path` was at its last load, a FileSignature, or None; kept with its tab."""
        return self._loaded.get(path)

    def mark_restored(self, path, signature):
        """A file tab came back from disk (tab_store.py), last loaded at `signature`: the watcher reloads it if
        the file is not so any more."""
        self._loaded[path] = signature

    # -- opening -------------------------------------------------------------

    def open(self, path, by=BY_PYTHON):
        """Open `path` in a tab and put it on screen; None, or why it could not be opened.

        `by` is who asked: `BY_PAGE` puts the tab on screen whatever its
        project, `BY_PYTHON` only within the project on screen. A file that is
        open already goes on screen the same way, and is read again if it
        changed meanwhile.
        """
        path = Path(os.path.expanduser(str(path))).absolute()
        name = file_tab_name(path)
        viewer = self.viewer
        with viewer.scene_lock:
            tab = viewer.tabs.get(name)
            if tab is not None and not tab.scene.is_empty():
                if by == BY_PAGE or viewer.tabs.in_project_on_screen(tab):
                    switched, camera = viewer.tabs.select(name, page_camera(viewer), comparing(viewer))
                    if switched:
                        show_active(viewer, camera)
                        send_tabs(viewer)
                fresh = _signature(path) == self._loaded.get(path)
                if fresh:
                    self._remember(path)
                    return None
        error = self._load(path, opening=by)
        if error is None:
            self._remember(path)
        return error

    def open_in_background(self, path):
        """`open` on a thread of its own, for the page, whose connection must not wait on a read."""

        def run():
            error = self.open(path, by=BY_PAGE)
            if error is not None:
                send_tabs(self.viewer, notice=error)

        threading.Thread(target=run, name="ocp-viewer-open", daemon=True).start()

    def _load(self, path, opening):
        """Read `path` and show it into its tab; None, or why not.

        `opening` is who opened the tab (`BY_PAGE`, `BY_PYTHON`), or None for
        a reload or a restore. On failure a tab being opened goes again, and an
        open one keeps its last scene with the error on it.
        """
        name = file_tab_name(path)
        viewer = self.viewer
        with self._loading:
            signature = _signature(path)
            project = self.project_of(path)
            with viewer.scene_lock:
                created = name not in viewer.tabs
                tab = viewer.tabs.add(name, kind=FILE, path=path, project=project)
                tab.opening = opening
            error = self._read_and_show(path, name) if signature is not None else f"{path}: no such file"
            if error is None:
                self._loaded[path] = signature
                self._seen.pop(path, None)
                # The show saved the tab already, maybe before the signature
                # was set, which a restart compares with the file.
                viewer.store.save()
                return None
            print(f"Warning: {error}")
            with viewer.scene_lock:
                tab = viewer.tabs.get(name)
                if tab is not None:
                    tab.opening = None
                    if created and tab.scene.is_empty():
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

    def project_of(self, path):
        """`git_project(path)`, asked once per path."""
        if path not in self.projects:
            self.projects[path] = git_project(path)
        return self.projects[path]

    # -- remembering -----------------------------------------------------------

    def _remember(self, path):
        self.project_of(path)  # for the recent files' project, outside the lock
        with self.viewer.scene_lock:
            recent = [p for p in self.viewer.recent if p != path]
            self.viewer.recent = [path, *recent][:RECENT]
        self.viewer.store.save()
        send_tabs(self.viewer)

    def closed(self, tab):
        """A tab was closed in the page: forget a file tab's file."""
        if tab.kind == FILE:
            self._loaded.pop(tab.path, None)
            self._seen.pop(tab.path, None)

    # -- starting and watching ---------------------------------------------------

    def start(self, restore=True):
        """Start watching, and take over an old list of open files (on a thread, the server must be running)."""
        old_state_file = tab_store.STATE_DIR / f"tabs-{self.viewer.port}.json"
        if restore and old_state_file.exists():
            threading.Thread(target=self._take_over, args=(old_state_file,), name="ocp-viewer-restore", daemon=True).start()
        self._watcher = threading.Thread(target=self._watch, name="ocp-viewer-watch", daemon=True)
        self._watcher.start()

    def stop(self):
        self._stop.set()

    def _take_over(self, old_state_file):
        """Open the files an old viewer's state file lists, add its recent files, and delete it: once."""
        try:
            state = json.loads(old_state_file.read_text())
            old_state_file.unlink()
        except (OSError, ValueError):
            return
        recent = [Path(p) for p in state.get("recent", [])][:RECENT]
        for path in recent:
            self.project_of(path)
        with self.viewer.scene_lock:
            self.viewer.recent = list(dict.fromkeys([*self.viewer.recent, *recent]))[:RECENT]
            open_already = {self.viewer.tabs.get(n).path for n in self.viewer.tabs.names()}
        for path in state.get("open", []):
            if Path(path) not in open_already:
                self._load(Path(path), opening=None)
        self.viewer.store.save()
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
            self._load(path, opening=None)

    def _gone(self, path):
        with self.viewer.scene_lock:
            tab = self.viewer.tabs.get(file_tab_name(path))
            if tab is None or tab.error is not None:
                return
            tab.error = f"{path}: the file is gone"
        self._loaded[path] = None
        send_tabs(self.viewer)
