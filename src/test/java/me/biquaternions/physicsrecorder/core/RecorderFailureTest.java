package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class RecorderFailureTest {

    /** A disk that is full after {@code limit} bytes. */
    private static final class FailingSink extends OutputStream {
        private final int limit;
        private final boolean unchecked;
        private int written;
        volatile boolean closed;

        FailingSink(int limit, boolean unchecked) {
            this.limit = limit;
            this.unchecked = unchecked;
        }

        @Override
        public void write(int b) throws IOException {
            write(new byte[] {(byte) b}, 0, 1);
        }

        @Override
        public void write(byte[] b, int off, int len) throws IOException {
            written += len;
            if (written > limit) {
                if (unchecked) {
                    throw new IllegalStateException("sink broke");
                }
                throw new IOException("sink full");
            }
        }

        @Override
        public void close() {
            closed = true;
        }
    }

    @TempDir
    Path dir;

    @Test
    void failureToOpenEndsTheSession() throws Exception {
        final Recorder recorder = new Recorder();
        recorder.start(() -> {
            throw new IOException("disk on fire");
        }, TestUtil.HEADER, true);

        TestUtil.await("the session to fail", 10000, () -> recorder.stats().failed);
        assertFailed(recorder, "disk on fire");
        assertNewSessionWorks(recorder);
    }

    @Test
    void fileThatCannotBeCreatedEndsTheSession() throws Exception {
        // A regular file where a directory is needed.
        Path blocker = Files.write(dir.resolve("blocker"), new byte[] {1});
        final Recorder recorder = new Recorder();
        recorder.start(blocker.resolve("sub/session.prc").toFile(), TestUtil.HEADER, false);

        TestUtil.await("the session to fail", 10000, () -> recorder.stats().failed);
        assertFailed(recorder, "session.prc");
        assertNewSessionWorks(recorder);
    }

    @ParameterizedTest(name = "compress={0}")
    @ValueSource(booleans = {false, true})
    void writeErrorEndsTheSession(boolean compress) throws Exception {
        final Recorder recorder = new Recorder();
        FailingSink sink = new FailingSink(64, false);
        recorder.start(() -> sink, TestUtil.HEADER, compress);
        // Each MARKER makes the writer flush; the file header alone is beyond the limit.
        for (int i = 0; i < 200; i++) {
            recorder.submit(RecordType.MARKER, TestUtil.payload(i));
        }

        TestUtil.await("the session to fail", 10000, () -> recorder.stats().failed);
        assertFailed(recorder, "sink full");
        assertTrue(sink.closed, "the sink is closed after a failure");
        assertNewSessionWorks(recorder);
    }

    @Test
    void uncheckedExceptionEndsTheSession() throws Exception {
        final Recorder recorder = new Recorder();
        FailingSink sink = new FailingSink(64, true);
        recorder.start(() -> sink, TestUtil.HEADER, false);
        recorder.submit(RecordType.MARKER, TestUtil.payload(0));

        TestUtil.await("the session to fail", 10000, () -> recorder.stats().failed);
        assertFailed(recorder, "sink broke");
        assertTrue(sink.closed);
        assertNewSessionWorks(recorder);
    }

    /** An Error is not caught, but the dying writer must not leave a session that looks alive. */
    @Test
    void errorInTheWriterEndsTheSession() throws Exception {
        final Recorder recorder = new Recorder();
        recorder.start(() -> {
            // Prints a stack trace to stderr through the default uncaught exception handler.
            throw new LinkageError("simulated");
        }, TestUtil.HEADER, false);

        TestUtil.await("the session to fail", 10000, () -> recorder.stats().failed);
        assertFailed(recorder, "writer thread died");
        assertNewSessionWorks(recorder);
    }

    private static void assertFailed(Recorder recorder, String messagePart) {
        // The writer has given up; this returns as soon as it has closed the sink.
        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertFalse(recorder.isRecording());
        String error = recorder.lastError();
        assertNotNull(error);
        assertTrue(error.contains(messagePart), error);

        // Game threads keep calling; nothing may come back at them.
        for (int i = 0; i < 100; i++) {
            recorder.submit(RecordType.KEY, TestUtil.payload(i));
            recorder.submit(RecordType.KEY, System.nanoTime(), null);
        }
        recorder.stop("stopped again");

        RecorderStats stats = recorder.stats();
        assertFalse(stats.recording);
        assertTrue(stats.failed);
        assertEquals(error, stats.error);
        assertEquals(0, stats.queueDepth);
        assertEquals(0, stats.droppedRecords);
    }

    private void assertNewSessionWorks(Recorder recorder) throws Exception {
        File file = dir.resolve("after-failure.prc").toFile();
        recorder.start(file, TestUtil.HEADER, true);
        assertTrue(recorder.isRecording());
        // The error belonged to the previous session.
        assertNull(recorder.lastError());
        assertFalse(recorder.stats().failed);
        for (int i = 0; i < 10; i++) {
            recorder.submit(RecordType.KEY, TestUtil.payload(i));
        }
        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertNull(recorder.lastError());

        PrcTestReader read = PrcTestReader.read(file.toPath());
        List<PrcTestReader.Frame> data = read.dataFrames();
        assertEquals(10, data.size());
        // A new session starts its seq at 1 again.
        assertEquals(1, data.get(0).seq);
        assertEquals(10, new TestUtil.End(read.lastFrame()).recordsWritten);
    }
}
