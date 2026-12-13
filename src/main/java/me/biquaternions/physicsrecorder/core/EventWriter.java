package me.biquaternions.physicsrecorder.core;

import java.io.BufferedOutputStream;
import java.io.FilterOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.util.concurrent.TimeUnit;

/** Body of the writer thread of one session: the only code that touches the disk. */
final class EventWriter implements Runnable {

    private static final int FILE_BUFFER = 256 * 1024;
    private static final long POLL_MILLIS = 100;
    private static final long INTERVAL_NANOS = 1000000000L;

    private final Session session;
    private final FrameWriter frames = new FrameWriter();
    private final RecordBuffer meta = new RecordBuffer();

    private OutputStream sink;
    private OutputStream out;
    private long records;
    private long lastSeq;

    EventWriter(Session session) {
        this.session = session;
    }

    @Override
    public void run() {
        // Errors are not caught on purpose. If one escapes, this message is what remains.
        String error = "writer thread died";
        try {
            open();
            pump();
            writeEnd();
            out.close();
            error = null;
        } catch (IOException | RuntimeException | InterruptedException e) {
            error = e.toString();
        } finally {
            if (error != null) {
                session.fail(error);
                closeQuietly(out);
                // In Java 8 a compressed stream that fails in close() leaves the file open.
                closeQuietly(sink);
            }
            session.writerFinished();
        }
    }

    private void open() throws IOException {
        sink = session.opener.open();
        OutputStream buffered = new BufferedOutputStream(new Counting(sink, session), FILE_BUFFER);
        out = buffered;
        FrameWriter.writeFileHeader(buffered, session.compress, session.headerJson);
        out = FrameWriter.wrapBody(buffered, session.compress);
    }

    private void pump() throws IOException, InterruptedException {
        long lastStats = System.nanoTime();
        for (;;) {
            Session.Entry entry = session.queue.poll(POLL_MILLIS, TimeUnit.MILLISECONDS);
            boolean flush = false;
            if (entry != null && entry != Session.WAKE) {
                frames.writeFrame(out, entry.type.id, entry.seq, entry.t, entry.tick, entry.frame,
                        entry.payload, 0, entry.payload.length);
                lastSeq = entry.seq;
                session.recordsWritten = ++records;
                session.bytesWritten = frames.bytesWritten();
                // These are placed by hand and are what a person watching the file waits for.
                flush = entry.type == RecordType.MARKER || entry.type == RecordType.SCENARIO;
            } else if (!session.accepting && session.queue.isEmpty()) {
                // Nothing is queued once accepting is false, so empty now means empty for good.
                return;
            }
            long now = System.nanoTime();
            if (now - lastStats >= INTERVAL_NANOS) {
                // STATS and the periodic flush share one timer: what is on disk after a crash
                // then ends with the state of the queue at that moment.
                writeStats(now);
                lastStats = now;
                flush = true;
            }
            if (flush) {
                out.flush();
            }
        }
    }

    private void writeStats(long now) throws IOException {
        long t = now - session.origin;
        Session.Entry oldest = session.queue.peek();
        // Counts the wake-up entry too while a stopped session drains: one too many then.
        int depth = session.queue.size();
        int maxDepth;
        long dropped;
        long droppedBytes;
        synchronized (session.lock) {
            // The maximum is only updated when a record is queued; a backlog that was already
            // there when the previous STATS reset it still counts.
            maxDepth = Math.max(session.maxQueueDepth, depth);
            session.maxQueueDepth = 0;
            dropped = session.dropped;
            droppedBytes = session.droppedBytes;
        }
        long oldestAge = oldest == null || oldest == Session.WAKE ? 0 : Math.max(0, t - oldest.t);
        meta.reset()
                .uvarint(depth)
                .uvarint(maxDepth)
                .uvarint(dropped)
                .uvarint(droppedBytes)
                .uvarint(records)
                .uvarint(frames.bytesWritten())
                .uvarint(oldestAge);
        writeMeta(RecordType.STATS, t);
    }

    private void writeEnd() throws IOException {
        String reason;
        long dropped;
        synchronized (session.lock) {
            reason = session.stopReason;
            dropped = session.dropped;
        }
        meta.reset().str(reason).uvarint(records).uvarint(dropped);
        writeMeta(RecordType.END, System.nanoTime() - session.origin);
    }

    private void writeMeta(RecordType type, long t) throws IOException {
        byte[] payload = meta.toByteArray();
        boolean stopped = !session.accepting;
        int tick = stopped ? session.stopTick : session.recorder.tick();
        int frame = stopped ? session.stopFrame : session.recorder.frame();
        frames.writeFrame(out, type.id, lastSeq, t, tick, frame, payload, 0, payload.length);
        session.bytesWritten = frames.bytesWritten();
    }

    /** Passes bytes on to the destination and publishes their count as the session's file size. */
    private static final class Counting extends FilterOutputStream {

        private final Session session;
        private long count;

        Counting(OutputStream out, Session session) {
            super(out);
            this.session = session;
        }

        @Override
        public void write(int b) throws IOException {
            out.write(b);
            session.fileBytes = ++count;
        }

        @Override
        public void write(byte[] b, int off, int len) throws IOException {
            // FilterOutputStream would write the bytes one at a time.
            out.write(b, off, len);
            count += len;
            session.fileBytes = count;
        }
    }

    private static void closeQuietly(OutputStream stream) {
        if (stream == null) {
            return;
        }
        try {
            stream.close();
        } catch (IOException | RuntimeException ignored) {
            // The first error is the one that is reported.
        }
    }
}
