package me.biquaternions.physicsrecorder.core;

import java.io.File;

/** Immutable snapshot of the most recent session, for the HUD. */
public final class RecorderStats {

    /** A session exists and accepts records. */
    public final boolean recording;

    /** Destination of the session; null if there is no session or it does not write to a file. */
    public final File file;

    /** Time since the session started; stops counting when the writer has finished. */
    public final long elapsedNanos;

    /** Records waiting for the writer thread. */
    public final int queueDepth;

    public final long droppedRecords;

    /** Total payload bytes of the dropped records. */
    public final long droppedBytes;

    /** Data records written so far. Meta records are not counted. */
    public final long recordsWritten;

    /** Uncompressed body bytes written so far, meta records included. */
    public final long bytesWritten;

    /**
     * Bytes of the file so far, header included and compressed if the body is: what has left the
     * writer's buffers. Lags behind by up to one flush interval.
     */
    public final long fileBytes;

    /** The writer ended the session because of an error. */
    public final boolean failed;

    /** Description of that error, null if the session did not fail. */
    public final String error;

    RecorderStats(boolean recording, File file, long elapsedNanos, int queueDepth,
            long droppedRecords, long droppedBytes, long recordsWritten, long bytesWritten,
            long fileBytes, boolean failed, String error) {
        this.recording = recording;
        this.file = file;
        this.elapsedNanos = elapsedNanos;
        this.queueDepth = queueDepth;
        this.droppedRecords = droppedRecords;
        this.droppedBytes = droppedBytes;
        this.recordsWritten = recordsWritten;
        this.bytesWritten = bytesWritten;
        this.fileBytes = fileBytes;
        this.failed = failed;
        this.error = error;
    }
}
