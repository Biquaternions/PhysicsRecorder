package me.biquaternions.physicsrecorder.ui;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.google.gson.JsonParser;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.File;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import me.biquaternions.physicsrecorder.auto.AutoInputConfig;
import me.biquaternions.physicsrecorder.auto.AutoInputGate;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.core.PrcTestReader;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.ui.RecorderActions.Reply;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** The commands and keys against a real controller and recorder, without the game. */
class RecorderActionsTest {

    @TempDir
    Path gameDir;

    private CaptureController controller;
    private RecorderActions actions;
    private final List<Boolean> everythingWrites = new ArrayList<Boolean>();

    @BeforeEach
    void setUp() {
        controller = new CaptureController(gameDir.toFile(), "test");
        controller.config().autoStart = false;
        controller.config().compress = false;
        actions = new RecorderActions(controller, on -> {
            everythingWrites.add(on);
            controller.config().recordEverything = on;
        });
    }

    private EmbeddedChannel connect() {
        EmbeddedChannel channel = new EmbeddedChannel(new ChannelInboundHandlerAdapter());
        controller.connection(channel);
        return channel;
    }

    private Reply run(String afterName) {
        String[] parts = ("prc" + afterName).split(" ");
        String[] args = new String[parts.length - 1];
        System.arraycopy(parts, 1, args, 0, args.length);
        return actions.run(CommandParser.parse(args));
    }

    private static void assertReply(Reply reply, boolean error, String start) {
        assertEquals(error, reply.error, reply.toString());
        assertTrue(reply.lines.get(0).startsWith(start), reply.toString());
    }

    private static String text(Reply reply) {
        return String.join("\n", reply.lines);
    }

    private PrcTestReader finish(File file) throws Exception {
        assertTrue(controller.recorder().stopAndWait("test", 10000));
        return PrcTestReader.read(file.toPath());
    }

    @Test
    void withoutAConnectionNothingStarts() {
        assertReply(run(" start"), true, "Not connected");
        assertReply(run(" stop"), false, "Nothing is being recorded");
        assertReply(run(" mark x"), true, "Nothing is being recorded: marker not written");
        assertReply(run(" scenario y"), true, "Nothing is being recorded: scenario not written");
        Reply status = run(" status");
        assertFalse(status.error);
        assertEquals("Not recording. Not connected.", status.lines.get(0));
        assertTrue(text(status).contains("autoStart=off, everything=off, rotation=512.0 MB"),
                text(status));
        assertFalse(controller.isRecording());
    }

    @Test
    void startMarkScenarioStop() throws Exception {
        connect();
        assertTrue(text(run(" status")).startsWith("Not recording. Connected to embedded."));

        assertReply(run(" start"), false, "Recording started: ");
        assertTrue(controller.isRecording());
        File file = controller.recordingFile();
        assertTrue(run(" start").lines.get(0).startsWith("Already recording to "
                + file.getName()));
        assertEquals(file, controller.recordingFile());

        assertReply(run(" mark hello world"), false, "Marker: hello world");
        assertReply(run(" scenario s1"), false, "Scenario: s1");
        assertReply(actions.mark(RecorderActions.KEY_MARKER_TEXT), false, "Marker: keybind");
        Reply status = run(" status");
        assertEquals("Recording to " + file.getName(), status.lines.get(0));
        assertTrue(status.lines.get(1).matches("\\d\\d:\\d\\d:\\d\\d, \\d+ records, q=\\d+, "
                + "drop=0, \\d+\\.\\d MB \\(\\d+\\.\\d MB uncompressed\\)"), status.lines.get(1));

        assertReply(run(" stop"), false, "Recording stopped: " + file.getName());
        assertFalse(controller.isRecording());
        assertReply(run(" stop"), false, "Nothing is being recorded");
        assertTrue(text(run(" status")).contains("Last file: " + file.getName()));

        PrcTestReader recorded = finish(file);
        List<PrcTestReader.Frame> frames = recorded.dataFrames();
        assertEquals(3, frames.size());
        assertEquals(RecordType.MARKER.id, frames.get(0).typeId);
        assertEquals("hello world", frames.get(0).payloadCursor().str());
        assertEquals(RecordType.SCENARIO.id, frames.get(1).typeId);
        assertEquals("s1", frames.get(1).payloadCursor().str());
        assertEquals("keybind", frames.get(2).payloadCursor().str());
        assertEquals("stopped", recorded.lastFrame().payloadCursor().str());
        assertEquals("command", new JsonParser().parse(recorded.headerJson).getAsJsonObject()
                .get("startReason").getAsString());
    }

    @Test
    void toggleStopsAndStarts() throws Exception {
        connect();
        assertReply(actions.toggle(), false, "Recording started: ");
        File first = controller.recordingFile();
        assertReply(actions.toggle(), false, "Recording stopped: ");
        assertFalse(controller.isRecording());
        assertReply(actions.toggle(), false, "Recording started: ");
        File second = controller.recordingFile();
        assertNotEquals(first, second);
        assertTrue(controller.isRecording());
        controller.stopRecording("stopped");
        assertEquals("stopped", finish(second).lastFrame().payloadCursor().str());
    }

    @Test
    void afterAFailureStartIsRefusedUntilTheNextConnection() {
        connect();
        assertReply(run(" start"), false, "Recording started");
        controller.fail(new IllegalStateException("boom"));
        assertFalse(controller.isRecording());
        assertReply(run(" start"), true, "Disabled after an error");
        assertTrue(text(run(" status")).contains("Stopped on error: capture failed"));

        connect();
        assertReply(run(" start"), false, "Recording started");
        controller.stopRecording("stopped");
    }

    @Test
    void everythingSwitchesAndIsWritten() {
        assertReply(run(" everything on"), false, "recordEverything is on");
        assertTrue(controller.config().recordEverything);
        assertReply(run(" everything off"), false, "recordEverything is off");
        assertFalse(controller.config().recordEverything);
        assertEquals("[true, false]", everythingWrites.toString());
    }

    @Test
    void autoWithoutAGateAndUsage() {
        assertReply(run(" auto run 3 20"), true, "Automated inputs are not available");
        assertReply(run(" auto run"), true, "Usage: /prc ");
        assertReply(run(""), true, "Usage: /prc ");
        assertReply(run(" mark"), true, "Usage: /prc ");
        assertFalse(controller.isRecording());
    }

    @Test
    void aStopFromACommandInsideATickTakesEffectAtTheEndOfTheTick() throws Exception {
        connect();
        assertReply(run(" start"), false, "Recording started");
        File file = controller.recordingFile();
        controller.tick();
        assertReply(run(" stop"), false, "Recording stops at the end of this tick: "
                + file.getName());
        assertTrue(controller.isRecording());
        assertTrue(run(" status").lines.get(0).endsWith("(stops at the end of this tick)"));
        // The rest of the tick is still recorded.
        assertReply(run(" mark late"), false, "Marker: late");
        assertEquals(null, actions.afterTick());
        controller.beforeTickEnd();
        controller.tickEnd();
        assertFalse(controller.isRecording());
        assertReply(actions.afterTick(), false, "Recording stopped: " + file.getName());
        assertEquals(null, actions.afterTick());
        PrcTestReader recorded = finish(file);
        assertEquals(1, recorded.dataFrames().size());
        assertEquals("stopped", recorded.lastFrame().payloadCursor().str());
    }

    @Test
    void aStartInTheSameTickCancelsThePendingStop() throws Exception {
        connect();
        assertReply(run(" start"), false, "Recording started");
        File file = controller.recordingFile();
        controller.tick();
        assertReply(actions.toggle(), false, "Recording stops at the end of this tick");
        // The toggle key again: the stop is pending, so it starts, i.e. cancels.
        assertReply(actions.toggle(), false, "Stop cancelled: still recording to "
                + file.getName());
        controller.beforeTickEnd();
        controller.tickEnd();
        assertTrue(controller.isRecording());
        assertEquals(file, controller.recordingFile());
        assertEquals(null, actions.afterTick());
        controller.stopRecording("stopped");
    }

    /** A runtime that only counts, in place of the game's AutoInput. */
    private static final class FakeRuntime implements AutoInputGate.Runtime {
        int registers;
        int unregisters;
        final List<AutoInputConfig> started = new ArrayList<AutoInputConfig>();
        String refusal;
        boolean active;

        @Override
        public void register() {
            registers++;
        }

        @Override
        public void unregister() {
            unregisters++;
            active = false;
        }

        @Override
        public String start(AutoInputConfig run) {
            if (refusal != null) {
                return refusal;
            }
            started.add(run);
            active = true;
            return null;
        }

        @Override
        public boolean stop(String reason) {
            boolean was = active;
            active = false;
            return was;
        }

        @Override
        public boolean isActive() {
            return active;
        }

        @Override
        public int clicksDone() {
            return active ? 2 : 0;
        }

        @Override
        public int count() {
            return active ? started.get(started.size() - 1).count : 0;
        }
    }

    @Test
    void autoCommandsGoThroughTheGate() {
        FakeRuntime runtime = new FakeRuntime();
        List<Boolean> writes = new ArrayList<Boolean>();
        AutoInputGate gate = new AutoInputGate(controller.config(), writes::add, runtime);
        gate.startup();
        actions = new RecorderActions(controller, on -> { }, gate);

        assertReply(run(" auto run 3 20"), true, "Automated inputs are disabled");
        assertReply(run(" auto stop"), false, "No automated run is active");
        assertEquals(0, runtime.registers);
        assertTrue(runtime.started.isEmpty());

        Reply enabled = run(" auto enable");
        assertReply(enabled, false, "Automated inputs enabled");
        assertTrue(text(enabled).contains("test fixture for cooperative sessions"), text(enabled));
        assertEquals(1, runtime.registers);
        assertTrue(controller.config().autoInput);

        Reply started = run(" auto run 3 20 aim=lock");
        assertReply(started, false, "Automated run: 3 clicks every 20 ticks, aim=lock");
        assertFalse(text(started).contains("test fixture"), "the notice is shown once");
        assertEquals(1, runtime.started.size());
        assertTrue(text(run(" status")).contains("Automated run active: AUTO 2/3"));
        assertReply(run(" auto stop"), false, "Automated run stopped");

        runtime.refusal = "nothing is being recorded";
        assertReply(run(" auto run 3 20"), true, "Automated run refused: nothing is being");

        assertReply(run(" auto disable"), false, "Automated inputs disabled");
        assertEquals(1, runtime.unregisters);
        assertFalse(controller.config().autoInput);
        assertReply(run(" auto run 3 20"), true, "Automated inputs are disabled");
        assertEquals("[true, false]", writes.toString());
        assertTrue(text(run(" status")).contains("autoInput=off"));
    }
}
