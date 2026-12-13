package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.File;
import java.io.IOException;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class RecorderRoundTripTest {

    private static final RecordType[] TYPES = {
        RecordType.TICK_START, RecordType.PLAYER_PRE, RecordType.NET_RX, RecordType.KEY,
        RecordType.MARKER, RecordType.PLAYER_POST, RecordType.CLOCK, RecordType.TICK_END,
        RecordType.SCENARIO, RecordType.NET_TX, RecordType.PKT_APPLY_END,
    };

    @TempDir
    Path dir;

    // Lengths 0..52, so that empty payloads and several sizes occur.
    private static byte[] payloadFor(int i) {
        byte[] payload = new byte[i % 53];
        for (int j = 0; j < payload.length; j++) {
            payload[j] = (byte) (i * 31 + j);
        }
        return payload;
    }

    @ParameterizedTest(name = "compress={0}")
    @ValueSource(booleans = {false, true})
    void roundTrip(boolean compress) throws Exception {
        // The parent directories do not exist yet: start() has to create them.
        File file = dir.resolve("nested/dir/session.prc").toFile();
        Recorder recorder = new Recorder();
        assertFalse(recorder.isRecording());

        recorder.start(file, TestUtil.HEADER, compress);
        assertTrue(recorder.isRecording());
        int n = 300;
        for (int i = 0; i < n; i++) {
            recorder.setTick(i / 3);
            recorder.setFrame(i * 2);
            byte[] payload = payloadFor(i);
            // An empty payload may also be passed as null.
            recorder.submit(TYPES[i % TYPES.length], payload.length == 0 && i % 2 == 0 ? null : payload);
        }
        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertFalse(recorder.isRecording());
        assertNull(recorder.lastError());

        PrcTestReader read = PrcTestReader.read(file.toPath());
        assertEquals(1, read.formatVersion);
        assertEquals(compress ? 1 : 0, read.flags);
        assertEquals(TestUtil.HEADER, read.headerJson);
        assertFalse(read.truncated);
        assertEquals(compress, read.zlibFinished);

        List<PrcTestReader.Frame> data = read.dataFrames();
        assertEquals(n, data.size());
        long previousT = 0;
        for (int i = 0; i < n; i++) {
            PrcTestReader.Frame frame = data.get(i);
            assertEquals(i + 1, frame.seq);
            assertEquals(TYPES[i % TYPES.length].id, frame.typeId);
            assertEquals(i / 3, frame.tick);
            assertEquals(i * 2, frame.frame);
            assertArrayEquals(payloadFor(i), frame.payload, "payload of record " + i);
            // One thread took all the timestamps, so they cannot go back.
            assertTrue(frame.t >= previousT, "timestamp of record " + i);
            previousT = frame.t;
        }

        long bodyBytes = 0;
        for (PrcTestReader.Frame frame : read.frames) {
            bodyBytes += frame.encodedLength;
            assertTrue(frame.typeId == PrcTestReader.TYPE_STATS || frame.typeId == PrcTestReader.TYPE_END
                    || !frame.isMeta());
        }
        PrcTestReader.Frame last = read.lastFrame();
        TestUtil.End end = new TestUtil.End(last);
        assertEquals("stopped", end.reason);
        assertEquals(n, end.recordsWritten);
        assertEquals(0, end.droppedRecords);
        // Meta records repeat the seq of the last data record and carry the current counters.
        assertEquals(n, last.seq);
        assertEquals((n - 1) / 3, last.tick);
        assertEquals((n - 1) * 2, last.frame);
        assertTrue(last.t >= previousT);
        assertEquals(1, countOfType(read, PrcTestReader.TYPE_END));

        RecorderStats stats = recorder.stats();
        assertFalse(stats.recording);
        assertEquals(file, stats.file);
        assertEquals(n, stats.recordsWritten);
        assertEquals(bodyBytes, stats.bytesWritten);
        assertEquals(0, stats.droppedRecords);
        assertEquals(0, stats.droppedBytes);
        assertEquals(0, stats.queueDepth);
        assertFalse(stats.failed);
        assertNull(stats.error);
        assertTrue(stats.elapsedNanos >= last.t);
        // The clock of an ended session stands still.
        assertEquals(stats.elapsedNanos, recorder.stats().elapsedNanos);
    }

    private static int countOfType(PrcTestReader read, int typeId) {
        int count = 0;
        for (PrcTestReader.Frame frame : read.frames) {
            if (frame.typeId == typeId) {
                count++;
            }
        }
        return count;
    }

    @Test
    void callerTimestampsAreStoredRelativeToTheSessionStart() throws Exception {
        File file = dir.resolve("timestamps.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(file, TestUtil.HEADER, false);
        long base = System.nanoTime();
        recorder.submit(RecordType.KEY, base + 1000, TestUtil.payload(0));
        recorder.submit(RecordType.KEY, base + 1000 + 12345, TestUtil.payload(1));
        // Captured before the previous one but queued after it: dtNanos is negative.
        recorder.submit(RecordType.KEY, base + 500, TestUtil.payload(2));
        assertTrue(recorder.stopAndWait("stopped", 10000));

        List<PrcTestReader.Frame> data = PrcTestReader.read(file.toPath()).dataFrames();
        assertEquals(3, data.size());
        assertTrue(data.get(0).t >= 1000, "base was taken after the session started");
        assertEquals(12345, data.get(1).t - data.get(0).t);
        assertEquals(-500, data.get(2).t - data.get(0).t);
    }

    /** Runs for a bit more than a second: STATS is written once per second. */
    @Test
    void statsRecordIsWrittenWhileRecording() throws Exception {
        final File file = dir.resolve("stats.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(file, TestUtil.HEADER, true);
        // After the start, which sets both counters to 0.
        recorder.setTick(7);
        recorder.setFrame(9);
        int before = 100;
        for (int i = 0; i < before; i++) {
            recorder.submit(RecordType.PLAYER_PRE, TestUtil.payload(i));
        }
        // The writer flushes right after a STATS, so it shows up in the file without a stop.
        TestUtil.await("a STATS record in the file", 10000, () -> {
            try {
                return PrcTestReader.read(file.toPath()).firstOfType(PrcTestReader.TYPE_STATS) != null;
            } catch (IOException notThereYet) {
                return false;
            }
        });
        int after = 50;
        for (int i = 0; i < after; i++) {
            recorder.submit(RecordType.PLAYER_POST, TestUtil.payload(i));
        }
        assertTrue(recorder.stopAndWait("stopped", 10000));

        PrcTestReader read = PrcTestReader.read(file.toPath());
        assertEquals(before + after, read.dataFrames().size());
        PrcTestReader.Frame statsFrame = read.firstOfType(PrcTestReader.TYPE_STATS);
        assertNotNull(statsFrame);
        TestUtil.Stats stats = new TestUtil.Stats(statsFrame);

        // What the file says was written before the STATS frame.
        long dataBefore = 0;
        long bytesBefore = 0;
        long lastSeq = 0;
        for (PrcTestReader.Frame frame : read.frames) {
            if (frame == statsFrame) {
                break;
            }
            dataBefore++;
            bytesBefore += frame.encodedLength;
            lastSeq = frame.seq;
        }
        assertEquals(dataBefore, stats.recordsWritten);
        assertEquals(bytesBefore, stats.bytesWritten);
        assertEquals(lastSeq, statsFrame.seq);
        assertTrue(stats.recordsWritten <= before);
        assertEquals(0, stats.droppedRecords);
        assertEquals(0, stats.droppedBytes);
        assertTrue(stats.queueDepth <= before);
        assertTrue(stats.maxQueueDepth >= stats.queueDepth);
        assertTrue(stats.maxQueueDepth <= before);
        if (stats.queueDepth == 0) {
            assertEquals(0, stats.oldestAgeNanos);
        }
        // Not earlier than one second after the session started.
        assertTrue(statsFrame.t >= 1000000000L, "STATS at " + statsFrame.t + " ns");
        assertEquals(7, statsFrame.tick);
        assertEquals(9, statsFrame.frame);
    }
}
