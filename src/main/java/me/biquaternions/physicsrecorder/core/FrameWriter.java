package me.biquaternions.physicsrecorder.core;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.zip.Deflater;
import java.util.zip.DeflaterOutputStream;

/**
 * Framing of the {@code .prc} format, docs/FORMAT.md sections 2 and 4. No threads and no I/O
 * policy: the caller decides where the bytes go and when they are flushed.
 */
public final class FrameWriter {

    public static final int FORMAT_VERSION = 1;
    public static final int FLAG_COMPRESSED = 1;
    public static final int MAX_BODY_LENGTH = 16 * 1024 * 1024;

    /** Worst case of the frame fields before the payload: type, seq, dtNanos, tick, frame. */
    static final int MAX_FIELDS_LENGTH = 1 + 10 + 10 + 5 + 5;

    private static final byte[] MAGIC = "PRC1".getBytes(StandardCharsets.US_ASCII);
    private static final int DEFLATE_BUFFER = 64 * 1024;

    // The length prefix is written right-aligned into this reserve, in front of the fields, once
    // the size of the fields is known. MAX_BODY_LENGTH fits in a 4-byte uvarint.
    private static final int LENGTH_RESERVE = 4;

    private final byte[] scratch = new byte[LENGTH_RESERVE + MAX_FIELDS_LENGTH];
    private long previousT;
    private long bytesWritten;

    /** Writes magic, formatVersion, flags and the header JSON. These are never compressed. */
    public static void writeFileHeader(OutputStream out, boolean compressed, String headerJson)
            throws IOException {
        new RecordBuffer()
                .raw(MAGIC, 0, MAGIC.length)
                .u16(FORMAT_VERSION)
                .u16(compressed ? FLAG_COMPRESSED : 0)
                .str(headerJson)
                .writeTo(out);
    }

    /**
     * Returns the stream that frames are written to. With {@code compress} it is a zlib stream
     * whose {@code flush()} is a sync flush, so that a reader can inflate everything up to it.
     * The caller buffers {@code fileOut}.
     */
    public static OutputStream wrapBody(OutputStream fileOut, boolean compress) {
        if (!compress) {
            return fileOut;
        }
        Deflater deflater = new Deflater(Deflater.BEST_SPEED, false);
        return new DeflaterOutputStream(fileOut, deflater, DEFLATE_BUFFER, true) {
            @Override
            public void close() throws IOException {
                try {
                    super.close();
                } finally {
                    // The stream does not own a deflater that was passed in; without this its
                    // native memory stays until the garbage collector finalizes it.
                    def.end();
                }
            }
        };
    }

    /**
     * Writes one frame. {@code tNanos} is the absolute time of the record in the session; the
     * frame stores the difference to the previous frame written through this instance.
     * {@code tick} and {@code frame} are taken as unsigned 32-bit values.
     *
     * @throws IllegalArgumentException if the frame body would exceed {@link #MAX_BODY_LENGTH};
     *     nothing is written in that case
     */
    public void writeFrame(OutputStream out, int typeId, long seq, long tNanos, int tick, int frame,
            byte[] payload, int payloadOffset, int payloadLength) throws IOException {
        byte[] b = scratch;
        int end = LENGTH_RESERVE;
        b[end++] = (byte) typeId;
        end = RecordBuffer.putUvarint(b, end, seq);
        end = RecordBuffer.putUvarint(b, end, RecordBuffer.zigZag(tNanos - previousT));
        end = RecordBuffer.putUvarint(b, end, tick & 0xFFFFFFFFL);
        end = RecordBuffer.putUvarint(b, end, frame & 0xFFFFFFFFL);

        long bodyLength = (long) (end - LENGTH_RESERVE) + payloadLength;
        if (payloadLength < 0 || bodyLength > MAX_BODY_LENGTH) {
            throw new IllegalArgumentException("frame body of " + bodyLength + " bytes");
        }
        int start = LENGTH_RESERVE - RecordBuffer.uvarintLength(bodyLength);
        RecordBuffer.putUvarint(b, start, bodyLength);

        out.write(b, start, end - start);
        if (payloadLength > 0) {
            out.write(payload, payloadOffset, payloadLength);
        }
        previousT = tNanos;
        bytesWritten += (end - start) + payloadLength;
    }

    /** Total uncompressed bytes of the frames written so far, including their length prefixes. */
    public long bytesWritten() {
        return bytesWritten;
    }
}
