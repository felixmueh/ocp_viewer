/*
 * The compare toolbar along the bottom of the view, drawn from the `compare`
 * entry of the server's `tabs` message (server/compare.py).
 *
 * Compare is a state of the view the server owns: the bar only asks and draws
 * what it is told, so every open page and a reload show the same comparison.
 * With compare off the bar is empty; on, it says what is compared
 * (`A main 3/3 · B main 2/3`) and shows the mode buttons, each tooltip naming
 * its key. A mode that cannot be drawn is greyed with the reason the server
 * gives ("no baseline: shift-click a tab").
 *
 * Compare is turned on from the renderer's main toolbar: the bar sets its
 * compare button (three-cad-viewer `Viewer.setCompareButton`) through
 * `setButton`, greyed with the reason while compare cannot be drawn, pressed
 * while it is on in any mode. A click turns side by side on, as `O` does, and
 * turns compare off again from any mode.
 *
 * The keys, free in the viewer's keymap: `O` turns side by side on, and off
 * again, `w` split, `o` the edges overlay, `d` the boolean diff. `q` (or `⇄`)
 * swaps A and B in the modes the server says swap does something in
 * (`compare.swaps`); the server keeps the swap, and the text says the sides in
 * the order they are drawn, left first (in the overlay: the solid one first; in
 * the diff: the first is the one whose own volume is green).
 *
 * In the diff, `c` (or the "shape changes" switch) draws changed parts grey,
 * like identical ones, so that only the moved parts, blue, stand out; and
 * back. The server keeps it (`compare.changes`), as it keeps the divider, so
 * every page draws the same. Moved and changed parts keep their red and green.
 *
 * Also in the diff, `m` (or the "animate moves" switch) has the moved parts,
 * with their pieces and labels, glide from their old place to their new one
 * and back, pausing at each end, until it is turned off; no speed control and
 * no scrubbing (Felix). The server keeps whether it is on (`compare.animate`)
 * and turns it off on leaving the diff; the page moves the groups of the diff
 * it has (`movesOf`, three-cad-viewer `Viewer.startMoves`). Greyed while the
 * diff has no moved parts.
 *
 * A mode the server computes in the background (the diff) is in
 * `compare.busy` meanwhile, and its button spins; the others stay usable.
 *
 * A mode that draws in colours of its own (the overlay's blue edges, the diff's
 * green, red and grey) has a legend after the text, from `compare.legend`,
 * which the server writes as it colours them, swap included. In the bar, which
 * is centred along the bottom, it stays clear of the tree panel on the left.
 */

// [mode, the button's text, its tooltip, its key], in the toolbar's order. The
// modes are the server's (server/compare.py MODES); this is how the page shows them.
const MODES = [
    ["side", "side by side", "Side by side: A and the pinned versions in a row", "O"],
    ["split", "split", "Split: A and B either side of a divider you drag", "w"],
    ["overlay", "edges overlay", "Edges overlay: B's edges in blue over solid A", "o"],
    ["diff", "diff", "Boolean diff: only in A green, only in B red, in both grey, moved blue", "d"]
];

const SWAP_KEY = "q";
const CHANGES_KEY = "c";
const ANIMATE_KEY = "m";
// The mode the shape changes and animate switches work in.
const CHANGES_MODE = "diff";

/**
 * What the renderer splits while split is on screen, for three-cad-viewer's
 * `Viewer.setSplit`: the composed scene's groups of A and B (their `path`) and
 * their labels, A on the left unless swapped, and where the divider is, which
 * the server keeps (`compare.divider`); null otherwise.
 */
export function splitOf(compare) {
    if (compare?.mode !== "split" || !compare.a || compare.sides.length === 0) return null;
    const [left, right] = compare.swapped ? [compare.sides[0], compare.a] : [compare.a, compare.sides[0]];
    return {
        left: left.path,
        right: right.path,
        leftLabel: left.label,
        rightLabel: right.label,
        position: compare.divider
    };
}

/**
 * The moves the renderer loops while the diff's moves are animated, for
 * three-cad-viewer's `Viewer.startMoves`; null otherwise. The server sends each
 * move in the direction the diff reads (swap included) as its group's turn
 * about its centre at the place it comes from, then a shift, which is the
 * renderer's `GroupMove` as it is. A tiny move is shown `shown` times larger
 * (server/diff.py `_shown`): its turn and shift scaled, and its label says so
 * while it plays; at rest every part is at its true place.
 */
export function movesOf(compare) {
    if (!compare?.animate || compare.mode !== CHANGES_MODE || compare.moves.length === 0) return null;
    return compare.moves.map(({ path, centre, shift, axis, angle, shown }) => ({
        path,
        center: centre,
        axis,
        angle: angle * shown,
        offset: shift.map((value) => value * shown),
        labelNote: Math.round(shown) > 1 ? `(shown \u00d7${Math.round(shown)})` : undefined
    }));
}

/**
 * @param element   the bar's element, over the bottom of the view
 * @param send      (message) => void, a `U` status message to the server
 * @param setButton (options) => void, the toolbar's compare button as
 *                  `Viewer.setCompareButton` takes it; null hides it
 * @returns {handle(compare)}: takes the `compare` entry of a `tabs` message
 */
export function createCompareBar({ element, send, setButton }) {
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

    /** Whether swap does something in the mode on screen; it is greyed in the others. */
    function swaps() {
        return compare !== null && compare.swaps.includes(compare.mode);
    }

    function swap() {
        if (swaps()) send({ command: "tab", text: { action: "swap" } });
    }

    /** Whether the shape changes switch works now: in the diff, while it can be drawn. */
    function changesSwitch() {
        return compare !== null && compare.mode === CHANGES_MODE && compare.modes[CHANGES_MODE] === null;
    }

    /** Ask for the state the switch shows not to be, so that two pages pressing at once agree. */
    function toggleChanges() {
        if (changesSwitch()) send({ command: "tab", text: { action: "changes", shown: !compare.changes } });
    }

    /** Why the animate switch is greyed now; null while it works (on, it stays usable to turn it off). */
    function whyNoAnimate() {
        if (!changesSwitch()) return "Animate moves: in the diff only";
        if (compare.moves.length === 0 && !compare.animate) return "Animate moves: no moved parts";
        return null;
    }

    function toggleAnimate() {
        if (whyNoAnimate() === null) setAnimate(!compare.animate);
    }

    function setAnimate(on) {
        send({ command: "tab", text: { action: "animate", on } });
    }

    function button(className, text, title, onClick) {
        const element = document.createElement("button");
        element.className = className;
        element.textContent = text;
        element.title = title;
        element.addEventListener("click", (event) => {
            event.stopPropagation();
            onClick();
        });
        return element;
    }

    /** The legend: a swatch in each colour, filled or a line as the mode draws it, and what it means. */
    function legend(entries) {
        const list = document.createElement("span");
        list.className = "ocp-compare-legend";
        for (const { color, style, text } of entries) {
            const entry = document.createElement("span");
            entry.className = "ocp-compare-legend-entry";
            const swatch = document.createElement("span");
            swatch.className = `ocp-compare-swatch ocp-compare-swatch-${style}`;
            swatch.style.setProperty("--ocp-compare-swatch", color);
            entry.append(swatch, text);
            list.append(entry);
        }
        return list;
    }

    document.addEventListener("keydown", (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        // Not while typing; but a button keeps the keys, since a click on the
        // toolbar's compare button (an <input type="button">) focuses it, and
        // its next key is a mode key (three-cad-viewer's isTextEntry).
        const target = event.target;
        if (target instanceof HTMLInputElement && target.type !== "button" && target.type !== "checkbox") return;
        if (target instanceof HTMLElement && target.closest("textarea, select, [contenteditable]")) return;
        if (event.key === SWAP_KEY) {
            event.preventDefault();
            swap();
            return;
        }
        if (event.key === CHANGES_KEY) {
            event.preventDefault();
            toggleChanges();
            return;
        }
        if (event.key === ANIMATE_KEY) {
            event.preventDefault();
            toggleAnimate();
            return;
        }
        const entry = MODES.find(([, , , key]) => key === event.key);
        if (entry === undefined) return;
        event.preventDefault();
        toggle(entry[0]);
    });

    /**
     * The toolbar's compare button: greyed with the reason while compare cannot
     * be turned on, pressed while it is on. On, it stays usable to turn compare
     * off, also when what was compared went away meanwhile.
     */
    function toolbarButton(reason) {
        const [firstMode, , , key] = MODES[0];
        const on = compare.mode !== null;
        // Keys in the format of the toolbar's other tooltips (`toolbar.shortcut`).
        let title = `Compare versions \u203a ${key}`;
        if (on) title = `Compare off \u203a ${key}`;
        else if (reason !== null) title = reason;
        return {
            enabled: on || reason === null,
            active: on,
            title,
            onClick: () => (compare.mode === null ? toggle(firstMode) : ask(null))
        };
    }

    function handle(message) {
        compare = message ?? null;
        element.replaceChildren();
        if (compare === null) {
            setButton(null);
            return;
        }
        // Why the first mode cannot be drawn, which is why compare as a whole cannot.
        const reason = compare.modes[MODES[0][0]];
        setButton(toolbarButton(reason));
        if (compare.mode === null) return;

        const what = document.createElement("span");
        what.className = "ocp-compare-what";
        // In the order the mode draws them: swapped, B comes first.
        const [a, b, ...rest] = [compare.a, ...compare.sides];
        const order = compare.swapped && swaps() && b ? [b, a, ...rest] : [a, b, ...rest];
        const names = order.filter((side) => side !== null && side !== undefined).map((side) => side.label);
        what.textContent = reason === null ? names.join(" · ") : `${names.join(" · ")} · ${reason}`;
        element.append(what);
        if (compare.legend.length > 0) element.append(legend(compare.legend));
        for (const [mode, text, tooltip, key] of MODES) {
            const why = compare.modes[mode];
            const modeButton = button("ocp-compare-mode", text, `${why ?? tooltip}  ${key}`, () => toggle(mode));
            modeButton.classList.toggle("ocp-compare-mode-on", compare.mode === mode);
            modeButton.classList.toggle("ocp-compare-busy", compare.busy.includes(mode));
            modeButton.disabled = why !== null && compare.mode !== mode;
            element.append(modeButton);
        }
        const changesTitle = changesSwitch()
            ? "Shape changes: red and green on changed parts; off draws them grey, so moves stand out"
            : "Shape changes: in the diff only";
        const changesButton = button(
            "ocp-compare-mode",
            "shape changes",
            `${changesTitle}  ${CHANGES_KEY}`,
            toggleChanges
        );
        changesButton.disabled = !changesSwitch();
        changesButton.classList.toggle("ocp-compare-mode-on", compare.changes && !changesButton.disabled);
        element.append(changesButton);
        const whyNot = whyNoAnimate();
        const animateTitle =
            whyNot ?? "Animate moves: moved parts glide from their old place to their new one and back";
        const animateButton = button(
            "ocp-compare-mode",
            "animate moves",
            `${animateTitle}  ${ANIMATE_KEY}`,
            toggleAnimate
        );
        animateButton.disabled = whyNot !== null;
        animateButton.classList.toggle("ocp-compare-mode-on", compare.animate && !animateButton.disabled);
        element.append(animateButton);
        const swapButton = button("ocp-compare-swap", "\u21c4", `Swap A and B  ${SWAP_KEY}`, swap);
        swapButton.disabled = !swaps() || reason !== null;
        swapButton.classList.toggle("ocp-compare-mode-on", compare.swapped && !swapButton.disabled);
        element.append(swapButton);
        element.append(button("ocp-compare-off", "×", "Compare off", () => ask(null)));
    }

    /**
     * The renderer ended the loop itself (explode, the model's own animation):
     * turn the switch off for every page. A new model ends it too, but the
     * page starts it again on the new model when it is still wanted.
     */
    function movesStopped(reason) {
        if (reason !== "model" && compare?.animate) setAnimate(false);
    }

    return { handle, movesStopped };
}
