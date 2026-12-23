"""The mouse control is the page's setting, whatever the model on screen was shown with.

A kept tab's model carries the `control` of the viewer that took its show, so a
tab from before a change of the setting would bring the old one back. In
headless Chromium with the real renderer, like test_joints_panel.py.

Skipped where Playwright or a Chromium is missing.
"""

import shutil

import pytest
from build123d import Box

import ocp_viewer

sync_api = pytest.importorskip("playwright.sync_api")

CHROMIUM = shutil.which("chromium-browser") or shutil.which("chromium")
GL_FLAGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]


@pytest.mark.parametrize("control", ["turntable", "trackball"])
def test_a_model_shown_with_another_mouse_control_takes_the_pages(standalone, monkeypatch, control):
    if CHROMIUM is None:
        pytest.skip("no Chromium on PATH")
    monkeypatch.delenv("OCP_VIEWER_PYTEST", raising=False)
    r = standalone(control=control)
    ocp_viewer.show(Box(1, 2, 3), port=r.port, orbit_control=True)
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROMIUM, args=GL_FLAGS)
        page = browser.new_page()
        page.goto(r.http + "/viewer?spacemouse=0")
        page.wait_for_function(
            """() => {
                const viewer = window.ocpViewerPage?.viewer();
                return viewer?._rendered != null && Object.keys(viewer.getStates()).some((path) => path.includes("Box") || path.includes("Solid"));
            }""",
            timeout=20000,
        )
        used = page.evaluate("[window.ocpViewerPage.viewer().state.get('control'), window.ocpViewerPage.viewer().rendered.controls.type]")
        browser.close()
    assert used == [control, control]
