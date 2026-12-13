package me.biquaternions.physicsrecorder.selftest;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.InflaterInputStream;

/**
 * Just enough of a {@code .prc} reader (docs/FORMAT.md sections 1, 2 and 4) for the self-test
 * to look at the file it has written. Expects a complete file.
 */
final class PrcFile {

    /** One frame; {@code payload} is the bytes after the frame's own fields. */
    static final class Frame {
        int type;
        long seq;
        long tick;
        long frame;
        byte[] payload;

        Cursor payload() {
            return new Cursor(payload);
        }
    }

    /** Reads the primitives of a payload. */
    static final class Cursor {
        private final byte[] data;
        private int pos;

        Cursor(byte[] data) {
            this.data = data;
        }

        int remaining() {
            return data.length - pos;
        }

        int u8() throws EOFException {
            if (pos >= data.length) {
                throw new EOFException();
            }
            return data[pos++] & 0xFF;
        }

        long i64() throws EOFException {
            long value = 0;
            for (int shift = 0; shift < 64; shift += 8) {
                value |= (long) u8() << shift;
            }
            return value;
        }

        float f32() throws EOFException {
            int bits = 0;
            for (int shift = 0; shift < 32; shift += 8) {
                bits |= u8() << shift;
            }
            return Float.intBitsToFloat(bits);
        }

        long uvarint() throws EOFException {
            long value = 0;
            for (int shift = 0; shift < 70; shift += 7) {
                int b = u8();
                value |= (long) (b & 0x7F) << shift;
                if ((b & 0x80) == 0) {
                    return value;
                }
            }
            throw new IllegalStateException("varint longer than 10 bytes");
        }

        long svarint() throws EOFException {
            long v = uvarint();
            return (v >>> 1) ^ -(v & 1);
        }

        String str() throws EOFException {
            int length = (int) uvarint();
            if (length > remaining()) {
                throw new EOFException();
            }
            String value = new String(data, pos, length, StandardCharsets.UTF_8);
            pos += length;
            return value;
        }
    }

    final String header;
    final List<Frame> frames = new ArrayList<Frame>();

    private PrcFile(String header) {
        this.header = header;
    }

    static PrcFile read(File file) throws IOException {
        InputStream raw = new BufferedInputStream(new FileInputStream(file));
        try {
            DataInputStream in = new DataInputStream(raw);
            byte[] magic = new byte[4];
            in.readFully(magic);
            if (!"PRC1".equals(new String(magic, StandardCharsets.US_ASCII))) {
                throw new IOException("not a .prc file");
            }
            int version = in.readUnsignedByte() | in.readUnsignedByte() << 8;
            int flags = in.readUnsignedByte() | in.readUnsignedByte() << 8;
            if (version != 1) {
                throw new IOException("format version " + version);
            }
            byte[] header = new byte[(int) uvarint(in, false)];
            in.readFully(header);
            PrcFile result = new PrcFile(new String(header, StandardCharsets.UTF_8));
            DataInputStream body = (flags & 1) != 0
                    ? new DataInputStream(new InflaterInputStream(in)) : in;
            while (true) {
                long length = uvarint(body, true);
                if (length < 0) {
                    return result;
                }
                byte[] bytes = new byte[(int) length];
                body.readFully(bytes);
                Cursor cursor = new Cursor(bytes);
                Frame frame = new Frame();
                frame.type = cursor.u8();
                frame.seq = cursor.uvarint();
                cursor.svarint();
                frame.tick = cursor.uvarint();
                frame.frame = cursor.uvarint();
                frame.payload = new byte[cursor.remaining()];
                System.arraycopy(bytes, bytes.length - frame.payload.length, frame.payload, 0,
                        frame.payload.length);
                result.frames.add(frame);
            }
        } finally {
            raw.close();
        }
    }

    // -1 at the end of the stream, if that is allowed before the first byte.
    private static long uvarint(DataInputStream in, boolean endAllowed) throws IOException {
        long value = 0;
        for (int shift = 0; shift < 70; shift += 7) {
            int b = in.read();
            if (b < 0) {
                if (shift == 0 && endAllowed) {
                    return -1;
                }
                throw new EOFException();
            }
            value |= (long) (b & 0x7F) << shift;
            if ((b & 0x80) == 0) {
                return value;
            }
        }
        throw new IOException("varint longer than 10 bytes");
    }
}
