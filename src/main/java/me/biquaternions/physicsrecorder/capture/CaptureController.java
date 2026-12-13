package me.biquaternions.physicsrecorder.capture;

import com.google.gson.JsonObject;
import io.netty.channel.Channel;
import io.netty.channel.ChannelFuture;
import io.netty.channel.ChannelFutureListener;
import io.netty.util.Attribute;
import io.netty.util.AttributeKey;
import java.io.File;
import java.net.InetSocketAddress;
import java.net.SocketAddress;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.core.Recorder;
import me.biquaternions.physicsrecorder.core.RecorderStats;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

/**
 * Decides when a recording runs and which connection it belongs to. One instance per game.
 *
 * <p>A connection becomes known when its first clientbound play packet is decoded, and is
 * forgotten when its channel closes. At most one connection is live, and only the live one can
 * be recorded. All methods can be called from any thread, except {@link #connection} (network
 * thread of the channel) and {@link #tick} (main thread).
 *
 * <h2>States and threads</h2>
 * The state is {@link #active} (the running recording or null), {@link #disabled} and
 * {@link #error}:
 * <ul>
 *   <li>idle: no recording, no error;</li>
 *   <li>recording: {@code active} names the connection and the recorder session;</li>
 *   <li>stopped on error: no recording, {@code error} says why; with {@code disabled} also set
 *       (a hook failed) nothing can be started until the next connection.</li>
 * </ul>
 * Transitions, all under the monitor of this:
 * <ul>
 *   <li>start: first packet of a connection with autoStart (network thread), {@code /prc start}
 *       or the toggle key (main thread), rotation (main thread, {@link #tick});</li>
 *   <li>stop: {@code /prc stop} or the toggle key (main thread, {@link #requestStop}: inside a
 *       client tick it takes effect at the end of that tick, after its {@code TICK_END}),
 *       channel close (network thread), a newer connection (network thread), {@link #fail}
 *       (any thread), rotation (stops the old file right before the new one starts);</li>
 *   <li>the writer ending a session on its own (I/O error, or the JVM shutdown hook, which talks
 *       to the recorder directly) is noticed by {@link #tick} on the main thread.</li>
 * </ul>
 *
 * <p>Why no record lands in the wrong file: every recording is a recorder session with its own
 * number, and {@code active} is an immutable pair of connection and session number, published
 * after the session has started. A hook reads {@code active} once, checks that it belongs to its
 * channel ({@link #recordingSession(Channel)}) and submits with that number; the recorder accepts
 * a record only while that very session is active and accepting
 * ({@link Recorder#submit(int, RecordType, byte[])}). A record whose recording was stopped or
 * replaced between the check and the submit is therefore dropped, never written into the next
 * file, which can belong to another connection. The main-thread hooks do the same with the
 * number they read at the start of each event.
 */
public final class CaptureController {

    private static final Logger LOGGER = LogManager.getLogger("PhysicsRecorder");

    // Netty 4.0 allows each key name once per JVM, so this must stay a constant.
    private static final AttributeKey<Connection> CONNECTION =
            AttributeKey.valueOf("physicsrecorder:connection");

    /** {@code startReason} of a recording that started with its connection. */
    public static final String START_CONNECT = "connect";
    /** {@code startReason} of a recording that the user started. */
    public static final String START_COMMAND = "command";
    /**
     * {@code startReason} of the file that continues a recording after a size rotation, and
     * {@code END} reason of the file before it.
     */
    public static final String ROTATED = "rotated";
    /** {@code END} reason of a recording that the user stopped. */
    public static final String END_STOPPED = "stopped";

    /** What {@link #requestStop} did. */
    public enum StopRequest {
        /** No recording was active. */
        NOT_RECORDING,
        /** The recording was stopped at once (the request came between two client ticks). */
        STOPPED,
        /** The recording stops at the end of the running client tick. */
        AT_TICK_END
    }

    /**
     * Told on the main thread right before the main thread ends a recording on purpose: a size
     * rotation, or a stop asked for with {@link #requestStop}. The recording still accepts
     * records during the call, so a listener can close what it has open in the file. Not told
     * about stops on other threads (disconnect, a newer connection, {@link #fail}) or about a
     * writer that ended on its own: the session is already closed then.
     */
    public interface StopListener {
        void beforeStop(int session, String reason);
    }

    private static final String MC_VERSION = "1.8.9";
    private static final int PROTOCOL = 47;
    private static final int RECORD_SCHEMA = 1;
    private static final int MAX_HOST_LENGTH = 64;

    /** A running recording: which connection, which recorder session. Immutable. */
    private static final class Active {
        final Connection connection;
        final int session;
        final File file;
        final String recordingId;

        Active(Connection connection, int session, File file, String recordingId) {
            this.connection = connection;
            this.session = session;
            this.file = file;
            this.recordingId = recordingId;
        }
    }

    private final File directory;
    private final String modVersion;
    private final Recorder recorder = new Recorder();
    private final CaptureConfig config = new CaptureConfig();

    // File names given out in this JVM, without the extension. Guarded by the monitor of this.
    private final Set<String> usedNames = new HashSet<String>();

    // The fields below are written under the monitor of this and read without it.
    private volatile Connection live;
    private volatile Active active;
    // Session number of the recording started last; 0 before the first.
    private volatile int generation;
    private volatile boolean disabled;
    // Why the last recording stopped on an error; null while healthy. Cleared by a start and by
    // a new connection.
    private volatile String error;
    // The most recent error message, never cleared, and the number of errors so far: the UI
    // tells the user once per error.
    private volatile String lastError;
    private volatile int errorCount;

    private volatile StopListener stopListener;
    // Main thread only: true between the start and the end of a client tick (tick() and
    // tickEnd()).
    private boolean inTick;
    // A stop asked for inside a client tick: the session it is for and the END reason; null
    // reason when none is pending. Main thread only.
    private int pendingStopSession;
    private String pendingStopReason;
    private boolean pendingStopNotified;

    /**
     * @param gameDir the game directory; recordings go to {@code physicsrecorder/recordings}
     *     below it
     */
    public CaptureController(File gameDir, String modVersion) {
        // Made absolute by name only, without asking the disk: the game directory is ".".
        File base = gameDir.toPath().toAbsolutePath().normalize().toFile();
        this.directory = new File(new File(base, "physicsrecorder"), "recordings");
        this.modVersion = modVersion;
    }

    public Recorder recorder() {
        return recorder;
    }

    public CaptureConfig config() {
        return config;
    }

    /**
     * Returns the state of the connection that {@code channel} belongs to. The first call for a
     * channel makes it the live connection and, if the configuration says so, starts a
     * recording. Returns null while the capture is disabled after a failure.
     *
     * <p>Must be called on the network thread of the channel, which is also the only thread
     * that may use the result.
     */
    public Connection connection(Channel channel) {
        Connection known = live;
        if (known == null || known.channel != channel) {
            known = find(channel);
        }
        return disabled ? null : known;
    }

    /**
     * Starts a recording of the live connection. A recording that is active is stopped first,
     * with END reason "restarted".
     *
     * @param reason the {@code startReason} of the file header
     * @return false if there is no live connection or the capture is disabled
     */
    public synchronized boolean startRecording(String reason) {
        Connection connection = live;
        if (connection == null || disabled) {
            return false;
        }
        start(connection, reason, "restarted");
        return true;
    }

    /**
     * Stops the recording, if one is active.
     *
     * @param reason the reason of the file's {@code END} record
     * @return true if a recording was stopped
     */
    public synchronized boolean stopRecording(String reason) {
        return stop(reason);
    }

    /**
     * Stops the recording on the user's request (command or key). Main thread only.
     *
     * <p>Inside a client tick (between {@link #tick} and {@link #tickEnd}) the stop is only
     * noted and takes effect in {@link #tickEnd}, after the tick's {@code TICK_END}, so that the
     * file ends with a complete tick. Between two ticks it takes effect at once. Either way the
     * {@link StopListener} is told first. A pending stop belongs to the recording it was asked
     * for: if that recording ends otherwise or is replaced before the tick ends, it is dropped.
     *
     * @param reason the reason of the file's {@code END} record
     */
    public StopRequest requestStop(String reason) {
        Active current = active;
        if (current == null) {
            return StopRequest.NOT_RECORDING;
        }
        if (inTick) {
            if (pendingStopReason == null || pendingStopSession != current.session) {
                pendingStopSession = current.session;
                pendingStopReason = reason;
                pendingStopNotified = false;
            }
            return StopRequest.AT_TICK_END;
        }
        notifyStop(current, reason);
        return stopIf(current, reason) ? StopRequest.STOPPED : StopRequest.NOT_RECORDING;
    }

    /** True while a stop asked for with {@link #requestStop} waits for the end of the tick. */
    public boolean isStopPending() {
        Active current = active;
        return pendingStopReason != null && current != null
                && current.session == pendingStopSession;
    }

    /** Drops a pending stop; returns true if one was pending. Main thread only. */
    public boolean cancelPendingStop() {
        boolean pending = isStopPending();
        pendingStopReason = null;
        return pending;
    }

    /** Sets the listener told before planned main-thread stops; null for none. */
    public void setStopListener(StopListener listener) {
        stopListener = listener;
    }

    /** The {@link StopListener} now set, null if none. */
    public StopListener stopListener() {
        return stopListener;
    }

    /** Returns true if a recording is active and its writer has not failed. */
    public boolean isRecording() {
        return recordingSession() != 0;
    }

    /** Returns true if a recording of the connection of {@code channel} is active. */
    public boolean isRecording(Channel channel) {
        return recordingSession(channel) != 0;
    }

    /**
     * Returns the recorder session number of the active recording, 0 if none is active or its
     * writer has stopped. Records are submitted with this number (see the class comment).
     */
    public int recordingSession() {
        Active current = active;
        return current != null && recorder.isRecording(current.session) ? current.session : 0;
    }

    /** Like {@link #recordingSession()}, but 0 unless the recording is of {@code channel}. */
    public int recordingSession(Channel channel) {
        Active current = active;
        return current != null && current.connection.channel == channel
                && recorder.isRecording(current.session) ? current.session : 0;
    }

    /**
     * Queues a record into the active recording.
     *
     * @return the seq of the record, 0 if nothing is recorded
     */
    public long submit(RecordType type, byte[] payload) {
        int session = recordingSession();
        return session == 0 ? 0 : recorder.submit(session, type, payload);
    }

    /**
     * A number that changes with every recording that is started: the recorder session number of
     * the recording started last.
     */
    public int generation() {
        return generation;
    }

    /** The file of the active recording, null if none. */
    public File recordingFile() {
        Active current = active;
        return current == null ? null : current.file;
    }

    /** Returns true while a connection is live (it can be recorded). */
    public boolean isConnected() {
        return live != null;
    }

    /** The {@code serverAddress} of the live connection, null if there is none. */
    public String liveAddress() {
        Connection connection = live;
        return connection == null ? null : addressOf(connection.channel.remoteAddress());
    }

    /** Returns true after {@link #fail} until the next connection. */
    public boolean isDisabled() {
        return disabled;
    }

    /**
     * Why the last recording stopped on an error, or null while healthy. Cleared when a recording
     * starts and when a new connection begins.
     */
    public String error() {
        return error;
    }

    /** The most recent error message; unlike {@link #error()} it is never cleared. */
    public String lastError() {
        return lastError;
    }

    /** Number of errors so far. Changes exactly once per error. */
    public int errorCount() {
        return errorCount;
    }

    /**
     * Called by a hook that caught something it did not expect. Logs the error, stops the
     * recording and disables the capture until the next connection. Further calls before that
     * do nothing.
     */
    public synchronized void fail(Throwable error) {
        if (disabled) {
            return;
        }
        disabled = true;
        LOGGER.error("[PhysicsRecorder] capture failed; disabled until the next connection", error);
        recordError("capture failed (" + error + "); disabled until the next connection");
        stop("error: " + error);
    }

    /**
     * Called on the main thread at the start of every client tick, before any record of the
     * tick. Notices a recording whose writer has stopped on its own, and rotates the file when it
     * has reached {@link CaptureConfig#rotateBytes}: the old file ends after a complete tick and
     * the new one begins with the tick that follows.
     */
    public void tick() {
        inTick = true;
        Active current = active;
        if (current == null) {
            return;
        }
        if (!recorder.isRecording(current.session)) {
            writerEnded(current);
        } else if (rotationDue(recorder.fileBytes(), config.rotateBytes)) {
            notifyStop(current, ROTATED);
            rotate(current);
        }
    }

    /**
     * Called on the main thread at the end of every client tick, before the tick's last
     * records ({@code TICK_END}): tells the {@link StopListener} about a stop that
     * {@link #requestStop} left for the end of this tick, while the file still takes records.
     */
    public void beforeTickEnd() {
        Active current = active;
        if (isStopPending() && !pendingStopNotified) {
            pendingStopNotified = true;
            notifyStop(current, pendingStopReason);
        }
    }

    /**
     * Called on the main thread at the end of every client tick, after its last record
     * ({@code TICK_END}): ends the tick and performs a stop that {@link #requestStop} left for
     * this moment.
     */
    public void tickEnd() {
        inTick = false;
        String reason = pendingStopReason;
        if (reason == null) {
            return;
        }
        pendingStopReason = null;
        Active current = active;
        if (current == null || current.session != pendingStopSession) {
            return;
        }
        if (!pendingStopNotified) {
            notifyStop(current, reason);
        }
        stopIf(current, reason);
    }

    // Stops the recording if it is still the given one.
    private synchronized boolean stopIf(Active expected, String reason) {
        return active == expected && stop(reason);
    }

    private void notifyStop(Active current, String reason) {
        StopListener listener = stopListener;
        if (listener == null || current == null) {
            return;
        }
        try {
            listener.beforeStop(current.session, reason);
        } catch (Throwable t) {
            // The listener's own business; the stop goes ahead.
            LOGGER.error("[PhysicsRecorder] stop listener failed", t);
        }
    }

    /** Whether a file of {@code fileBytes} is to be rotated at the {@code limit} (0: never). */
    public static boolean rotationDue(long fileBytes, long limit) {
        return limit > 0 && fileBytes >= limit;
    }

    private synchronized void writerEnded(Active ended) {
        if (active != ended) {
            return;
        }
        active = null;
        RecorderStats stats = recorder.stats();
        String writerError = recorder.lastError();
        if (writerError != null) {
            recordError("writing " + ended.file.getName() + " failed: " + writerError);
        }
        logStopped(stats, writerError != null ? "write failed: " + writerError
                : "ended by the recorder");
    }

    private synchronized void rotate(Active current) {
        if (active != current || disabled || live != current.connection) {
            return;
        }
        start(current.connection, ROTATED, ROTATED);
    }

    // Called with the monitor held.
    private void recordError(String message) {
        error = message;
        lastError = message;
        errorCount = errorCount + 1;
    }

    private synchronized Connection find(Channel channel) {
        Attribute<Connection> attribute = channel.attr(CONNECTION);
        Connection known = attribute.get();
        if (known != null) {
            // Not the live connection any more: closed, or replaced by a newer one.
            return known;
        }
        final Connection created = new Connection(channel);
        attribute.set(created);
        if (!channel.isOpen()) {
            // A frame that was still buffered when the channel closed.
            return created;
        }
        stop("connection replaced");
        live = created;
        disabled = false;
        error = null;
        if (config.autoStart) {
            start(created, START_CONNECT, "restarted");
        }
        // Registered last: if the channel has closed in the meantime the listener runs at once,
        // and must find the recording that it has to stop.
        channel.closeFuture().addListener(new ChannelFutureListener() {
            @Override
            public void operationComplete(ChannelFuture future) {
                closed(created);
            }
        });
        return created;
    }

    private void closed(Connection connection) {
        try {
            synchronized (this) {
                if (live == connection) {
                    live = null;
                }
                Active current = active;
                if (current != null && current.connection == connection) {
                    stop("disconnect");
                }
            }
        } catch (Throwable t) {
            fail(t);
        }
    }

    // Called with the monitor held.
    private void start(Connection connection, String reason, String previousEndReason) {
        Active previous = active;
        stop(previousEndReason);
        SocketAddress remote = connection.channel.remoteAddress();
        long now = System.currentTimeMillis();
        String name = new SimpleDateFormat("yyyy-MM-dd_HH-mm-ss", Locale.ROOT).format(new Date(now))
                + "_" + hostOf(remote);
        File file = new File(directory, unique(name) + ".prc");
        String recordingId = UUID.randomUUID().toString();
        // Only a rotated file continues another one (docs/FORMAT.md section 3).
        String previousId = ROTATED.equals(reason) && previous != null
                && previous.connection == connection ? previous.recordingId : null;
        int session = recorder.start(file, header(recordingId, now, remote, reason, previousId),
                config.compress);
        // Published after the session exists: a hook that sees it can submit into it.
        generation = session;
        active = new Active(connection, session, file, recordingId);
        error = null;
        LOGGER.info("[PhysicsRecorder] recording started: {} ({})", file, reason);
    }

    // Called with the monitor held.
    private boolean stop(String reason) {
        Active current = active;
        if (current == null) {
            return false;
        }
        active = null;
        // A writer failure that tick() has not seen yet is still reported.
        String writerError = recorder.isRecording(current.session) ? null : recorder.lastError();
        recorder.stop(reason);
        if (writerError != null) {
            recordError("writing " + current.file.getName() + " failed: " + writerError);
        }
        logStopped(recorder.stats(), writerError != null ? "write failed: " + writerError
                : reason);
        return true;
    }

    // The writer thread is still writing what was queued: these are the counts so far.
    private static void logStopped(RecorderStats stats, String reason) {
        LOGGER.info("[PhysicsRecorder] recording stopped: {} ({}), {} records written, {} queued, "
                + "{} dropped, {} bytes in the file so far", stats.file, reason,
                stats.recordsWritten, stats.queueDepth, stats.droppedRecords, stats.fileBytes);
    }

    // No look at the disk, which the calling thread must not touch: a name is only unique among
    // the recordings of this JVM, and a start in a later second gets a new name anyway.
    private String unique(String name) {
        String candidate = name;
        for (int n = 2; !usedNames.add(candidate); n++) {
            candidate = name + "_" + n;
        }
        return candidate;
    }

    private String header(String recordingId, long now, SocketAddress remote, String reason,
            String previousRecordingId) {
        JsonObject header = new JsonObject();
        header.addProperty("recordingId", recordingId);
        header.addProperty("createdUnixMs", now);
        header.addProperty("modVersion", modVersion);
        header.addProperty("recordSchema", RECORD_SCHEMA);
        header.addProperty("mcVersion", MC_VERSION);
        header.addProperty("protocol", PROTOCOL);
        header.addProperty("serverAddress", addressOf(remote));
        header.addProperty("startReason", reason);
        if (previousRecordingId != null) {
            header.addProperty("previousRecordingId", previousRecordingId);
        }
        return header.toString();
    }

    /** The {@code serverAddress} of the header: {@code host:port} for a socket address. */
    static String addressOf(SocketAddress remote) {
        if (remote instanceof InetSocketAddress) {
            InetSocketAddress address = (InetSocketAddress) remote;
            return address.getHostString() + ":" + address.getPort();
        }
        return remote == null ? "unknown" : remote.toString();
    }

    /** The host part of the file name: at most 64 characters of {@code [A-Za-z0-9._-]}. */
    static String hostOf(SocketAddress remote) {
        // getHostString() does not ask the name service.
        String host = remote instanceof InetSocketAddress
                ? ((InetSocketAddress) remote).getHostString() : String.valueOf(remote);
        int length = Math.min(host.length(), MAX_HOST_LENGTH);
        if (remote == null || length == 0) {
            return "unknown";
        }
        StringBuilder result = new StringBuilder(length);
        for (int i = 0; i < length; i++) {
            char c = host.charAt(i);
            boolean allowed = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
                    || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-';
            result.append(allowed ? c : '_');
        }
        return result.toString();
    }
}
