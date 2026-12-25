/*
 * The Joints panel over the bottom right of the view: the joints an agent
 * declared with `show(joints=, poses=, pose=, pose_dependent=)`, as sliders,
 * and the configurations to step through (`.scratch/viewer-joints/spec.md`).
 *
 * The model's root carries `mechanism` (ocp_viewer/mechanism.py): joints with
 * their axes as built, the agent's poses, the pose-dependent parts and the
 * show's `pose`. The page computes where every part is drawn (`placementOf`,
 * the spec's one placement rule) and hands the renderer the moves
 * (three-cad-viewer `Viewer.setGroupPoses`). Nothing here asks the server
 * except the saved configurations, which belong to the tab and come back
 * with every `tabs` message (`saved_poses`).
 *
 * **Choices.** `mechanism.choices` are options that are not a position (a
 * drum inside or outside, a motor's side): a row each above the joints. The
 * model on screen is built for each one's `at`, and the page cannot draw
 * another option: picking one marks the row as waiting for a rebuild, ghosts
 * the pose-dependent parts as a pose off as built does, and tells the server
 * (below), where the script that built the model reads it and builds again.
 * A model that arrives starts every choice at its `at`; a pick is not kept
 * per tab as joint values are, since a choice defines the model. A model may
 * have choices and no joints: the panel is then only these rows.
 *
 * **The pose the page holds: one per tab.** Values by joint name, kept for
 * each tab (by its id) across the models it shows: a version step or a new
 * show into the tab takes the tab's values for joints of the same name,
 * clamped to the new limits, so stepping versions keeps the head where Felix
 * put it. A tab switch never carries a pose over (Felix, 2026-12-19: poses
 * synced between tabs by default are weird); the tab switched to gets back
 * its own. Joints the tab has no value for start at `at`, and so does a
 * joint whose `at` differs from the tab's model before: the script moved it
 * (a watcher adopted where Felix left it, or reset it for a choice). A Ctrl+click on a
 * tab in the strip copies that tab's pose onto the tab on screen
 * (`copyPoseFrom`), with its camera (viewer.html).
 *
 * The poses live in this page, and in the browser tab's sessionStorage when
 * the page goes (`pagehide`), so a reload keeps them; a fresh page (a new
 * browser tab, a page opened only for a screenshot) starts without. The
 * server does not keep them for the page, which never asks for them back.
 *
 * **The pose the server is told** (`report`). Whenever Felix changes the
 * tab's pose and lets go (a slider, handle or part released, a number
 * committed, a configuration's glide finished, a choice picked), the page
 * sends the leaders' values and the choices' options, and the server keeps
 * the latest per tab for a script to read (`ocp_viewer.current_pose`): a
 * belt between two motors is built in Python, so it follows only when the
 * script hears where Felix left them. Not on every frame of a drag, not on
 * Play's loop, and never for a model that arrives or a tab switched to: the
 * script's own rebuild arrives as a model, and must not set it off again.
 *
 * **When the show's `pose=` wins.** For a model that arrives as a new show,
 * and for the first model of a tab this page draws (a fresh page, a page
 * opened only for a screenshot, a tab not seen before). A model drawn again
 * for a version step or a switch back to a tab (a replay, js/model-cache.js)
 * keeps the tab's pose: otherwise every step back to a version would throw
 * Felix's pose away for the one its show asked for.
 *
 * A `pose=` naming one of Felix's saved configurations may arrive before the
 * page knows it: a show into the name of a closed tab takes over its saved
 * configurations, and the `tabs` message that says so comes after the model.
 * The name is then held until the next `tabs` message (screenshots wait
 * meanwhile, `whenSettled`), and dropped with a notice if it is still unknown.
 *
 * **A comparison** (server/compare.py `_joints_together`) is one model with
 * several versions in it, and its `mechanism` has `sides`: each version's own
 * mechanism. The sliders are one per joint name; the model is posed side by
 * side, each by its own joints at the sliders' values and stopping at its own
 * limits, so versions whose axes, `at` or limits differ are still seen at the
 * same angles. The pose is that of A's tab, which is what the panel shows,
 * saves to and reports: the comparison opens at it, and leaving keeps what
 * was moved there. What the server is told is A's joints only, within A's
 * limits, since the script that reads it knows no others.
 *
 * **The lock** (ticket 05). Locked, the default, the view behaves as without
 * joints: clicks pick and select. Unlocked (the header's button, or J), a
 * click on a jointed part selects its joint, whose small handle then shows,
 * and a drag on the handle or on a part drives its joint (three-cad-viewer
 * `Viewer.setJointGizmos`); the selected joint's row is marked, and a click
 * on a joint's name selects it in the view. The panel
 * hands over the joints as drawn now (`jointGizmos`) after every pose change
 * and turns the values a drag asks for into poses, as the slider does. One
 * lock for the page, not per tab: it is a way of working, not a property of
 * a model, so it stays as Felix switches tabs or steps versions.
 */

// ==============================================================================
// The placement rule
// ==============================================================================

/** The name of the configuration where every joint is at its `at`. */
export const AS_BUILT = "as built";

// Joint values closer than this count as equal: as built, or at a configuration.
const SAME = 1e-6;
// Values a configuration is matched against are rounded to this for display
// and saving, so a slider that stops at 80.0000001 still reads "at task".
const MATCH = 0.05;

/**
 * The id of the tab a model belongs to, from its root's `project` and `scene`
 * (server/tabs.py `tab_id`). Not the `tabs` message's `active`: on a switch or
 * a version step the scene arrives before the strip that says so.
 */
export function tabIdOf(shapes) {
    const text = (value) => (typeof value === "string" && value !== "" ? value : null);
    const scene = text(shapes?.scene) ?? "show";
    const project = text(shapes?.project);
    return project === null ? scene : `${project}\x1f${scene}`;
}

function clamp(joint, value) {
    const [lo, hi] = joint.limits;
    return Math.min(hi, Math.max(lo, value));
}

/**
 * A follower by a function, read from its table (mechanism.py): `follows.values`
 * holds the function over `follows.axes`, one `[lo, hi, samples]` per leader,
 * the first leader the slow index. Linear between the samples in every
 * leader, and held at the table's edge outside it.
 */
export function tableValue(follows, at) {
    const cells = follows.axes.map(([lo, hi, samples], i) => {
        if (samples < 2 || !(hi > lo)) return [0, 0];
        const t = Math.min(1, Math.max(0, (at[i] - lo) / (hi - lo))) * (samples - 1);
        const index = Math.min(Math.floor(t), samples - 2);
        return [index, t - index];
    });
    let value = 0;
    for (let corner = 0; corner < 1 << cells.length; corner++) {
        let weight = 1;
        let offset = 0;
        cells.forEach(([index, part], i) => {
            const upper = (corner >> i) & 1;
            weight *= upper === 1 ? part : 1 - part;
            const samples = follows.axes[i][2];
            offset = offset * samples + Math.min(index + upper, samples - 1);
        });
        if (weight !== 0) value += weight * follows.values[offset];
    }
    return value;
}

/**
 * Every joint's value for the leaders' values `given` (followers in it are
 * ignored): a leader the page has no value for is at its `at`, every value is
 * clamped to its limits, and a follower is at `at + ratio × (leader − leader's
 * at)`, or where its table says for its leaders' values, clamped to its own
 * limits (one step only, as Python checks).
 */
export function jointValues(mechanism, given) {
    const values = {};
    for (const joint of mechanism.joints) {
        if (joint.follows !== null) continue;
        const value = Number(given?.[joint.name]);
        values[joint.name] = clamp(joint, Number.isFinite(value) ? value : joint.at);
    }
    const byName = new Map(mechanism.joints.map((joint) => [joint.name, joint]));
    for (const joint of mechanism.joints) {
        if (joint.follows === null) continue;
        if (joint.follows.values !== undefined) {
            const at = joint.follows.joints.map((name) => values[name] ?? byName.get(name)?.at ?? 0);
            values[joint.name] = clamp(joint, tableValue(joint.follows, at));
            continue;
        }
        const leader = byName.get(joint.follows.joint);
        const offset = leader === undefined ? 0 : values[leader.name] - leader.at;
        values[joint.name] = clamp(joint, joint.at + joint.follows.ratio * offset);
    }
    return values;
}

/**
 * The renderer's moves for the joint values `values` (three-cad-viewer
 * `GroupMove`s, one list for `setGroupPoses`): a part on joint j with the
 * chain root … j gets [M_j, …, M_root], the child's motion first. Each
 * motion is in as-built model coordinates, which is why no frame bookkeeping
 * is needed: M_j turns by `v − at` degrees about `axis` through `origin`
 * (revolute), or shifts by `v − at` mm along the unit `axis` (prismatic).
 * Joints at their `at` add no move; a part with none is not listed.
 */
export function placementOf(mechanism, values) {
    const byName = new Map(mechanism.joints.map((joint) => [joint.name, joint]));
    const motion = (joint) => {
        const delta = values[joint.name] - joint.at;
        if (!(Math.abs(delta) > SAME)) return null;
        if (joint.kind === "prismatic") {
            return { center: [0, 0, 0], axis: joint.axis, angle: 0, offset: joint.axis.map((a) => a * delta) };
        }
        return { center: joint.origin, axis: joint.axis, angle: delta, offset: [0, 0, 0] };
    };
    const moves = [];
    for (const joint of mechanism.joints) {
        const chain = [];
        for (let link = joint; link !== undefined; link = link.parent === null ? undefined : byName.get(link.parent)) {
            const move = motion(link);
            if (move !== null) chain.push(move);
        }
        for (const path of joint.parts) for (const move of chain) moves.push({ path, ...move });
    }
    return moves;
}

/**
 * The mechanisms that pose the model: a comparison's sides, A first (one
 * without joints has an empty list), or the mechanism itself.
 */
export function sidesOf(mechanism) {
    return mechanism.sides ?? [mechanism];
}

/**
 * Every joint's value for the panel, as `jointValues`; in a comparison a
 * follower shows the value it has on the first side that has it. The sliders
 * reach over every side's limits, so its leader may be past that side's.
 */
export function shownValues(mechanism, given) {
    const values = jointValues(mechanism, given);
    if (mechanism.sides === undefined) return values;
    const followers = new Set(mechanism.joints.filter((joint) => joint.follows !== null).map((joint) => joint.name));
    for (const side of mechanism.sides) {
        const own = jointValues(side, values);
        for (const joint of side.joints) if (followers.delete(joint.name)) values[joint.name] = own[joint.name];
    }
    return values;
}

/** Whether every joint is at its `at`. */
export function isAsBuilt(mechanism, values) {
    return mechanism.joints.every((joint) => Math.abs(values[joint.name] - joint.at) <= SAME);
}

/** `point` turned by `degrees` about the unit-less `axis` through `center` (right hand, Rodrigues). */
function turned(point, axis, center, degrees) {
    const length = Math.hypot(...axis);
    if (!(length > 0)) return point;
    const [kx, ky, kz] = axis.map((a) => a / length);
    const [vx, vy, vz] = point.map((p, i) => p - center[i]);
    const t = (degrees * Math.PI) / 180;
    const cos = Math.cos(t);
    const sin = Math.sin(t);
    const dot = kx * vx + ky * vy + kz * vz;
    const cross = [ky * vz - kz * vy, kz * vx - kx * vz, kx * vy - ky * vx];
    return [vx, vy, vz].map((v, i) => center[i] + v * cos + cross[i] * sin + [kx, ky, kz][i] * dot * (1 - cos));
}

/**
 * The joints as drawn at `values`, for three-cad-viewer's `setJointGizmos`:
 * each joint's axis and origin carried by the motions of its parent chain
 * (the parent's first, then up to the root, as `placementOf` places parts),
 * its value and limits, the parts it moves directly. A joint without parts
 * (it only carries the joints on it) gets the parts of those joints, so its
 * handle stands on what it moves. Followers get no handle (`handle: false`),
 * but their parts can still be dragged, and a click on them selects their
 * leader (`leader`).
 */
export function jointGizmos(mechanism, values) {
    const byName = new Map(mechanism.joints.map((joint) => [joint.name, joint]));
    const carriedBy = (joint) =>
        mechanism.joints
            .filter((other) => other.parent === joint.name)
            .flatMap((child) => (child.parts.length > 0 ? child.parts : carriedBy(child)));
    return mechanism.joints.map((joint) => {
        let axis = [...joint.axis];
        let origin = joint.origin === null ? null : [...joint.origin];
        for (let link = byName.get(joint.parent); link !== undefined; link = byName.get(link.parent)) {
            const delta = values[link.name] - link.at;
            if (!(Math.abs(delta) > SAME)) continue;
            if (link.kind === "prismatic") {
                const length = Math.hypot(...link.axis);
                if (origin !== null) origin = origin.map((p, i) => p + (link.axis[i] / length) * delta);
            } else {
                axis = turned(axis, link.axis, [0, 0, 0], delta);
                if (origin !== null) origin = turned(origin, link.axis, link.origin, delta);
            }
        }
        return {
            name: joint.name,
            kind: joint.kind,
            axis,
            origin,
            value: values[joint.name],
            limits: joint.limits,
            parts: joint.parts.length > 0 ? joint.parts : carriedBy(joint),
            handle: joint.follows === null,
            ...(joint.follows === null ? {} : { leader: joint.follows.joint }),
            ...(joint.drag_with ? { dragWith: joint.drag_with } : {}),
            ...(joint.drag_as ? { dragAs: joint.drag_as } : {})
        };
    });
}

/** A value as the panel and Copy for agent write it: one decimal at most, plain minus. */
export function formatValue(value) {
    return String(Number(value.toFixed(1)) || 0);
}

// ==============================================================================
// The panel
// ==============================================================================

// A click on a configuration glides there in this long, eased, as the compare
// moves loop glides: Felix sees how it moves, not only where it ends up.
const GLIDE_MS = 700;
// Play holds at each configuration this long before gliding on.
const HOLD_MS = 600;
// While a slider is dragged the collision check runs at most this often
// (a check is ~3 ms on the letos wrist, but a drag fires at 60-120 Hz).
const CHECK_EVERY_MS = 80;
// A saved name the show asked for waits this long at most for the `tabs`
// message that may bring it, in case none comes (a lost connection).
const PENDING_MS = 3000;
// The key that locks and unlocks dragging joints in the view.
const LOCK_KEY = "j";
// The sessionStorage key the tabs' poses are kept under across a reload.
const STORED_POSES = "ocp-viewer-joint-poses";
// A choice of up to this many options is drawn as buttons side by side, all
// options in view; one with more as a select, which the panel's width takes.
const BUTTONS_UP_TO = 3;
// The longest joint name, in characters, that fits the name column beside a slider
const LONGEST_NAME_BESIDE_SLIDER = 8;

/** A choice's name or option in Copy for agent's line: quoted when it has a space or an equals sign. */
function word(text) {
    return /[\s="]/.test(text) ? JSON.stringify(text) : text;
}

/** The tabs' poses a reload kept (`pagehide` below), as a Map of tab id -> values; empty when none or unreadable. */
function storedPoses(key) {
    try {
        const stored = JSON.parse(sessionStorage.getItem(key) ?? "{}");
        return new Map(Object.entries(stored).filter(([, values]) => values !== null && typeof values === "object"));
    } catch {
        return new Map();
    }
}

/**
 * @param element   the panel's element, fixed over the bottom right of the view
 * @param send      (message) => void, a `U` status message to the server
 * @param getViewer () => the three-cad-viewer Viewer, or null before the first model
 * @param machine   the machine whose viewer the page shows first, null for this one: its tabs may have the same ids
 * @returns {modelArrived, handleTabs, whenSettled, copyPoseFrom, agentSuffix, state, setMachine}
 */
export function createJointsPanel({ element, send, getViewer, machine = null }) {
    // The mechanism of the model on screen and the tab it belongs to; null without.
    let mechanism = null;
    let tabId = null;
    // Every joint's value now (followers included), for the model on screen.
    let values = {};
    // The pose each tab holds, by tab id, then joint name, across the tab's
    // models; a tab not in it has not been drawn by this page (the show's
    // `pose=` wins then). `held` is the tab on screen's, null without one.
    // One such map per machine the page has shown.
    const storedKey = (name) => (name === null ? STORED_POSES : `${STORED_POSES}@${name}`);
    let heldByTab = storedPoses(storedKey(machine));
    const heldByMachine = new Map([[machine, heldByTab]]);
    // Each tab's joints as its last model was built (name -> `at`), to tell
    // a rebuild that moved a joint (modelArrived). Not kept across a reload.
    let builtByTab = new Map();
    const builtByMachine = new Map([[machine, builtByTab]]);
    let held = null;
    window.addEventListener("pagehide", () => {
        try {
            for (const [name, poses] of heldByMachine) {
                sessionStorage.setItem(storedKey(name), JSON.stringify(Object.fromEntries(poses)));
            }
        } catch {
            // Storage full or refused (a private window): the poses just
            // do not outlive the page.
        }
    });
    // The option picked for each choice of the model on screen, by the
    // choice's name; every one at its `at` when the model arrives.
    let chosen = {};
    // The pose the server was last sent for the tab on screen, or the one its
    // model arrived with (`poseNow()` as JSON): only a pose Felix changed
    // from it is sent. Null without a mechanism.
    let reported = null;
    // Saved configurations by tab id, from the last `tabs` message.
    let savedByTab = new Map();
    // A saved name the show asked for that the page does not know yet, and the
    // screenshots waiting for it.
    let pending = null;
    let waiting = [];
    let pendingTimer = null;
    // Animation: the glide under way and the play loop.
    let glide = null;
    let playing = false;
    let holdTimer = null;
    // The collision check: on or off, the last pairs, the throttle.
    let collisionsOn = false;
    let pairs = [];
    let checkTimer = null;
    let checkAgain = false;
    // Why the renderer holds the poses back (explode, the model's animation,
    // the compare moves loop); the sliders are greyed meanwhile.
    let pausedBy = null;
    // The pose-dependent parts ghosted now, by path (their model is off the as-built pose).
    let ghosted = new Set();
    // A line under the panel saying what the page refused or could not do.
    let notice = null;
    let collapsed = false;
    // The inline name field: {mode: "save"} or {mode: "rename", name}; null when closed.
    let editing = null;
    // The parts of the DOM that change on every slider move, filled by render().
    let rows = new Map();
    let configItems = [];
    // How many models were drawn, for tests to wait on.
    let arrivals = 0;
    // Dragging joints in the view: off (locked) by default, one switch for
    // the page. `dragStart` is the pose before the drag under way, which
    // Escape puts back.
    let unlocked = false;
    let dragStart = null;
    // The joint selected in the view (its handle shows), marked in its row;
    // a click on a row's name selects it there too.
    let selectedJoint = null;
    // The joints handed to the renderer, by the name it knows them under:
    // {side, joint}. In a comparison that name carries the side's letter.
    let gizmoJoints = new Map();

    // --------------------------------------------------------------------------
    // Configurations
    // --------------------------------------------------------------------------

    function leaders() {
        return mechanism.joints.filter((joint) => joint.follows === null);
    }

    function agentPoses() {
        return mechanism.poses ?? [];
    }

    /** The model's choices; none for a model from before there were choices. */
    function choices() {
        return mechanism.choices ?? [];
    }

    /** The choices whose picked option is not the one the model is built for. */
    function waitingChoices() {
        return choices().filter((choice) => chosen[choice.name] !== choice.at);
    }

    /** The mechanism of the tab the panel belongs to: in a comparison A's, without the other sides' joints. */
    function own() {
        return sidesOf(mechanism)[0];
    }

    /** Where the joints of `side` are: at the sliders' values, within its own limits. */
    function valuesOn(side) {
        return jointValues(side, values);
    }

    /** Whether `side` is drawn as built: every joint at its `at`, and for the tab's own model every choice too. */
    function asBuilt(side) {
        return isAsBuilt(side, valuesOn(side)) && (side !== own() || waitingChoices().length === 0);
    }

    /**
     * The options a configuration picks, of those `given` by choice name:
     * only for choices this model has and options they still offer (the
     * server does not check saved ones). A choice it does not name stays as
     * it is: unlike a joint, it has no value that means "not moved".
     */
    function knownChoices(given) {
        const result = {};
        for (const choice of choices()) {
            const option = given?.[choice.name];
            if (choice.options.includes(option)) result[choice.name] = option;
        }
        return result;
    }

    function savedPoses() {
        return savedByTab.get(tabId) ?? [];
    }

    /**
     * The values of a configuration's leaders: those it names (known joints
     * only, the server does not check saved ones), every other at `at`. A
     * configuration is a whole pose, not a change to the held one.
     */
    function poseValues(given) {
        const result = {};
        for (const joint of leaders()) {
            const value = Number(given?.[joint.name]);
            result[joint.name] = Number.isFinite(value) ? value : joint.at;
        }
        return result;
    }

    /** The list Play steps through: as built, the agent's poses, then Felix's saved ones. */
    function configurations() {
        const atValues = Object.fromEntries(leaders().map((joint) => [joint.name, joint.at]));
        const atChoices = Object.fromEntries(choices().map((choice) => [choice.name, choice.at]));
        return [
            { kind: "built", name: AS_BUILT, values: atValues, choices: atChoices, note: "every joint at its value as modelled" },
            // The agent's poses are joint values only: they pick no option.
            ...agentPoses().map((pose) => ({ kind: "agent", name: pose.name, values: poseValues(pose.values), choices: {}, note: pose.note })),
            ...savedPoses().map((pose) => ({
                kind: "saved",
                name: pose.name,
                values: poseValues(pose.values),
                choices: knownChoices(pose.choices),
                note: pose.note
            }))
        ];
    }

    /** The values a show's `pose` asks for, or undefined while its name is unknown. */
    function resolvePose(pose) {
        if (pose !== null && typeof pose === "object") return poseValues(pose);
        const found = [...agentPoses(), ...savedPoses()].find((entry) => entry.name === pose);
        return found === undefined ? undefined : poseValues(found.values);
    }

    /** The configuration the pose is at now (its name), or null. */
    function currentConfiguration() {
        if (mechanism === null) return null;
        for (const entry of configurations()) {
            const target = jointValues(mechanism, entry.values);
            const picked = Object.entries(entry.choices).every(([name, option]) => chosen[name] === option);
            if (picked && leaders().every((joint) => Math.abs(target[joint.name] - values[joint.name]) < MATCH)) return entry.name;
        }
        return null;
    }

    // --------------------------------------------------------------------------
    // Posing the model
    // --------------------------------------------------------------------------

    /**
     * Pose the model at the leaders' values `given`: the renderer's moves, the
     * ghosting of pose-dependent parts, the collision check, the held pose.
     * Cheap enough for every slider input and every frame of a glide.
     */
    function pose(given) {
        values = shownValues(mechanism, given);
        for (const joint of leaders()) held[joint.name] = values[joint.name];
        const viewer = getViewer();
        const draw = () => {
            if (typeof viewer?.setGroupPoses === "function") {
                viewer.setGroupPoses(sidesOf(mechanism).flatMap((side) => placementOf(side, valuesOn(side))));
            }
            // Annotations that change with a joint (a label's text, a plot's
            // cursor) read every joint's value, followers' too.
            viewer?.setAnnotationValues?.(values);
            showGizmos();
            ghost();
        };
        // Each of these paints the scene, tens of milliseconds for a large
        // assembly and more for a comparison of two: once is enough.
        if (typeof viewer?.batchUpdates === "function") viewer.batchUpdates(draw);
        else draw();
        scheduleCheck();
        update();
    }

    // --------------------------------------------------------------------------
    // Choices, and the pose the server is told
    // --------------------------------------------------------------------------

    /**
     * The pose as the server is sent it: the values of the tab's own leaders
     * as held (not rounded), and every choice's option.
     */
    function poseNow() {
        const at = valuesOn(own());
        const mine = own().joints.filter((joint) => joint.follows === null);
        return {
            values: Object.fromEntries(mine.map((joint) => [joint.name, at[joint.name]])),
            choices: Object.fromEntries(choices().map((choice) => [choice.name, chosen[choice.name]]))
        };
    }

    /** The pose now is the one the model arrived with: nothing of Felix's to send. */
    function markReported() {
        reported = mechanism === null ? null : JSON.stringify(poseNow());
    }

    /**
     * Felix changed the pose and let go: send it to the server, for the
     * script that follows the tab (`ocp_viewer.current_pose`). Called where
     * a change of his ends, never from `pose()`, which also runs on every
     * frame of a drag or glide and when a model arrives. A glide under way
     * sends at its end. Nothing is sent for a pose the server has already
     * (a click on a part that did not move it, "as built" while as built):
     * a script that rebuilds for every pose it is sent would rebuild for
     * nothing.
     */
    function report() {
        if (mechanism === null || glide !== null) return;
        const now = poseNow();
        const text = JSON.stringify(now);
        if (text === reported) return;
        reported = text;
        send({ command: "tab", text: { action: "pose", id: tabId, ...now } });
    }

    /** Set the options `picked` (by choice name), and what follows on screen: the rows, the ghosting. */
    function pick(picked) {
        chosen = { ...chosen, ...picked };
        ghost();
        render();
    }

    /** Felix picked `option` for `choice`: marked as waiting unless it is the built one, and sent. */
    function choose(choice, option) {
        if (chosen[choice.name] === option) return;
        // Play would glide on under the pose sent; a choice is a reason to stop and look.
        if (playing) stopPlay();
        pick({ [choice.name]: option });
        report();
    }

    /**
     * Ghost the pose-dependent parts (cables, springs) while the pose is not
     * as built, in the context menu's ghost look: they are drawn as modelled,
     * which is right only as built. Each side of a comparison by itself: one
     * may be as built where the other, built for another pose, is not.
     *
     * TODO: three-cad-viewer has no public ghost call yet; `_ghost` and
     * `_makeOpaque` are the context menu's own, guarded in case they go.
     */
    function ghost() {
        const viewer = getViewer();
        if (typeof viewer?._ghost !== "function" || typeof viewer._makeOpaque !== "function") return;
        const wanted = new Set(sidesOf(mechanism).flatMap((side) => (asBuilt(side) ? [] : (side.pose_dependent ?? []))));
        // With the toolbar's transparency on, every part is see-through
        // anyway, and making these opaque would go against it.
        const transparent = viewer.getTransparent?.() === true;
        for (const path of wanted) if (!ghosted.has(path)) viewer._ghost(path, false);
        for (const path of ghosted) if (!wanted.has(path) && !transparent) viewer._makeOpaque(path);
        ghosted = wanted;
    }

    function stopGlide() {
        if (glide !== null) cancelAnimationFrame(glide.frame);
        glide = null;
    }

    /** Glide from the pose now to `target` (leaders' values), eased, then `done()`. */
    function glideTo(target, done = () => {}) {
        stopGlide();
        const from = Object.fromEntries(leaders().map((joint) => [joint.name, values[joint.name]]));
        const goal = jointValues(mechanism, target);
        const start = performance.now();
        const step = (now) => {
            const t = Math.min(1, (now - start) / GLIDE_MS);
            // Ease in and out (cubic): no jolt at either end.
            const eased = t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2;
            const at = {};
            for (const name in from) at[name] = from[name] + (goal[name] - from[name]) * eased;
            pose(at);
            if (t < 1) {
                glide.frame = requestAnimationFrame(step);
            } else {
                glide = null;
                done();
            }
        };
        glide = { frame: requestAnimationFrame(step) };
    }

    function stopPlay() {
        playing = false;
        clearTimeout(holdTimer);
        holdTimer = null;
        stopGlide();
    }

    /** Glide through the configurations in list order, holding at each, until stopped. */
    function play() {
        stopPlay();
        playing = true;
        const next = () => {
            if (!playing || mechanism === null) return;
            const list = configurations();
            const here = list.findIndex((entry) => entry.name === currentConfiguration());
            const target = list[(here + 1) % list.length];
            glideTo(target.values, () => {
                if (playing) holdTimer = setTimeout(next, HOLD_MS);
            });
        };
        next();
        render();
    }

    // --------------------------------------------------------------------------
    // Dragging joints in the view
    // --------------------------------------------------------------------------

    // What a drag in the view tells the panel (three-cad-viewer
    // `setJointGizmos`). A drag is a user's change like a slider move: it
    // ends a glide or Play, and the collision check and ghosting follow.
    const dragCallbacks = {
        onDragStart() {
            if (playing) stopPlay();
            stopGlide();
            dragStart = Object.fromEntries(leaders().map((joint) => [joint.name, values[joint.name]]));
            render();
        },
        onDrag(name, value) {
            const dragged = mechanism === null ? undefined : gizmoJoints.get(name);
            if (dragged === undefined) return;
            const { side, joint } = dragged;
            if (joint.follows === null) return userSets(joint, value);
            // A follower's part: drive its leader so that the follower lands
            // on `value` (follower − at = ratio × (leader − leader's at)). A
            // follower by a function has no one leader to turn: its part
            // drives nothing.
            const leader = side.joints.find((entry) => entry.name === joint.follows.joint);
            if (leader === undefined || !joint.follows.ratio || !onSlider(leader)) return;
            userSets(leader, leader.at + (value - joint.at) / joint.follows.ratio);
        },
        onDragEnd(name, cancelled) {
            // The viewer has asked for the value from before already; for a
            // follower's leader that is exact only without clamping, so the
            // pose before the drag is put back as a whole.
            if (cancelled && dragStart !== null && mechanism !== null) pose(dragStart);
            dragStart = null;
            // Let go: the server hears where the joint was left (nothing
            // after Escape, which put the pose back).
            report();
        },
        onSelect(name) {
            selectedJoint = gizmoJoints.get(name)?.joint.name ?? null;
            markSelected();
        }
    };

    /** Mark the selected joint's row (and only while unlocked). */
    function markSelected() {
        for (const [name, entry] of rows) {
            entry.row?.classList.toggle("ocp-joint-selected", unlocked && name === selectedJoint);
        }
    }

    /** A click on a joint's name, while unlocked: select it in the view (a follower: its leader), or none if it is selected. */
    function selectFromRow(joint) {
        const viewer = getViewer();
        if (!unlocked || typeof viewer?.selectJointGizmo !== "function") return;
        const name = joint.follows === null ? joint.name : joint.follows.joint;
        // In a comparison the handle on the first side that has the joint.
        const [gizmo] = [...gizmoJoints].find(([, entry]) => entry.joint.name === name) ?? [null];
        viewer.selectJointGizmo(name === selectedJoint ? null : gizmo);
    }

    /**
     * Whether a side's joint goes with the sliders. In a comparison one of
     * another kind (degrees against mm) than the joint shown under its name
     * does not: the server keeps it as built.
     */
    function onSlider(joint) {
        const shown = mechanism.joints.find((entry) => entry.name === joint.name);
        return shown === undefined || shown.kind === joint.kind;
    }

    /**
     * Every side's joints as drawn now (`jointGizmos`), and what each is, in
     * `gizmoJoints`. The renderer tells joints apart by name and writes the
     * name on the handle, so in a comparison it carries the side's letter:
     * `yaw (B)`.
     */
    function gizmos() {
        gizmoJoints = new Map();
        const all = [];
        for (const side of sidesOf(mechanism)) {
            const named = (name) => (mechanism.sides === undefined ? name : `${name} (${side.letter})`);
            jointGizmos(side, valuesOn(side)).forEach((gizmo, i) => {
                const joint = side.joints[i];
                if (!onSlider(joint)) return;
                const renamed = { ...gizmo, name: named(gizmo.name) };
                for (const key of ["leader", "dragWith", "dragAs"]) if (gizmo[key]) renamed[key] = named(gizmo[key]);
                gizmoJoints.set(renamed.name, { side, joint });
                all.push(renamed);
            });
        }
        return all;
    }

    /** Hand the renderer the joints as drawn now, while unlocked; nothing to do while locked. */
    function showGizmos() {
        const viewer = getViewer();
        if (!unlocked || mechanism === null || typeof viewer?.setJointGizmos !== "function") return;
        viewer.setJointGizmos(gizmos(), dragCallbacks);
    }

    function setUnlocked(flag) {
        unlocked = flag;
        selectedJoint = null;
        if (unlocked) showGizmos();
        else getViewer()?.setJointGizmos?.(null);
        render();
    }

    // J locks and unlocks, while a model with joints is on screen and no text
    // field (a name being typed, the tab strip's rename) has the keys.
    document.addEventListener("keydown", (event) => {
        if (event.key !== LOCK_KEY || event.ctrlKey || event.metaKey || event.altKey) return;
        const target = event.target;
        const typing =
            target instanceof HTMLElement &&
            (target.isContentEditable ||
                target instanceof HTMLTextAreaElement ||
                (target instanceof HTMLInputElement && !["button", "checkbox", "range", "radio"].includes(target.type)));
        if (typing || target instanceof HTMLSelectElement || mechanism === null || mechanism.joints.length === 0) return;
        event.preventDefault();
        setUnlocked(!unlocked);
    });

    // --------------------------------------------------------------------------
    // Collisions
    // --------------------------------------------------------------------------

    /**
     * Run the check after a pose change: now, and while changes keep coming
     * (a drag, a glide) at most every CHECK_EVERY_MS, with a last check after
     * the last change so the list ends on the final pose.
     */
    function scheduleCheck() {
        if (!collisionsOn) return;
        if (checkTimer !== null) {
            checkAgain = true;
            return;
        }
        check();
        checkTimer = setTimeout(function again() {
            checkTimer = null;
            if (checkAgain) {
                checkAgain = false;
                check();
                checkTimer = setTimeout(again, CHECK_EVERY_MS);
            }
        }, CHECK_EVERY_MS);
    }

    function check() {
        const viewer = getViewer();
        if (mechanism === null || typeof viewer?.checkCollisions !== "function") return;
        // Pose-dependent parts are drawn as built, so they would collide with
        // whatever moves through them: never part of the check.
        // A comparison's sides overlap by design, so only parts of one side
        // are checked against each other.
        const apart = (mechanism.sides ?? []).map((side) => side.path);
        pairs = viewer.checkCollisions({ ignore: mechanism.pose_dependent ?? [], apart });
        renderPairs();
    }

    function setCollisions(on) {
        collisionsOn = on;
        clearTimeout(checkTimer);
        checkTimer = null;
        checkAgain = false;
        pairs = [];
        if (on) check();
        else getViewer()?.clearCollisionTint?.();
        render();
    }

    /**
     * Show only the two parts of a colliding pair, as the context menu's
     * "Hide all others" does for one; "Show all" there brings the rest back.
     */
    function isolate(pair) {
        const viewer = getViewer();
        if (viewer === null) return;
        const states = {};
        for (const path of Object.keys(viewer.getStates())) states[path] = pair.includes(path) ? [1, 1] : [0, 0];
        viewer.setStates(states);
        viewer.update?.(true);
    }

    // --------------------------------------------------------------------------
    // Saved configurations
    // --------------------------------------------------------------------------

    /** Why `name` cannot name a saved configuration, or null. */
    function whyNotName(name, renaming = null) {
        if (name === "") return "A configuration needs a name";
        if (name.toLowerCase() === AS_BUILT) return `"${AS_BUILT}" is the model as modelled; pick another name`;
        if (agentPoses().some((entry) => entry.name === name)) return `"${name}" is the agent's configuration; pick another name`;
        if (renaming !== null && name !== renaming && savedPoses().some((entry) => entry.name === name)) {
            return `A saved configuration is already called "${name}"`;
        }
        return null;
    }

    function saveCurrent(name) {
        const why = whyNotName(name);
        if (why !== null) return say(why);
        // Rounded as the panel shows them, so what is saved is what Felix read.
        const saved = {};
        for (const [joint, value] of Object.entries(poseNow().values)) saved[joint] = Number(value.toFixed(2));
        send({ command: "tab", text: { action: "save_pose", id: tabId, name, values: saved, choices: { ...chosen }, note: null } });
        editing = null;
        say(null);
    }

    function rename(name, newName) {
        const why = whyNotName(newName, name);
        if (why !== null) return say(why);
        if (newName !== name) send({ command: "tab", text: { action: "rename_pose", id: tabId, name, new_name: newName } });
        editing = null;
        say(null);
    }

    function remove(name) {
        send({ command: "tab", text: { action: "delete_pose", id: tabId, name } });
    }

    function say(text) {
        notice = text;
        render();
    }

    // --------------------------------------------------------------------------
    // Drawing
    // --------------------------------------------------------------------------

    function make(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function button(className, text, title, onClick) {
        const node = make("button", className, text);
        node.title = title;
        node.addEventListener("click", (event) => {
            event.stopPropagation();
            onClick();
        });
        return node;
    }

    function unit(joint) {
        return joint.kind === "prismatic" ? "mm" : "\u00b0";
    }

    /** The joints in tree order: each child right under its parent, its depth for the indent. */
    function treeOrder() {
        const order = [];
        const visit = (parent, depth) => {
            for (const joint of mechanism.joints) {
                if (joint.parent !== parent) continue;
                order.push([joint, depth]);
                visit(joint.name, depth + 1);
            }
        };
        visit(null, 0);
        return order;
    }

    /** A user's own change to a joint: ends a glide or Play, then poses. */
    function userSets(joint, value) {
        if (!Number.isFinite(value)) return;
        if (playing) {
            stopPlay();
            render();
        }
        stopGlide();
        pose({ ...values, [joint.name]: value });
    }

    /** In a comparison, where the sides differ on a joint: who has it, and whose limits are narrower. */
    function sidesHints(joint) {
        if (mechanism.sides === undefined) return [];
        const theirs = mechanism.sides.map((side) => [side.letter, side.joints.find((entry) => entry.name === joint.name)]);
        const same = theirs.filter(([, entry]) => entry !== undefined && onSlider(entry));
        const hints = [];
        for (const [letter, entry] of theirs) {
            if (entry === undefined) hints.push(`${letter} has no such joint`);
            else if (!onSlider(entry)) hints.push(`${letter}'s is another kind of joint: it stays as built`);
        }
        const ranges = same.map(([, entry]) => entry.limits.map((limit) => formatValue(limit) + unit(entry)).join(" to "));
        if (new Set(ranges).size > 1) {
            const list = same.map(([letter], i) => `${letter} ${ranges[i]}`).join(", ");
            hints.push(`${list}: each stops at its own limit`);
        }
        return hints;
    }

    function jointRow(joint, depth) {
        const row = make("div", "ocp-joint");
        row.style.paddingLeft = `${depth * 14}px`;
        const line = make("div", "ocp-joint-line");
        const name = make("span", "ocp-joint-name", joint.name);
        // A name that does not fit the name column stands on a line of its
        // own, over its slider: names that differ only at their end
        // (`capstan_motor_dx`, `_dz`) must stay readable
        name.classList.toggle("ocp-joint-name-long", joint.name.length > LONGEST_NAME_BESIDE_SLIDER);
        const hint = [joint.note, ...sidesHints(joint)].filter(Boolean).join("\n");
        if (hint !== "") name.title = hint;
        name.addEventListener("click", () => selectFromRow(joint));
        row.classList.toggle("ocp-joint-selected", unlocked && joint.name === selectedJoint);
        line.append(name);
        if (joint.follows !== null) {
            // A follower has no slider: its value is its leader's times the ratio, or its function's.
            const value = make("span", "ocp-joint-follower");
            line.append(value, make("span", "ocp-joint-unit", unit(joint)));
            const how =
                joint.follows.values !== undefined
                    ? joint.follows.joints.join(", ")
                    : `${joint.follows.joint} \u00d7${formatValue(joint.follows.ratio)}`;
            line.append(make("span", "ocp-joint-follows", `follows ${how}`));
            row.append(line);
            rows.set(joint.name, { follower: value, row });
            return row;
        }
        const [lo, hi] = joint.limits;
        const slider = make("input", "ocp-joint-slider");
        slider.type = "range";
        slider.min = String(lo);
        slider.max = String(hi);
        slider.step = joint.kind === "prismatic" ? "0.1" : "0.5";
        slider.disabled = pausedBy !== null;
        slider.addEventListener("input", () => userSets(joint, Number(slider.value)));
        // `change` comes once, when the slider is let go (or after a key press).
        slider.addEventListener("change", () => report());
        const field = make("input", "ocp-joint-value");
        field.type = "number";
        field.min = String(lo);
        field.max = String(hi);
        field.step = slider.step;
        field.disabled = pausedBy !== null;
        // On change, not on input: half-typed numbers ("-", "1") would jump the part.
        field.addEventListener("change", () => {
            userSets(joint, Number(field.value));
            report();
        });
        line.append(slider, field, make("span", "ocp-joint-unit", unit(joint)));
        row.append(line);
        const [whyLo, whyHi] = joint.limit_notes ?? [null, null];
        const limits = make("div", "ocp-joint-limits");
        limits.append(
            make("span", "", `${formatValue(lo)}${unit(joint)}${whyLo ? ` ${whyLo}` : ""}`),
            make("span", "", `${whyHi ? `${whyHi} ` : ""}${formatValue(hi)}${unit(joint)}`)
        );
        row.append(limits);
        rows.set(joint.name, { slider, field, row });
        return row;
    }

    /**
     * A choice's row: its name and its options, as buttons side by side
     * (the picked one filled, the one the model is built for outlined) or
     * as a select; and, while the picked option is not the built one, a
     * line saying that the model on screen is still the other.
     */
    function choiceRow(choice) {
        const picked = chosen[choice.name];
        const row = make("div", "ocp-choice");
        const hint = choice.note ?? choice.name;
        row.title = hint;
        const line = make("div", "ocp-choice-line");
        line.append(make("span", "ocp-choice-name", choice.name));
        if (choice.options.length <= BUTTONS_UP_TO) {
            const options = make("span", "ocp-choice-options");
            for (const option of choice.options) {
                const node = button("ocp-choice-option", option, hint, () => choose(choice, option));
                node.classList.toggle("ocp-joints-on", option === picked);
                node.classList.toggle("ocp-choice-built", option === choice.at);
                options.append(node);
            }
            line.append(options);
        } else {
            const select = make("select", "ocp-choice-select");
            for (const option of choice.options) {
                const node = make("option", "", option);
                node.value = option;
                select.append(node);
            }
            select.value = picked;
            select.addEventListener("change", () => choose(choice, select.value));
            line.append(select);
        }
        row.append(line);
        if (picked !== choice.at) {
            row.classList.add("ocp-choice-waiting");
            row.append(make("div", "ocp-choice-wait", `waiting for a rebuild: the model shows "${choice.at}"`));
        }
        return row;
    }

    function configurationItem(entry, current) {
        const item = make("li", `ocp-config ocp-config-${entry.kind}`);
        item.classList.toggle("ocp-config-current", entry.name === current);
        if (editing?.mode === "rename" && entry.kind === "saved" && editing.name === entry.name) {
            item.append(nameField(entry.name, (text) => rename(entry.name, text)));
            return item;
        }
        const label = button("ocp-config-name", entry.name, entry.note ?? `Go to "${entry.name}"`, () => {
            stopPlay();
            notice = null;
            pick(entry.choices);
            glideTo(entry.values, report);
        });
        item.append(label);
        if (entry.kind === "saved") {
            item.append(make("span", "ocp-config-mark", "saved"));
            item.append(
                button("ocp-config-tool", "\u270e", "Rename", () => {
                    editing = { mode: "rename", name: entry.name };
                    render();
                }),
                button("ocp-config-tool", "\u00d7", "Delete", () => remove(entry.name))
            );
        }
        configItems.push([entry, item]);
        return item;
    }

    /** The inline name field of Save current and Rename: Enter takes it, Escape closes it. */
    function nameField(initial, take) {
        const field = make("input", "ocp-config-field");
        field.type = "text";
        field.value = initial;
        field.placeholder = "name";
        field.addEventListener("keydown", (event) => {
            event.stopPropagation();
            if (event.key === "Enter") take(field.value.trim());
            if (event.key === "Escape") {
                editing = null;
                say(null);
            }
        });
        queueMicrotask(() => {
            field.focus();
            field.select();
        });
        return field;
    }

    function renderPairs() {
        const list = element.querySelector(".ocp-joints-pairs");
        if (list === null) return;
        list.replaceChildren();
        const leaf = (path) => path.split("/").pop();
        for (const pair of pairs) {
            const side = mechanism?.sides?.find((entry) => pair[0].startsWith(entry.path + "/"));
            const where = side === undefined ? "" : `${side.letter}: `;
            const item = make("li");
            item.append(
                button("ocp-joints-pair", `${where}${leaf(pair[0])} \u00d7 ${leaf(pair[1])}`, `${pair[0]} \u00d7 ${pair[1]}: click to show only these two`, () =>
                    isolate(pair)
                )
            );
            list.append(item);
        }
        const count = element.querySelector(".ocp-joints-count");
        if (count !== null) count.textContent = collisionsOn ? (pairs.length === 0 ? "none" : String(pairs.length)) : "";
    }

    /** Rebuild the panel: on a new model, a list change, a toggle. Slider moves only `update()`. */
    function render() {
        rows = new Map();
        configItems = [];
        element.replaceChildren();
        element.classList.toggle("ocp-joints-unlocked", unlocked);
        if (mechanism === null) return;
        // Choices alone: nothing moves, so no lock, sliders, configurations or collisions.
        const jointed = mechanism.joints.length > 0;
        const header = make("div", "ocp-joints-header");
        header.append(
            button(
                "ocp-joints-title",
                `${collapsed ? "\u25b8" : "\u25be"} ${jointed ? "Joints" : "Choices"}`,
                collapsed ? "Show the panel" : "Fold the panel",
                () => {
                    collapsed = !collapsed;
                    render();
                }
            )
        );
        if (pausedBy !== null) {
            header.append(make("span", "ocp-joints-paused", `paused: ${pausedBy}`));
            header.title = "The poses step aside while explode, the model's animation or the compare moves run";
        }
        const tools = make("span", "ocp-joints-tools");
        if (unlocked && jointed) {
            // Reserved for ticket 06: the grabbed point follows the mouse.
            const ik = button("ocp-joints-ik", "IK", "IK, the grabbed point follows the mouse: not yet (ticket 06)", () => {});
            ik.disabled = true;
            tools.append(ik);
        }
        const lock = button(
            "ocp-joints-lock",
            unlocked ? "\u25cb unlocked" : "\u25cf locked",
            unlocked
                ? `Lock (${LOCK_KEY.toUpperCase()}): clicks pick and select again`
                : `Unlock (${LOCK_KEY.toUpperCase()}): click a part to show its joint's handle; drag the handle, or the part, to move the joint`,
            () => setUnlocked(!unlocked)
        );
        lock.classList.toggle("ocp-joints-on", unlocked);
        if (jointed) tools.append(lock);
        header.append(tools);
        element.append(header);
        if (collapsed) return;

        if (choices().length > 0) {
            const list = make("div", "ocp-choices");
            for (const choice of choices()) list.append(choiceRow(choice));
            element.append(list);
        }
        if (jointed) renderJoints();
        if (ghosted.size > 0) {
            const count = ghosted.size;
            const hint = make("div", "ocp-joints-hint", `${count} pose-dependent part${count === 1 ? "" : "s"} ghosted`);
            hint.dataset.count = String(count);
            element.append(hint);
        }
        if (notice !== null) element.append(make("div", "ocp-joints-notice", notice));
        update();
    }

    /** The part of the panel that is about joints: their rows, the configurations, the collisions toggle. */
    function renderJoints() {
        const joints = make("div", "ocp-joints-list");
        for (const [joint, depth] of treeOrder()) joints.append(jointRow(joint, depth));
        element.append(joints);

        const section = make("div", "ocp-joints-section");
        section.append(make("span", "", "Configurations"));
        const playButton = button("ocp-joints-play", playing ? "\u25a0 stop" : "\u25b6 play", playing ? "Stop" : "Glide through the configurations, in a loop", () => {
            if (!playing) return play();
            // Stopped by Felix: the pose stays where the loop was, and the server hears it.
            stopPlay();
            render();
            report();
        });
        playButton.classList.toggle("ocp-joints-on", playing);
        section.append(playButton);
        element.append(section);
        const list = make("ul", "ocp-configs");
        const current = currentConfiguration();
        for (const entry of configurations()) list.append(configurationItem(entry, current));
        element.append(list);
        if (editing?.mode === "save") {
            const saveRow = make("div", "ocp-joints-save");
            saveRow.append(nameField("", (text) => saveCurrent(text)));
            element.append(saveRow);
        } else if (own().joints.length > 0) {
            // Not in a comparison where only the other side has joints: the
            // tab would keep a configuration of nothing.
            element.append(
                button("ocp-joints-save-button", "+ save current", "Save the pose as a configuration of this tab", () => {
                    editing = { mode: "save" };
                    render();
                })
            );
        }

        const collisions = make("div", "ocp-joints-section");
        const toggle = make("label", "ocp-joints-toggle");
        const box = make("input");
        box.type = "checkbox";
        box.checked = collisionsOn;
        box.addEventListener("change", () => setCollisions(box.checked));
        toggle.append(box, " collisions");
        toggle.title = "Tint parts red that cross now but not as built (pose-dependent parts left out)";
        collisions.append(toggle, make("span", "ocp-joints-count"));
        element.append(collisions, make("ul", "ocp-joints-pairs"));
        renderPairs();
    }

    /** The values on the sliders, fields and followers, and which configuration is current. */
    function update() {
        for (const [name, row] of rows) {
            const value = values[name];
            if (row.follower) {
                row.follower.textContent = formatValue(value);
                continue;
            }
            row.slider.value = String(value);
            if (document.activeElement !== row.field) row.field.value = formatValue(value);
        }
        const current = currentConfiguration();
        for (const [entry, item] of configItems) item.classList.toggle("ocp-config-current", entry.name === current);
        // More or fewer parts are ghosted: the line that says so changes.
        const hint = element.querySelector(".ocp-joints-hint");
        if (!collapsed && rows.size > 0 && Number(hint?.dataset.count ?? 0) !== ghosted.size) render();
    }

    // --------------------------------------------------------------------------
    // What the page tells the panel
    // --------------------------------------------------------------------------

    function settle() {
        clearTimeout(pendingTimer);
        pendingTimer = null;
        pending = null;
        const callbacks = waiting;
        waiting = [];
        for (const callback of callbacks) callback();
    }

    /**
     * A model was drawn (after the renderer has it, inside the same paint):
     * pose it, or close the panel when it has no mechanism. `replay` is a
     * model drawn for a version step, switch or reload (js/model-cache.js).
     */
    function modelArrived(shapes, { replay = false } = {}) {
        arrivals += 1;
        stopPlay();
        stopGlide();
        if (pending !== null) settle();
        // clear() took the groups, so their ghosting, tint and pairs, with it.
        ghosted = new Set();
        pairs = [];
        editing = null;
        // And the joints' handle with its selection: none is selected now.
        selectedJoint = null;
        // The rows drawn for the last model, which pose() below would update.
        rows = new Map();
        configItems = [];
        const next = shapes?.mechanism;
        const has = (list) => Array.isArray(list) && list.length > 0;
        mechanism = Array.isArray(next?.joints) && (has(next.joints) || has(next.choices)) ? next : null;
        tabId = mechanism === null ? null : tabIdOf(shapes);
        // The model is built for each choice's `at`, whatever was picked
        // for the model before it: before pose() below, which ghosts for a
        // choice that waits.
        chosen = mechanism === null ? {} : Object.fromEntries(choices().map((choice) => [choice.name, choice.at]));
        if (mechanism === null) {
            held = null;
            reported = null;
            dragStart = null;
            // clear() took the gizmos already; say so in case it did not.
            if (unlocked) getViewer()?.setJointGizmos?.(null);
            render();
            return;
        }
        const viewer = getViewer();
        viewer?.setGroupPosesPauseListener?.((reason) => {
            pausedBy = reason;
            render();
        });
        const known = heldByTab.get(tabId);
        // A joint the model was rebuilt with another `at` for takes it: the
        // script that builds the model moved it (it adopted where Felix
        // left it, rounded, or gave it another start for a choice), and the
        // value kept from the build before would pose it off as built.
        const builtBefore = builtByTab.get(tabId);
        if (known !== undefined && builtBefore !== undefined) {
            for (const joint of mechanism.joints) {
                const before = builtBefore[joint.name];
                if (before !== undefined && Math.abs(joint.at - before) > SAME) delete known[joint.name];
            }
        }
        builtByTab.set(tabId, Object.fromEntries(mechanism.joints.map((joint) => [joint.name, joint.at])));
        let start = known ?? {};
        const asked = mechanism.pose ?? null;
        if (asked !== null && (!replay || known === undefined)) {
            const resolved = resolvePose(asked);
            if (resolved !== undefined) start = resolved;
            else {
                pending = asked;
                pendingTimer = setTimeout(() => dropPending(), PENDING_MS);
            }
        }
        held = known ?? {};
        heldByTab.set(tabId, held);
        pose(start);
        // An arrival is not Felix's change: nothing is sent, and what he
        // changes is measured from here.
        markReported();
        pausedBy = viewer?.groupPosesPausedBy?.() ?? null;
        notice = null;
        render();
    }

    function dropPending() {
        if (pending === null) return;
        notice = `No configuration "${pending}" in this tab: shown at the tab's pose`;
        settle();
        render();
    }

    /** The server's `tabs` message: the saved configurations of every tab. */
    /** The page shows `name`'s viewer now, whose tabs are other ones even under the same ids; its model follows. */
    function setMachine(name) {
        if (!heldByMachine.has(name)) {
            heldByMachine.set(name, storedPoses(storedKey(name)));
            builtByMachine.set(name, new Map());
        }
        heldByTab = heldByMachine.get(name);
        builtByTab = builtByMachine.get(name);
    }

    function handleTabs(message) {
        savedByTab = new Map((message.tabs ?? []).map((tab) => [tab.id, tab.saved_poses ?? []]));
        if (mechanism === null) return;
        editing = editing?.mode === "rename" && !savedPoses().some((entry) => entry.name === editing.name) ? null : editing;
        if (pending !== null) {
            const resolved = resolvePose(pending);
            if (resolved === undefined) {
                dropPending();
                return;
            }
            pose(resolved);
            // Still the show's pose, arriving late: not Felix's change.
            markReported();
            settle();
        }
        render();
    }

    /**
     * Run `callback` (a screenshot) once the show's pose is applied: now,
     * or when the `tabs` message that may name its saved configuration came.
     */
    function whenSettled(callback) {
        if (pending === null) callback();
        else waiting.push(callback);
    }

    /**
     * Ctrl+click on a tab in the strip: pose the model on screen as the tab
     * `source` (an id) holds its pose, joint by name, clamped to this
     * model's limits; joints the source has no value for stay where they
     * are, followers follow. What happened, for the page's notice:
     * "copied", "none" (no joints on screen), "unknown" (this page has not
     * drawn the source's joints, so it holds no pose for it), or "same" (the
     * source is the tab on screen).
     */
    function copyPoseFrom(source) {
        if (mechanism === null) return "none";
        if (source === tabId) return "same";
        const theirs = heldByTab.get(source);
        if (theirs === undefined) return "unknown";
        stopPlay();
        say(null);
        const mine = Object.fromEntries(leaders().map((joint) => [joint.name, values[joint.name]]));
        for (const joint of leaders()) {
            const value = Number(theirs[joint.name]);
            if (Number.isFinite(value)) mine[joint.name] = value;
        }
        pose(mine);
        render();
        report();
        return "copied";
    }

    /**
     * What Copy for agent appends while the pose is not as built:
     * ` | pose: pitch=80 yaw=40`, with the configuration's name when it is at
     * one (` | pose "task": pitch=80 yaw=40`); and, while a choice waits for
     * its rebuild, every choice's option, so the agent reads what Felix asked
     * for and not only what is drawn: ` | choices: drum=inside side=inboard`.
     * "" as built or without a mechanism.
     */
    function agentSuffix() {
        if (mechanism === null) return "";
        let suffix = "";
        if (!sidesOf(mechanism).every((side) => isAsBuilt(side, valuesOn(side)))) {
            const named = currentConfiguration();
            const list = leaders()
                .map((joint) => `${joint.name}=${formatValue(values[joint.name])}`)
                .join(" ");
            suffix = named === null ? ` | pose: ${list}` : ` | pose "${named}": ${list}`;
        }
        if (waitingChoices().length > 0) {
            const list = choices()
                .map((choice) => `${word(choice.name)}=${word(chosen[choice.name])}`)
                .join(" ");
            suffix += ` | choices: ${list}`;
        }
        return suffix;
    }

    /** For tests and the console: what the panel holds now. */
    function state() {
        return {
            tab: tabId,
            values: { ...values },
            held: held === null ? null : { ...held },
            choices: { ...chosen },
            waiting: mechanism === null ? [] : waitingChoices().map((choice) => choice.name),
            poses: Object.fromEntries([...heldByTab].map(([id, pose]) => [id, { ...pose }])),
            current: mechanism === null ? null : currentConfiguration(),
            pending,
            pairs: pairs.map((pair) => [...pair]),
            ghosted: ghosted.size > 0,
            pausedBy,
            playing,
            arrivals,
            unlocked,
            selectedJoint
        };
    }

    return { modelArrived, handleTabs, whenSettled, copyPoseFrom, setMachine, agentSuffix, setUnlocked, state };
}
