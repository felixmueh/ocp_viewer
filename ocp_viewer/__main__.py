"""The command line: `python -m ocp_viewer`.

Every option is a viewer setting, and click hands us a value for all of them
whether the user typed one or not - so `track_param` records which were
actually set, and only those override the config file. That is the whole reason
the callback exists.

`main` is a group only for the subcommands that ask a running viewer
something (`poses`); without one, it runs the viewer, as it always did.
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

import sys

import click
import orjson
import yaml
from click.core import ParameterSource

from .server import serve
from .server.settings import DEFAULTS, write_config_file


def represent_list(dumper, data):
    """Write a YAML list on one line, so a config file stays readable."""
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True)


yaml.add_representer(list, represent_list)


def track_param(ctx, param, value):
    """Record the options the user actually gave.

    A default handed on as though it were a choice would override the config
    file with the built-in value, so only what came from the command line (or
    the environment) is kept. click answers "where did this value come from"
    since 8.0; this used to compare the value against `param.default`, which
    click 8.5 broke for flags - their default became a sentinel, every untyped
    flag compared unequal, and `--axes0` off and `--timeit` off were recorded as
    choices on every start. The three that are always recorded are not
    settings: they say where to listen and how loudly.
    """
    if not hasattr(ctx, "params_set"):
        ctx.params_set = {}
    source = ctx.get_parameter_source(param.name)
    typed = source in (ParameterSource.COMMANDLINE, ParameterSource.ENVIRONMENT)
    if typed or param.name in ["port", "host", "debug"]:
        ctx.params_set[param.name] = value
    return value


@click.group(invoke_without_command=True)
@click.option(
    "--create_configfile",
    is_flag=True,
    help="Create the config file .ocpvscode_standalone in the home directory",
    callback=track_param,
)
@click.option(
    "--host",
    default="127.0.0.1",
    help="The host to start OCP CAD with",
    callback=track_param,
)
@click.option(
    "--port",
    default=3939,
    help="The port to start OCP CAD with",
    callback=track_param,
)
@click.option(
    "--title",
    type=click.STRING,
    default=None,
    help="The page's title, shown in the browser tab, to tell viewers on several ports apart (default: 'OCP Viewer')",
    callback=track_param,
)
@click.option(
    "--projects",
    type=click.Path(),
    default=None,
    help="The folder whose subfolders are the projects a recipe link (/go?...&from=...) may build a tab from",
    callback=track_param,
)
@click.option(
    "--ocpview",
    type=click.Path(),
    default=None,
    help="The ocpview.py that shows a recipe link's scene (the cad skill's script)",
    callback=track_param,
)
@click.option(
    "--debug",
    is_flag=True,
    help="Show debugging information",
    callback=track_param,
)
@click.option(
    "--timeit",
    is_flag=True,
    help="Show timing information",
    callback=track_param,
)
@click.option(
    "--tree_width",
    type=click.INT,
    default=None,
    help=f"OCP CAD Viewer navigation tree width (default: {DEFAULTS['tree_width']})",
    callback=track_param,
)
@click.option(
    "--no_glass",
    is_flag=True,
    help="Do not use glass mode with transparent navigation tree",
    callback=track_param,
)
@click.option(
    "--theme",
    type=click.STRING,
    default=None,
    help=f"Use theme 'light', 'dark', or 'browser' (default: {DEFAULTS['theme']!r})",
    callback=track_param,
)
@click.option(
    "--no_tools",
    is_flag=True,
    help="Do not show toolbar",
    callback=track_param,
)
@click.option(
    "--control",
    type=click.STRING,
    default=None,
    help=f"Use control mode 'turntable', 'orbit' or 'trackball' (default: {DEFAULTS['control']!r})",
    callback=track_param,
)
@click.option(
    "--reset_camera",
    type=click.STRING,
    default=None,
    help=f"Set camera behavior to 'reset', 'keep' or 'center' (default: {DEFAULTS['reset_camera']!r})",
    callback=track_param,
)
@click.option(
    "--up",
    type=click.STRING,
    default=None,
    help=f"Provides up direction, 'Z' or 'Y' (default: {DEFAULTS['up']!r})",
    callback=track_param,
)
@click.option(
    "--rotate_speed",
    type=click.FLOAT,
    default=None,
    help=f"Rotation speed (default: {DEFAULTS['rotate_speed']})",
    callback=track_param,
)
@click.option(
    "--zoom_speed",
    type=click.FLOAT,
    default=None,
    help=f"Zoom speed (default: {DEFAULTS['zoom_speed']})",
    callback=track_param,
)
@click.option(
    "--pan_speed",
    type=click.FLOAT,
    default=None,
    help=f"Pan speed (default: {DEFAULTS['pan_speed']})",
    callback=track_param,
)
@click.option(
    "--cursor_pivot/--no_cursor_pivot",
    default=None,
    help=f"Rotate around the point under the cursor, or around the centre of the visible objects when the drag starts on the background; --no_cursor_pivot rotates around the camera target (default: {DEFAULTS['cursor_pivot']})",
    callback=track_param,
)
@click.option(
    "--zoom_to_cursor/--no_zoom_to_cursor",
    default=None,
    help=f"Zoom towards the cursor with the wheel and trackpad pinch; --no_zoom_to_cursor zooms towards the centre of the view (default: {DEFAULTS['zoom_to_cursor']})",
    callback=track_param,
)
@click.option(
    "--axes",
    is_flag=True,
    help="Show axes",
    callback=track_param,
)
@click.option(
    "--axes0",
    is_flag=True,
    help="Show axes at the origin (0, 0, 0)",
    callback=track_param,
)
@click.option(
    "--black_edges",
    is_flag=True,
    help="Show edges in black",
    callback=track_param,
)
@click.option(
    "--grid_xy",
    is_flag=True,
    help="Show grid on XY plane",
    callback=track_param,
)
@click.option(
    "--grid_yz",
    is_flag=True,
    help="Show grid on YZ plane",
    callback=track_param,
)
@click.option(
    "--grid_xz",
    is_flag=True,
    help="Show grid on XZ plane",
    callback=track_param,
)
@click.option(
    "--center_grid",
    is_flag=True,
    help="Show grid planes crossing at center of object or global origin (default: False)",
    callback=track_param,
)
@click.option(
    "--grid_font_size",
    type=click.INT,
    default=None,
    help=f"Size of grid's axis label font (default: {DEFAULTS['grid_font_size']})",
    callback=track_param,
)
@click.option(
    "--collapse",
    type=click.STRING,
    default=None,
    help=(
        "leaves: collapse all single-leaf nodes, all: collapse all nodes, "
        "none: expand all nodes, root: expand root only "
        f"(default: {DEFAULTS['collapse']!r})"
    ),
    callback=track_param,
)
@click.option(
    "--perspective",
    is_flag=True,
    help="Use perspective camera",
    callback=track_param,
)
@click.option(
    "--ticks",
    type=click.INT,
    default=None,
    help=f"Default number of ticks (default: {DEFAULTS['ticks']})",
    callback=track_param,
)
@click.option(
    "--transparent",
    is_flag=True,
    help="Show objects transparent",
    callback=track_param,
)
@click.option(
    "--default_opacity",
    type=click.FLOAT,
    default=None,
    help=f"Default opacity for transparent objects (default: {DEFAULTS['default_opacity']})",
    callback=track_param,
)
@click.option(
    "--explode",
    is_flag=True,
    help="Turn explode mode on",
    callback=track_param,
)
@click.option(
    "--angular_tolerance",
    type=click.FLOAT,
    default=None,
    help=f"Angular tolerance for tessellation algorithm (default: {DEFAULTS['angular_tolerance']})",
    callback=track_param,
)
@click.option(
    "--deviation",
    type=click.FLOAT,
    default=None,
    help=f"Deviation for tessellation algorithm (default: {DEFAULTS['deviation']})",
    callback=track_param,
)
@click.option(
    "--python_enumeration/--no_python_enumeration",
    default=None,
    help=f"Number repeated object names from 0 like Python indices, Solid(0), Solid(1), ... instead of Solid, Solid(2), ...; --no_python_enumeration restores the former names (default: {DEFAULTS['python_enumeration']})",
    callback=track_param,
)
@click.option(
    "--default_color",
    type=click.STRING,
    default=None,
    help=f"Default shape color, CSS3 color names are allowed (default: {DEFAULTS['default_color']})",
    callback=track_param,
)
@click.option(
    "--default_edgecolor",
    type=click.STRING,
    default=None,
    help=f"Default color of the edges of shapes, CSS3 color names are allowed (default: {DEFAULTS['default_edgecolor']})",
    callback=track_param,
)
@click.option(
    "--default_thickedgecolor",
    type=click.STRING,
    default=None,
    help=f"Default color of thick edges, CSS3 color names are allowed (default: {DEFAULTS['default_thickedgecolor']})",
    callback=track_param,
)
@click.option(
    "--default_facecolor",
    type=click.STRING,
    default=None,
    help=f"Default color of faces, CSS3 color names are allowed (default: {DEFAULTS['default_facecolor']})",
    callback=track_param,
)
@click.option(
    "--default_vertexcolor",
    type=click.STRING,
    default=None,
    help=f"Default color of vertices, CSS3 color names are allowed (default: {DEFAULTS['default_vertexcolor']})",
    callback=track_param,
)
@click.option(
    "--ambient_intensity",
    type=click.FLOAT,
    default=None,
    help=f"Intensity of ambient light (default: {DEFAULTS['ambient_intensity']})",
    callback=track_param,
)
@click.option(
    "--direct_intensity",
    type=click.FLOAT,
    default=None,
    help=f"Intensity of direct light (default: {DEFAULTS['direct_intensity']})",
    callback=track_param,
)
@click.option(
    "--metalness",
    type=click.FLOAT,
    default=None,
    help=f"Metalness property of material (default: {DEFAULTS['metalness']})",
    callback=track_param,
)
@click.option(
    "--roughness",
    type=click.FLOAT,
    default=None,
    help=f"Roughness property of material (default: {DEFAULTS['roughness']})",
    callback=track_param,
)
@click.option(
    "--max_reconnect_attempts",
    default=300,
    help="Maximum number of attempts to reconnect to the viewer server in standalone mode. Use -1 for infinite attempts (default: 300)",
    callback=track_param,
)
@click.option(
    "--open",
    "open_path",
    type=click.Path(),
    default=None,
    help="Open a 3D file (STEP, STL, GLB, 3MF) in a tab of the viewer running on --port, instead of starting one",
)
@click.pass_context
def main(ctx, **kwargs):
    """Write a config file, or run the viewer; `poses` asks a running viewer instead.

    `ctx.params_set` rather than `kwargs`: it holds the options the user
    actually gave, and the config file fills in the rest.
    """

    if ctx.invoked_subcommand is not None:
        return

    if kwargs.get("create_configfile"):
        print(f"Created config file {write_config_file()}")
        return

    if kwargs.get("open_path"):
        from ocp_viewer.show import open_file

        try:
            open_file(kwargs["open_path"], port=kwargs["port"])
        except RuntimeError as ex:
            raise click.ClickException(str(ex)) from ex
        return

    serve(ctx.params_set)


@main.command()
@click.option("--project", default=None, help="The tab's project, as show(project=) names it")
@click.option("--scene", default=None, help="The tab, as show(scene=) names it")
@click.option("--port", type=click.INT, default=None, help="The running viewer's port (default: the one show() finds)")
@click.option(
    "--current",
    is_flag=True,
    help="Print the pose the tab was left in instead, as ocp_viewer.current_pose() returns it (null: none sent yet)",
)
def poses(project, scene, port, current):
    """Print the configurations saved in a viewer tab, as JSON.

    Without --project and --scene, the tab on screen; with --project alone,
    the tab that project last had on screen. Prints the viewer's answer:
    {"tab", "project", "scene", "closed", "poses": [{"name", "values",
    "choices", "note", "time"}]}, where each pose's values go to
    show(pose=...) as they are.

    With --current, the pose the user left the tab in: {"values": {joint:
    number}, "choices": {name: option}, "time": seconds}, or null while the
    page has sent none.
    """
    from ocp_viewer.comms import comms
    from ocp_viewer.show import ask_saved_poses, current_pose

    if current:
        try:
            pose = current_pose(project, scene, port)
        except RuntimeError as ex:
            raise click.ClickException(str(ex)) from ex
        sys.stdout.write(orjson.dumps(pose, option=orjson.OPT_INDENT_2).decode("utf-8") + "\n")
        return
    answer = ask_saved_poses(project, scene, port)
    if answer is None:
        raise click.ClickException(f"No viewer answered on port {port or comms.port}")
    if not answer.get("ok"):
        raise click.ClickException(answer.get("error") or "The viewer has no such tab")
    # `current` is --current's: this prints what it always printed.
    answer = {key: value for key, value in answer.items() if key not in ("command", "ok", "current")}
    sys.stdout.write(orjson.dumps(answer, option=orjson.OPT_INDENT_2).decode("utf-8") + "\n")


if __name__ == "__main__":
    main()
