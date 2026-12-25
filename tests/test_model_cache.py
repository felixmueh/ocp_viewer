"""The page's model cache (static/js/model-cache.js) as a browser runs it.

Each test feeds the cache the messages the server would send, in order, and
reads what it delivered to the page and what it asked the server for. In
headless Chromium, without the renderer or a server, like test_compare_bar.py.

Skipped where Playwright or a Chromium is missing.
"""

import shutil
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

STATIC = Path(__file__).parent.parent / "ocp_viewer" / "server" / "static"
ORIGIN = "http://model-cache.test"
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
                route.fulfill(content_type="text/html", body="<p>cache</p>")
            else:
                route.fulfill(content_type="text/javascript", body=(STATIC / path).read_bytes())

        page.route(ORIGIN + "/**", serve)
        page.goto(ORIGIN + "/")
        yield page
        browser.close()


def run(page, messages, size=6, reset_after=None):
    """Feed `messages`; what was delivered (type, model name, resetCamera), what was asked for, the keys kept."""
    return page.evaluate(
        """async ([messages, size, resetAfter]) => {
            const { createModelCache } = await import("/js/model-cache.js");
            const delivered = [];
            const requested = [];
            const cache = createModelCache({
                budget: size,
                request: (key) => { requested.push(key); cache.askedOnSocket(key); },
                deliver: (m) => delivered.push([m.type, m.data?.name ?? null, m.config?.resetCamera ?? null]),
                compact: (m) => { if (m.data) m.data.compacted = true; },
            });
            messages.forEach((m, i) => {
                cache.receive(structuredClone(m));
                if (i === resetAfter) cache.reset();
            });
            return { delivered, requested, keys: cache.keys() };
        }""",
        [messages, size, reset_after],
    )


def key(k):
    return {"type": "model_key", "key": k}


def data(name, reset="reset"):
    return {"type": "data", "data": {"name": name}, "config": {"resetCamera": reset}}


def ref(k, reset="keep"):
    return {"type": "model_ref", "key": k, "config": {"resetCamera": reset}}


UI = {"type": "ui", "config": {"axes": True}}


def test_a_shown_model_is_drawn_and_kept_under_its_key(page):
    result = run(page, [key("a"), data("A")])
    assert result["delivered"] == [["data", "A", "reset"]]
    assert result["keys"] == ["a"]


def test_a_ref_to_a_kept_model_draws_it_with_the_ref_s_config_asking_nothing(page):
    result = run(page, [key("a"), data("A"), key("b"), data("B"), ref("a")])
    assert result["delivered"][-1] == ["data", "A", "keep"]
    assert result["requested"] == []


def test_a_ref_to_a_model_not_kept_asks_for_it_and_draws_it_with_the_ref_s_config(page):
    result = run(page, [ref("a"), key("a"), data("A", reset="reset")])
    assert result["requested"] == ["a"]
    assert result["delivered"] == [["data", "A", "keep"]]


def test_messages_after_a_ref_wait_for_its_model_and_follow_it_in_order(page):
    result = run(page, [ref("a"), UI, key("a"), data("A")])
    assert result["delivered"] == [["data", "A", "keep"], ["ui", None, None]]


def test_a_show_arriving_while_a_model_is_asked_for_takes_its_place(page):
    result = run(page, [ref("a"), UI, key("b"), data("B"), key("a"), data("A")])
    assert result["delivered"] == [["data", "B", "reset"]], "A and what was for it came too late to be drawn"
    assert set(result["keys"]) == {"a", "b"}


def test_a_kept_model_is_drawn_at_once_while_another_is_on_its_way(page):
    messages = [key("a"), data("A"), ref("b"), UI, ref("a")]
    result = run(page, messages)
    assert result["delivered"] == [["data", "A", "reset"], ["data", "A", "keep"]]
    # B is kept when it comes, and drawn from memory.
    result = run(page, [*messages, key("b"), data("B"), ref("b")])
    assert result["delivered"][2:] == [["data", "B", "keep"]]
    assert result["requested"] == ["b"]


def test_a_screenshot_asked_for_while_a_model_is_on_its_way_is_of_the_picture_that_took_its_place(page):
    result = run(page, [ref("a"), {"type": "screenshot"}, key("b"), data("B")])
    assert result["delivered"] == [["data", "B", "reset"], ["screenshot", None, None]]


def test_the_model_on_screen_stays_kept_whatever_comes_for_later(page):
    # A is drawn; B and C arrive for tabs left before they came.
    result = run(page, [key("a"), data("A"), ref("b"), ref("c"), ref("a"), key("b"), data("B"), key("c"), data("C")], size=2)
    assert result["keys"] == ["a", "c"]


def test_a_model_the_server_no_longer_has_lets_the_waiting_messages_go_on(page):
    result = run(page, [ref("a"), UI, {"type": "model_gone", "key": "a"}])
    assert result["delivered"] == [["ui", None, None]]


def test_the_least_recently_drawn_model_is_dropped_beyond_the_size(page):
    messages = [key("a"), data("A"), key("b"), data("B"), ref("a"), key("c"), data("C")]
    assert run(page, messages, size=2)["keys"] == ["a", "c"]


def test_a_new_connection_forgets_what_was_asked_for_on_the_old_one(page):
    result = run(page, [ref("a"), UI, ref("b")], reset_after=1)
    assert result["requested"] == ["a", "b"]
    assert result["delivered"] == []


def test_a_delivered_model_is_compacted_in_the_cache_too(page):
    result = page.evaluate(
        """async () => {
            const { createModelCache } = await import("/js/model-cache.js");
            const seen = [];
            const cache = createModelCache({
                budget: 2,
                request: () => {},
                deliver: (m) => seen.push(m.data.instances === undefined),
                compact: (m) => { delete m.data.instances; },
            });
            cache.receive({ type: "model_key", key: "a" });
            cache.receive({ type: "data", data: { instances: [1], shapes: {} }, config: {} });
            cache.receive({ type: "model_ref", key: "a", config: {} });
            return seen;
        }"""
    )
    assert result == [False, True]


def test_a_preloaded_model_is_kept_where_there_is_room_and_takes_no_other_s_place(page):
    result = page.evaluate(
        """async () => {
            const { createModelCache } = await import("/js/model-cache.js");
            const drawn = [];
            const cache = createModelCache({ budget: 2, request: () => {}, deliver: (m) => drawn.push(m.data.name) });
            const model = (name) => ({ type: "data", data: { name }, config: {} });
            for (const name of ["a", "b", "c"]) cache.arrived(name, model(name), 1, { spare: true });
            const kept = cache.keys();
            // One a click waits for is drawn and kept, preloaded or not.
            cache.receive({ type: "model_ref", key: "c", config: {} });
            cache.arrived("c", model("c"), 1, { spare: true });
            return { kept, drawn, after: cache.keys() };
        }"""
    )
    assert result == {"kept": ["a", "b"], "drawn": ["c"], "after": ["b", "c"]}
