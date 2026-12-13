package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.fail;

import java.io.EOFException;
import java.util.concurrent.Callable;

/** Helpers shared by the recorder tests. */
final class TestUtil {

    static final String HEADER = "{\"recordingId\":\"11111111-2222-4333-8444-555555555555\","
            + "\"createdUnixMs\":1700000000000,\"modVersion\":\"test\",\"recordSchema\":1}";

    private TestUtil() {
    }

    /** Polls until the condition holds; fails the test after the timeout. */
    static void await(String what, long timeoutMillis, Callable<Boolean> condition) throws Exception {
        long deadline = System.nanoTime() + timeoutMillis * 1000000L;
        while (!condition.call()) {
            if (System.nanoTime() - deadline > 0) {
                fail("timed out after " + timeoutMillis + " ms waiting for: " + what);
            }
            Thread.sleep(5);
        }
    }

    /** Payload that identifies a record: four bytes, little-endian. */
    static byte[] payload(int value) {
        return new byte[] {(byte) value, (byte) (value >>> 8), (byte) (value >>> 16), (byte) (value >>> 24)};
    }

    static int payloadValue(byte[] payload) {
        assertEquals(4, payload.length);
        return (payload[0] & 0xFF) | (payload[1] & 0xFF) << 8 | (payload[2] & 0xFF) << 16
                | (payload[3] & 0xFF) << 24;
    }

    /** The END payload of FORMAT.md section 6. */
    static final class End {
        final String reason;
        final long recordsWritten;
        final long droppedRecords;

        End(PrcTestReader.Frame frame) throws EOFException {
            assertEquals(PrcTestReader.TYPE_END, frame.typeId);
            PrcTestReader.Cursor in = frame.payloadCursor();
            reason = in.str();
            recordsWritten = in.uvarint();
            droppedRecords = in.uvarint();
            assertEquals(0, in.remaining());
        }
    }

    /** The STATS payload of FORMAT.md section 6. */
    static final class Stats {
        final long queueDepth;
        final long maxQueueDepth;
        final long droppedRecords;
        final long droppedBytes;
        final long recordsWritten;
        final long bytesWritten;
        final long oldestAgeNanos;

        Stats(PrcTestReader.Frame frame) throws EOFException {
            assertEquals(PrcTestReader.TYPE_STATS, frame.typeId);
            PrcTestReader.Cursor in = frame.payloadCursor();
            queueDepth = in.uvarint();
            maxQueueDepth = in.uvarint();
            droppedRecords = in.uvarint();
            droppedBytes = in.uvarint();
            recordsWritten = in.uvarint();
            bytesWritten = in.uvarint();
            oldestAgeNanos = in.uvarint();
            assertEquals(0, in.remaining());
        }
    }
}
