package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.netty.buffer.ByteBuf;
import io.netty.buffer.Unpooled;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.File;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import me.biquaternions.physicsrecorder.core.PrcTestReader;
import net.minecraft.network.EnumConnectionState;
import net.minecraft.network.NetworkManager;
import net.minecraft.network.Packet;
import net.minecraft.network.play.server.S03PacketTimeUpdate;
import net.minecraft.network.play.server.S12PacketEntityVelocity;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/**
 * The receiving side of the hooks, called the way the Mixins call them. The frames are not
 * decoded here: the packet objects only stand for "the packet made from this frame". The sending
 * side needs a running game and is covered by the self-test.
 */
class PacketCaptureTest {

    private static final int NET_RX = 0x50;
    private static final int PKT_APPLY_BEGIN = 0x53;
    private static final int PKT_APPLY_END = 0x54;

    private static final byte[] TIME_UPDATE =
            {0x03, 0, 0, 0, 0, 0, 0, 3, 0x10, 0, 0, 0, 0, 0, 0, 7, 8};
    private static final byte[] CHUNK_DATA = {0x21, 0, 0, 0, 1, 0, 0, 0, 2, 1, 0, 0, 0};
    private static final byte[] SPAWN_PLAYER_300 = new byte[1 + 2 + 16 + 12 + 2 + 2 + 1];
    private static final byte[] VELOCITY_300 = {0x12, (byte) 0xAC, 0x02, 0, 1, 0, 2, 0, 3};

    static {
        SPAWN_PLAYER_300[0] = 0x0C;
        SPAWN_PLAYER_300[1] = (byte) 0xAC;
        SPAWN_PLAYER_300[2] = 0x02;
        SPAWN_PLAYER_300[SPAWN_PLAYER_300.length - 1] = 0x7F;
    }

    @TempDir
    Path gameDir;

    private CaptureController controller;
    private EmbeddedChannel channel;
    private final AtomicInteger taskRuns = new AtomicInteger();
    private final Runnable task = new Runnable() {
        @Override
        public void run() {
            taskRuns.incrementAndGet();
        }
    };

    @BeforeEach
    void setUp() {
        controller = new CaptureController(gameDir.toFile(), "test");
        controller.config().compress = false;
        PacketCapture.install(controller);
        channel = new EmbeddedChannel(new ChannelInboundHandlerAdapter());
        channel.attr(NetworkManager.attrKeyConnectionState).set(EnumConnectionState.PLAY);
    }

    @AfterEach
    void tearDown() {
        controller.stopRecording("stopped");
        PacketCapture.install(null);
    }

    /** What the decoder Mixin does after the game's decoder has turned the frame into a packet. */
    private void decoded(byte[] frame, Object packet) {
        // The frame is in the middle of the buffer, and the decoder has read all of it.
        ByteBuf in = Unpooled.buffer();
        in.writeZero(4);
        in.writeBytes(frame);
        in.readerIndex(in.writerIndex());
        List<Object> out = new ArrayList<Object>();
        out.add(packet);
        PacketCapture.onDecoded(channel, in, 4, out);
        assertEquals(in.writerIndex(), in.readerIndex());
        assertFalse(controller.isDisabled());
    }

    private File currentFile() {
        return controller.recorder().stats().file;
    }

    private List<PrcTestReader.Frame> stopAndRead(File file) throws Exception {
        assertTrue(controller.recorder().stopAndWait("stopped", 10000));
        return PrcTestReader.read(file.toPath()).dataFrames();
    }

    private static void assertTypes(List<PrcTestReader.Frame> frames, int... types) {
        int[] actual = new int[frames.size()];
        for (int i = 0; i < actual.length; i++) {
            actual[i] = frames.get(i).typeId;
        }
        assertEquals(Arrays.toString(types), Arrays.toString(actual));
    }

    private static long rxSeqOf(PrcTestReader.Frame frame) throws Exception {
        return frame.payloadCursor().uvarint();
    }

    @Test
    void recordedPacketGetsApplyRecordsAroundItsTask() throws Exception {
        Packet<?> first = new S03PacketTimeUpdate();
        Packet<?> second = new S03PacketTimeUpdate();
        decoded(TIME_UPDATE, first);
        File file = currentFile();
        Runnable firstApply = PacketCapture.wrapApply(first, task);
        assertNotSame(task, firstApply);
        // The link is used up.
        assertSame(task, PacketCapture.wrapApply(first, task));

        decoded(TIME_UPDATE, second);
        Runnable secondApply = PacketCapture.wrapApply(second, task);
        assertNotSame(task, secondApply);

        assertEquals(0, taskRuns.get());
        firstApply.run();
        assertEquals(1, taskRuns.get());
        secondApply.run();
        assertEquals(2, taskRuns.get());

        List<PrcTestReader.Frame> frames = stopAndRead(file);
        assertTypes(frames, NET_RX, NET_RX, PKT_APPLY_BEGIN, PKT_APPLY_END, PKT_APPLY_BEGIN,
                PKT_APPLY_END);
        assertEquals(1, frames.get(0).seq);
        assertEquals(2, frames.get(1).seq);
        assertEquals(1, rxSeqOf(frames.get(2)));
        assertEquals(1, rxSeqOf(frames.get(3)));
        assertEquals(2, rxSeqOf(frames.get(4)));
        assertEquals(2, rxSeqOf(frames.get(5)));

        PrcTestReader.Cursor rx = frames.get(0).payloadCursor();
        assertEquals(0, rx.u8());
        assertEquals(TIME_UPDATE.length, rx.uvarint());
        assertArrayEquals(TIME_UPDATE, rx.bytes());
    }

    @Test
    void onlyThePacketJustRecordedIsWrapped() throws Exception {
        Packet<?> recorded = new S03PacketTimeUpdate();
        Packet<?> other = new S03PacketTimeUpdate();
        decoded(TIME_UPDATE, recorded);
        assertSame(task, PacketCapture.wrapApply(other, task));
        assertSame(task, PacketCapture.wrapApply(null, task));
        // Asking for another packet does not use up the link.
        assertNotSame(task, PacketCapture.wrapApply(recorded, task));

        // The next packet takes the place of one that was never handed over.
        decoded(TIME_UPDATE, recorded);
        decoded(TIME_UPDATE, other);
        assertSame(task, PacketCapture.wrapApply(recorded, task));
        assertNotSame(task, PacketCapture.wrapApply(other, task));
    }

    @Test
    void droppedPacketIsNotWrappedAndClearsTheLink() throws Exception {
        Packet<?> recorded = new S03PacketTimeUpdate();
        Packet<?> dropped = new S12PacketEntityVelocity();
        decoded(TIME_UPDATE, recorded);
        File file = currentFile();
        decoded(CHUNK_DATA, dropped);
        assertSame(task, PacketCapture.wrapApply(dropped, task));
        assertSame(task, PacketCapture.wrapApply(recorded, task));
        assertTypes(stopAndRead(file), NET_RX);
    }

    @Test
    void linkBelongsToTheThreadThatDecoded() throws Exception {
        final Packet<?> recorded = new S03PacketTimeUpdate();
        decoded(TIME_UPDATE, recorded);
        final AtomicReference<Runnable> fromOtherThread = new AtomicReference<Runnable>();
        Thread thread = new Thread(new Runnable() {
            @Override
            public void run() {
                fromOtherThread.set(PacketCapture.wrapApply(recorded, task));
            }
        });
        thread.start();
        thread.join();
        assertSame(task, fromOtherThread.get());
        assertNotSame(task, PacketCapture.wrapApply(recorded, task));
    }

    @Test
    void exceptionOfTheTaskPassesThroughAndTheEndIsWritten() throws Exception {
        Packet<?> recorded = new S03PacketTimeUpdate();
        decoded(TIME_UPDATE, recorded);
        File file = currentFile();
        final RuntimeException thrown = new IllegalStateException("handler failed");
        Runnable apply = PacketCapture.wrapApply(recorded, new Runnable() {
            @Override
            public void run() {
                throw thrown;
            }
        });
        assertSame(thrown, assertThrows(IllegalStateException.class, apply::run));
        assertFalse(controller.isDisabled());
        assertTrue(controller.isRecording());

        List<PrcTestReader.Frame> frames = stopAndRead(file);
        assertTypes(frames, NET_RX, PKT_APPLY_BEGIN, PKT_APPLY_END);
        assertEquals(1, rxSeqOf(frames.get(2)));
    }

    @Test
    void applyOfAnEarlierRecordingIsNotWritten() throws Exception {
        Packet<?> early = new S03PacketTimeUpdate();
        Packet<?> late = new S03PacketTimeUpdate();
        decoded(TIME_UPDATE, early);
        Runnable earlyApply = PacketCapture.wrapApply(early, task);
        File first = currentFile();

        assertTrue(controller.startRecording("command"));
        File second = currentFile();
        decoded(TIME_UPDATE, late);
        Runnable lateApply = PacketCapture.wrapApply(late, task);
        earlyApply.run();
        lateApply.run();
        assertEquals(2, taskRuns.get());

        assertTypes(stopAndRead(second), NET_RX, PKT_APPLY_BEGIN, PKT_APPLY_END);
        assertTypes(PrcTestReader.read(first.toPath()).dataFrames(), NET_RX);
    }

    @Test
    void applyAfterTheStopIsNotWritten() throws Exception {
        Packet<?> recorded = new S03PacketTimeUpdate();
        decoded(TIME_UPDATE, recorded);
        File file = currentFile();
        Runnable apply = PacketCapture.wrapApply(recorded, task);

        decoded(TIME_UPDATE, recorded);
        Runnable stopping = PacketCapture.wrapApply(recorded, new Runnable() {
            @Override
            public void run() {
                controller.stopRecording("stopped");
            }
        });
        // The recording ends while the second packet is applied: BEGIN without END.
        stopping.run();
        apply.run();
        assertEquals(1, taskRuns.get());

        List<PrcTestReader.Frame> frames = stopAndRead(file);
        assertTypes(frames, NET_RX, NET_RX, PKT_APPLY_BEGIN);
        assertEquals(2, rxSeqOf(frames.get(2)));
    }

    @Test
    void nothingHappensOutsideThePlayState() {
        Packet<?> packet = new S03PacketTimeUpdate();
        for (EnumConnectionState state : new EnumConnectionState[] {EnumConnectionState.HANDSHAKING,
                EnumConnectionState.LOGIN, EnumConnectionState.STATUS, null}) {
            channel.attr(NetworkManager.attrKeyConnectionState).set(state);
            decoded(TIME_UPDATE, packet);
            assertFalse(controller.isRecording(), String.valueOf(state));
            assertSame(task, PacketCapture.wrapApply(packet, task));
        }
        assertNull(currentFile());
    }

    @Test
    void decoderCallsWithoutAPacketAreIgnored() {
        ByteBuf in = Unpooled.wrappedBuffer(TIME_UPDATE);
        // Nothing was read: the decoder returned at once.
        PacketCapture.onDecoded(channel, in, 0, Collections.<Object>emptyList());
        in.readerIndex(in.writerIndex());
        PacketCapture.onDecoded(channel, in, 0, Collections.<Object>emptyList());
        PacketCapture.onDecoded(channel, in, in.writerIndex(),
                Collections.<Object>singletonList(new S03PacketTimeUpdate()));
        assertFalse(controller.isRecording());
        assertFalse(controller.isDisabled());
        assertNull(currentFile());
    }

    @Test
    void entitiesAreTrackedWhileNothingIsRecorded() throws Exception {
        controller.config().autoStart = false;
        Packet<?> packet = new S12PacketEntityVelocity();
        decoded(SPAWN_PLAYER_300, new S03PacketTimeUpdate());
        decoded(VELOCITY_300, packet);
        assertSame(task, PacketCapture.wrapApply(packet, task));
        assertFalse(controller.isRecording());

        assertTrue(controller.startRecording("command"));
        File file = currentFile();
        decoded(VELOCITY_300, packet);
        assertNotSame(task, PacketCapture.wrapApply(packet, task));
        assertTypes(stopAndRead(file), NET_RX);
    }

    @Test
    void failureInsideAHookDisablesTheCaptureAndDoesNotEscape() throws Exception {
        decoded(TIME_UPDATE, new S03PacketTimeUpdate());
        File file = currentFile();
        // A list that cannot be read stands for anything unexpected inside the hook.
        ByteBuf in = Unpooled.wrappedBuffer(TIME_UPDATE);
        in.readerIndex(in.writerIndex());
        PacketCapture.onDecoded(channel, in, 0, null);
        assertTrue(controller.isDisabled());
        assertFalse(controller.isRecording());

        Packet<?> packet = new S03PacketTimeUpdate();
        List<Object> out = new ArrayList<Object>();
        out.add(packet);
        PacketCapture.onDecoded(channel, in, 0, out);
        assertSame(task, PacketCapture.wrapApply(packet, task));
        assertFalse(controller.isRecording());

        assertTrue(controller.recorder().stopAndWait("stopped", 10000));
        PrcTestReader recorded = PrcTestReader.read(file.toPath());
        assertEquals(1, recorded.dataFrames().size());
        String reason = recorded.lastFrame().payloadCursor().str();
        assertTrue(reason.startsWith("error: java.lang.NullPointerException"), reason);
    }

    @Test
    void hooksDoNothingBeforeTheModIsInitialized() {
        PacketCapture.install(null);
        Packet<?> packet = new S03PacketTimeUpdate();
        List<Object> out = new ArrayList<Object>();
        out.add(packet);
        ByteBuf in = Unpooled.wrappedBuffer(TIME_UPDATE);
        in.readerIndex(in.writerIndex());
        PacketCapture.onDecoded(channel, in, 0, out);
        PacketCapture.onDispatch(channel, packet);
        assertSame(task, PacketCapture.wrapApply(packet, task));
        assertFalse(controller.isRecording());
    }
}
