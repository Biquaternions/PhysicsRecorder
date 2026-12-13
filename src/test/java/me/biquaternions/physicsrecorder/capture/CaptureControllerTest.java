package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import io.netty.buffer.Unpooled;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.File;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.SocketAddress;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.Set;
import java.util.UUID;
import me.biquaternions.physicsrecorder.core.PrcTestReader;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class CaptureControllerTest {

    private static final int NET_RX = 0x50;

    @TempDir
    Path gameDir;

    private CaptureController controller;

    @BeforeEach
    void setUp() {
        controller = new CaptureController(gameDir.toFile(), "1.2-test");
    }

    private static EmbeddedChannel newChannel() {
        return new EmbeddedChannel(new ChannelInboundHandlerAdapter());
    }

    private File currentFile() {
        return controller.recorder().stats().file;
    }

    private void record(int value) {
        byte[] frame = {0x00, (byte) value};
        PacketRecords.rx(controller.recorder(), controller.recorder().session(),
                Unpooled.wrappedBuffer(frame), 0, 2, 65536);
    }

    /** Waits for the writer of the most recent recording, which must have been stopped. */
    private PrcTestReader read(File file) throws Exception {
        assertFalse(controller.isRecording());
        assertTrue(controller.recorder().stopAndWait("test did not expect a recording", 10000));
        assertNull(controller.recorder().lastError());
        return PrcTestReader.read(file.toPath());
    }

    private static String endReason(PrcTestReader file) throws Exception {
        PrcTestReader.Frame end = file.lastFrame();
        assertEquals(PrcTestReader.TYPE_END, end.typeId);
        return end.payloadCursor().str();
    }

    @Test
    void firstPacketOfAConnectionStartsARecordingAndCloseEndsIt() throws Exception {
        assertFalse(controller.isRecording());
        assertFalse(controller.startRecording("command"));
        int generationBefore = controller.generation();
        long before = System.currentTimeMillis();

        EmbeddedChannel channel = newChannel();
        Connection connection = controller.connection(channel);
        assertNotNull(connection);
        assertSame(channel, connection.channel);
        assertSame(connection, controller.connection(channel));
        assertTrue(controller.isRecording());
        assertTrue(controller.isRecording(channel));
        assertFalse(controller.isRecording(newChannel()));
        assertFalse(controller.isRecording(null));
        assertNotEquals(generationBefore, controller.generation());

        File file = currentFile();
        assertEquals(new File(gameDir.toFile(), "physicsrecorder/recordings"),
                file.getParentFile());
        String pattern = "\\d{4}-\\d\\d-\\d\\d_\\d\\d-\\d\\d-\\d\\d_embedded\\.prc";
        assertTrue(file.getName().matches(pattern), file.getName());

        record(1);
        record(2);
        channel.close();
        assertFalse(controller.isRecording());
        assertFalse(controller.isRecording(channel));
        assertFalse(controller.startRecording("command"));
        record(3);

        PrcTestReader recorded = read(file);
        assertEquals(1, recorded.flags & 1);
        assertEquals("disconnect", endReason(recorded));
        assertEquals(2, recorded.dataFrames().size());
        assertEquals(NET_RX, recorded.dataFrames().get(0).typeId);

        JsonObject header = new JsonParser().parse(recorded.headerJson).getAsJsonObject();
        assertEquals(8, header.entrySet().size());
        assertEquals(4, UUID.fromString(header.get("recordingId").getAsString()).version());
        long created = header.get("createdUnixMs").getAsLong();
        assertTrue(created >= before && created <= System.currentTimeMillis());
        assertEquals("1.2-test", header.get("modVersion").getAsString());
        assertEquals(1, header.get("recordSchema").getAsInt());
        assertEquals("1.8.9", header.get("mcVersion").getAsString());
        assertEquals(47, header.get("protocol").getAsInt());
        assertEquals("embedded", header.get("serverAddress").getAsString());
        assertEquals("connect", header.get("startReason").getAsString());
    }

    @Test
    void recordingsOfTheSameSecondGetDifferentNames() {
        controller.config().autoStart = false;
        controller.connection(newChannel());
        Set<String> names = new HashSet<String>();
        boolean numbered = false;
        // More starts than a second boundary can separate.
        for (int i = 0; i < 5; i++) {
            assertTrue(controller.startRecording("command"));
            String name = currentFile().getName();
            assertTrue(names.add(name), name);
            numbered |= name.matches(".*_embedded_[2-5]\\.prc");
        }
        assertTrue(numbered, names.toString());
        controller.stopRecording("stopped");
    }

    @Test
    void withoutAutoStartARecordingIsStartedByHand() throws Exception {
        controller.config().autoStart = false;
        controller.config().compress = false;
        EmbeddedChannel channel = newChannel();
        assertNotNull(controller.connection(channel));
        assertFalse(controller.isRecording());
        assertNull(currentFile());
        int generation = controller.generation();

        assertTrue(controller.startRecording("command"));
        assertTrue(controller.isRecording(channel));
        assertNotEquals(generation, controller.generation());
        generation = controller.generation();
        File first = currentFile();
        record(1);

        // A second start ends the first recording.
        assertTrue(controller.startRecording("command"));
        assertNotEquals(generation, controller.generation());
        File second = currentFile();
        assertNotEquals(first, second);
        record(2);
        record(3);

        generation = controller.generation();
        controller.stopRecording("stopped");
        assertFalse(controller.isRecording());
        assertFalse(controller.isRecording(channel));
        assertEquals(generation, controller.generation());
        controller.stopRecording("stopped again");

        PrcTestReader secondFile = read(second);
        assertEquals(0, secondFile.flags & 1);
        assertEquals("stopped", endReason(secondFile));
        assertEquals(2, secondFile.dataFrames().size());
        JsonObject header = new JsonParser().parse(secondFile.headerJson).getAsJsonObject();
        assertEquals("command", header.get("startReason").getAsString());

        PrcTestReader firstFile = PrcTestReader.read(first.toPath());
        assertEquals("restarted", endReason(firstFile));
        assertEquals(1, firstFile.dataFrames().size());

        // The connection is still there: a third recording can be started, and the close ends it.
        assertTrue(controller.startRecording("command"));
        File third = currentFile();
        channel.close();
        assertEquals("disconnect", endReason(read(third)));
    }

    @Test
    void failureStopsTheRecordingAndDisablesUntilTheNextConnection() throws Exception {
        EmbeddedChannel channel = newChannel();
        assertNotNull(controller.connection(channel));
        File file = currentFile();
        record(1);
        assertFalse(controller.isDisabled());

        controller.fail(new IllegalStateException("boom"));
        assertTrue(controller.isDisabled());
        assertFalse(controller.isRecording());
        assertFalse(controller.isRecording(channel));
        assertNull(controller.connection(channel));
        assertFalse(controller.startRecording("command"));
        // Only the first failure counts.
        controller.fail(new IllegalStateException("second"));
        assertEquals("error: java.lang.IllegalStateException: boom", endReason(read(file)));

        EmbeddedChannel next = newChannel();
        Connection connection = controller.connection(next);
        assertNotNull(connection);
        assertFalse(controller.isDisabled());
        assertTrue(controller.isRecording(next));
        assertNotEquals(file, currentFile());
        // The channel that failed is not the live connection, but its tracking goes on.
        assertNotNull(controller.connection(channel));
        assertNotSame(connection, controller.connection(channel));
        assertTrue(controller.isRecording(next));
        next.close();
    }

    @Test
    void failureWithoutARecordingDisablesToo() {
        controller.config().autoStart = false;
        EmbeddedChannel channel = newChannel();
        assertNotNull(controller.connection(channel));
        controller.fail(new RuntimeException("boom"));
        assertNull(controller.connection(channel));
        assertFalse(controller.startRecording("command"));
        assertNotNull(controller.connection(newChannel()));
        assertTrue(controller.startRecording("command"));
        controller.stopRecording("stopped");
    }

    @Test
    void aNewConnectionReplacesTheOldOne() throws Exception {
        EmbeddedChannel old = newChannel();
        Connection oldConnection = controller.connection(old);
        File oldFile = currentFile();
        record(1);

        EmbeddedChannel next = newChannel();
        Connection nextConnection = controller.connection(next);
        assertNotSame(oldConnection, nextConnection);
        assertTrue(controller.isRecording(next));
        assertFalse(controller.isRecording(old));
        File nextFile = currentFile();
        assertNotEquals(oldFile, nextFile);
        assertEquals("connection replaced", endReason(PrcTestReader.read(awaitEnd(oldFile))));

        // Packets and the close of the old channel do not touch the new recording.
        assertSame(oldConnection, controller.connection(old));
        assertSame(nextConnection, controller.connection(next));
        old.close();
        assertTrue(controller.isRecording(next));
        assertSame(oldConnection, controller.connection(old));
        assertTrue(controller.isRecording(next));
        assertEquals(nextFile, currentFile());

        next.close();
        assertEquals("disconnect", endReason(read(nextFile)));
    }

    // The writer of a recording that was replaced cannot be waited for through the recorder.
    private static Path awaitEnd(File file) throws Exception {
        long deadline = System.nanoTime() + 10000000000L;
        for (;;) {
            if (file.isFile()) {
                PrcTestReader read = PrcTestReader.read(file.toPath());
                if (!read.frames.isEmpty() && read.lastFrame().typeId == PrcTestReader.TYPE_END) {
                    return file.toPath();
                }
            }
            assertTrue(System.nanoTime() - deadline < 0, "no END in " + file);
            Thread.sleep(10);
        }
    }

    @Test
    void rotationTrigger() {
        assertFalse(CaptureController.rotationDue(0, 0));
        assertFalse(CaptureController.rotationDue(Long.MAX_VALUE, 0));
        assertFalse(CaptureController.rotationDue(Long.MAX_VALUE, -1));
        assertFalse(CaptureController.rotationDue(99, 100));
        assertTrue(CaptureController.rotationDue(100, 100));
        assertTrue(CaptureController.rotationDue(101, 100));
    }

    // The file size is known once the writer has flushed, about once per second.
    private void awaitFileBytes(long bytes) throws Exception {
        long deadline = System.nanoTime() + 10000000000L;
        while (controller.recorder().fileBytes() < bytes) {
            assertTrue(System.nanoTime() - deadline < 0, "file size "
                    + controller.recorder().fileBytes());
            Thread.sleep(10);
        }
    }

    @Test
    void aFileThatReachedTheLimitIsContinuedInANewOne() throws Exception {
        controller.config().compress = false;
        controller.config().rotateBytes = 0;
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        File first = currentFile();
        int generation = controller.generation();
        record(1);
        awaitFileBytes(1);
        // Rotation off: nothing happens.
        controller.tick();
        assertEquals(first, currentFile());

        controller.config().rotateBytes = controller.recorder().fileBytes() + 1000000;
        controller.tick();
        assertEquals(first, currentFile());

        controller.config().rotateBytes = 1;
        controller.tick();
        File second = currentFile();
        assertNotEquals(first, second);
        assertEquals(second, controller.recordingFile());
        assertNotEquals(generation, controller.generation());
        assertTrue(controller.isRecording(channel));
        // The new file starts at 0 bytes: no second rotation before it has grown.
        controller.tick();
        assertEquals(second, currentFile());
        record(2);
        record(3);

        PrcTestReader firstFile = PrcTestReader.read(awaitEnd(first));
        assertEquals("rotated", endReason(firstFile));
        assertEquals(1, firstFile.dataFrames().size());
        channel.close();
        PrcTestReader secondFile = read(second);
        assertEquals("disconnect", endReason(secondFile));
        assertEquals(2, secondFile.dataFrames().size());
        JsonObject secondHeader = new JsonParser().parse(secondFile.headerJson).getAsJsonObject();
        assertEquals("rotated", secondHeader.get("startReason").getAsString());
        // The rotated file names the file it continues; the first of the chain names none.
        JsonObject firstHeader = new JsonParser().parse(firstFile.headerJson).getAsJsonObject();
        assertFalse(firstHeader.has("previousRecordingId"));
        assertEquals(firstHeader.get("recordingId").getAsString(),
                secondHeader.get("previousRecordingId").getAsString());
        assertNotEquals(firstHeader.get("recordingId").getAsString(),
                secondHeader.get("recordingId").getAsString());
        assertEquals(9, secondHeader.entrySet().size());
        assertNull(controller.error());
    }

    @Test
    void onlyARotatedFileGetsAPreviousRecordingId() throws Exception {
        controller.config().autoStart = false;
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        assertTrue(controller.startRecording("command"));
        File first = currentFile();
        // A restart by hand continues nothing.
        assertTrue(controller.startRecording("command"));
        File second = currentFile();
        controller.stopRecording("stopped");
        PrcTestReader secondFile = read(second);
        JsonObject header = new JsonParser().parse(secondFile.headerJson).getAsJsonObject();
        assertEquals("command", header.get("startReason").getAsString());
        assertFalse(header.has("previousRecordingId"));
        assertFalse(new JsonParser().parse(PrcTestReader.read(first.toPath()).headerJson)
                .getAsJsonObject().has("previousRecordingId"));
    }

    @Test
    void aStopAskedForInsideATickWaitsForTheEndOfTheTick() throws Exception {
        controller.config().compress = false;
        java.util.List<String> told = new java.util.ArrayList<String>();
        controller.setStopListener((session, reason) -> {
            // The file still takes records while the listener runs.
            assertTrue(controller.isRecording());
            told.add(session + ":" + reason);
            record(9);
        });
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        File file = currentFile();
        int session = controller.recordingSession();

        // Between two ticks: at once.
        controller.tick();
        controller.tickEnd();
        record(1);
        controller.tick();
        assertEquals(CaptureController.StopRequest.AT_TICK_END,
                controller.requestStop("stopped"));
        assertTrue(controller.isStopPending());
        assertTrue(controller.isRecording());
        record(2);
        // A second request does not change anything.
        assertEquals(CaptureController.StopRequest.AT_TICK_END,
                controller.requestStop("other"));
        assertTrue(told.isEmpty());
        controller.beforeTickEnd();
        assertEquals(java.util.Collections.singletonList(session + ":stopped"), told);
        record(3);
        assertTrue(controller.isRecording());
        controller.tickEnd();
        assertFalse(controller.isStopPending());
        assertEquals(1, told.size());
        record(4);
        PrcTestReader recorded = read(file);
        assertEquals("stopped", endReason(recorded));
        // 1, 2, the listener's 9, 3; not 4.
        assertEquals(4, recorded.dataFrames().size());
        assertEquals(CaptureController.StopRequest.NOT_RECORDING,
                controller.requestStop("stopped"));
    }

    @Test
    void aStopBetweenTicksIsImmediateAndTellsTheListener() throws Exception {
        java.util.List<String> told = new java.util.ArrayList<String>();
        controller.setStopListener((session, reason) -> told.add(reason));
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        File file = currentFile();
        controller.tick();
        controller.tickEnd();
        assertEquals(CaptureController.StopRequest.STOPPED, controller.requestStop("stopped"));
        assertFalse(controller.isRecording());
        assertEquals(java.util.Collections.singletonList("stopped"), told);
        assertEquals("stopped", endReason(read(file)));
    }

    @Test
    void aPendingStopIsCancelledOrDroppedWithItsRecording() throws Exception {
        java.util.List<String> told = new java.util.ArrayList<String>();
        controller.setStopListener((session, reason) -> told.add(reason));
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        controller.tick();
        controller.requestStop("stopped");
        assertTrue(controller.cancelPendingStop());
        assertFalse(controller.cancelPendingStop());
        controller.beforeTickEnd();
        controller.tickEnd();
        assertTrue(controller.isRecording());

        // Pending, then the connection closes: the stop is not carried over to anything.
        controller.tick();
        controller.requestStop("stopped");
        channel.close();
        assertFalse(controller.isStopPending());
        controller.beforeTickEnd();
        controller.tickEnd();
        assertTrue(told.isEmpty(), told.toString());
        EmbeddedChannel next = newChannel();
        controller.connection(next);
        assertTrue(controller.isRecording(next));
        controller.tick();
        controller.tickEnd();
        assertTrue(controller.isRecording(next));
        next.close();
    }

    @Test
    void rotationTellsTheListenerBeforeTheOldFileEnds() throws Exception {
        controller.config().compress = false;
        java.util.List<String> told = new java.util.ArrayList<String>();
        controller.setStopListener((session, reason) -> {
            told.add(reason);
            record(7);
        });
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        File first = currentFile();
        record(1);
        awaitFileBytes(1);
        controller.config().rotateBytes = 1;
        controller.tick();
        assertEquals(java.util.Collections.singletonList("rotated"), told);
        controller.config().rotateBytes = 0;
        PrcTestReader firstFile = PrcTestReader.read(awaitEnd(first));
        assertEquals(2, firstFile.dataFrames().size());
        channel.close();
        controller.recorder().stopAndWait("test", 10000);
        // Not told about the disconnect.
        assertEquals(1, told.size());
    }

    @Test
    void aWriterThatFailsStopsTheRecordingWithAnError() throws Exception {
        // A file where the directory of the recordings would have to be.
        assertTrue(new File(gameDir.toFile(), "physicsrecorder").createNewFile());
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        File file = controller.recordingFile();
        long deadline = System.nanoTime() + 10000000000L;
        while (controller.isRecording()) {
            assertTrue(System.nanoTime() - deadline < 0, "the writer did not fail");
            Thread.sleep(10);
        }
        assertNotNull(controller.recorder().lastError());
        assertEquals(file, controller.recordingFile());
        int errors = controller.errorCount();

        controller.tick();
        assertNull(controller.recordingFile());
        assertEquals(errors + 1, controller.errorCount());
        String error = controller.error();
        assertNotNull(error);
        assertTrue(error.startsWith("writing " + file.getName() + " failed: "), error);
        assertEquals(error, controller.lastError());
        assertFalse(controller.isDisabled());
        controller.tick();
        assertEquals(errors + 1, controller.errorCount());
        assertFalse(controller.stopRecording("stopped"));
        channel.close();
    }

    @Test
    void errorsAreCountedAndClearedByTheNextStart() {
        controller.config().autoStart = false;
        controller.connection(newChannel());
        assertNull(controller.error());
        assertEquals(0, controller.errorCount());
        controller.fail(new IllegalStateException("boom"));
        assertEquals(1, controller.errorCount());
        assertTrue(controller.error().contains("IllegalStateException: boom"));
        controller.fail(new IllegalStateException("again"));
        assertEquals(1, controller.errorCount());

        // A new connection clears the state; the message stays readable.
        controller.connection(newChannel());
        assertNull(controller.error());
        assertTrue(controller.lastError().contains("boom"));
        assertTrue(controller.startRecording("command"));
        assertTrue(controller.stopRecording("stopped"));
        assertFalse(controller.stopRecording("stopped"));
        assertEquals(1, controller.errorCount());
    }

    @Test
    void aRecordOfTheOldConnectionNeverReachesTheNewFile() throws Exception {
        controller.config().compress = false;
        EmbeddedChannel old = newChannel();
        controller.connection(old);
        int oldSession = controller.recordingSession(old);
        assertTrue(oldSession != 0);
        assertEquals(0, controller.recordingSession(newChannel()));

        EmbeddedChannel next = newChannel();
        controller.connection(next);
        File nextFile = currentFile();
        assertEquals(0, controller.recordingSession(old));
        // A hook of the old channel that read its session before the switch.
        assertEquals(0, PacketRecords.rx(controller.recorder(), oldSession,
                Unpooled.wrappedBuffer(new byte[] {0x00, 1}), 0, 2, 65536));
        assertEquals(0, controller.recorder().submit(oldSession,
                me.biquaternions.physicsrecorder.core.RecordType.MARKER, new byte[] {0}));
        next.close();
        assertEquals(0, read(nextFile).dataFrames().size());
    }

    @Test
    void aChannelThatIsAlreadyClosedIsNotRecorded() {
        EmbeddedChannel channel = newChannel();
        channel.close();
        Connection connection = controller.connection(channel);
        assertNotNull(connection);
        assertSame(connection, controller.connection(channel));
        assertFalse(controller.isRecording());
        assertFalse(controller.startRecording("command"));
        assertNull(currentFile());
    }

    @Test
    void closeBeforeAnyRecordingForgetsTheConnection() {
        controller.config().autoStart = false;
        EmbeddedChannel channel = newChannel();
        controller.connection(channel);
        channel.close();
        assertFalse(controller.startRecording("command"));
        assertFalse(controller.isRecording());
    }

    private static SocketAddress named(final String text) {
        return new SocketAddress() {
            @Override
            public String toString() {
                return text;
            }
        };
    }

    @Test
    void hostAndAddressOfTheRemoteAddress() throws Exception {
        SocketAddress byName = InetSocketAddress.createUnresolved("Play.Example-Server.net", 25565);
        assertEquals("Play.Example-Server.net", CaptureController.hostOf(byName));
        assertEquals("Play.Example-Server.net:25565", CaptureController.addressOf(byName));

        SocketAddress byIp = new InetSocketAddress(
                InetAddress.getByAddress(new byte[] {10, 1, 2, 3}), 25570);
        assertEquals("10.1.2.3", CaptureController.hostOf(byIp));
        assertEquals("10.1.2.3:25570", CaptureController.addressOf(byIp));

        byte[] loopback = new byte[16];
        loopback[15] = 1;
        SocketAddress v6 = new InetSocketAddress(InetAddress.getByAddress(loopback), 25565);
        assertEquals("0_0_0_0_0_0_0_1", CaptureController.hostOf(v6));
        assertEquals("0:0:0:0:0:0:0:1:25565", CaptureController.addressOf(v6));

        SocketAddress odd = named("local:E:3f/..\\ x\ty\u00e9z");
        assertEquals("local_E_3f_..__x_y_z", CaptureController.hostOf(odd));
        assertEquals("local:E:3f", CaptureController.addressOf(named("local:E:3f")));
        assertEquals("unknown", CaptureController.hostOf(named("")));
        assertEquals("unknown", CaptureController.hostOf(null));
        assertEquals("unknown", CaptureController.addressOf(null));

        StringBuilder longName = new StringBuilder();
        for (int i = 0; i < 30; i++) {
            longName.append("abc.");
        }
        String host = CaptureController.hostOf(
                InetSocketAddress.createUnresolved(longName.toString(), 1));
        assertEquals(64, host.length());
        assertEquals(longName.substring(0, 64), host);
    }
}
