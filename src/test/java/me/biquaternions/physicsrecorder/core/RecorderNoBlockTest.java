package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

class RecorderNoBlockTest {

    /** A disk that hangs: every write waits until the test releases it. */
    private static final class BlockingSink extends OutputStream {
        final ByteArrayOutputStream data = new ByteArrayOutputStream();
        final CountDownLatch entered = new CountDownLatch(1);
        final CountDownLatch release = new CountDownLatch(1);

        @Override
        public void write(int b) throws IOException {
            write(new byte[] {(byte) b}, 0, 1);
        }

        @Override
        public void write(byte[] b, int off, int len) throws IOException {
            entered.countDown();
            try {
                release.await();
            } catch (InterruptedException e) {
                throw new InterruptedIOException();
            }
            data.write(b, off, len);
        }
    }

    @Test
    void submitDropsInsteadOfWaitingForTheDisk() throws Exception {
        final int capacity = 64;
        final int total = 10000;
        final BlockingSink sink = new BlockingSink();
        final Recorder recorder = new Recorder(capacity);
        recorder.start(() -> sink, TestUtil.HEADER, false);

        // The writer flushes after a MARKER; that flush is the first write to the sink and hangs.
        // From then on the writer takes nothing from the queue.
        recorder.submit(RecordType.MARKER, TestUtil.payload(0));
        assertTrue(sink.entered.await(10, TimeUnit.SECONDS), "writer did not reach the sink");

        long begin = System.nanoTime();
        for (int i = 1; i < total; i++) {
            recorder.submit(RecordType.KEY, TestUtil.payload(i));
        }
        long elapsedNanos = System.nanoTime() - begin;
        assertTrue(elapsedNanos < 1000000000L, "submit loop took " + elapsedNanos + " ns");

        // The queue takes 64 records, all others are dropped. (No exact count: if the test
        // thread stalled for a second before the MARKER, the writer hangs in its periodic flush
        // instead and the MARKER is one of the 64.)
        RecorderStats blocked = recorder.stats();
        assertTrue(blocked.recording);
        assertTrue(blocked.droppedRecords >= total - 1 - capacity, "dropped " + blocked.droppedRecords);
        assertEquals(4 * blocked.droppedRecords, blocked.droppedBytes);
        assertEquals(capacity, blocked.queueDepth);
        assertEquals(total, blocked.recordsWritten + blocked.queueDepth + blocked.droppedRecords);

        sink.release.countDown();
        TestUtil.await("the writer to drain the queue", 10000, () -> {
            RecorderStats now = recorder.stats();
            return now.recordsWritten + now.droppedRecords == total;
        });
        // Written after the dropped ones, so that the file shows the gap in seq.
        recorder.submit(RecordType.KEY, TestUtil.payload(total));
        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertNull(recorder.lastError());

        PrcTestReader read = PrcTestReader.parse(sink.data.toByteArray());
        List<PrcTestReader.Frame> data = read.dataFrames();
        long lastSeq = 0;
        long missing = 0;
        for (PrcTestReader.Frame frame : data) {
            assertTrue(frame.seq > lastSeq);
            missing += frame.seq - lastSeq - 1;
            lastSeq = frame.seq;
            // The payload is the submit index, and seq starts at 1.
            assertEquals(frame.seq - 1, TestUtil.payloadValue(frame.payload));
        }
        assertEquals(total + 1, lastSeq);

        TestUtil.End end = new TestUtil.End(read.lastFrame());
        RecorderStats stats = recorder.stats();
        assertEquals(blocked.droppedRecords, missing);
        assertEquals(missing, end.droppedRecords);
        assertEquals(missing, stats.droppedRecords);
        assertEquals(data.size(), end.recordsWritten);
        assertEquals(data.size(), stats.recordsWritten);
        assertEquals(total + 1, data.size() + missing);
        assertEquals(0, stats.queueDepth);
    }

    @Test
    void stopDoesNotWaitForAHangingDisk() throws Exception {
        final BlockingSink sink = new BlockingSink();
        Recorder recorder = new Recorder(64);
        recorder.start(() -> sink, TestUtil.HEADER, true);
        recorder.submit(RecordType.MARKER, TestUtil.payload(0));
        assertTrue(sink.entered.await(10, TimeUnit.SECONDS), "writer did not reach the sink");

        long begin = System.nanoTime();
        recorder.stop("stopped");
        assertFalse(recorder.isRecording());
        // The wait gives up after its timeout.
        assertFalse(recorder.stopAndWait("ignored", 50));
        assertTrue(System.nanoTime() - begin < 5000000000L);
        // Records after the stop are ignored without an error.
        recorder.submit(RecordType.KEY, TestUtil.payload(1));

        sink.release.countDown();
        // The session is already stopped; this only waits for its writer. The first reason stays.
        assertTrue(recorder.stopAndWait("ignored too", 10000));
        assertNull(recorder.lastError());

        PrcTestReader read = PrcTestReader.parse(sink.data.toByteArray());
        assertEquals(1, read.dataFrames().size());
        TestUtil.End end = new TestUtil.End(read.lastFrame());
        assertEquals("stopped", end.reason);
        assertEquals(1, end.recordsWritten);
        assertEquals(0, end.droppedRecords);
        assertTrue(read.zlibFinished);
    }
}
