/*
 * The compare toolbar along the bottom of the view, drawn from the `compare`
 * entry of the server's `tabs` message (server/compare.py).
 *
 * Compare is a state of the view the server owns: the bar only asks and draws
 * what it is told, so every open page and a reload show the same comparison.
 * With compare off the bar folds to one small "compare" button; on, it says
 * what is compared (`A main 3/3 · B main 2/3`) and shows the mode buttons,
 * each tooltip naming its key. A mode that cannot be drawn is greyed with the
 * reason the server gives ("no baseline: shift-click a tab").
 *
 * The keys, free in the viewer's keymap: `O` turns side by side on, and off
 * again. Each later mode adds itself to `MODES`.
 */

// [mode, the button's text, its tooltip, its key], in the toolbar's order.
const MODES = [["side", "side by side", "Side by side: A and the pinned versions in a row", "O"]];

/**
 * @param element the bar's element, over the bottom of the view
 * @param send    (message) => void, a `U` status message to the server
 * @returns {handle(compare)}: takes the `compare` entry of a `tabs` message
 */
export function createCompareBar({ element, send }) {
    // The last `compare` entry, for the keys; null before the first.
    let compare = null;

    function ask(mode) {
        send({ command: "tab", text: { action: "compare", mode } });
    }

    /** Turn `mode` on, or off when it is the mode on screen: the toolbar's buttons and the keys alike. */
    function toggle(mode) {
        if (compare === null) return;
        if (compare.mode === mode) ask(null);
        else if (compare.modes[mode] === null) ask(mode);
    }

    function button(className, text, title, onClick) {
        const b = document.createElement("button");
        b.className = className;
        b.textContent = text;
        b.title = title;
        b.addEventListener("click", (event) => {
            event.stopPropagation();
            onClick();
        });
        return b;
    }

    document.addEventListener("keydown", (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (event.target instanceof HTMLElement && event.target.closest("input, textarea, [contenteditable]")) return;
        const entry = MODES.find(([, , , key]) => key === event.key);
        if (entry === undefined) return;
        event.preventDefault();
        toggle(entry[0]);
    });

    function handle(message) {
        compare = message ?? null;
        element.replaceChildren();
        if (compare === null) return;
        // Why the first mode cannot be drawn, which is why compare as a whole cannot.
        const reason = compare.modes[MODES[0][0]];

        if (compare.mode === null) {
            const [mode, , , key] = MODES[0];
            const on = button("ocp-compare-fold", "compare", reason ?? `Compare versions  ${key}`, () => toggle(mode));
            on.disabled = reason !== null;
            element.append(on);
            return;
        }

        const what = document.createElement("span");
        what.className = "ocp-compare-what";
        const names = [compare.a, ...compare.sides].filter((side) => side !== null).map((side) => side.label);
        what.textContent = reason === null ? names.join(" · ") : `${names.join(" · ")} · ${reason}`;
        element.append(what);
        for (const [mode, text, tooltip, key] of MODES) {
            const why = compare.modes[mode];
            const b = button("ocp-compare-mode", text, `${why ?? tooltip}  ${key}`, () => toggle(mode));
            b.classList.toggle("ocp-compare-mode-on", compare.mode === mode);
            b.disabled = why !== null && compare.mode !== mode;
            element.append(b);
        }
        element.append(button("ocp-compare-off", "×", "Compare off", () => ask(null)));
    }

    return { handle };
}
