"""The viewer's tabs: named scenes grouped by project, one of them on screen.

A viewer used to hold one scene, so every `show()` replaced what was on screen
and a second picture needed a second viewer. Now it holds tabs, and the page
shows the active one. A tab is a `Scene` (the messages that draw it) plus the
measurement backend's model for it, so the measure tools work on whatever tab
is on screen.

Two kinds:

- a *shown* tab holds what `show()` sent. `show(..., scene="name")` names the
  tab, which is created on first use; a show without a name goes to the tab
  `show`, so a plain `show()` behaves as it did with one scene.
- a *file* tab holds a 3D file the server read itself (`files.py`), and reloads
  when the file changes.

Every tab belongs to a project, which the page draws as a row of its own above
the project's tabs. A shown tab's project is what the show names
(`show(..., project="lamp")`); a file tab's is the folder name of the file's
Git repository (`file_tabs.py`). A tab without one is in the project None,
which the page calls "other". Tabs are told apart by project and name, so two
projects can each have a tab "main".

What goes on screen, decided 2026-12-13: Felix works on one project at a time
while agents show into several, and a show must not pull him away from the
project he is looking at. So:

- a show into the project on screen puts its tab on screen, as with one scene:
  what was just shown is what the user wants to see;
- a show into another project, and a file tab reloading off screen, only marks
  the tab `changed`, and so its project; the mark goes when the tab is shown;
- opening a file from the page puts it on screen whatever its project, since
  Felix asked for it; opening one from Python goes as a show does.

Each project remembers the tab it last had on screen, which the page returns
to when its project is clicked. Each tab remembers the page's camera when it
was last left, which a switch back to it restores; a tab never on screen
gets the camera its show asked for. Decided 2026-12-19 (Felix: views synced
between tabs by default are weird), in place of one camera per project kept
across switches within it: flipping between two models now goes through
versions of one tab, or a Ctrl+click on a tab in the page, which copies that
tab's camera (sent with the strip, `describe`) and pose onto the tab on
screen. While compare is on, a switch keeps the camera and remembers none:
the camera on screen is the comparison's, framing A wherever A goes.

A tab holds versions of its model, and the page steps through them, keeping
the camera. Decided 2026-12-13: a version is kept only when the show asks for
it (`show(..., new_version=True)`, or the new version's name), so an agent
re-showing while it works does not pile them up; a plain show replaces the
newest version, and a file tab's reload is a plain show. A show while Felix looks at an older version of
that tab puts the model on top and marks the tab changed, leaving him where he
is. A version is addressed by its tab and its index in the tab's list, oldest
first (`Tabs.version`): the compare feature's default baseline is "the tab's
previous version".

The comparison (compare.py) compares the tab on screen with pinned versions:
a shift-click on a tab pins it at the version it has on screen (`Tabs.pins`).
The pins are kept here, since they live and die with the versions: the cap
never drops a pinned version, a pin on the newest version follows plain shows
(which replace that version's scene), and closing a tab drops its pin.

`show()` opens a connection per message, so a tab cannot be a property of the
connection: the model message names it (`data.shapes.scene`, and
`data.shapes.project`), and the backend model that `show()` sends right after
it belongs to the same tab. `ui` configs and clears are for the tab on screen.

A tab also keeps the configurations Felix saved in its Joints panel
(`Tab.saved_poses`, `.scratch/viewer-joints/spec.md`): they belong to the
tab, not to a version, so a new show into the tab keeps them, as does a
version step. The page sends save, rename and delete (sockets.py, `_tab`)
and is sent them with the strip (`describe`); agents read them back
(sockets.py, `_poses`).

And the pose Felix left it in (`Tab.current_pose`): the page sends it when he
lets go of a joint or picks a choice, and a script that rebuilds the model
for it reads it back the same way. In memory only: it says what Felix just
did, which a restart of the viewer has no use for.

The tabs, with their versions, are kept on disk and come back after a
restart (tab_store.py, `restore`); the pins are not.

Not thread-safe by itself: the server holds `Viewer.scene_lock` around every
call, together with the relay that goes with it.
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

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import orjson

from ..files import MESH_SUFFIXES
from .scene import KEEP, Scene

# The tab a show goes to when it names none.
DEFAULT = "show"
SHOWN = "shown"
FILE = "file"

# A file tab's name: its path behind this prefix, so a show can never land in
# it by naming a scene like the file.
FILE_PREFIX = "file:"

# Who opened a file tab that is being read, which decides whether it goes on
# screen: Felix from the page always, Python as a show does.
BY_PAGE = "page"
BY_PYTHON = "python"

# The page's name for the project None.
OTHER = "other"

# The versions a tab keeps; the oldest goes first.
MAX_VERSIONS = 10

# Between a tab's project and its name in its id. A character no project or
# scene name has, so ids of different tabs never meet.
_ID_SEPARATOR = "\x1f"


def file_tab_name(path):
    return FILE_PREFIX + str(path)


def tab_id(project, name):
    """The id of the tab `name` in `project`: the name alone for the project None, as before projects."""
    return name if project is None else f"{project}{_ID_SEPARATOR}{name}"


class FileSignature(NamedTuple):
    """A file tab's file as it was at a load, which tells whether it changed since (file_tabs.py)."""

    mtime_ns: int
    size: int

    @classmethod
    def stored(cls, value):
        """The signature kept in the tab store's index (tab_store.py), a JSON list, or None for none."""
        return None if value is None else cls(*value)


def _shapes_value(message, key):
    """What the model message carries at `data.shapes[key]`, or None."""
    data = message.get("data") if isinstance(message, dict) else None
    shapes = data.get("shapes") if isinstance(data, dict) else None
    return shapes.get(key) if isinstance(shapes, dict) else None


def _shapes_name(message, key):
    """A non-empty string the model message carries at `data.shapes[key]`, or None."""
    name = _shapes_value(message, key)
    return name if isinstance(name, str) and name != "" else None


def scene_name(message):
    """The tab a model message names, or None for the default one."""
    return _shapes_name(message, "scene")


def project_name(message):
    """The project a model message names, or None."""
    return _shapes_name(message, "project")


def new_version(message):
    """Whether a model message asks its tab to keep a new version: (asked, the version's name or None)."""
    name = _shapes_name(message, "new_version")
    return name is not None or _shapes_value(message, "new_version") is True, name


@dataclass(eq=False)
class Version:
    """One version of a tab's model: what draws it, and what the measure tools work on.

    Compared by identity, as a pin (`Tabs.pins`) finds its version in the list.
    """

    scene: Scene = field(default_factory=Scene)
    # The backend message (`B`) for the scene's model, as Python sent it.
    backend: str | None = None
    # When its model last arrived (seconds since the epoch); the page names an
    # unnamed version by it.
    time: float = 0.0
    # What `show(new_version="...")` called it, else None.
    name: str | None = None

    def describe(self):
        if self.name is not None:
            return self.name
        return time.strftime("%H:%M:%S", time.localtime(self.time))

    def backend_model(self):
        """The model in the backend message, decoded, for the measure tools; None until it has arrived."""
        return orjson.loads(self.backend)["model"] if self.backend is not None else None


@dataclass
class Tab:
    # The id, `tab_id(project, name)`; the page selects and closes by it.
    name: str
    kind: str = SHOWN
    path: Path | None = None
    project: str | None = None
    # The name the show gave, without the project: what the strip shows.
    shown_as: str | None = None
    # Oldest first, and the index of the one on screen (or shown when the tab
    # is). A show puts its model in the newest.
    versions: list[Version] = field(default_factory=lambda: [Version()])
    version_index: int = 0
    # A file tab that is being opened, `BY_PAGE` or `BY_PYTHON`: its first
    # model may put it on screen.
    opening: str | None = None
    # Why the file could not be read the last time, for the page to say.
    error: str | None = None
    # A new scene arrived while another tab was on screen.
    changed: bool = False
    # When its scene last arrived, in models since the viewer started.
    updated: int = 0
    # The configurations Felix saved, in the order he saved them:
    # {"name", "values": {joint: number}, "choices": {choice: option},
    #  "note": str | None, "time": epoch s}.
    saved_poses: list[dict] = field(default_factory=list)
    # The pose the page last sent for the tab, None until it has:
    # {"values": {joint: number}, "choices": {choice: option}, "time": epoch s}.
    current_pose: dict | None = None

    @property
    def scene(self):
        """The scene of the version on screen."""
        return self.versions[self.version_index].scene

    @property
    def version(self):
        """The version on screen."""
        return self.versions[self.version_index]

    @property
    def backend(self):
        return self.version.backend

    @property
    def holds_mesh(self):
        """Whether it is a file tab of triangles (STL, 3MF, GLB), which has no B-rep for booleans."""
        return self.kind == FILE and self.path is not None and self.path.suffix.lower() in MESH_SUFFIXES

    def newest(self):
        return self.version_index == len(self.versions) - 1

    def label(self):
        if self.path is not None:
            return self.path.name
        return self.shown_as or self.name

    def title(self, viewer_title):
        """The page title while this tab is on screen, which Copy for agent puts in front of its line."""
        if self.path is not None:
            title = _home_relative(self.path)
        elif self.project is None:
            title = viewer_title if self.name == DEFAULT else self.name
        else:
            title = f"{self.project}: {self.label()}"
        if len(self.versions) > 1:
            on_screen = self.versions[self.version_index]
            title += f" ({self.version_index + 1}/{len(self.versions)} {on_screen.describe()})"
        return title

    # -- saved configurations ---------------------------------------------------
    #
    # Each returns None, or why it did nothing, for the page to say. The
    # values are not checked against the model's joints: the server does not
    # read the mechanism (models are relayed as they came), and a saved pose
    # outlives the joints it names, as the page's pose kept by joint name does.

    def save_pose(self, name, values, note, now, choices=None):
        """Save the configuration `name`, replacing one of that name in its place."""
        pose = {"name": name, "values": values, "choices": choices or {}, "note": note, "time": now}
        for index, saved in enumerate(self.saved_poses):
            if saved["name"] == name:
                self.saved_poses[index] = pose
                return
        self.saved_poses.append(pose)
        return

    def rename_pose(self, name, new_name):
        if any(saved["name"] == new_name for saved in self.saved_poses if saved["name"] != name):
            return f"a configuration is already named {new_name!r}"
        for saved in self.saved_poses:
            if saved["name"] == name:
                saved["name"] = new_name
                return None
        return f"no configuration is named {name!r}"

    def delete_pose(self, name):
        kept = [saved for saved in self.saved_poses if saved["name"] != name]
        if len(kept) == len(self.saved_poses):
            return f"no configuration is named {name!r}"
        self.saved_poses = kept
        return None

    def keep_current_pose(self, values, choices, now):
        """Keep the pose the page sent: the joints' values and the choices' options, and when it arrived."""
        self.current_pose = {"values": values, "choices": choices, "time": now}

    def keep_new_version(self, scene, name, now, pinned=()):
        """Put `scene` on top as the newest version; drop the oldest beyond `MAX_VERSIONS`.

        A tab on its newest version moves on to the new one. One on an older
        version stays there, and that version is never dropped, even when it
        is the oldest: the page still shows it, so the one after it goes
        instead. Neither are the versions in `pinned`, which the comparison
        holds. A tab has one pin, so there is always an older version to drop.
        """
        follow = self.newest()
        self.versions.append(Version(scene=scene, time=now, name=name))
        if follow:
            self.version_index = len(self.versions) - 1
        while len(self.versions) > MAX_VERSIONS:
            dropped = next(
                index
                for index, version in enumerate(self.versions)
                if index != self.version_index and version not in pinned
            )
            del self.versions[dropped]
            if dropped < self.version_index:
                self.version_index -= 1


def copy_of_saved_pose(pose):
    """A saved configuration as a dict of its own, for another tab or another thread to hold.

    With `choices`, which one saved before there were choices lacks: every
    reader (the page, `saved_poses`) then finds the key.
    """
    return dict(pose, values=dict(pose["values"]), choices=dict(pose.get("choices") or {}))


def _home_relative(path):
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


class Tabs:
    """The tabs in the order the page draws them, which one is on screen, and what each project remembers."""

    def __init__(self):
        self._tabs: dict[str, Tab] = {}
        self.active: str | None = None
        # The tab of the last model message, which the backend model after it
        # belongs to.
        self._last_model: str | None = None
        # A backend model that arrived before its model message, for the
        # version the next model goes to (`take_backend`).
        self._early_backend: str | None = None
        # project -> the id of its tab last on screen; tab id -> the page's
        # camera when it last switched away from the tab.
        self._project_tab: dict[str | None, str] = {}
        self._cameras: dict[str, dict] = {}
        self._models = 0
        # The pinned versions, for the comparison (compare.py), in the order
        # they were pinned, which letters them B, C, ...: (tab id, Version),
        # one per tab. A pin holds the Version itself, not its index, so it
        # stays on its version as versions come and go, and follows plain
        # shows into it, which replace the version's scene in place.
        self.pins: list[tuple[str, Version]] = []

    def __len__(self):
        return len(self._tabs)

    def __contains__(self, name):
        return name in self._tabs

    def get(self, name):
        return self._tabs.get(name)

    def names(self):
        return list(self._tabs)

    def active_tab(self):
        return self._tabs.get(self.active) if self.active is not None else None

    def version(self, name, index):
        """The version `index` (oldest first) of the tab `name`, or None."""
        tab = self._tabs.get(name)
        if tab is None or not 0 <= index < len(tab.versions):
            return None
        return tab.versions[index]

    def restore(self, tabs, active, project_tabs, cameras):
        """Take back the tabs a restart kept (tab_store.py), in the strip's order, and what the projects remembered.

        `project_tabs` and `cameras` are `remembered()` as it was; what no
        longer fits the tabs (a tab dropped since) is left out.
        """
        self._tabs = {tab.name: tab for tab in tabs}
        projects = self.projects()
        self._project_tab = {project: name for project, name in project_tabs.items() if name in self._tabs}
        self._cameras = {name: camera for name, camera in cameras.items() if name in self._tabs}
        self._models = max((tab.updated for tab in tabs), default=0)
        self.active = None
        if active in self._tabs:
            self.active = active
        elif projects:
            # The tab on screen was dropped (another format): the first project's.
            self._put_on_screen(self.project_tab(projects[0]))

    def remembered(self):
        """What the projects and tabs remember, as copies: (project -> its tab last on screen, tab id -> camera)."""
        return dict(self._project_tab), dict(self._cameras)

    def row_index(self, name):
        """The place of the tab `name` in its project's row, or None."""
        tab = self._tabs.get(name)
        if tab is None:
            return None
        return [n for n, t in self._tabs.items() if t.project == tab.project].index(name)

    def add(self, name, kind=SHOWN, path=None, project=None, shown_as=None):
        """The tab with the id `name`, created at the end if it is new."""
        tab = self._tabs.get(name)
        if tab is None:
            tab = Tab(name, kind, path, project, shown_as)
            self._tabs[name] = tab
        return tab

    def insert(self, tab, row):
        """Put `tab`, a closed tab reopened, back at the place `row` in its project's row (past the end is the end).

        Its project's row may have changed since it closed; the place is
        counted among the tabs there now. A project that has gone from the
        strip comes back at the end, as a new project does (`add`).
        """
        names = list(self._tabs)
        row_names = [n for n, t in self._tabs.items() if t.project == tab.project]
        if row < len(row_names):
            position = names.index(row_names[max(row, 0)])
        elif row_names:
            position = names.index(row_names[-1]) + 1
        else:
            position = len(names)
        names.insert(position, tab.name)
        self._tabs[tab.name] = tab
        self._reorder(names)

    # -- pins ------------------------------------------------------------------

    def toggle_pin(self, name):
        """Pin the tab `name` at the version it has on screen, or unpin it; whether anything changed.

        One pin per tab: a shift-click on a pinned tab unpins it whatever
        version it shows. To pin an older version, step to it first.
        """
        tab = self._tabs.get(name)
        if tab is None:
            return False
        if self.pin_letter(name) is not None:
            self._unpin(name)
        else:
            self.pins.append((name, tab.version))
        return True

    def _unpin(self, name):
        self.pins = [(pinned, version) for pinned, version in self.pins if pinned != name]

    def pin_letter(self, name):
        """The letter of the tab's pin, or None: B, C, ... in the order of the pins, since A is the tab on screen."""
        for position, (pinned, _version) in enumerate(self.pins):
            if pinned == name:
                return chr(ord("B") + position)
        return None

    # -- projects --------------------------------------------------------------

    def projects(self):
        """The projects that have tabs, in the order of their first tab; the project None last."""
        order = list(dict.fromkeys(tab.project for tab in self._tabs.values()))
        if None in order:
            order.remove(None)
            order.append(None)
        return order

    def project_tab(self, project):
        """The tab a click on `project` goes to: the one it last had on screen, else its newest scene."""
        name = self._project_tab.get(project)
        if name in self._tabs and self._tabs[name].project == project:
            return name
        tabs = [tab for tab in self._tabs.values() if tab.project == project]
        return max(tabs, key=lambda tab: tab.updated).name if tabs else None

    def in_project_on_screen(self, tab):
        """Whether `tab` may go on screen for a show: nothing is, or its project is."""
        active = self.active_tab()
        return active is None or active.project == tab.project

    def _put_on_screen(self, name):
        tab = self._tabs[name]
        self.active = name
        tab.changed = False
        self._project_tab[tab.project] = name

    def camera(self, name):
        """The page's camera when it last left the tab `name`, or None: never left, or forgotten."""
        return self._cameras.get(name)

    def _camera_for(self, leaving, arriving, camera, keep):
        """Where the page's camera goes when it switches from `leaving` to `arriving`: see `Scene.messages`.

        `camera` is the page's camera now, kept for the tab it leaves.
        `keep`: compare is on, and the camera is the comparison's (module
        docstring): it stays, and is no tab's to remember.
        """
        if keep:
            return KEEP
        self._remember_camera(leaving, camera)
        return self._cameras.get(arriving.name)

    def _remember_camera(self, leaving, camera):
        if leaving is not None and camera:
            self._cameras[leaving.name] = dict(camera)

    # -- what arrives from Python ----------------------------------------------

    def _unnamed_target(self):
        """The tab a message that names none is for: the one on screen, else the default one."""
        tab = self.active_tab()
        if tab is None:
            tab = self.add(DEFAULT, shown_as=DEFAULT)
            self._put_on_screen(DEFAULT)
        return tab

    def take_data(self, payload, message, camera=None):
        """Put a `D` message in its tab: (send it to the page, kept, tabs changed).

        `camera` is the page's camera now, remembered for the tab on screen
        when the model puts another tab there (None while compare is on).

        A model goes to the tab it names, into a new version when it asks for
        one and the tab has a model, else in place of the newest version; a
        clear or an animation to the version on screen. A `data` message
        without parts, which the page ignores, is passed on to the page when
        its tab is on screen and kept nowhere.
        """
        kind = message.get("type") if isinstance(message, dict) else None
        if kind != "data":
            if self.active is None and kind != "clear":
                # An animation with nothing on screen: nothing to animate.
                return True, False, False
            before = (self.names(), self.active)
            kept = self._unnamed_target().scene.take_data(payload, message)
            return True, kept, before != (self.names(), self.active)

        shown_as = scene_name(message) or DEFAULT
        project = project_name(message)
        name = tab_id(project, shown_as)
        # A model without parts makes no tab and no version (`Scene.take_data`).
        scene = Scene()
        if not scene.take_data(payload, message):
            return self.active in (None, name), False, False
        asked, version_name = new_version(message)
        now = time.time()

        tab = self._tabs.get(name)
        if tab is None:
            tab = self.add(name, project=project, shown_as=shown_as)
            tab.versions = [Version(scene=scene, time=now, name=version_name)]
            had_scene = False
            looking_back = False
            changed = True
        else:
            had_scene = not tab.versions[-1].scene.is_empty()
            # Felix is stepping through this tab's older versions: he stays.
            # Otherwise the tab shows its newest version from now on, set
            # before a new version is kept so that the cap drops the oldest,
            # not the version the tab showed when it was last on screen.
            looking_back = name == self.active and not tab.newest()
            if not looking_back:
                tab.version_index = len(tab.versions) - 1
            if asked and had_scene and tab.kind == SHOWN:
                tab.keep_new_version(scene, version_name, now, [version for _name, version in self.pins])
                changed = True
            else:
                newest = tab.versions[-1]
                newest.scene, newest.time = scene, now
                # The B-rep of the model replaced; the new one follows it
                # (`take_backend`), and until then the comparison's diff
                # must not read the old one as the new model's.
                newest.backend = None
                # An unnamed version is named by its time, which moved.
                changed = len(tab.versions) > 1

        if self._early_backend is not None:
            tab.versions[-1].backend, self._early_backend = self._early_backend, None

        self._models += 1
        tab.updated = self._models
        self._last_model = name
        if tab.error is not None:
            tab.error = None
            changed = True

        if looking_back:
            if not tab.changed:
                tab.changed = True
                changed = True
            return False, True, changed

        if self.active is None:
            on_screen = True
        elif tab.kind == FILE and tab.opening is None:
            on_screen = False  # a reload
        elif tab.opening == BY_PAGE:
            on_screen = True
        else:
            on_screen = self.in_project_on_screen(tab)
        # A file tab restored at start has nothing new to tell.
        restored = tab.kind == FILE and tab.opening is None and not had_scene
        tab.opening = None

        if on_screen:
            if self.active != name:
                changed = True
                self._remember_camera(self.active_tab(), camera)
            self._put_on_screen(name)
        elif name != self.active and not restored and not tab.changed:
            tab.changed = True
            changed = True
        return self.active == name, True, changed

    def take_config(self, payload, message):
        """Keep a `ui` config in the tab on screen; whether it was kept."""
        tab = self.active_tab()
        return tab is not None and tab.scene.take_config(payload, message)

    def take_backend(self, payload):
        """Keep the backend model for the tab of the last model message; whether it is on screen.

        The last model went to its tab's newest version, so the backend model
        belongs there too. Unless that version has its backend model already:
        `show()` sends the two on connections of their own, one thread each
        here, and the backend model may be taken first. It then belongs to
        the model still on its way, and waits for it (`take_data`). With no
        tab at all it is measured at once too, as before tabs.
        """
        name = self._last_model if self._last_model in self._tabs else self.active
        tab = self._tabs.get(name) if name is not None else None
        if tab is None or tab.versions[-1].backend is not None:
            self._early_backend = payload
            return tab is None
        tab.versions[-1].backend = payload
        return name == self.active and tab.newest()

    # -- what the page asks for --------------------------------------------------

    def select(self, name, camera=None, keep_camera=False):
        """Put `name` on screen: (whether that changed anything, where the page's camera goes).

        `camera` is the page's camera now (`scene.CAMERA_KEYS`), remembered
        for the tab the switch leaves; `keep_camera` while compare is on
        (`_camera_for`).
        """
        if name not in self._tabs or name == self.active:
            return False, None
        view = self._camera_for(self.active_tab(), self._tabs[name], camera, keep_camera)
        self._put_on_screen(name)
        return True, view

    def select_version(self, name, index, camera=None, keep_camera=False):
        """Put the version `index` of the tab `name` on screen: as `select`.

        Stepping within the tab on screen keeps the camera: it is a blink
        between two versions. Reaching the newest clears the tab's mark,
        which a show while Felix looked back set.
        """
        if self.version(name, index) is None:
            return False, None
        tab = self._tabs[name]
        if name != self.active:
            tab.version_index = index
            return self.select(name, camera, keep_camera)
        if index == tab.version_index:
            return False, None
        tab.version_index = index
        if tab.newest():
            tab.changed = False
        return True, KEEP

    def close(self, name, keep_camera=False):
        """Remove a tab: (whether the tab on screen changed, where the page's camera goes).

        A neighbour in the same project takes the closed active tab's place,
        as in a browser; the last tab of a project gives its place to the
        neighbouring project's tab. The tab that takes the place gets the
        camera it had when it was left (`keep_camera`: compare is on, the
        camera stays).
        """
        if name not in self._tabs:
            return False, None
        tab = self._tabs[name]
        row = [n for n, t in self._tabs.items() if t.project == tab.project]
        index = row.index(name)
        projects = self.projects()
        del self._tabs[name]
        self._cameras.pop(name, None)
        self._unpin(name)
        row.remove(name)
        if self._last_model == name:
            self._last_model = None
        if not row:
            # The project is gone from the strip, and what it remembered with it.
            self._project_tab.pop(tab.project, None)
        if self.active != name:
            return False, None

        if row:
            self._put_on_screen(row[min(index, len(row) - 1)])
            return True, KEEP if keep_camera else self._cameras.get(self.active)
        rest = self.projects()
        if not rest:
            self.active = None
            return True, None
        # The project that took the closed one's place in the row, else the one before it.
        position = projects.index(tab.project)
        project = rest[min(position, len(rest) - 1)]
        self._put_on_screen(self.project_tab(project))
        return True, KEEP if keep_camera else self._cameras.get(self.active)

    # -- the order, which the page rearranges -------------------------------------
    #
    # The order of `_tabs` is the order the page draws, so it is the one thing
    # that says where a tab or a project stands: a project stands where its
    # first tab does. A show's new tab goes to the end (`add`), and so does a
    # new project, before "other", which `projects` always puts last.

    def _reorder(self, names):
        self._tabs = {name: self._tabs[name] for name in names}

    def move(self, name, index):
        """Move the tab `name` to `index` in its project's row (past the end is the end); whether it moved.

        The tab trades places with the tabs of its own project only; the
        other projects' tabs keep theirs.
        """
        tab = self._tabs.get(name)
        if tab is None:
            return False
        row = [n for n, t in self._tabs.items() if t.project == tab.project]
        new_row = [n for n in row if n != name]
        new_row.insert(max(0, min(index, len(new_row))), name)
        if new_row == row:
            return False
        # The project's tabs take the slots its tabs had, in the new order.
        rearranged = iter(new_row)
        self._reorder([next(rearranged) if t.project == tab.project else n for n, t in self._tabs.items()])
        return True

    def move_project(self, project, index):
        """Move `project` to `index` in the project row, never past "other"; whether it moved.

        "other" (the project None) does not move: it stays last. The tabs are
        regrouped project by project in the new order, each project's in its
        own, so that the first tab of each stands where the project does.
        """
        order = self.projects()
        if project is None or project not in order:
            return False
        named = [p for p in order if p is not None and p != project]
        named.insert(max(0, min(index, len(named))), project)
        if named == [p for p in order if p is not None]:
            return False
        position = {p: i for i, p in enumerate(named)}
        position[None] = len(named)
        self._reorder(sorted(self._tabs, key=lambda n: position[self._tabs[n].project]))
        return True

    def describe(self, viewer_title, recent=(), notice=None):
        """The `tabs` message for the page's tab strip.

        `recent` holds (path, project) pairs, most recent first.
        """
        active = self.active_tab()
        return {
            "type": "tabs",
            "projects": [
                {
                    "id": project,
                    "label": OTHER if project is None else project,
                    "tab": self.project_tab(project),
                    "changed": any(t.changed for t in self._tabs.values() if t.project == project),
                    "active": active is not None and active.project == project,
                    # The letters of its pinned tabs, so a pin in a project
                    # off screen still shows.
                    "pin": "".join(
                        letter
                        for letter in (self.pin_letter(n) for n, t in self._tabs.items() if t.project == project)
                        if letter is not None
                    )
                    or None,
                }
                for project in self.projects()
            ],
            "tabs": [
                {
                    "id": tab.name,
                    "label": tab.label(),
                    "title": tab.title(viewer_title),
                    "kind": tab.kind,
                    "path": None if tab.path is None else str(tab.path),
                    "project": tab.project,
                    "changed": tab.changed,
                    "error": tab.error,
                    "versions": [
                        {"index": index, "name": version.name, "time": version.time}
                        for index, version in enumerate(tab.versions)
                    ],
                    "version": tab.version_index,
                    # The model a click on the tab shows, by the key the page
                    # keeps it under, or null: what "preload all" fetches.
                    "key": tab.scene.key,
                    "pin": self.pin_letter(tab.name),
                    "saved_poses": tab.saved_poses,
                    # Where the page's camera was when it last left the tab,
                    # or null: what a Ctrl+click on the tab copies.
                    "camera": self._cameras.get(tab.name),
                }
                for tab in self._tabs.values()
            ],
            "active": self.active,
            "title": active.title(viewer_title) if active is not None else viewer_title,
            "recent": [{"path": str(path), "project": project} for path, project in recent],
            "notice": notice,
        }
