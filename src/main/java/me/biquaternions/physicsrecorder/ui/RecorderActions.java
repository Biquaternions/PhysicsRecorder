package me.biquaternions.physicsrecorder.ui;

import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import me.biquaternions.physicsrecorder.auto.AutoInputGate;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.capture.Records;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.core.RecorderStats;

/**
 * What {@code /prc} and the key bindings do, as replies of chat lines. Knows no game classes, so
 * that the transitions can be tested without the game. Called on the main thread.
 *
 * <p>A stop asked for inside a client tick (a chat command always is) takes effect at the end of
 * that tick ({@link CaptureController#requestStop}); the reply says so, and {@link #afterTick}
 * gives the line with the final numbers once it has happened.
 */
public final class RecorderActions {

    /** Marker text of the marker key. */
    public static final String KEY_MARKER_TEXT = "keybind";

    /** Writes {@code recordEverything} to the configuration file. */
    public interface EverythingSwitch {
        void set(boolean on);
    }

    /** Lines for the chat; {@code error} lines are shown in red. */
    public static final class Reply {

        public final List<String> lines;
        public final boolean error;

        Reply(List<String> lines, boolean error) {
            this.lines = Collections.unmodifiableList(lines);
            this.error = error;
        }

        static Reply of(String line) {
            return new Reply(Collections.singletonList(line), false);
        }

        static Reply error(String line) {
            return new Reply(Collections.singletonList(line), true);
        }

        @Override
        public String toString() {
            return (error ? "ERROR " : "") + lines;
        }
    }

    private final CaptureController controller;
    private final EverythingSwitch everything;
    // Null: automated inputs are not available (tests without them).
    private final AutoInputGate auto;
    // The file of a stop that waits for the end of the tick, null if none.
    private File stopAnnounced;

    public RecorderActions(CaptureController controller, EverythingSwitch everything) {
        this(controller, everything, null);
    }

    public RecorderActions(CaptureController controller, EverythingSwitch everything,
            AutoInputGate auto) {
        this.controller = controller;
        this.everything = everything;
        this.auto = auto;
    }

    /** The switch of the automated inputs, null if they are not available. */
    public AutoInputGate auto() {
        return auto;
    }

    /** Runs a parsed {@code /prc} command. */
    public Reply run(CommandParser.Parsed command) {
        switch (command.action) {
            case START:
                return start();
            case STOP:
                return stop();
            case STATUS:
                return status();
            case MARK:
                return mark(command.text);
            case SCENARIO:
                return scenario(command.text);
            case EVERYTHING:
                return everything(command.on);
            case AUTO:
                return auto(command);
            default:
                return Reply.error("Usage: " + CommandParser.USAGE + " (" + command.text + ")");
        }
    }

    public Reply start() {
        if (controller.cancelPendingStop()) {
            stopAnnounced = null;
            return Reply.of("Stop cancelled: still recording to "
                    + name(controller.recordingFile()) + ".");
        }
        if (controller.isRecording()) {
            return Reply.of("Already recording to " + name(controller.recordingFile()) + ".");
        }
        if (controller.isDisabled()) {
            return Reply.error("Disabled after an error until the next connection.");
        }
        if (!controller.isConnected()) {
            return Reply.error("Not connected to a server: nothing to record.");
        }
        if (!controller.startRecording(CaptureController.START_COMMAND)) {
            // The connection closed in the meantime, or a failure disabled the capture.
            return Reply.error("The recording could not be started.");
        }
        return Reply.of("Recording started: " + name(controller.recordingFile()));
    }

    public Reply stop() {
        File file = controller.recordingFile();
        switch (controller.requestStop(CaptureController.END_STOPPED)) {
            case STOPPED:
                stopAnnounced = null;
                return stopped(file);
            case AT_TICK_END:
                stopAnnounced = file;
                return Reply.of("Recording stops at the end of this tick: " + name(file) + ".");
            default:
                return Reply.of("Nothing is being recorded.");
        }
    }

    /**
     * Called at the end of every client tick: the line for a stop that {@link #stop} left for
     * the end of a tick, once it has happened; null otherwise.
     */
    public Reply afterTick() {
        File file = stopAnnounced;
        if (file == null || controller.isStopPending()) {
            return null;
        }
        stopAnnounced = null;
        if (controller.isRecording() && file.equals(controller.recordingFile())) {
            // Not stopped after all (cannot happen without a cancel, which clears the field).
            return null;
        }
        return stopped(file);
    }

    private Reply stopped(File file) {
        RecorderStats stats = controller.recorder().stats();
        return Reply.of("Recording stopped: " + name(file) + ", "
                + HudFormat.duration(stats.elapsedNanos) + ", " + stats.recordsWritten
                + " records so far.");
    }

    /** The toggle key: stops a running recording, otherwise starts one. */
    public Reply toggle() {
        return controller.isRecording() && !controller.isStopPending() ? stop() : start();
    }

    private Reply auto(CommandParser.Parsed command) {
        if (auto == null) {
            return Reply.error("Automated inputs are not available.");
        }
        AutoInputGate.Result result;
        switch (command.auto) {
            case ENABLE:
                result = auto.enable();
                break;
            case DISABLE:
                result = auto.disable();
                break;
            case RUN:
                result = auto.run(command.run);
                break;
            default:
                result = auto.stop();
                break;
        }
        return new Reply(new ArrayList<String>(result.lines), result.error);
    }

    public Reply mark(String text) {
        if (controller.submit(RecordType.MARKER, Records.marker(text)) == 0) {
            return Reply.error("Nothing is being recorded: marker not written.");
        }
        return Reply.of("Marker: " + text);
    }

    public Reply scenario(String name) {
        if (controller.submit(RecordType.SCENARIO, Records.scenario(name)) == 0) {
            return Reply.error("Nothing is being recorded: scenario not written.");
        }
        return Reply.of("Scenario: " + name);
    }

    public Reply everything(boolean on) {
        everything.set(on);
        return Reply.of("recordEverything is " + (on ? "on" : "off")
                + " (saved; applies from the next packet).");
    }

    public Reply status() {
        List<String> lines = new ArrayList<String>();
        RecorderStats stats = controller.recorder().stats();
        CaptureConfig config = controller.config();
        if (controller.isRecording()) {
            lines.add("Recording to " + name(controller.recordingFile())
                    + (controller.isStopPending() ? " (stops at the end of this tick)" : ""));
            lines.add(statsLine(stats));
        } else {
            String address = controller.liveAddress();
            lines.add("Not recording. " + (address != null ? "Connected to " + address + "."
                    : "Not connected."));
            String error = controller.error();
            if (error != null) {
                lines.add("Stopped on error: " + error);
            }
            if (stats.file != null) {
                lines.add("Last file: " + stats.file.getName());
                lines.add(statsLine(stats));
            }
        }
        lines.add("autoStart=" + onOff(config.autoStart) + ", everything="
                + onOff(config.recordEverything) + ", rotation="
                + (config.rotateBytes > 0 ? HudFormat.size(config.rotateBytes) : "off")
                + ", autoInput=" + onOff(config.autoInput));
        String autoHud = auto != null ? auto.hud() : null;
        if (autoHud != null) {
            lines.add("Automated run active: " + autoHud);
        }
        return new Reply(lines, false);
    }

    private static String statsLine(RecorderStats stats) {
        return HudFormat.duration(stats.elapsedNanos) + ", " + stats.recordsWritten
                + " records, q=" + stats.queueDepth + ", drop=" + stats.droppedRecords + ", "
                + HudFormat.size(stats.fileBytes) + " (" + HudFormat.size(stats.bytesWritten)
                + " uncompressed)" + (stats.failed ? ", failed: " + stats.error : "");
    }

    private static String onOff(boolean value) {
        return value ? "on" : "off";
    }

    private static String name(File file) {
        return file == null ? "?" : file.getName();
    }
}
