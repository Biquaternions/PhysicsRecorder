package me.biquaternions.physicsrecorder.auto;

/**
 * The schedule of one run, tick by tick, without the game: which tick clicks, which keys the
 * run holds down or up, which it hands back to the user, and which of those are changes worth
 * an {@code AUTO_INPUT KEY} record. {@link AutoInput} calls {@link #advance} once at the start
 * of every client tick of the run and then applies what this class says.
 *
 * <p>Ticks are counted from the run's first tick (0, the tick of {@code RUN_START}). Click k
 * (from 1) is at {@link AutoInputConfig#clickTick}. The run completes at the tick after the last
 * click, so that the last click's tick keeps the same held keys as the others.
 *
 * <p>A key is in one of three states: {@link #USER} (the run does not drive it: it follows the
 * user's physical key), held up ({@link #RELEASED}) or held down ({@link #PRESSED}). By sprint
 * mode:
 * <ul>
 *   <li>{@code off}: the sprint key, held up for the whole run;</li>
 *   <li>{@code hold}: the sprint key, held down for the whole run;</li>
 *   <li>{@code reset}: forward and sprint, per click at tick T: up from
 *       {@code T - resetLeadTicks} to {@code T - 2}, down at {@code T - 1} and T, returned to the
 *       user at {@code T + 1}. Outside these windows the run does not drive them, so it never
 *       moves the player toward the partner on its own (docs/FORMAT.md section 7).</li>
 * </ul>
 * Other keys stay with the user. At the end of a run every key it still drives is returned.
 */
public final class AutoRun {

    /** Index of the forward key in the key arrays of this class. */
    public static final int FORWARD = 0;
    /** Index of the sprint key. */
    public static final int SPRINT = 1;
    public static final int KEY_COUNT = 2;

    /** {@link #change} result: nothing to do. */
    public static final int NO_CHANGE = -2;
    /** Key state: not driven by the run, it follows the user's physical key. */
    public static final int USER = -1;
    /** Key state and {@link #change} result: held up by the run. */
    public static final int RELEASED = 0;
    /** Key state and {@link #change} result: held down by the run. */
    public static final int PRESSED = 1;
    /** {@link #change} result: the run stops driving the key and hands it back to the user. */
    public static final int RETURNED = 3;

    private final AutoInputConfig config;
    private int tick = -1;
    private int clicksDone;
    // State the run last applied per key: USER, RELEASED or PRESSED.
    private final int[] applied = {USER, USER};

    public AutoRun(AutoInputConfig config) {
        this.config = config;
    }

    public AutoInputConfig config() {
        return config;
    }

    /** Moves to the next client tick; the first call moves to tick 0. */
    public void advance() {
        tick++;
    }

    /** The current tick, counted from the run's first tick; -1 before {@link #advance}. */
    public int tick() {
        return tick;
    }

    /** Clicks performed so far (counted by {@link #clickDone}). */
    public int clicksDone() {
        return clicksDone;
    }

    /** True once every click is done and the tick after the last click has come. */
    public boolean completed() {
        return tick > config.lastClickTick();
    }

    /** Number of the click due in this tick (from 1), 0 if none. */
    public int clickNow() {
        return clickAt(config, tick);
    }

    /** Counts a click as done; call when {@link #clickNow} was acted on. */
    public void clickDone() {
        clicksDone++;
    }

    /**
     * The number of the next click at or after this tick: the {@code clickIndex} of a held-key
     * change. {@code count + 1} after the last click.
     */
    public int nextClick() {
        return nextClickAt(config, tick);
    }

    /** Whether the run's mode drives key {@code key} ({@link #FORWARD} or {@link #SPRINT}) at all. */
    public boolean drives(int key) {
        return drives(config, key);
    }

    /** The state key {@code key} must have in this tick: {@link #USER}, {@link #RELEASED} or {@link #PRESSED}. */
    public int wanted(int key) {
        return wanted(config, key, tick);
    }

    /**
     * Compares the wanted state of a key with the one the run last applied and records it as
     * applied.
     *
     * @return {@link #PRESSED}, {@link #RELEASED} or {@link #RETURNED} if this is a change to
     *     apply and to record, {@link #NO_CHANGE} otherwise
     */
    public int change(int key) {
        int wanted = wanted(key);
        if (applied[key] == wanted) {
            return NO_CHANGE;
        }
        applied[key] = wanted;
        return wanted == USER ? RETURNED : wanted;
    }

    /** True if the run currently drives key {@code key} (holds it up or down). */
    public boolean asserts(int key) {
        return applied[key] != USER;
    }

    /** True if the run currently holds key {@code key} down. */
    public boolean holdsDown(int key) {
        return applied[key] == PRESSED;
    }

    /** Marks key {@code key} as returned to the user (at the run's end). */
    public void returned(int key) {
        applied[key] = USER;
    }

    // ---- The schedule as pure functions, for the tests and the class above. ----

    /** Number of the click at tick {@code t} (from 1), 0 if none. */
    public static int clickAt(AutoInputConfig config, int t) {
        if (t < config.startTicks) {
            return 0;
        }
        int offset = t - config.startTicks;
        if (offset % config.cadenceTicks != 0) {
            return 0;
        }
        int k = offset / config.cadenceTicks + 1;
        return k <= config.count ? k : 0;
    }

    /** Number of the first click at or after tick {@code t}; {@code count + 1} after the last. */
    public static int nextClickAt(AutoInputConfig config, int t) {
        if (t <= config.startTicks) {
            return 1;
        }
        int offset = t - config.startTicks;
        // Ceiling division: the first click whose tick is >= t.
        int k = (offset + config.cadenceTicks - 1) / config.cadenceTicks + 1;
        return Math.min(k, config.count + 1);
    }

    public static boolean drives(AutoInputConfig config, int key) {
        return key == SPRINT || (key == FORWARD && config.sprint == AutoInputConfig.Sprint.RESET);
    }

    /** The state of key {@code key} at tick {@code t}: {@link #USER}, {@link #RELEASED} or {@link #PRESSED}. */
    public static int wanted(AutoInputConfig config, int key, int t) {
        if (!drives(config, key)) {
            return USER;
        }
        switch (config.sprint) {
            case OFF:
                return RELEASED;
            case HOLD:
                return PRESSED;
            default:
                break;
        }
        // RESET: forward and sprint follow the same pattern, in the window of the next click.
        // Windows do not overlap (cadenceTicks >= resetLeadTicks + 2, AutoInputConfig), so the
        // tick after a click (its return) is never in the next click's window.
        int k = nextClickAt(config, t);
        if (k > config.count) {
            return USER;
        }
        int click = config.clickTick(k);
        if (t < click - config.resetLeadTicks) {
            return USER;
        }
        return t >= click - 1 ? PRESSED : RELEASED;
    }
}
