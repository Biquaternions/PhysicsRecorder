package me.biquaternions.physicsrecorder.core;

import java.io.File;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** One recording: its queue, its counters and its writer thread. Sessions share nothing. */
final class Session {

    static final class Entry {
        final RecordType type;
        final long t;
        final int tick;
        final int frame;
        final byte[] payload;
        // Assigned under the session lock, just before the entry is queued.
        long seq;

        Entry(RecordType type, long t, int tick, int frame, byte[] payload) {
            this.type = type;
            this.t = t;
            this.tick = tick;
            this.frame = frame;
            this.payload = payload;
        }
    }

    /** Queued by stop() so that the writer does not sit out its poll timeout. Not a record. */
    static final Entry WAKE = new Entry(null, 0, 0, 0, null);

    // Leaves room for the largest possible frame fields, so the check does not depend on them.
    static final int MAX_PAYLOAD_LENGTH = FrameWriter.MAX_BODY_LENGTH - FrameWriter.MAX_FIELDS_LENGTH;

    private static final byte[] EMPTY = new byte[0];

    final Recorder recorder;
    /** Number of this session among those of its recorder, from 1 on. */
    final int number;
    final File file;
    final SinkOpener opener;
    final String headerJson;
    final boolean compress;
    final long origin = System.nanoTime();
    final ArrayBlockingQueue<Entry> queue;
    final Object lock = new Object();

    // Written under the lock. Volatile because isRecording() and the writer read it without.
    volatile boolean accepting = true;

    // Guarded by the lock.
    private long nextSeq = 1;
    long dropped;
    long droppedBytes;
    int maxQueueDepth;
    String stopReason;
    // The recorder's counters when the session was stopped: a session started right after this
    // one resets them, and the meta records still to be written here belong to this session.
    // Written before accepting becomes false, so a reader that saw it false sees these.
    int stopTick;
    int stopFrame;

    // Written by the writer thread only.
    volatile long recordsWritten;
    volatile long bytesWritten;
    // Bytes handed to the destination so far: header and body as they are in the file.
    volatile long fileBytes;
    volatile boolean failed;
    volatile String error;
    private volatile long endNanos;
    private final CountDownLatch finished = new CountDownLatch(1);

    Session(Recorder recorder, int number, File file, SinkOpener opener, String headerJson,
            boolean compress, int queueCapacity) {
        this.recorder = recorder;
        this.number = number;
        this.file = file;
        this.opener = opener;
        this.headerJson = headerJson;
        this.compress = compress;
        this.queue = new ArrayBlockingQueue<Entry>(queueCapacity);
    }

    void startWriter() {
        Thread thread = new Thread(new EventWriter(this), "PhysicsRecorder-Writer");
        thread.setDaemon(true);
        thread.setPriority(Thread.MIN_PRIORITY);
        thread.start();
    }

    /** Returns the seq the record received, or 0 if the session no longer accepts records. */
    long submit(RecordType type, long nanoTime, int tick, int frame, byte[] payload) {
        if (payload == null) {
            payload = EMPTY;
        }
        Entry entry = new Entry(type, nanoTime - origin, tick, frame, payload);
        synchronized (lock) {
            if (!accepting) {
                return 0;
            }
            // seq and queue position are assigned together: file order is capture order.
            entry.seq = nextSeq++;
            if (payload.length > MAX_PAYLOAD_LENGTH || !queue.offer(entry)) {
                dropped++;
                droppedBytes += payload.length;
            } else {
                int depth = queue.size();
                if (depth > maxQueueDepth) {
                    maxQueueDepth = depth;
                }
            }
            return entry.seq;
        }
    }

    /** Stops accepting records. The writer drains the queue, writes END and closes. */
    void stop(String reason) {
        synchronized (lock) {
            if (!accepting) {
                return;
            }
            stopTick = recorder.tick();
            stopFrame = recorder.frame();
            accepting = false;
            stopReason = reason;
            // If the queue is full the writer is busy and will see the flag without being woken.
            queue.offer(WAKE);
        }
    }

    /** Called by the writer when it gives up. No record is accepted or written after this. */
    void fail(String message) {
        synchronized (lock) {
            error = message;
            failed = true;
            accepting = false;
        }
        queue.clear();
        recorder.sessionFailed(this);
    }

    /** Called by the writer as its last action, after the stream is closed. */
    void writerFinished() {
        endNanos = System.nanoTime();
        finished.countDown();
    }

    boolean awaitFinished(long timeoutMillis) {
        try {
            return finished.await(timeoutMillis, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    RecorderStats stats() {
        long droppedNow;
        long droppedBytesNow;
        synchronized (lock) {
            droppedNow = dropped;
            droppedBytesNow = droppedBytes;
        }
        long now = finished.getCount() == 0 ? endNanos : System.nanoTime();
        return new RecorderStats(accepting, file, now - origin, queue.size(), droppedNow,
                droppedBytesNow, recordsWritten, bytesWritten, fileBytes, failed, error);
    }
}
