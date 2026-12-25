"""What the running viewer knows: its clients, its config, and its state.

One object rather than module globals, so that two viewers in one process are
two viewers - the defect the same restructuring closed on the Python client
side. `serve` builds one and binds it into the two handlers it hands the
server.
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

import threading

import orjson
from ocp_viewer_core.backend import ViewerBackend

from .compare import Comparison
from .file_tabs import FileTabs
from .machines import Machines
from .recipes import Recipes
from .settings import resolve
from .tab_store import TabStore
from .tabs import Tabs

# The closed tabs the page's `+` menu offers to reopen, most recent first.
RECENTLY_CLOSED = 10


class Viewer:
    """The state one running viewer has."""

    def __init__(self, params):
        self.params = params
        self.debug = params.get("debug", False)
        self.host = params.get("host", "127.0.0.1")
        self.port = params.get("port", 3939)
        self.max_reconnect_attempts = params.get("max_reconnect_attempts")
        self.title = params.get("title", "OCP Viewer")

        self.config = resolve(params)
        self.status = {}
        self.last_changes = {}

        # The two ends: a user's Python process, and the browser. Either can
        # come and go, and both are recorded when they first say something.
        self.python = None
        self.browser = None

        # True until the first real model arrives, which is what tells the
        # config call that the logo is still on screen.
        self.splash = True

        # The tabs and their scenes, for the page on screen and for a page
        # that registers later (tabs.py). The lock makes keeping a message and
        # relaying it one step, and so is registering a page and replaying the
        # scene to it: otherwise a model arriving while a page registers could
        # reach it before the older scene being replayed, and be replaced by
        # it. A tab switch holds it too.
        self.tabs = Tabs()
        # Whether the view compares the tab on screen with other versions,
        # and how (compare.py); under the scene lock too.
        self.compare = Comparison()
        # Re-entrant: the file tabs send the tab strip both with and without it.
        self.scene_lock = threading.RLock()
        # Files opened in tabs, most recent first, for the page to offer.
        self.recent = []
        # Opens, reloads and remembers the file tabs; `start` it once the
        # server runs.
        self.files = FileTabs(self)
        # Keeps the tabs on disk; `restore` them once the port is known.
        self.store = TabStore(self)
        # Builds the tabs that recipe links ask for and this viewer does not
        # hold (recipes.py): from the projects in `--projects`, with `--ocpview`.
        self.recipes = Recipes(self, params.get("projects"), params.get("ocpview"))

        # The viewers on other machines, for the page to show (machines.py).
        self.machines = Machines()

        # The files Python asked screenshots for and the page has not answered
        # yet, one entry per request. A list, because two requests for one file
        # are two answers. The lock, because the request and the answer are
        # handled on two connections, and so on two threads.
        self._screenshots = []
        self._screenshots_lock = threading.Lock()

        # No transport: the backend computes and returns, and `sockets._update`
        # - which already holds the browser's socket - is what delivers.
        self.backend = ViewerBackend()
        # Whether the backend has yet to be given the model of the tab on
        # screen, which waits until a measure tool is used (sockets.py).
        self.measure_due = False

    def log(self, *message):
        if self.debug:
            print("Debug:", *message)

    def no_browser(self):
        print(
            "\nNo browser registered. Please open the viewer in a browser "
            "or refresh the viewer page\n"
        )

    def ask_screenshot(self, filename):
        """Record that Python asked for a screenshot into `filename`."""
        with self._screenshots_lock:
            self._screenshots.append(filename)

    def take_screenshot(self, filename):
        """Whether a screenshot into `filename` was asked for; the request is used up."""
        with self._screenshots_lock:
            if filename in self._screenshots:
                self._screenshots.remove(filename)
                return True
            return False

    def reconfigure(self):
        """Re-read the settings, for a client asking what they are now."""
        self.config = resolve(self.params)
        self.config["_splash"] = self.splash
        return self.config

    def tabs_message(self, notice=None):
        """The `tabs` message that draws the page's tab strip, encoded for the page."""
        recent = [(path, self.files.projects.get(path)) for path in self.recent]
        message = self.tabs.describe(self.title, recent, notice)
        message["compare"] = self.compare.describe(self.tabs)
        # Under the scene lock, as every caller sends it.
        message["closed"] = [closed.describe() for closed in self.store.closed_tabs()[:RECENTLY_CLOSED]]
        return orjson.dumps(message).decode("utf-8")

    def record(self, changes):
        """Take the browser's report of what changed, and keep the picture."""
        diff = {
            key: value
            for key, value in changes.items()
            if key not in self.last_changes or self.last_changes[key] != value
        }
        if diff:
            self.log("Incremental UI changes", diff)
        self.last_changes = dict(changes)
        self.status.update(changes)
        return diff
