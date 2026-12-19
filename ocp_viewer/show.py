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

import orjson
from ocp_viewer_core.comms import MessageType
from ocp_viewer_core.show import ignore_camera_warnings, none_filter

from ocp_viewer.annotations import AnnotatingViewer, with_annotations
from ocp_viewer.comms import comms
from ocp_viewer.config import config

__all__ = [
    "Animation",
    "annotate",
    "current_pose",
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
    """The viewer's answer about a tab's saved configurations and current pose, or None when no viewer answered.

    The answer (server/sockets.py, `_poses`): `{"command": "poses", "ok": true,
    "tab": id, "project": P, "scene": S, "closed": bool, "poses": [{"name",
    "values", "choices", "note", "time"}, ...], "current": {"values",
    "choices", "time"} | null}`, or `{"command": "poses", "ok": false,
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
    """The configurations Felix saved in a viewer tab: `[{"name", "values", "choices", "note", "time"}, ...]`.

    `values` are joint values by joint name, as `show(pose=...)` takes them;
    `choices` the option of each of the model's choices by name (empty for a
    model without, and for a configuration saved before there were choices);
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


def current_pose(project=None, scene=None, port=None):
    """The pose Felix left a viewer tab in: `{"values": {joint: number}, "choices": {name: option}, "time": float}`.

    For a script that rebuilds what follows from the positions (a belt, a
    rope, a spring) when Felix lets go of a joint, or builds another option
    when he picks one: poll this and compare `time`, when the page sent the
    pose (seconds since the epoch). The page sends it whenever he changes
    the tab's pose and lets go (a drag or slider released, a number typed, a
    configuration clicked, a choice picked), never for a model that arrives,
    so the script's own show does not look like a change.

    `values` are the joints with a slider, by name, as `show(pose=...)`
    takes them and unrounded; `choices` the option picked for each of the
    model's choices. None while the page has sent none for the tab: nothing
    moved there since the viewer started (it is not kept across a restart)
    or since the tab was closed. The tab is named as for `saved_poses`, with
    the same errors: RuntimeError when no viewer answers or there is no such
    tab.
    """
    answer = ask_saved_poses(project, scene, port)
    if answer is None:
        raise RuntimeError(f"No viewer answered on port {port or comms.port}")
    if not answer.get("ok"):
        raise RuntimeError(answer.get("error") or "The viewer has no such tab")
    if "current" not in answer:
        # A viewer started before this feature answers `poses` without it.
        raise RuntimeError(
            f"The viewer on port {port or comms.port} is older than this ocp_viewer and keeps no current pose: "
            "restart it"
        )
    return answer["current"]


def annotate(
    project=None,
    scene=None,
    *,
    dims=None,
    labels=None,
    highlight=None,
    caption=None,
    scale_bar=None,
    text_scale=None,
    hud=None,
    drawings=None,
    port=None,
):
    """Replace the annotations of a viewer tab, leaving its model: `show()`'s annotation keywords, nothing else.

    For a script that explains the pose Felix left a tab in (`current_pose`)
    with what a table over the joints cannot hold, without sending the model
    again: the tab keeps its model, camera and pose, and the page redraws the
    annotations alone. The tab is `scene` in `project`, as `show(scene=,
    project=)` names it (the tab "show" without a scene); its newest version
    gets the annotations, which replace those it was shown with until the next
    model. `on=` names the tab's parts as in `show()`, and a live function
    reads its joints. Raises RuntimeError when no viewer answers, or with the
    viewer's reason (no such tab, a glob that names no part); ValueError for a
    mistake found before asking.
    """
    from ocp_viewer.annotations import encode_annotations

    def ask(request):
        answer = _ask_with_timeout(request, port)
        if not isinstance(answer, dict) or answer.get("command") != request["type"]:
            raise RuntimeError(
                f"No viewer that takes annotations answered on port {port or comms.port}: "
                "is it older than this ocp_viewer? restart it"
            )
        if not answer.get("ok"):
            raise RuntimeError(answer.get("error") or "The viewer refused the annotations")
        return answer

    live = any(callable(getattr(lb, "text", None)) or isinstance(getattr(lb, "text", None), tuple) for lb in labels or [])
    live = live or any(getattr(h, "cursor", None) is not None for h in (hud if isinstance(hud, (list, tuple)) else [hud]))
    live = live or any(
        not isinstance(getattr(d, "items", None), (list, tuple))
        for d in (drawings if isinstance(drawings, (list, tuple)) else [drawings])
        if d is not None
    )
    # Live functions are tabulated over the tab's joints, which only the viewer holds now.
    mechanism = ask({"type": "mechanism", "project": project, "scene": scene})["mechanism"] if live else None
    annotations = encode_annotations(
        dims, labels, highlight, caption, scale_bar, text_scale, hud, mechanism, drawings
    )
    ask({"type": "annotations", "project": project, "scene": scene, "annotations": annotations or {}})


# How long an agent's command waits for the viewer's answer (`_ask_with_timeout`).
ANSWER_TIMEOUT_S = 10


def _ask_with_timeout(request, port=None):
    """A command's answer, or None when none comes within ANSWER_TIMEOUT_S (or no viewer listens).

    The core's `_send` waits for ever, and a viewer from before a command
    ignores it without answering: an agent's script must not hang on that.
    """
    from websockets.sync.client import connect

    body = b"C:" + orjson.dumps(request)
    try:
        with connect(f"{comms.url}:{port or comms.port}", close_timeout=0.05, max_size=None) as ws:
            ws.send(body)
            return orjson.loads(ws.recv(timeout=ANSWER_TIMEOUT_S))
    except (OSError, TimeoutError, ValueError):
        return None
    except Exception as error:  # websockets' closed-connection errors
        if type(error).__module__.startswith("websockets"):
            return None
        raise


# The core's Animation, bound like the show family: `Animation()` constructs
# an animation over this viewer's last show.
Animation = viewer.animation
