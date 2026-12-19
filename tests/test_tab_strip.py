"""The tab strip (static/js/tab-strip.js) as a browser runs it: a tab's right-click menu.

Like test_compare_bar.py: the strip is drawn from a `tabs` message in headless
Chromium, without the renderer or a server, and the clipboard is stubbed to
read what a menu item copied.

Skipped where Playwright or a Chromium is missing.
"""

import shutil
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

STATIC = Path(__file__).parent.parent / "ocp_viewer" / "server" / "static"
ORIGIN = "http://localhost:3940"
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
                route.fulfill(content_type="text/html", body="<div id=strip></div>")
            else:
                route.fulfill(content_type="text/javascript", body=(STATIC / path).read_bytes())

        page.route(ORIGIN + "/**", serve)
        page.goto(ORIGIN + "/")
        yield page
        browser.close()


def tab(**changes):
    entry = {
        "id": "lamp/hinge neck A",
        "label": "hinge neck A",
        "title": "lamp: hinge neck A (3/4 12:03:11)",
        "kind": "shown",
        "path": None,
        "project": "lamp",
        "changed": False,
        "error": None,
        "versions": [{"index": i, "name": None, "time": 0} for i in range(4)],
        "version": 2,
        "pin": None,
    }
    return {**entry, **changes}


def right_click(page, entry, item=None):
    """Right-click `entry`'s tab: the menu's item texts, and what clicking `item` copied (or None)."""
    return page.evaluate(
        """async ([entry, item]) => {
            const { createTabStrip } = await import("/js/tab-strip.js");
            const element = document.getElementById("strip");
            let copied = null;
            document.execCommand = () => false;
            Object.defineProperty(navigator, "clipboard", {
                configurable: true,
                value: { writeText: async (text) => { copied = text; } },
            });
            const strip = createTabStrip({ element, send: () => {}, onResize: () => {} });
            strip.handle({
                projects: [{ id: entry.project, label: entry.project ?? "other", tab: entry.id, active: true }],
                tabs: [entry],
                active: entry.id,
                title: entry.title,
            });
            element.querySelector(".ocp-tab").dispatchEvent(
                new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 10, clientY: 10 })
            );
            const menu = document.querySelector(".ocp-tab-context");
            const items = [...menu.querySelectorAll("button")];
            if (item !== null) items.find((b) => b.textContent === item).click();
            await Promise.resolve();
            const open = document.querySelector(".ocp-tab-context") !== null;
            document.querySelector(".ocp-tab-context")?.remove();
            return { items: items.map((b) => b.textContent), copied, open };
        }""",
        [entry, item],
    )


def test_right_click_on_a_tab_offers_its_name_and_a_line_for_an_agent(page):
    assert right_click(page, tab())["items"] == ["Copy for agent", "Copy name"]


def test_copy_name_copies_the_tab_s_name_without_the_version(page):
    result = right_click(page, tab(), "Copy name")
    assert result["copied"] == "lamp: hinge neck A"
    assert result["open"] is False


def test_copy_for_agent_names_the_tab_how_to_show_into_it_and_its_link(page):
    copied = right_click(page, tab(), "Copy for agent")["copied"]
    assert copied == (
        'viewer tab "lamp: hinge neck A (3/4 12:03:11)" | show(..., project="lamp", scene="hinge neck A")'
        " | http://localhost:3940/go?project=lamp&tab=hinge+neck+A"
    )


def test_copy_for_agent_on_a_tab_without_a_project_leaves_the_project_out(page):
    copied = right_click(page, tab(project=None, title="a", label="a", versions=[], version=0), "Copy for agent")[
        "copied"
    ]
    assert copied == 'viewer tab "a" | show(..., scene="a") | http://localhost:3940/go?tab=a'


def test_a_file_tab_is_named_by_its_path(page):
    entry = tab(kind="file", path="/home/me/lamp/neck.step", label="neck.step", title="~/lamp/neck.step")
    assert right_click(page, entry, "Copy name")["copied"] == "/home/me/lamp/neck.step"
    assert right_click(page, entry, "Copy for agent")["copied"] == (
        'viewer file tab "~/lamp/neck.step" | file /home/me/lamp/neck.step'
        " | http://localhost:3940/go?file=%2Fhome%2Fme%2Flamp%2Fneck.step"
    )
