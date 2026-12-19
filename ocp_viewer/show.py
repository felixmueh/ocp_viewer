"""The show family, bound to this host's viewer.

The pipeline is `ocp_viewer_core.show.Viewer`; what is here is the one Viewer
this process shows through and the names bound off it. Bound methods and
nothing else - `show` carries 84 keywords, and a wrapper would have to restate
every one to keep hover and completion.

The same file, the same names and the same reasoning as ocp_vscode's show.py.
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

from pathlib import Path

from ocp_viewer_core.comms import MessageType
from ocp_viewer_core.show import ignore_camera_warnings, none_filter

from ocp_viewer.annotations import AnnotatingViewer, with_annotations
from ocp_viewer.comms import comms
from ocp_viewer.config import config

__all__ = [
    "Animation",
    "get_colormap",
    "get_last_paths",
    "ignore_camera_warnings",
    "none_filter",
    "open_file",
    "push_object",
    "remove_object",
    "reset_show",
    "save_screenshot",
    "saved_poses",
    "set_colormap",
    "show",
    "show_all",
    "show_clear",
    "show_object",
    "show_objects",
    "unset_colormap",
]

# `None` is the handle type: the browser hands nothing back, so `show` returns
# None here.
viewer = AnnotatingViewer(config)

# The one exception to "bound methods and nothing else": `show` takes the
# annotation keywords (dims, labels, highlight, ...) on top of the core's, and
# hands the rest through. Its signature is the core's plus those, for help().
show = with_annotations(viewer)
show_object = viewer.show_object
show_objects = viewer.show_objects
show_all = viewer.show_all
show_clear = viewer.show_clear
push_object = viewer.push_object
remove_object = viewer.remove_object
reset_show = viewer.reset_show
save_screenshot = viewer.save_screenshot

get_colormap = viewer.get_colormap
set_colormap = viewer.set_colormap
unset_colormap = viewer.unset_colormap
get_last_paths = viewer.get_last_paths

def open_file(path, port=None):
    """Open a 3D file (STEP, STL, GLB, 3MF) in a tab of the running viewer, and put it on screen.

    The viewer reads the file itself and reloads the tab whenever the file
    changes. The tab's project is the file's Git repository. It goes on screen,
    as a file open already does, only while nothing or a tab of the same project
    is on screen; otherwise it is marked changed in the tab strip. Raises
    RuntimeError with the viewer's reason when the file cannot be opened.
    """
    absolute = str(Path(path).expanduser().absolute())
    # `_send` for its port argument: `send_command` has none, and a script
    # opening a file names the viewer as `show(port=)` does.
    answer = comms._send({"type": "open", "path": absolute}, MessageType.COMMAND, port=port)
    if answer is None:
        raise RuntimeError(f"No viewer answered on port {port or comms.port}")
    if not answer.get("ok"):
        raise RuntimeError(answer.get("error") or f"The viewer could not open {absolute}")


def ask_saved_poses(project=None, scene=None, port=None):
    """The viewer's answer about a tab's saved configurations, or None when no viewer answered.

    The answer (server/sockets.py, `_poses`): `{"command": "poses", "ok": true,
    "tab": id, "project": P, "scene": S, "closed": bool, "poses": [{"name",
    "values", "note", "time"}, ...]}`, or `{"command": "poses", "ok": false,
    "error": why, "tab_exists": false}`. Neither project nor scene asks about
    the tab on screen; a project alone about the tab it last had on screen.
    """
    request = {"type": "poses", "project": project, "scene": scene}
    answer = comms._send(request, MessageType.COMMAND, port=port)
    # A viewer that is not running gives the core's stand-in config, and one
    # from before this command an answer of another kind.
    if not isinstance(answer, dict) or answer.get("command") != "poses":
        return None
    return answer


def saved_poses(project=None, scene=None, port=None):
    """The configurations Felix saved in a viewer tab: `[{"name", "values", "note", "time"}, ...]`.

    `values` are joint values by joint name, as `show(pose=...)` takes them;
    `time` is when it was saved (seconds since the epoch). The tab is
    `scene` in `project`, as `show(scene=, project=)` names it; with neither,
    the tab on screen; with a project alone, the tab that project last had on
    screen. A closed tab still kept answers too. Raises RuntimeError when no
    viewer answers or there is no such tab.
    """
    answer = ask_saved_poses(project, scene, port)
    if answer is None:
        raise RuntimeError(f"No viewer answered on port {port or comms.port}")
    if not answer.get("ok"):
        raise RuntimeError(answer.get("error") or "The viewer has no such tab")
    return answer["poses"]


# The core's Animation, bound like the show family: `Animation()` constructs
# an animation over this viewer's last show.
Animation = viewer.animation
