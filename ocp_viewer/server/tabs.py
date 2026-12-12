"""The viewer's tabs: named scenes, one of them on screen.

A viewer used to hold one scene, so every `show()` replaced what was on screen
and a second picture needed a second viewer. Now it holds tabs, and the page
shows the active one. A tab is a `Scene` (the messages that draw it) plus the
measurement backend's model for it, so the measure tools work on whatever tab
is on screen.

Two kinds:

- a *shown* tab holds what `show()` sent. `show(..., scene="name")` names the
  tab, which is created on first use; a show without a name goes to the tab
  `show`, so a plain `show()` behaves as it did with one scene. A show makes its
  tab the active one: what was just shown is what the user wants to see.
- a *file* tab holds a 3D file the server read itself (`files.py`), and reloads
  when the file changes. A reload does not switch to the tab; opening it does.

`show()` opens a connection per message, so a tab cannot be a property of the
connection: the model message names it (`data.shapes.scene`), and the backend
model that `show()` sends right after it belongs to the same tab. `ui` configs
and clears are for the tab on screen.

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

from dataclasses import dataclass, field
from pathlib import Path

from .scene import Scene

# The tab a show goes to when it names none.
DEFAULT = "show"
SHOWN = "shown"
FILE = "file"

# A file tab's name: its path behind this prefix, so a show can never land in
# it by naming a scene like the file.
FILE_PREFIX = "file:"


def file_tab_name(path):
    return FILE_PREFIX + str(path)


def scene_name(message):
    """The tab a model message names, or None for the default one."""
    data = message.get("data") if isinstance(message, dict) else None
    shapes = data.get("shapes") if isinstance(data, dict) else None
    name = shapes.get("scene") if isinstance(shapes, dict) else None
    return name if isinstance(name, str) and name != "" else None


@dataclass
class Tab:
    name: str
    kind: str = SHOWN
    path: Path | None = None
    scene: Scene = field(default_factory=Scene)
    # The backend message (`B`) for the scene's model, as Python sent it.
    backend: str | None = None
    # A file tab that is being opened: its first model switches to it.
    opening: bool = False
    # Why the file could not be read the last time, for the page to say.
    error: str | None = None

    def label(self):
        return self.path.name if self.path is not None else self.name

    def title(self, viewer_title):
        """The page title while this tab is on screen, which Copy for agent puts in front of its line."""
        if self.path is not None:
            return _home_relative(self.path)
        if self.name == DEFAULT:
            return viewer_title
        return self.name


def _home_relative(path):
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


class Tabs:
    """The tabs in order of opening, and which one is on screen."""

    def __init__(self):
        self._tabs: dict[str, Tab] = {}
        self.active: str | None = None
        # The tab of the last model message, which the backend model after it
        # belongs to.
        self._last_model: str | None = None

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

    def add(self, name, kind=SHOWN, path=None):
        """The tab called `name`, created at the end if it is new."""
        tab = self._tabs.get(name)
        if tab is None:
            tab = Tab(name, kind, path)
            self._tabs[name] = tab
        return tab

    def _unnamed_target(self):
        """The tab a message that names none is for: the one on screen, else the default one."""
        tab = self.active_tab()
        if tab is None:
            tab = self.add(DEFAULT)
            self.active = DEFAULT
        return tab

    def take_data(self, payload, message):
        """Put a `D` message in its tab: (send it to the page, kept, tabs changed).

        A model goes to the tab it names; a clear or an animation to the tab on
        screen. A `data` message without parts, which the page ignores, is
        passed on to the page when its tab is on screen and kept nowhere.
        """
        kind = message.get("type") if isinstance(message, dict) else None
        if kind != "data":
            if self.active is None and kind != "clear":
                # An animation with nothing on screen: nothing to animate.
                return True, False, False
            before = (self.names(), self.active)
            kept = self._unnamed_target().scene.take_data(payload, message)
            return True, kept, before != (self.names(), self.active)

        name = scene_name(message) or DEFAULT
        tab = self._tabs.get(name)
        if tab is None:
            # Not a tab yet, and only a model with parts makes one.
            probe = Scene()
            if not probe.take_data(payload, message):
                return self.active in (None, name), False, False
            tab = self.add(name)
            tab.scene = probe
            changed = True
        else:
            if not tab.scene.take_data(payload, message):
                return self.active == name, False, False
            changed = False

        self._last_model = name
        if tab.error is not None:
            tab.error = None
            changed = True
        if tab.kind == SHOWN or tab.opening or self.active is None:
            tab.opening = False
            changed = changed or self.active != name
            self.active = name
        return self.active == name, True, changed

    def take_config(self, payload, message):
        """Keep a `ui` config in the tab on screen; whether it was kept."""
        tab = self.active_tab()
        return tab is not None and tab.scene.take_config(payload, message)

    def take_backend(self, payload):
        """Keep the backend model for the tab of the last model message; whether that tab is on screen."""
        name = self._last_model if self._last_model in self._tabs else self.active
        tab = self._tabs.get(name) if name is not None else None
        if tab is None:
            return True
        tab.backend = payload
        return name == self.active

    def select(self, name):
        """Put `name` on screen; whether that changed anything."""
        if name not in self._tabs or name == self.active:
            return False
        self.active = name
        return True

    def close(self, name):
        """Remove a tab; whether the tab on screen changed. A neighbour takes the closed active tab's place."""
        if name not in self._tabs:
            return False
        names = self.names()
        index = names.index(name)
        del self._tabs[name]
        if self._last_model == name:
            self._last_model = None
        if self.active != name:
            return False
        rest = self.names()
        self.active = rest[min(index, len(rest) - 1)] if rest else None
        return True

    def describe(self, viewer_title, recent=(), notice=None):
        """The `tabs` message for the page's tab strip."""
        active = self.active_tab()
        return {
            "type": "tabs",
            "tabs": [
                {
                    "id": tab.name,
                    "label": tab.label(),
                    "title": tab.title(viewer_title),
                    "kind": tab.kind,
                    "path": None if tab.path is None else str(tab.path),
                    "error": tab.error,
                }
                for tab in self._tabs.values()
            ],
            "active": self.active,
            "title": active.title(viewer_title) if active is not None else viewer_title,
            "recent": [str(path) for path in recent],
            "notice": notice,
        }
