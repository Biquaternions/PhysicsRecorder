package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.netty.buffer.ByteBuf;
import io.netty.buffer.Unpooled;
import java.io.EOFException;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import me.biquaternions.physicsrecorder.core.PrcTestReader;
import me.biquaternions.physicsrecorder.core.Recorder;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** Writes packet records to a file and decodes them again after docs/FORMAT.md section 8. */
class PacketRecordsTest {

    private static final String HEADER =
            "{\"recordingId\":\"11111111-2222-4333-8444-555555555555\","
            + "\"createdUnixMs\":1700000000000,\"modVersion\":\"test\",\"recordSchema\":1}";

    private static final int NET_RX = 0x50;
    private static final int NET_TX = 0x51;
    private static final int PKT_APPLY_BEGIN = 0x53;
    private static final int PKT_APPLY_END = 0x54;

    @TempDir
    Path dir;

    private static byte[] pattern(int length, int seed) {
        byte[] result = new byte[length];
        for (int i = 0; i < length; i++) {
            result[i] = (byte) (seed + i * 7);
        }
        return result;
    }

    /** The payload of a NET_RX record; for NET_TX with the thread byte. */
    private static final class Decoded {
        final int flags;
        final int thread;
        final long originalLength;
        final byte[] data;

        Decoded(PrcTestReader.Frame frame) throws EOFException {
            PrcTestReader.Cursor in = frame.payloadCursor();
            flags = in.u8();
            thread = frame.typeId == NET_TX ? in.u8() : -1;
            originalLength = in.uvarint();
            data = in.bytes();
            assertEquals(0, in.remaining());
        }
    }

    private static long rxSeqOf(PrcTestReader.Frame frame) throws EOFException {
        PrcTestReader.Cursor in = frame.payloadCursor();
        long rxSeq = in.uvarint();
        assertEquals(0, in.remaining());
        return rxSeq;
    }

    private List<PrcTestReader.Frame> finish(Recorder recorder, Path file) throws Exception {
        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertNull(recorder.lastError());
        return PrcTestReader.read(file).dataFrames();
    }

    @Test
    void rxRecords() throws Exception {
        Path file = dir.resolve("rx.prc");
        Recorder recorder = new Recorder();
        int s = recorder.start(file.toFile(), HEADER, false);

        byte[] small = pattern(20, 1);
        // Longer than the record buffer's first capacity and than the limit.
        byte[] large = pattern(70000, 2);
        byte[] chat = pattern(40, 3);
        byte[] all = new byte[5 + small.length + large.length + chat.length + 5];
        Arrays.fill(all, (byte) 0xEE);
        int smallAt = 5;
        int largeAt = smallAt + small.length;
        int chatAt = largeAt + large.length;
        System.arraycopy(small, 0, all, smallAt, small.length);
        System.arraycopy(large, 0, all, largeAt, large.length);
        System.arraycopy(chat, 0, all, chatAt, chat.length);
        ByteBuf buf = Unpooled.wrappedBuffer(all);
        buf.readerIndex(2);

        assertEquals(1, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, 65536));
        assertEquals(2, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, small.length));
        assertEquals(3, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, small.length - 1));
        assertEquals(4, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, 1));
        assertEquals(5, PacketRecords.rx(recorder, s, buf, largeAt, chatAt, 65536));
        assertEquals(6, PacketRecords.rx(recorder, s, buf, largeAt, chatAt, 1048576));
        assertEquals(7, PacketRecords.rx(recorder, s, buf, chatAt, chatAt + chat.length,
                PacketPolicy.WITHHELD));
        assertEquals(8, PacketRecords.rx(recorder, s, buf, chatAt, chatAt + 1, PacketPolicy.WITHHELD));
        // Nothing is written for these.
        assertEquals(0, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, PacketPolicy.DROP));
        assertEquals(0, PacketRecords.rx(recorder, s, buf, smallAt, smallAt, 65536));
        assertEquals(0, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, 0));
        assertEquals(0, PacketRecords.rx(recorder, s, buf, smallAt, largeAt, -3));
        assertEquals(2, buf.readerIndex());

        ByteBuf direct = Unpooled.directBuffer(64);
        try {
            direct.writeZero(9);
            direct.writeBytes(small);
            assertFalse(direct.hasArray());
            assertEquals(9, PacketRecords.rx(recorder, s, direct, 9, 9 + small.length, 12));
            assertEquals(0, direct.readerIndex());
        } finally {
            direct.release();
        }

        List<PrcTestReader.Frame> frames = finish(recorder, file);
        assertEquals(9, frames.size());
        for (int i = 0; i < frames.size(); i++) {
            assertEquals(NET_RX, frames.get(i).typeId);
            assertEquals(i + 1, frames.get(i).seq);
        }

        Decoded full = new Decoded(frames.get(0));
        assertEquals(0, full.flags);
        assertEquals(small.length, full.originalLength);
        assertArrayEquals(small, full.data);

        Decoded exact = new Decoded(frames.get(1));
        assertEquals(0, exact.flags);
        assertArrayEquals(small, exact.data);

        Decoded cutByOne = new Decoded(frames.get(2));
        assertEquals(PacketRecords.FLAG_CUT, cutByOne.flags);
        assertEquals(small.length, cutByOne.originalLength);
        assertArrayEquals(Arrays.copyOf(small, small.length - 1), cutByOne.data);

        Decoded cutToOne = new Decoded(frames.get(3));
        assertEquals(PacketRecords.FLAG_CUT, cutToOne.flags);
        assertArrayEquals(Arrays.copyOf(small, 1), cutToOne.data);

        Decoded cutLarge = new Decoded(frames.get(4));
        assertEquals(PacketRecords.FLAG_CUT, cutLarge.flags);
        assertEquals(large.length, cutLarge.originalLength);
        assertArrayEquals(Arrays.copyOf(large, 65536), cutLarge.data);

        Decoded fullLarge = new Decoded(frames.get(5));
        assertEquals(0, fullLarge.flags);
        assertEquals(large.length, fullLarge.originalLength);
        assertArrayEquals(large, fullLarge.data);

        Decoded withheld = new Decoded(frames.get(6));
        assertEquals(PacketRecords.FLAG_WITHHELD, withheld.flags);
        assertEquals(chat.length, withheld.originalLength);
        assertArrayEquals(Arrays.copyOf(chat, 1), withheld.data);

        Decoded withheldOneByte = new Decoded(frames.get(7));
        assertEquals(PacketRecords.FLAG_WITHHELD, withheldOneByte.flags);
        assertEquals(1, withheldOneByte.originalLength);
        assertArrayEquals(Arrays.copyOf(chat, 1), withheldOneByte.data);

        Decoded fromDirect = new Decoded(frames.get(8));
        assertEquals(PacketRecords.FLAG_CUT, fromDirect.flags);
        assertEquals(small.length, fromDirect.originalLength);
        assertArrayEquals(Arrays.copyOf(small, 12), fromDirect.data);
    }

    @Test
    void txRecords() throws Exception {
        Path file = dir.resolve("tx.prc");
        Recorder recorder = new Recorder();
        int s = recorder.start(file.toFile(), HEADER, true);

        byte[] frame = pattern(30, 4);
        byte[] array = new byte[100];
        Arrays.fill(array, (byte) 0xEE);
        System.arraycopy(frame, 0, array, 13, frame.length);

        assertEquals(1, PacketRecords.tx(recorder, s, array, 13, frame.length, 65536,
                PacketRecords.THREAD_CLIENT));
        assertEquals(2, PacketRecords.tx(recorder, s, array, 13, frame.length, 8,
                PacketRecords.THREAD_NETWORK));
        assertEquals(3, PacketRecords.tx(recorder, s, array, 13, frame.length, PacketPolicy.WITHHELD,
                PacketRecords.THREAD_OTHER));
        assertEquals(4,
                PacketRecords.tx(recorder, s, frame, 0, 1, 65536, PacketRecords.THREAD_CLIENT));
        assertEquals(0, PacketRecords.tx(recorder, s, array, 13, frame.length, PacketPolicy.DROP, 0));
        assertEquals(0, PacketRecords.tx(recorder, s, array, 13, 0, 65536, 0));

        List<PrcTestReader.Frame> frames = finish(recorder, file);
        assertEquals(4, frames.size());
        for (PrcTestReader.Frame written : frames) {
            assertEquals(NET_TX, written.typeId);
        }

        Decoded full = new Decoded(frames.get(0));
        assertEquals(0, full.flags);
        assertEquals(0, full.thread);
        assertEquals(frame.length, full.originalLength);
        assertArrayEquals(frame, full.data);

        Decoded cut = new Decoded(frames.get(1));
        assertEquals(PacketRecords.FLAG_CUT, cut.flags);
        assertEquals(1, cut.thread);
        assertEquals(frame.length, cut.originalLength);
        assertArrayEquals(Arrays.copyOf(frame, 8), cut.data);

        Decoded withheld = new Decoded(frames.get(2));
        assertEquals(PacketRecords.FLAG_WITHHELD, withheld.flags);
        assertEquals(2, withheld.thread);
        assertEquals(frame.length, withheld.originalLength);
        assertArrayEquals(Arrays.copyOf(frame, 1), withheld.data);

        Decoded idOnly = new Decoded(frames.get(3));
        assertEquals(0, idOnly.flags);
        assertEquals(1, idOnly.originalLength);
        assertArrayEquals(Arrays.copyOf(frame, 1), idOnly.data);
    }

    @Test
    void applyRecordsCarryTheRxSeq() throws Exception {
        Path file = dir.resolve("apply.prc");
        Recorder recorder = new Recorder();
        int s = recorder.start(file.toFile(), HEADER, false);

        ByteBuf packet = Unpooled.wrappedBuffer(pattern(10, 5));
        long first = PacketRecords.rx(recorder, s, packet, 0, 10, 65536);
        long second = PacketRecords.rx(recorder, s, packet, 0, 10, 65536);
        assertEquals(3, PacketRecords.applyBegin(recorder, s, first));
        assertEquals(4, PacketRecords.applyEnd(recorder, s, first));
        assertEquals(5, PacketRecords.applyBegin(recorder, s, second));
        assertEquals(6, PacketRecords.applyEnd(recorder, s, second));
        // A seq that takes more than one byte.
        assertEquals(7, PacketRecords.applyBegin(recorder, s, 3000000000L));

        List<PrcTestReader.Frame> frames = finish(recorder, file);
        assertEquals(7, frames.size());
        int[] types = {NET_RX, NET_RX, PKT_APPLY_BEGIN, PKT_APPLY_END, PKT_APPLY_BEGIN,
                PKT_APPLY_END, PKT_APPLY_BEGIN};
        for (int i = 0; i < types.length; i++) {
            assertEquals(types[i], frames.get(i).typeId);
        }
        assertEquals(1, rxSeqOf(frames.get(2)));
        assertEquals(1, rxSeqOf(frames.get(3)));
        assertEquals(2, rxSeqOf(frames.get(4)));
        assertEquals(2, rxSeqOf(frames.get(5)));
        assertEquals(3000000000L, rxSeqOf(frames.get(6)));
    }

    @Test
    void recordsGoOnlyIntoTheSessionTheyWereMeantFor() throws Exception {
        Path first = dir.resolve("first.prc");
        Path second = dir.resolve("second.prc");
        Recorder recorder = new Recorder();
        int one = recorder.start(first.toFile(), HEADER, false);
        ByteBuf packet = Unpooled.wrappedBuffer(pattern(10, 8));
        assertEquals(1, PacketRecords.rx(recorder, one, packet, 0, 10, 65536));
        int two = recorder.start(second.toFile(), HEADER, false);
        assertNotEquals(one, two);
        // A hook that decided under the first session must not write into the second.
        assertEquals(0, PacketRecords.rx(recorder, one, packet, 0, 10, 65536));
        assertEquals(0, PacketRecords.applyBegin(recorder, one, 1));
        assertEquals(1, PacketRecords.rx(recorder, two, packet, 0, 10, 65536));
        recorder.stop("stopped");
        assertEquals(0, PacketRecords.rx(recorder, two, packet, 0, 10, 65536));
        assertEquals(1, finish(recorder, second).size());
        // The writer of the first session ends on its own.
        long deadline = System.nanoTime() + 10000000000L;
        PrcTestReader read = null;
        while (read == null || read.frames.isEmpty()
                || read.lastFrame().typeId != PrcTestReader.TYPE_END) {
            assertTrue(System.nanoTime() - deadline < 0, "no END in the first file");
            Thread.sleep(10);
            read = first.toFile().isFile() ? PrcTestReader.read(first) : null;
        }
        assertEquals(1, read.dataFrames().size());
    }

    @Test
    void nothingIsRecordedWithoutASession() {
        Recorder recorder = new Recorder();
        int s = recorder.session();
        ByteBuf packet = Unpooled.wrappedBuffer(pattern(10, 6));
        assertEquals(0, PacketRecords.rx(recorder, s, packet, 0, 10, 65536));
        assertEquals(0, PacketRecords.tx(recorder, s, pattern(10, 7), 0, 10, 65536, 0));
        assertEquals(0, PacketRecords.applyBegin(recorder, s, 1));
        assertEquals(0, PacketRecords.applyEnd(recorder, s, 1));
    }

    @Test
    void threadKinds() {
        assertEquals(0, PacketRecords.threadKind(true, "Client thread"));
        assertEquals(0, PacketRecords.threadKind(true, "Netty Client IO #0"));
        assertEquals(1, PacketRecords.threadKind(false, "Netty Client IO #0"));
        assertEquals(1, PacketRecords.threadKind(false, "Netty Epoll Client IO #3"));
        assertEquals(1, PacketRecords.threadKind(false, "Netty Local Client IO #1"));
        assertEquals(2, PacketRecords.threadKind(false, "Client thread"));
        assertEquals(2, PacketRecords.threadKind(false, "Thread-12"));
        assertEquals(2, PacketRecords.threadKind(false, "netty"));
        assertEquals(2, PacketRecords.threadKind(false, ""));
    }
}
