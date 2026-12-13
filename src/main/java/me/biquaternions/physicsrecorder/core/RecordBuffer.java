package me.biquaternions.physicsrecorder.core;

import java.io.IOException;
import java.io.OutputStream;
import java.util.Arrays;

/**
 * Growable little-endian byte writer for the primitive encodings of docs/FORMAT.md section 1.
 *
 * <p>Not thread-safe. Game code takes the instance of its own thread with {@link #local()},
 * writes one record payload and copies it out with {@link #toByteArray()}.
 */
public final class RecordBuffer {

    static final int INITIAL_CAPACITY = 512;
    static final int RETAIN_LIMIT = 1 << 20;

    // The largest array size that every JVM can allocate.
    private static final int MAX_CAPACITY = Integer.MAX_VALUE - 8;

    private static final ThreadLocal<RecordBuffer> LOCAL = ThreadLocal.withInitial(RecordBuffer::new);

    private byte[] buf = new byte[INITIAL_CAPACITY];
    private int size;

    RecordBuffer() {
    }

    /**
     * Returns the buffer of the calling thread, already reset.
     *
     * <p>There is one buffer per thread: a second call on the same thread returns the same
     * instance and discards what the first caller wrote. Copy the payload out before the next
     * record is started.
     */
    public static RecordBuffer local() {
        RecordBuffer buffer = LOCAL.get();
        if (buffer.buf.length > RETAIN_LIMIT) {
            // One huge record must not pin its memory for the rest of the thread's life.
            buffer.buf = new byte[INITIAL_CAPACITY];
        }
        buffer.size = 0;
        return buffer;
    }

    /** Writes the low 8 bits of {@code value}. */
    public RecordBuffer u8(int value) {
        ensure(1);
        buf[size++] = (byte) value;
        return this;
    }

    /** Writes one byte, 1 for true and 0 for false. */
    public RecordBuffer bool(boolean value) {
        return u8(value ? 1 : 0);
    }

    /** Writes the low 16 bits of {@code value}, little-endian. */
    public RecordBuffer u16(int value) {
        ensure(2);
        buf[size++] = (byte) value;
        buf[size++] = (byte) (value >>> 8);
        return this;
    }

    /** Writes four bytes, little-endian. */
    public RecordBuffer i32(int value) {
        ensure(4);
        byte[] b = buf;
        int p = size;
        b[p] = (byte) value;
        b[p + 1] = (byte) (value >>> 8);
        b[p + 2] = (byte) (value >>> 16);
        b[p + 3] = (byte) (value >>> 24);
        size = p + 4;
        return this;
    }

    /** Writes eight bytes, little-endian. */
    public RecordBuffer i64(long value) {
        ensure(8);
        byte[] b = buf;
        int p = size;
        for (int shift = 0; shift < 64; shift += 8) {
            b[p++] = (byte) (value >>> shift);
        }
        size = p;
        return this;
    }

    /** Writes the raw IEEE 754 bits (NaN payloads are kept), little-endian. */
    public RecordBuffer f32(float value) {
        return i32(Float.floatToRawIntBits(value));
    }

    /** Writes the raw IEEE 754 bits (NaN payloads are kept), little-endian. */
    public RecordBuffer f64(double value) {
        return i64(Double.doubleToRawLongBits(value));
    }

    /** Writes an unsigned LEB128 varint. {@code value} is taken as an unsigned 64-bit number. */
    public RecordBuffer uvarint(long value) {
        ensure(MAX_UVARINT_LENGTH);
        size = putUvarint(buf, size, value);
        return this;
    }

    /** Writes a signed 64-bit value as a zig-zag varint. */
    public RecordBuffer svarint(long value) {
        return uvarint(zigZag(value));
    }

    /** Writes the length of {@code src} as a uvarint, then its bytes. */
    public RecordBuffer bytes(byte[] src) {
        return bytes(src, 0, src.length);
    }

    /** Writes {@code len} as a uvarint, then {@code len} bytes of {@code src} from {@code off}. */
    public RecordBuffer bytes(byte[] src, int off, int len) {
        uvarint(len);
        return raw(src, off, len);
    }

    /**
     * Writes a string as its UTF-8 length (uvarint) and its UTF-8 bytes. Null is written as the
     * empty string. A surrogate without its pair is written as {@code '?'}, as
     * {@code String.getBytes} does.
     */
    public RecordBuffer str(String value) {
        if (value == null) {
            return u8(0);
        }
        int utf8Length = utf8Length(value);
        uvarint(utf8Length);
        ensure(utf8Length);
        byte[] b = buf;
        int p = size;
        for (int i = 0, chars = value.length(); i < chars; i++) {
            char c = value.charAt(i);
            if (c < 0x80) {
                b[p++] = (byte) c;
            } else if (c < 0x800) {
                b[p++] = (byte) (0xC0 | (c >> 6));
                b[p++] = (byte) (0x80 | (c & 0x3F));
            } else if (!Character.isSurrogate(c)) {
                b[p++] = (byte) (0xE0 | (c >> 12));
                b[p++] = (byte) (0x80 | ((c >> 6) & 0x3F));
                b[p++] = (byte) (0x80 | (c & 0x3F));
            } else if (isPair(value, i, chars)) {
                int codePoint = Character.toCodePoint(c, value.charAt(++i));
                b[p++] = (byte) (0xF0 | (codePoint >> 18));
                b[p++] = (byte) (0x80 | ((codePoint >> 12) & 0x3F));
                b[p++] = (byte) (0x80 | ((codePoint >> 6) & 0x3F));
                b[p++] = (byte) (0x80 | (codePoint & 0x3F));
            } else {
                b[p++] = '?';
            }
        }
        size = p;
        return this;
    }

    /** Writes {@code len} bytes of {@code src} from {@code off}, without a length prefix. */
    public RecordBuffer raw(byte[] src, int off, int len) {
        ensure(len);
        System.arraycopy(src, off, buf, size, len);
        size += len;
        return this;
    }

    /**
     * Makes room for {@code len} bytes that the caller fills in itself, and returns the index of
     * the first one in {@link #array()}. For copying from a source that is not a byte array.
     */
    public int reserve(int len) {
        ensure(len);
        int start = size;
        size += len;
        return start;
    }

    /**
     * Returns the backing array. Only valid until the next write, which may replace it; meant to
     * be used right after {@link #reserve}.
     */
    public byte[] array() {
        return buf;
    }

    /** Returns the number of bytes written since the last reset. */
    public int size() {
        return size;
    }

    /** Returns a copy of the bytes written since the last reset, in an array of exactly that size. */
    public byte[] toByteArray() {
        return Arrays.copyOf(buf, size);
    }

    /** Writes the bytes written since the last reset to {@code out}. */
    public void writeTo(OutputStream out) throws IOException {
        out.write(buf, 0, size);
    }

    /** Discards the content. The capacity is kept. */
    public RecordBuffer reset() {
        size = 0;
        return this;
    }

    int capacity() {
        return buf.length;
    }

    // Varint helpers, shared with FrameWriter so that the encoding exists once.

    static final int MAX_UVARINT_LENGTH = 10;

    /** Writes {@code value} at {@code dst[pos]} and returns the position after it. */
    static int putUvarint(byte[] dst, int pos, long value) {
        while ((value & ~0x7FL) != 0) {
            dst[pos++] = (byte) (value | 0x80);
            value >>>= 7;
        }
        dst[pos++] = (byte) value;
        return pos;
    }

    static int uvarintLength(long value) {
        int length = 1;
        while ((value >>>= 7) != 0) {
            length++;
        }
        return length;
    }

    static long zigZag(long value) {
        return (value << 1) ^ (value >> 63);
    }

    // Must take the same branches as the encoding loop in str().
    private static int utf8Length(String value) {
        int length = 0;
        for (int i = 0, chars = value.length(); i < chars; i++) {
            char c = value.charAt(i);
            if (c < 0x80) {
                length++;
            } else if (c < 0x800) {
                length += 2;
            } else if (!Character.isSurrogate(c)) {
                length += 3;
            } else if (isPair(value, i, chars)) {
                length += 4;
                i++;
            } else {
                length++;
            }
        }
        return length;
    }

    private static boolean isPair(String value, int i, int chars) {
        return Character.isHighSurrogate(value.charAt(i))
                && i + 1 < chars
                && Character.isLowSurrogate(value.charAt(i + 1));
    }

    private void ensure(int extra) {
        if (extra > buf.length - size) {
            grow(extra);
        }
    }

    private void grow(int extra) {
        long needed = (long) size + extra;
        if (needed > MAX_CAPACITY) {
            throw new IllegalStateException("RecordBuffer cannot hold " + needed + " bytes");
        }
        long capacity = buf.length;
        while (capacity < needed) {
            capacity <<= 1;
        }
        buf = Arrays.copyOf(buf, (int) Math.min(capacity, MAX_CAPACITY));
    }
}
