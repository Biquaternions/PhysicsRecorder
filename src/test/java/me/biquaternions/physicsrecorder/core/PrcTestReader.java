package me.biquaternions.physicsrecorder.core;

import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.zip.DataFormatException;
import java.util.zip.Inflater;

/**
 * Reader of {@code .prc} files for the tests, written from docs/FORMAT.md alone. It shares no
 * code with the writer on purpose: a mistake in the writer's encoding must not cancel out here.
 */
public final class PrcTestReader {

    public static final int TYPE_STATS = 0x01;
    public static final int TYPE_END = 0x02;

    public static final class Frame {
        public int typeId;
        public long seq;
        /** Absolute time, the sum of all dtNanos up to this frame. */
        public long t;
        public long tick;
        public long frame;
        public byte[] payload;
        /** Length prefix plus body. */
        public int encodedLength;

        public boolean isMeta() {
            return typeId <= 0x0F;
        }

        public Cursor payloadCursor() {
            return new Cursor(payload, 0, payload.length);
        }
    }

    /** Reads the primitive encodings of FORMAT.md section 1. */
    public static final class Cursor {
        private final byte[] data;
        private final int end;
        private int pos;

        public Cursor(byte[] data, int pos, int end) {
            this.data = data;
            this.pos = pos;
            this.end = end;
        }

        public int remaining() {
            return end - pos;
        }

        public int u8() throws EOFException {
            if (pos >= end) {
                throw new EOFException();
            }
            return data[pos++] & 0xFF;
        }

        public int u16() throws EOFException {
            int low = u8();
            return low | (u8() << 8);
        }

        public int i32() throws EOFException {
            int value = 0;
            for (int i = 0; i < 4; i++) {
                value |= u8() << (8 * i);
            }
            return value;
        }

        public float f32() throws EOFException {
            return Float.intBitsToFloat(i32());
        }

        public long i64() throws EOFException {
            long value = 0;
            for (int i = 0; i < 8; i++) {
                value |= (long) u8() << (8 * i);
            }
            return value;
        }

        public long uvarint() throws EOFException {
            long value = 0;
            for (int group = 0; group < 10; group++) {
                int b = u8();
                value |= (long) (b & 0x7F) << (7 * group);
                if ((b & 0x80) == 0) {
                    return value;
                }
            }
            throw new IllegalStateException("uvarint longer than 10 bytes");
        }

        public long svarint() throws EOFException {
            long zigZag = uvarint();
            return (zigZag >>> 1) ^ -(zigZag & 1);
        }

        public byte[] bytes() throws EOFException {
            long length = uvarint();
            if (length < 0 || length > remaining()) {
                throw new EOFException();
            }
            byte[] result = Arrays.copyOfRange(data, pos, pos + (int) length);
            pos += (int) length;
            return result;
        }

        public String str() throws EOFException {
            return new String(bytes(), StandardCharsets.UTF_8);
        }

        public byte[] rest() {
            byte[] result = Arrays.copyOfRange(data, pos, end);
            pos = end;
            return result;
        }
    }

    public int formatVersion;
    public int flags;
    public String headerJson;
    public final List<Frame> frames = new ArrayList<Frame>();
    /** Bytes that do not form a complete frame follow the last frame. */
    public boolean truncated;
    /** The body is compressed and its zlib stream is complete, with final block and trailer. */
    public boolean zlibFinished;

    public static PrcTestReader read(Path file) throws IOException {
        return parse(Files.readAllBytes(file));
    }

    /** Throws EOFException if not even the file header is complete. */
    public static PrcTestReader parse(byte[] file) throws IOException {
        PrcTestReader result = new PrcTestReader();
        Cursor head = new Cursor(file, 0, file.length);
        if (head.u8() != 'P' || head.u8() != 'R' || head.u8() != 'C' || head.u8() != '1') {
            throw new IOException("bad magic");
        }
        result.formatVersion = head.u16();
        result.flags = head.u16();
        result.headerJson = head.str();

        byte[] body;
        if ((result.flags & 1) != 0) {
            body = result.inflate(file, head.pos);
        } else {
            body = Arrays.copyOfRange(file, head.pos, file.length);
        }
        result.parseFrames(body);
        return result;
    }

    // Accepts a stream that stops anywhere: returns what could be inflated up to there.
    private byte[] inflate(byte[] file, int offset) throws IOException {
        Inflater inflater = new Inflater(false);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try {
            inflater.setInput(file, offset, file.length - offset);
            byte[] chunk = new byte[64 * 1024];
            while (!inflater.finished()) {
                int n = inflater.inflate(chunk);
                if (n == 0) {
                    break;
                }
                out.write(chunk, 0, n);
            }
            zlibFinished = inflater.finished();
        } catch (DataFormatException e) {
            throw new IOException("corrupt zlib stream", e);
        } finally {
            inflater.end();
        }
        return out.toByteArray();
    }

    private void parseFrames(byte[] body) throws IOException {
        Cursor in = new Cursor(body, 0, body.length);
        long t = 0;
        while (in.remaining() > 0) {
            int start = in.pos;
            long bodyLength;
            try {
                bodyLength = in.uvarint();
            } catch (EOFException e) {
                truncated = true;
                return;
            }
            if (bodyLength < 0 || bodyLength > 16 * 1024 * 1024) {
                throw new IOException("corrupt: bodyLength " + bodyLength);
            }
            if (bodyLength > in.remaining()) {
                truncated = true;
                return;
            }
            Cursor fields = new Cursor(body, in.pos, in.pos + (int) bodyLength);
            Frame frame = new Frame();
            frame.typeId = fields.u8();
            frame.seq = fields.uvarint();
            t += fields.svarint();
            frame.t = t;
            frame.tick = fields.uvarint();
            frame.frame = fields.uvarint();
            frame.payload = fields.rest();
            in.pos += (int) bodyLength;
            frame.encodedLength = in.pos - start;
            frames.add(frame);
        }
    }

    public List<Frame> dataFrames() {
        List<Frame> result = new ArrayList<Frame>();
        for (Frame frame : frames) {
            if (!frame.isMeta()) {
                result.add(frame);
            }
        }
        return result;
    }

    public Frame lastFrame() {
        return frames.get(frames.size() - 1);
    }

    public Frame firstOfType(int typeId) {
        for (Frame frame : frames) {
            if (frame.typeId == typeId) {
                return frame;
            }
        }
        return null;
    }
}
