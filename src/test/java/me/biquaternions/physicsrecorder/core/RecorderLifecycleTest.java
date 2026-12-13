package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.File;
import java.io.IOException;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class RecorderLifecycleTest {

    @TempDir
    Path dir;

    @Test
    void withoutASessionEverythingIsANoOp() {
        Recorder recorder = new Recorder();
        recorder.submit(RecordType.KEY, TestUtil.payload(1));
        recorder.submit(RecordType.KEY, System.nanoTime(), TestUtil.payload(2));
        recorder.stop("stopped");
        assertTrue(recorder.stopAndWait("stopped", 0));
        assertFalse(recorder.isRecording());
        assertNull(recorder.lastError());

        RecorderStats stats = recorder.stats();
        assertFalse(stats.recording);
        assertNull(stats.file);
        assertEquals(0, stats.elapsedNanos);
        assertEquals(0, stats.recordsWritten);
        assertFalse(stats.failed);
    }

    @Test
    void tickAndFrameAreKept() {
        Recorder recorder = new Recorder();
        assertEquals(0, recorder.tick());
        assertEquals(0, recorder.frame());
        recorder.setTick(12);
        recorder.setFrame(345);
        assertEquals(12, recorder.tick());
        assertEquals(345, recorder.frame());
    }

    @Test
    void startResetsTickAndFrame() throws Exception {
        Recorder recorder = new Recorder();
        recorder.setTick(12);
        recorder.setFrame(345);
        recorder.start(dir.resolve("counters.prc").toFile(), TestUtil.HEADER, false);
        assertEquals(0, recorder.tick());
        assertEquals(0, recorder.frame());
        recorder.submit(RecordType.KEY, TestUtil.payload(1));
        assertTrue(recorder.stopAndWait("stopped", 10000));

        PrcTestReader.Frame first =
                PrcTestReader.read(dir.resolve("counters.prc")).dataFrames().get(0);
        assertEquals(0, first.tick);
        assertEquals(0, first.frame);
    }

    @Test
    void theEndOfAReplacedSessionCarriesItsOwnCounters() throws Exception {
        Recorder recorder = new Recorder();
        Path first = dir.resolve("first.prc");
        int one = recorder.start(first.toFile(), TestUtil.HEADER, false);
        recorder.setTick(7);
        recorder.setFrame(21);
        recorder.submit(RecordType.KEY, TestUtil.payload(1));
        int two = recorder.start(dir.resolve("second.prc").toFile(), TestUtil.HEADER, false);
        assertTrue(two != one);
        assertTrue(recorder.isRecording(two));
        assertFalse(recorder.isRecording(one));
        assertEquals(two, recorder.session());
        // The new session's counters start again while the first writer is still writing.
        recorder.setTick(1);
        recorder.setFrame(1);
        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertEquals(0, recorder.session());

        long deadline = System.nanoTime() + 10000000000L;
        PrcTestReader read = null;
        while (read == null || read.frames.isEmpty()
                || read.lastFrame().typeId != PrcTestReader.TYPE_END) {
            assertTrue(System.nanoTime() - deadline < 0, "no END in the first file");
            Thread.sleep(10);
            read = first.toFile().isFile() ? PrcTestReader.read(first) : null;
        }
        assertEquals(7, read.lastFrame().tick);
        assertEquals(21, read.lastFrame().frame);
    }

    @Test
    void emptySessionIsHeaderAndEnd() throws Exception {
        File file = dir.resolve("empty.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(file, TestUtil.HEADER, true);
        assertTrue(recorder.stopAndWait("disconnect", 10000));

        PrcTestReader read = PrcTestReader.read(file.toPath());
        assertEquals(TestUtil.HEADER, read.headerJson);
        assertEquals(0, read.dataFrames().size());
        PrcTestReader.Frame last = read.lastFrame();
        // No data record was written: the seq of a meta record is 0 then.
        assertEquals(0, last.seq);
        TestUtil.End end = new TestUtil.End(last);
        assertEquals("disconnect", end.reason);
        assertEquals(0, end.recordsWritten);
        assertEquals(0, end.droppedRecords);
    }

    @Test
    void firstStopReasonWinsAndLaterRecordsAreIgnored() throws Exception {
        File file = dir.resolve("stopped.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(file, TestUtil.HEADER, false);
        recorder.submit(RecordType.KEY, TestUtil.payload(1));
        recorder.stop("first");
        assertFalse(recorder.isRecording());
        recorder.submit(RecordType.KEY, TestUtil.payload(2));
        recorder.stop("second");
        assertTrue(recorder.stopAndWait("third", 10000));

        PrcTestReader read = PrcTestReader.read(file.toPath());
        assertEquals(1, read.dataFrames().size());
        TestUtil.End end = new TestUtil.End(read.lastFrame());
        assertEquals("first", end.reason);
        assertEquals(1, end.recordsWritten);
        assertEquals(0, end.droppedRecords);
    }

    @Test
    void startWhileRecordingEndsTheOldSessionAsRestarted() throws Exception {
        final File first = dir.resolve("first.prc").toFile();
        File second = dir.resolve("second.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(first, TestUtil.HEADER, true);
        for (int i = 0; i < 10; i++) {
            recorder.submit(RecordType.KEY, TestUtil.payload(i));
        }
        recorder.start(second, TestUtil.HEADER, false);
        assertTrue(recorder.isRecording());
        assertEquals(second, recorder.stats().file);
        for (int i = 100; i < 105; i++) {
            recorder.submit(RecordType.KEY, TestUtil.payload(i));
        }
        assertTrue(recorder.stopAndWait("stopped", 10000));

        PrcTestReader readSecond = PrcTestReader.read(second.toPath());
        List<PrcTestReader.Frame> data = readSecond.dataFrames();
        assertEquals(5, data.size());
        for (int i = 0; i < 5; i++) {
            assertEquals(i + 1, data.get(i).seq);
            assertEquals(100 + i, TestUtil.payloadValue(data.get(i).payload));
        }
        assertEquals("stopped", new TestUtil.End(readSecond.lastFrame()).reason);

        // The recorder only waits for its latest session; the old one closes on its own.
        TestUtil.await("the first file to be closed", 10000, () -> {
            try {
                return PrcTestReader.read(first.toPath()).firstOfType(PrcTestReader.TYPE_END) != null;
            } catch (IOException notThereYet) {
                return false;
            }
        });
        PrcTestReader readFirst = PrcTestReader.read(first.toPath());
        assertEquals(10, readFirst.dataFrames().size());
        TestUtil.End end = new TestUtil.End(readFirst.lastFrame());
        assertEquals("restarted", end.reason);
        assertEquals(10, end.recordsWritten);
    }

    @Test
    void payloadThatCannotFitAFrameIsDroppedAndCounted() throws Exception {
        File file = dir.resolve("large.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(file, TestUtil.HEADER, false);
        byte[] largest = new byte[Session.MAX_PAYLOAD_LENGTH];
        largest[largest.length - 1] = 0x77;
        byte[] tooLarge = new byte[Session.MAX_PAYLOAD_LENGTH + 1];

        recorder.submit(RecordType.KEY, TestUtil.payload(1));
        recorder.submit(RecordType.NET_RX, largest);
        recorder.submit(RecordType.NET_RX, tooLarge);
        recorder.submit(RecordType.KEY, TestUtil.payload(4));
        assertTrue(recorder.stopAndWait("stopped", 30000));
        assertNull(recorder.lastError());

        RecorderStats stats = recorder.stats();
        assertEquals(1, stats.droppedRecords);
        assertEquals(tooLarge.length, stats.droppedBytes);
        assertEquals(3, stats.recordsWritten);

        PrcTestReader read = PrcTestReader.read(file.toPath());
        List<PrcTestReader.Frame> data = read.dataFrames();
        assertEquals(3, data.size());
        assertEquals(1, data.get(0).seq);
        assertEquals(2, data.get(1).seq);
        assertEquals(largest.length, data.get(1).payload.length);
        assertEquals(0x77, data.get(1).payload[largest.length - 1]);
        // The dropped record has used seq 3.
        assertEquals(4, data.get(2).seq);
        assertArrayEquals(TestUtil.payload(4), data.get(2).payload);
        TestUtil.End end = new TestUtil.End(read.lastFrame());
        assertEquals(3, end.recordsWritten);
        assertEquals(1, end.droppedRecords);
    }

    @Test
    void metaTypesCannotBeSubmitted() throws Exception {
        Recorder recorder = new Recorder();
        // Also without a session, so that the mistake shows the first time the code runs.
        assertThrows(IllegalArgumentException.class, () -> recorder.submit(RecordType.STATS, null));
        assertThrows(IllegalArgumentException.class,
                () -> recorder.submit(RecordType.END, System.nanoTime(), null));
    }

    @Test
    void shutdownHookCanBeInstalledTwice() {
        Recorder recorder = new Recorder();
        recorder.installShutdownHook();
        recorder.installShutdownHook();
    }

    @Test
    void recordTypeIdsMatchTheFormat() {
        assertEquals(27, RecordType.values().length);
        assertEquals(0x01, RecordType.STATS.id);
        assertEquals(0x02, RecordType.END.id);
        assertEquals(0x12, RecordType.MARKER.id);
        assertEquals(0x13, RecordType.SCENARIO.id);
        assertEquals(0x14, RecordType.CLOCK.id);
        assertEquals(0x16, RecordType.SESSION_INFO.id);
        assertEquals(0x44, RecordType.ATTACK.id);
        assertEquals(0x45, RecordType.ATTACK_RESULT.id);
        // Retired ids are never reused.
        assertNull(RecordType.byId(0x35));
        assertNull(RecordType.byId(0x52));
        assertEquals(0x54, RecordType.PKT_APPLY_END.id);
        for (RecordType type : RecordType.values()) {
            assertSame(type, RecordType.byId(type.id));
            assertEquals(type == RecordType.STATS || type == RecordType.END, type.meta);
            // Ids 0x01-0x0F are reserved for meta records.
            assertEquals(type.meta, type.id <= 0x0F);
        }
        assertNull(RecordType.byId(0));
        assertNull(RecordType.byId(0x7E));
        assertNull(RecordType.byId(-1));
        assertNull(RecordType.byId(256));
    }
}
