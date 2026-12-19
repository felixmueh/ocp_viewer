"""Recipe links: a tab link that says where its scene comes from, so a tab this viewer does not hold is built.

A tab link (pages.py, `/go`) finds a tab this viewer has shown. On another
machine, or once a closed tab has expired, it finds nothing. A recipe link
also says what shows the scene, and the viewer then runs it:

    /go?project=lamp&tab=shade&from=cad/shade:exploded&transparent=glass*
    /go?project=lamp&worktree=wide&tab=wide: shade&from=cad/shade

- `from`: the folder, from the checkout's root, and what ocpview shows in it:
  MODULE, MODULE:FUNC or a 3D file.
- `worktree`: the checkout, `.worktrees/<worktree>` of the project, when it is
  not the main one. Its tabs carry its name, as ocpview names them.
- ocpview's scene options (`OPTIONS`), each as `name=value`.

The project is a folder of that name in the viewer's `--projects` folder, and
the scene is shown by the viewer's `--ocpview` script, run there as an agent
runs it: `ocpview.py shade:exploded --live --tab=shade --transparent=glass*`.

A link runs code, so it is held to what an agent could have shown anyway: a
module or file inside a project's checkout, with scene options only. Who may
ask is pages.py's part.
"""

import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

# ocpview's options that say what the scene is. The others write files, keep
# versions or stop the viewer, and are not a link's to give.
OPTIONS = (
    "view", "focus", "width", "center", "cut", "only", "hide", "dim", "label", "holes", "caption",
    "transparent", "pose",
)  # fmt: skip
FILE_TYPES = (".step", ".stp", ".stl", ".3mf", ".glb", ".gltf")

# A folder or file name in a link: nothing hidden, nothing ocpview would read
# as an option, no way up.
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(:[A-Za-z_][A-Za-z0-9_]*)?")

BUILD_TIMEOUT_S = 30 * 60
# What a failed build's page shows of ocpview's output: its end, where the error is.
OUTPUT_KEPT = 4000

BUILDING = "building"
FAILED = "failed"


class CannotBuild(Exception):
    """Why a recipe is not built, for the page; `bad_link` when the link itself is wrong rather than this machine
    lacking what it names."""

    def __init__(self, why, bad_link=False):
        super().__init__(why)
        self.bad_link = bad_link


@dataclass(frozen=True)
class Recipe:
    """What a recipe link asks to be shown; `problem` is what is wrong with the link itself, or None."""

    project: str | None
    worktree: str | None
    tab: str
    source: str
    options: tuple[tuple[str, str], ...]

    @classmethod
    def read(cls, query, project, tab):
        """The recipe in a tab link's query (`parse_qs` with blank values kept), or None for a plain tab link."""
        if "from" not in query:
            return None
        worktree = query.get("worktree", [None])[0] or None
        options = tuple((name, value) for name in OPTIONS for value in query.get(name, []))
        return cls(project, worktree, tab, query["from"][0], options)

    @property
    def folder(self):
        """The folder the scene is shown from, from the checkout's root."""
        return self.source.rpartition("/")[0]

    @property
    def what(self):
        """What ocpview shows in the folder: MODULE, MODULE:FUNC or a 3D file's name."""
        return self.source.rpartition("/")[2]

    @property
    def is_file(self):
        return self.what.lower().endswith(FILE_TYPES)

    @property
    def tab_option(self):
        """The `--tab` that makes ocpview name the tab as the link does, None for the checkout's default tab.

        ocpview names a tab after its checkout: `main` or the worktree's name
        without `--tab`, and the worktree's name in front of a `--tab`.
        """
        if self.worktree is None:
            return None if self.tab == "main" else self.tab
        if self.tab == self.worktree:
            return None
        return self.tab.removeprefix(f"{self.worktree}: ")

    @property
    def problem(self):
        if self.project is None or _NAME.fullmatch(self.project) is None:
            return "a link that says where its scene comes from names its project (?project=…), a folder's name"
        if self.worktree is not None:
            if _NAME.fullmatch(self.worktree) is None:
                return f"worktree={self.worktree!r} is not a worktree's folder name"
            if self.tab != self.worktree and not self.tab.startswith(f"{self.worktree}: "):
                return (
                    f"a scene shown from the worktree {self.worktree} is in a tab named “{self.worktree}: …”, "
                    f"not “{self.tab}”"
                )
        folders = self.folder.split("/") if self.folder else []
        if any(_NAME.fullmatch(folder) is None for folder in folders):
            return f"from={self.source!r} does not name a folder from the checkout's root (no hidden folders, no “..”)"
        named = _NAME.fullmatch(self.what) is not None and self.is_file
        if not named and _MODULE.fullmatch(self.what) is None:
            return (
                f"from={self.source!r} ends in neither a module (MODULE or MODULE:FUNC) nor a 3D file "
                f"({', '.join(FILE_TYPES)})"
            )
        return None

    def command(self, python, ocpview):
        tab = [] if self.tab_option is None else [f"--tab={self.tab_option}"]
        return [python, ocpview, self.what, "--live", *tab, *(f"--{name}={value}" for name, value in self.options)]


class Recipes:
    """Builds the tabs recipe links ask for: one at a time, each on a thread of its own."""

    def __init__(self, viewer, projects, ocpview):
        self._viewer = viewer
        self._projects = None if projects is None else Path(projects).expanduser()
        self._ocpview = None if ocpview is None else Path(ocpview).expanduser()
        # Tab id -> (BUILDING, None) or (FAILED, why): a tab that was built is a tab, and no longer here.
        self._builds = {}
        self._lock = threading.Lock()
        # A build takes a core and memory by the gigabyte; a page of links followed at once queues up.
        self._one_at_a_time = threading.Lock()

    def folder(self, recipe):
        """The folder to show the recipe's scene from; raises `CannotBuild` with what to tell Felix instead."""
        if recipe.problem is not None:
            raise CannotBuild(recipe.problem, bad_link=True)
        if self._projects is None or self._ocpview is None:
            raise CannotBuild(
                "its link says how to build it, but this viewer was started without --projects and --ocpview "
                "(ocpview.py starts it with both)"
            )
        project = self._projects / recipe.project
        if not project.is_dir():
            raise CannotBuild(f"its link says how to build it, but there is no project {recipe.project} in {self._projects}")
        checkout = project
        if recipe.worktree is not None:
            checkout = project / ".worktrees" / recipe.worktree
            if not checkout.is_dir():
                raise CannotBuild(
                    f"its link builds it in a worktree, but there is no worktree {recipe.worktree} of "
                    f"{recipe.project} on this machine: add it for the branch the scene is on ({checkout})"
                )
        folder = checkout / recipe.folder
        # A link reaches only into its checkout, whatever a symlink in it points at.
        if not folder.resolve().is_relative_to(checkout.resolve()):
            raise CannotBuild(f"from={recipe.source!r} does not name a folder from the checkout's root", bad_link=True)
        if recipe.is_file:
            if not (folder / recipe.what).is_file():
                raise CannotBuild(f"its link shows the file {recipe.source}, which is not there: build it first ({checkout})")
        else:
            module = recipe.what.partition(":")[0]
            if not (folder / f"{module}.py").is_file() and not (folder / module / "__init__.py").is_file():
                script = f"{recipe.folder}/{module}.py" if recipe.folder else f"{module}.py"
                raise CannotBuild(f"its link builds it from {recipe.source}, but there is no {script} in {checkout}")
        return folder

    def state(self, name):
        """(BUILDING, None), (FAILED, why) or None for the tab `name`."""
        with self._lock:
            return self._builds.get(name)

    def forget(self, name):
        """A failure has been told: the next request for the tab builds again."""
        with self._lock:
            if self._builds.get(name, (None,))[0] == FAILED:
                del self._builds[name]

    def start(self, name, recipe, folder, show):
        """Build the tab `name` in `folder` unless it is being built; `show()` then puts it on screen (None, or
        why not)."""
        with self._lock:
            if self._builds.get(name, (None,))[0] == BUILDING:
                return
            self._builds[name] = (BUILDING, None)
        threading.Thread(
            target=self._build, args=(name, recipe, folder, show), name="ocp-viewer-recipe", daemon=True
        ).start()

    def _build(self, name, recipe, folder, show):
        command = recipe.command(sys.executable, str(self._ocpview))
        # ocpview shows in the live viewer on this port: the one that was asked.
        environment = {**os.environ, "OCPVIEW_LIVE_PORT": str(self._viewer.port)}
        with self._one_at_a_time:
            try:
                run = subprocess.run(
                    command,
                    cwd=folder,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=BUILD_TIMEOUT_S,
                    check=False,
                )
                output, failed = run.stdout, run.returncode != 0
            except subprocess.TimeoutExpired as ex:
                output, failed = f"{ex.stdout or ''}\nstopped after {BUILD_TIMEOUT_S // 60} minutes", True
            except OSError as ex:
                output, failed = str(ex), True
        output = output.strip()[-OUTPUT_KEPT:]
        why = output if failed else show()
        if why is not None and not failed:
            why = f"ocpview ran, but the viewer has no such tab afterwards ({why}). It said:\n{output}"
        with self._lock:
            if why is None:
                del self._builds[name]
            else:
                self._builds[name] = (FAILED, why)
