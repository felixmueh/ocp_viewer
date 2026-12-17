"""The compare toolbar (static/js/compare-bar.js) as a browser runs it.

The bar is drawn from the `compare` entry of the `tabs` message and sends the
page's requests; that is its seam. Each test hands it an entry, reads the
buttons it draws and the messages a click sends, in headless Chromium, without
the renderer or a server: the module is served from the package's static files.

Skipped where Playwright or a Chromium is missing: Playwright is not a
dependency of the viewer, and its own Chromium is often not downloaded, so the
system's is used.
"""

import shutil
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

STATIC = Path(__file__).parent.parent / "ocp_viewer" / "server" / "static"
ORIGIN = "http://compare-bar.test"
CHROMIUM = shutil.which("chromium-browser") or shutil.which("chromium")


@pytest.fixture(scope="module")
def page():
    if CHROMIUM is None:
        pytest.skip("no Chromium on PATH")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROMIUM)
        page = browser.new_page()

        def serve(route):
            path = route.request.url.removeprefix(ORIGIN + "/")
            if path == "":
                route.fulfill(content_type="text/html", body="<div id=bar></div>")
            else:
                route.fulfill(content_type="text/javascript", body=(STATIC / path).read_bytes())

        page.route(ORIGIN + "/**", serve)
        page.goto(ORIGIN + "/")
        yield page
        browser.close()


def compare_entry(**changes):
    """A `compare` entry of the diff on screen, computed, with one moved part, animate off."""
    side = {"label": "A main 2/2", "path": "/A", "has_brep": True}
    entry = {
        "mode": "diff",
        "a": side,
        "sides": [{**side, "label": "B main 1/2", "path": "/B", "letter": "B"}],
        "swapped": False,
        "divider": 0.5,
        "modes": {"side": None, "split": None, "overlay": None, "diff": None},
        "swaps": ["split", "overlay", "diff"],
        "busy": [],
        "legend": [],
        "changes": True,
        "animate": False,
        "moves": [
            {"path": "/diff/slider/moved", "centre": [0, 0, 0], "shift": [0, 0, -1], "axis": [0, 0, 1],
             "angle": 0.0, "label": "\u0394z \u22121.00", "shown": 1.0}
        ],
    }
    return {**entry, **changes}


def animate_switch(page, compare, click=False):
    """The bar's "animate moves" button for `compare`: {"title", "disabled", "on"}, and what a click on it sent."""
    return page.evaluate(
        """async ([compare, click]) => {
            const { createCompareBar } = await import("/js/compare-bar.js");
            const element = document.getElementById("bar");
            const sent = [];
            const bar = createCompareBar({ element, send: (message) => sent.push(message), setButton: () => {} });
            bar.handle(compare);
            const button = [...element.querySelectorAll("button")].find((b) => b.textContent === "animate moves");
            if (click) button.click();
            return {
                title: button.title,
                disabled: button.disabled,
                on: button.classList.contains("ocp-compare-mode-on"),
                sent,
            };
        }""",
        [compare, click],
    )


def test_animate_moves_says_the_diff_is_computing_while_it_is(page):
    switch = animate_switch(page, compare_entry(busy=["diff"], moves=[]))
    assert switch["disabled"] is True
    assert switch["title"].startswith("Animate moves: diff computing")


@pytest.mark.parametrize(
    "meanwhile",
    [
        {"busy": ["diff"], "moves": []},
        {"modes": {"side": None, "split": None, "overlay": None, "diff": "diff needs B-rep (STEP or a shown model)"},
         "moves": []},
    ],
    ids=["diff computing", "b-rep on its way"],
)
def test_animate_moves_that_is_on_can_always_be_turned_off(page, meanwhile):
    """A version step while it animates draws A, then computes the diff again: the switch stays usable."""
    switch = animate_switch(page, compare_entry(animate=True, **meanwhile), click=True)
    assert switch["disabled"] is False
    assert switch["on"] is True
    assert switch["sent"] == [{"command": "tab", "text": {"action": "animate", "on": False}}]


def test_animate_moves_is_greyed_without_moved_parts_and_outside_the_diff(page):
    assert animate_switch(page, compare_entry(moves=[]))["title"].startswith("Animate moves: no moved parts")
    outside = animate_switch(page, compare_entry(mode="overlay"))
    assert outside["disabled"] is True
    assert outside["title"].startswith("Animate moves: in the diff only")
