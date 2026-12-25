/*
 * "Preload all": the models of every tab of a machine, fetched one after the
 * other before anyone clicks on them, so that the first click on a tab is as
 * quick as a click back. The strip's button starts and stops it and shows how
 * far it is (js/tab-strip.js); the fetching is the page's (viewer.html).
 *
 * One at a time: a tab clicked meanwhile shares the network with one model,
 * not with ten. What is preloaded takes no other model's place. Once the page
 * is full, the rest of another machine's models still go to this machine's
 * disk (server/machines.py), which is most of the wait.
 *
 * Each machine has a run of its own, which goes on while the page shows
 * another. A run fetches the models the tabs had when it started: a tab shown
 * anew since is fetched by its click, or by pressing the button again.
 */

/**
 * @param has      (key) => whether the page keeps the model `key`
 * @param load     (key, machine) => promise of "kept", "full" (no room), or "failed" (gone, or not reachable)
 * @param toDisk   (key, machine) => promise, the model fetched to this machine's disk only; for another machine's
 * @param onChange () => void, called when a run went on
 * @param say      (text) => void, called at a run's end when tabs are left that are not loaded
 * @returns {state(machine, tabs), toggle(machine, tabs, project)}
 */
export function createPreloader({ has, load, toDisk, onChange, say }) {
    // machine (null for this one) -> {done, total, key, stopped}
    const runs = new Map();

    function missing(tabs) {
        const keys = tabs.map((tab) => tab.key ?? null).filter((key) => key !== null && !has(key));
        return [...new Set(keys)];
    }

    async function run(machine, keys) {
        const now = { done: 0, total: keys.length, key: null, stopped: false };
        runs.set(machine, now);
        let [full, failed] = [0, 0];
        for (const key of keys) {
            if (now.stopped) break;
            now.key = key;
            onChange();
            if (full === 0) {
                const outcome = await load(key, machine);
                if (outcome === "full") full += 1;
                else if (outcome === "failed") failed += 1;
            } else {
                full += 1;
                if (machine !== null) await toDisk(key, machine);
            }
            now.done += 1;
        }
        runs.delete(machine);
        onChange();
        const left = [];
        if (full > 0) left.push(`${full} did not fit in memory` + (machine === null ? "" : ", but are on this machine's disk now"));
        if (failed > 0) left.push(`${failed} could not be loaded`);
        if (left.length > 0) say(`Preloaded ${now.done - full - failed} of ${now.total} models; ${left.join("; ")}`);
    }

    /** The machine's run, {done, total, key}, or null; and how many of its tabs' models are not loaded. */
    function state(machine, tabs) {
        return { run: runs.get(machine) ?? null, missing: missing(tabs).length };
    }

    /** The button: start a run over `tabs`, those of `project` first, or stop the one going on after its model. */
    function toggle(machine, tabs, project) {
        const going = runs.get(machine);
        if (going !== undefined) {
            going.stopped = true;
            return;
        }
        const own = tabs.filter((tab) => tab.project === project);
        const others = tabs.filter((tab) => tab.project !== project);
        const keys = missing([...own, ...others]);
        if (keys.length > 0) run(machine, keys);
    }

    return { state, toggle };
}
