package me.biquaternions.physicsrecorder.auto;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;

/**
 * The switch in front of the automated attacker inputs (PLAN.md section 16.11), without game
 * classes. The runtime ({@link AutoInput}) is registered on the event bus only while
 * {@code autoInput} is on: {@link #startup} registers it if the loaded configuration says so,
 * {@code /prc auto enable} turns the option on (saved) and registers it, {@code /prc auto disable}
 * ends any run, unregisters it and turns the option off (saved). {@code /prc auto run} refuses
 * while the option is off. Main thread only.
 *
 * <p>The notice of PLAN.md section 16.11 ("Scope") is printed once per game start: with the
 * first {@code /prc auto enable}, or with the first {@code /prc auto run} if the option was
 * already on in the configuration file.
 */
public final class AutoInputGate {

    /** What the game side does. Implemented by {@link AutoInput}. */
    public interface Runtime {
        /** Registers the event listeners. */
        void register();

        /** Ends any run (reason "disabled"), releases its keys, unregisters the listeners. */
        void unregister();

        /**
         * Accepts a run; it begins at the start of the next client tick.
         *
         * @return null if accepted, otherwise why not, for the user
         */
        String start(AutoInputConfig run);

        /** Ends the active or accepted run; false if there is none. */
        boolean stop(String reason);

        /** True while a run is accepted or active. */
        boolean isActive();

        /** Clicks done by the active run. */
        int clicksDone();

        /** Clicks requested by the active run, 0 if none. */
        int count();
    }

    /** Saves {@code autoInput} in the configuration file. */
    public interface ConfigWriter {
        void setAutoInput(boolean on);
    }

    /** Chat lines; {@code error} lines are shown in red. */
    public static final class Result {

        public final List<String> lines;
        public final boolean error;

        Result(List<String> lines, boolean error) {
            this.lines = Collections.unmodifiableList(lines);
            this.error = error;
        }

        static Result of(String... lines) {
            return new Result(Arrays.asList(lines), false);
        }

        static Result error(String line) {
            return new Result(Collections.singletonList(line), true);
        }

        @Override
        public String toString() {
            return (error ? "ERROR " : "") + lines;
        }
    }

    /** The notice of PLAN.md section 16.11, "Scope". */
    public static final List<String> NOTICE = Collections.unmodifiableList(Arrays.asList(
            "Automated inputs: attacker inputs only (click, aim, forward/sprint). No automated "
                    + "movement toward a target, no strafing, no reaction to incoming hits.",
            "This is a test fixture for cooperative sessions on servers where automated input "
                    + "is permitted (your own server, or with the operator's consent)."));

    /** {@code RUN_END} reasons (docs/FORMAT.md section 7). */
    public static final String END_COMPLETED = "completed";
    public static final String END_STOPPED = "stopped";
    public static final String END_SCREEN = "screen";
    public static final String END_PARTNER_LOST = "partner lost";
    public static final String END_DEATH = "death";
    public static final String END_WORLD_CHANGE = "world change";
    public static final String END_DISCONNECT = "disconnect";
    public static final String END_RECORDING_STOPPED = "recording stopped";
    public static final String END_DISABLED = "disabled";

    private final CaptureConfig config;
    private final ConfigWriter writer;
    private final Runtime runtime;
    private boolean registered;
    private boolean noticeShown;

    public AutoInputGate(CaptureConfig config, ConfigWriter writer, Runtime runtime) {
        this.config = config;
        this.writer = writer;
        this.runtime = runtime;
    }

    /** Registers the runtime if the loaded configuration has {@code autoInput=true}. */
    public void startup() {
        if (config.autoInput && !registered) {
            runtime.register();
            registered = true;
        }
    }

    /** True while the runtime is registered on the event bus. */
    public boolean isRegistered() {
        return registered;
    }

    public Result enable() {
        List<String> lines = new ArrayList<String>();
        if (config.autoInput && registered) {
            lines.add("Automated inputs are already enabled.");
        } else {
            writer.setAutoInput(true);
            config.autoInput = true;
            if (!registered) {
                runtime.register();
                registered = true;
            }
            lines.add("Automated inputs enabled (autoInput=true saved). Start a run with "
                    + AutoInputConfig.SYNTAX + ".");
        }
        addNotice(lines);
        return new Result(lines, false);
    }

    public Result disable() {
        boolean wasOn = config.autoInput || registered;
        boolean stopped = false;
        if (registered) {
            stopped = runtime.isActive();
            runtime.unregister();
            registered = false;
        }
        if (config.autoInput) {
            writer.setAutoInput(false);
            config.autoInput = false;
        }
        if (!wasOn) {
            return Result.of("Automated inputs are already disabled.");
        }
        return Result.of((stopped ? "Automated run stopped. " : "")
                + "Automated inputs disabled (autoInput=false saved).");
    }

    public Result run(AutoInputConfig run) {
        if (!config.autoInput || !registered) {
            return Result.error("Automated inputs are disabled: /prc auto enable first "
                    + "(autoInput in config/physicsrecorder.cfg).");
        }
        String refused = runtime.start(run);
        if (refused != null) {
            return Result.error("Automated run refused: " + refused);
        }
        List<String> lines = new ArrayList<String>();
        lines.add("Automated run: " + run.describe() + ". It ends when a screen opens.");
        addNotice(lines);
        return new Result(lines, false);
    }

    public Result stop() {
        if (registered && runtime.stop(END_STOPPED)) {
            return Result.of("Automated run stopped.");
        }
        return Result.of("No automated run is active.");
    }

    /** The HUD text, {@code AUTO n/count}, or null while no run is active. */
    public String hud() {
        if (!registered || !runtime.isActive()) {
            return null;
        }
        return "AUTO " + runtime.clicksDone() + "/" + runtime.count();
    }

    private void addNotice(List<String> lines) {
        if (!noticeShown) {
            noticeShown = true;
            lines.addAll(NOTICE);
        }
    }
}
