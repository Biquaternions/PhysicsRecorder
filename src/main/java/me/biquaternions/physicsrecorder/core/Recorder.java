package me.biquaternions.physicsrecorder.core;

import java.io.File;
import java.io.FileOutputStream;

/**
 * Takes records from the game threads and writes them to a {@code .prc} file (docs/FORMAT.md) on
 * a background thread. This is the only class of the core that game code talks to.
 *
 * <p>All methods can be called from any thread. None of them touches the disk or waits for it,
 * except {@link #stopAndWait}, which waits for the writer for at most its timeout. An I/O error
 * never reaches the caller: it ends the session and is reported by {@link #lastError()}.
 */
public final class Recorder {

    private static final int DEFAULT_QUEUE_CAPACITY = 65536;

    private final int queueCapacity;

    // The session that accepts records, null if none. Written under the monitor of this.
    private volatile Session session;
    // The session started last, kept after it ended for stats() and lastError().
    private volatile Session last;

    private volatile int tick;
    private volatile int frame;

    // Number of the session started last, 0 before the first. Guarded by the monitor of this.
    private int sessions;

    private boolean shutdownHookInstalled;

    public Recorder() {
        this(DEFAULT_QUEUE_CAPACITY);
    }

    Recorder(int queueCapacity) {
        this.queueCapacity = queueCapacity;
    }

    /**
     * Starts a session that writes to {@code file}; parent directories are created. Returns
     * immediately: the file is opened on the writer thread, and a failure to open it shows up in
     * {@link #lastError()}. A session that is active is stopped first, with reason "restarted".
     *
     * @param headerJson the header JSON object of docs/FORMAT.md section 3
     * @param compress whether the body is written as a zlib stream
     * @return the number of the new session, for {@link #submit(int, RecordType, byte[])}
     */
    public int start(File file, String headerJson, boolean compress) {
        return start(file, () -> {
            File parent = file.getAbsoluteFile().getParentFile();
            if (parent != null) {
                // A failure shows up as the FileNotFoundException of the next line.
                parent.mkdirs();
            }
            return new FileOutputStream(file);
        }, headerJson, compress);
    }

    int start(SinkOpener opener, String headerJson, boolean compress) {
        return start(null, opener, headerJson, compress);
    }

    private synchronized int start(File file, SinkOpener opener, String headerJson,
            boolean compress) {
        stopCurrent("restarted");
        // The counters belong to a session (docs/FORMAT.md 4.3): 0 until its first tick.
        tick = 0;
        frame = 0;
        int number = ++sessions;
        Session started = new Session(this, number, file, opener, headerJson, compress,
                queueCapacity);
        // Before the session is published: if the thread cannot be created, nothing accepts
        // records that nobody would write.
        started.startWriter();
        last = started;
        session = started;
        return number;
    }

    /**
     * Ends the active session, if any. Returns immediately; the writer thread writes what is
     * queued, then the END record with {@code reason}, and closes the file.
     */
    public synchronized void stop(String reason) {
        stopCurrent(reason);
    }

    /**
     * Like {@link #stop}, then waits until the writer thread of the most recent session has
     * closed its file. Also waits if that session was stopped earlier and is still being written.
     *
     * @return true if the writer finished within the timeout, or there never was a session
     */
    public boolean stopAndWait(String reason, long timeoutMillis) {
        Session target;
        synchronized (this) {
            stopCurrent(reason);
            target = last;
        }
        // Outside the monitor: start() and stop() must not wait behind this.
        return target == null || target.awaitFinished(timeoutMillis);
    }

    /** Returns true if a session exists and accepts records. */
    public boolean isRecording() {
        Session current = session;
        return current != null && current.accepting;
    }

    /** Returns true if the session with this number is the active one and accepts records. */
    public boolean isRecording(int number) {
        Session current = session;
        return current != null && current.number == number && current.accepting;
    }

    /** Returns the number of the active session, or 0 if there is none. */
    public int session() {
        Session current = session;
        return current == null ? 0 : current.number;
    }

    /**
     * Queues a record, timestamped with {@code System.nanoTime()} taken in this call. Does
     * nothing if no session is active. Never blocks: if the queue is full the record is dropped
     * and counted.
     *
     * @param payload the record payload, which must not be modified afterwards; null means empty
     * @return the seq the record received (also when it was dropped because the queue was full),
     *     or 0 if no session is active
     * @throws IllegalArgumentException if {@code type} is a meta type; those are written by the
     *     recorder itself
     */
    public long submit(RecordType type, byte[] payload) {
        checkType(type);
        Session current = session;
        if (current == null) {
            return 0;
        }
        return current.submit(type, System.nanoTime(), tick, frame, payload);
    }

    /**
     * Like {@link #submit(RecordType, byte[])} with a timestamp that the caller captured earlier.
     *
     * @param nanoTime a raw {@code System.nanoTime()} value
     */
    public long submit(RecordType type, long nanoTime, byte[] payload) {
        checkType(type);
        Session current = session;
        if (current == null) {
            return 0;
        }
        return current.submit(type, nanoTime, tick, frame, payload);
    }

    /**
     * Like {@link #submit(RecordType, byte[])}, but only into the session with the given number:
     * if another session (or none) is active, nothing is queued and 0 is returned. A caller that
     * decided to record because of the state of one session uses this, so that its record
     * cannot land in a session that was started in the meantime.
     */
    public long submit(int number, RecordType type, byte[] payload) {
        checkType(type);
        Session current = session;
        if (current == null || current.number != number) {
            return 0;
        }
        return current.submit(type, System.nanoTime(), tick, frame, payload);
    }

    /** {@link #submit(int, RecordType, byte[])} with a timestamp captured earlier. */
    public long submit(int number, RecordType type, long nanoTime, byte[] payload) {
        checkType(type);
        Session current = session;
        if (current == null || current.number != number) {
            return 0;
        }
        return current.submit(type, nanoTime, tick, frame, payload);
    }

    /** Sets the tick counter that is stored with every record from now on. */
    public void setTick(int tick) {
        this.tick = tick;
    }

    public int tick() {
        return tick;
    }

    /** Sets the frame counter that is stored with every record from now on. */
    public void setFrame(int frame) {
        this.frame = frame;
    }

    public int frame() {
        return frame;
    }

    /**
     * Returns a snapshot of the most recently started session, also after it has ended. Does not
     * wait for I/O.
     */
    public RecorderStats stats() {
        Session recent = last;
        if (recent == null) {
            return new RecorderStats(false, null, 0, 0, 0, 0, 0, 0, 0, false, null);
        }
        return recent.stats();
    }

    /**
     * Returns the file size of the most recently started session so far (see
     * {@link RecorderStats#fileBytes}), 0 if there was none. Allocates nothing.
     */
    public long fileBytes() {
        Session recent = last;
        return recent == null ? 0 : recent.fileBytes;
    }

    /**
     * Returns the description of the error that ended the most recently started session, or null
     * if it did not fail or there was none.
     */
    public String lastError() {
        Session recent = last;
        return recent == null ? null : recent.error;
    }

    /**
     * Registers a JVM shutdown hook that stops the session and gives the writer up to two seconds
     * to close the file. Calling this again has no effect.
     */
    public synchronized void installShutdownHook() {
        if (shutdownHookInstalled) {
            return;
        }
        shutdownHookInstalled = true;
        Thread hook = new Thread(() -> stopAndWait("shutdown", 2000), "PhysicsRecorder-Shutdown");
        try {
            Runtime.getRuntime().addShutdownHook(hook);
        } catch (IllegalStateException ignored) {
            // The JVM is already shutting down; there is nothing left to register for.
        }
    }

    /** Called by the writer thread of a session that failed. */
    synchronized void sessionFailed(Session failed) {
        if (session == failed) {
            session = null;
        }
    }

    private void stopCurrent(String reason) {
        Session current = session;
        if (current != null) {
            session = null;
            current.stop(reason);
        }
    }

    private static void checkType(RecordType type) {
        if (type.meta) {
            throw new IllegalArgumentException(type + " is written by the recorder itself");
        }
    }
}
