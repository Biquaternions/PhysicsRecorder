package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.File;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class RecorderConcurrencyTest {

    private static final int THREADS = 4;
    private static final int PER_THREAD = 50000;

    @TempDir
    Path dir;

    @ParameterizedTest(name = "compress={0}")
    @ValueSource(booleans = {false, true})
    void seqIsGaplessAndEachThreadKeepsItsOrder(boolean compress) throws Exception {
        File file = dir.resolve("concurrent.prc").toFile();
        // Larger than everything that is submitted: nothing can be dropped, however slow the disk.
        final Recorder recorder = new Recorder(1 << 18);
        recorder.start(file, TestUtil.HEADER, compress);

        final CountDownLatch go = new CountDownLatch(1);
        final AtomicReference<Throwable> failure = new AtomicReference<Throwable>();
        Thread[] producers = new Thread[THREADS];
        for (int i = 0; i < THREADS; i++) {
            final int index = i;
            producers[i] = new Thread(() -> {
                try {
                    go.await();
                    for (int counter = 0; counter < PER_THREAD; counter++) {
                        recorder.submit(RecordType.NET_RX,
                                RecordBuffer.local().u8(index).i32(counter).toByteArray());
                    }
                } catch (Throwable t) {
                    failure.set(t);
                }
            }, "producer-" + i);
            producers[i].start();
        }
        go.countDown();
        for (Thread producer : producers) {
            producer.join(30000);
            assertFalse(producer.isAlive(), "producer did not finish");
        }
        assertNull(failure.get());
        assertTrue(recorder.stopAndWait("stopped", 30000));
        assertNull(recorder.lastError());

        int total = THREADS * PER_THREAD;
        RecorderStats stats = recorder.stats();
        assertEquals(0, stats.droppedRecords);
        assertEquals(total, stats.recordsWritten);

        PrcTestReader read = PrcTestReader.read(file.toPath());
        List<PrcTestReader.Frame> data = read.dataFrames();
        assertEquals(total, data.size());
        int[] nextCounter = new int[THREADS];
        long[] previousT = new long[THREADS];
        for (int i = 0; i < total; i++) {
            PrcTestReader.Frame frame = data.get(i);
            if (frame.seq != i + 1) {
                assertEquals(i + 1, frame.seq, "seq of data frame " + i);
            }
            byte[] p = frame.payload;
            assertEquals(5, p.length);
            int thread = p[0];
            int counter = (p[1] & 0xFF) | (p[2] & 0xFF) << 8 | (p[3] & 0xFF) << 16 | (p[4] & 0xFF) << 24;
            if (counter != nextCounter[thread]) {
                assertEquals(nextCounter[thread], counter, "counter of thread " + thread + " at seq " + frame.seq);
            }
            nextCounter[thread]++;
            // Each thread takes its timestamp and queues the record before it takes the next.
            assertTrue(frame.t >= previousT[thread], "time of thread " + thread + " went back");
            previousT[thread] = frame.t;
        }
        for (int i = 0; i < THREADS; i++) {
            assertEquals(PER_THREAD, nextCounter[i]);
        }

        TestUtil.End end = new TestUtil.End(read.lastFrame());
        assertEquals(total, end.recordsWritten);
        assertEquals(0, end.droppedRecords);
        assertEquals(total, read.lastFrame().seq);
    }
}
