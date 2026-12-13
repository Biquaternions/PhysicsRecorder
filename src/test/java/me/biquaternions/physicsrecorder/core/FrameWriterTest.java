package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Arrays;
import java.util.List;
import org.junit.jupiter.api.Test;

class FrameWriterTest {

    private static final Path GOLDEN_DIR = Paths.get(System.getProperty("prc.projectDir", "."), "tools", "tests", "golden");
    private static final String GOLDEN_HEADER =
            "{\"recordingId\":\"00000000-0000-4000-8000-000000000001\","
                    + "\"createdUnixMs\":1700000000000,\"modVersion\":\"golden\",\"recordSchema\":1,"
                    + "\"startReason\":\"rotated\","
                    + "\"previousRecordingId\":\"00000000-0000-4000-8000-000000000000\"}";
    private static final String GOLDEN_SCENARIO = "scenario-1 \u00FCn\u00EF";

    private static byte[] bytes(int... values) {
        byte[] result = new byte[values.length];
        for (int i = 0; i < values.length; i++) {
            result[i] = (byte) values[i];
        }
        return result;
    }

    private static void write(FrameWriter writer, OutputStream out, int typeId, long seq, long t,
            int tick, int frame, byte[] payload) throws IOException {
        writer.writeFrame(out, typeId, seq, t, tick, frame, payload, 0, payload.length);
    }

    @Test
    void fileHeader() throws IOException {
        ByteArrayOutputStream plain = new ByteArrayOutputStream();
        FrameWriter.writeFileHeader(plain, false, "{}");
        assertArrayEquals(bytes('P', 'R', 'C', '1', 1, 0, 0, 0, 2, '{', '}'), plain.toByteArray());

        ByteArrayOutputStream compressed = new ByteArrayOutputStream();
        FrameWriter.writeFileHeader(compressed, true, "{}");
        assertArrayEquals(bytes('P', 'R', 'C', '1', 1, 0, 1, 0, 2, '{', '}'), compressed.toByteArray());
    }

    @Test
    void fileHeaderLengthCountsUtf8Bytes() throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FrameWriter.writeFileHeader(out, false, "{\"k\":\"\u00FC\"}");
        byte[] file = out.toByteArray();
        // Nine chars, one of them two bytes long.
        assertEquals(10, file[8]);
        assertEquals(8 + 1 + 10, file.length);
    }

    @Test
    void frameBytes() throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FrameWriter writer = new FrameWriter();

        // dt = 1000 -> zig-zag 2000 = D0 0F. Body: type, seq, dt(2), tick, frame, payload(6) = 12.
        write(writer, out, 0x12, 1, 1000, 0, 0, bytes(5, 's', 't', 'a', 'r', 't'));
        assertArrayEquals(
                bytes(0x0C, 0x12, 0x01, 0xD0, 0x0F, 0x00, 0x00, 0x05, 's', 't', 'a', 'r', 't'),
                out.toByteArray());
        assertEquals(13, writer.bytesWritten());

        // Time goes back by 100 ns: dt = -100 -> zig-zag 199 = C7 01. tick 300 = AC 02.
        out.reset();
        write(writer, out, 0x20, 128, 900, 300, 2, bytes());
        assertArrayEquals(bytes(0x08, 0x20, 0x80, 0x01, 0xC7, 0x01, 0xAC, 0x02, 0x02), out.toByteArray());
        assertEquals(13 + 9, writer.bytesWritten());

        // The next dt is relative to 900, not to the largest time seen.
        out.reset();
        write(writer, out, 0x20, 129, 901, 300, 2, bytes());
        assertArrayEquals(bytes(0x07, 0x20, 0x81, 0x01, 0x02, 0xAC, 0x02, 0x02), out.toByteArray());
    }

    @Test
    void payloadSliceAndNullEmptyPayload() throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FrameWriter writer = new FrameWriter();
        writer.writeFrame(out, 0x30, 1, 0, 0, 0, bytes(9, 8, 7, 6, 5), 1, 3);
        assertArrayEquals(bytes(0x08, 0x30, 0x01, 0x00, 0x00, 0x00, 8, 7, 6), out.toByteArray());

        out.reset();
        writer.writeFrame(out, 0x30, 2, 0, 0, 0, null, 0, 0);
        assertArrayEquals(bytes(0x05, 0x30, 0x02, 0x00, 0x00, 0x00), out.toByteArray());
    }

    @Test
    void widestFields() throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FrameWriter writer = new FrameWriter();
        // seq 2^64-1 and dt = Long.MIN_VALUE take ten bytes each; negative counters are taken as
        // unsigned 32-bit and take five.
        writer.writeFrame(out, 0xFF, -1L, Long.MIN_VALUE, -1, Integer.MIN_VALUE, null, 0, 0);
        assertArrayEquals(
                bytes(
                        31,
                        0xFF,
                        0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01,
                        0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01,
                        0xFF, 0xFF, 0xFF, 0xFF, 0x0F,
                        0x80, 0x80, 0x80, 0x80, 0x08),
                out.toByteArray());
        assertEquals(FrameWriter.MAX_FIELDS_LENGTH, 31);
    }

    @Test
    void bodyLengthLimit() throws IOException {
        byte[] payload = new byte[FrameWriter.MAX_BODY_LENGTH];
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FrameWriter writer = new FrameWriter();

        // Five bytes of fields here, so this body is exactly 16 MiB: length prefix 80 80 80 08.
        writer.writeFrame(out, 0x30, 1, 5, 0, 0, payload, 0, FrameWriter.MAX_BODY_LENGTH - 5);
        assertEquals(4 + FrameWriter.MAX_BODY_LENGTH, out.size());
        assertEquals(4 + FrameWriter.MAX_BODY_LENGTH, writer.bytesWritten());
        assertArrayEquals(bytes(0x80, 0x80, 0x80, 0x08, 0x30), Arrays.copyOf(out.toByteArray(), 5));

        out.reset();
        assertThrows(IllegalArgumentException.class,
                () -> writer.writeFrame(out, 0x30, 2, 5, 0, 0, payload, 0, FrameWriter.MAX_BODY_LENGTH - 4));
        assertEquals(0, out.size());
        assertEquals(4 + FrameWriter.MAX_BODY_LENGTH, writer.bytesWritten());

        // The rejected frame did not move the time base: dt of the next frame is 6 - 5.
        write(writer, out, 0x30, 3, 6, 0, 0, bytes());
        assertArrayEquals(bytes(0x05, 0x30, 0x03, 0x02, 0x00, 0x00), out.toByteArray());
    }

    @Test
    void wrapBodyWithoutCompressionIsTheSameStream() {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        assertSame(out, FrameWriter.wrapBody(out, false));
    }

    @Test
    void compressedBodyDecodesAfterFlushAndAfterClose() throws IOException {
        ByteArrayOutputStream file = new ByteArrayOutputStream();
        FrameWriter.writeFileHeader(file, true, "{}");
        int headerLength = file.size();
        OutputStream body = FrameWriter.wrapBody(file, true);
        FrameWriter writer = new FrameWriter();

        write(writer, body, 0x12, 1, 10, 0, 0, bytes(1, 'a'));
        body.flush();

        byte[] flushed = file.toByteArray();
        // RFC 1950: deflate with a 32K window, and the two header bytes are a multiple of 31.
        assertEquals(0x78, flushed[headerLength] & 0xFF);
        assertEquals(0, ((flushed[headerLength] & 0xFF) * 256 + (flushed[headerLength + 1] & 0xFF)) % 31);
        // A sync flush ends with an empty stored block.
        assertArrayEquals(
                bytes(0x00, 0x00, 0xFF, 0xFF), Arrays.copyOfRange(flushed, flushed.length - 4, flushed.length));
        PrcTestReader open = PrcTestReader.parse(flushed);
        assertEquals(1, open.frames.size());
        assertFalse(open.zlibFinished);
        assertFalse(open.truncated);

        write(writer, body, 0x12, 2, 20, 0, 0, bytes(1, 'b'));
        body.close();

        PrcTestReader closed = PrcTestReader.parse(file.toByteArray());
        assertEquals(1, closed.flags);
        assertEquals(2, closed.frames.size());
        assertTrue(closed.zlibFinished);
        assertArrayEquals(bytes(1, 'b'), closed.frames.get(1).payload);
    }

    // Golden files: the same bytes are decoded by the Python reader tests in tools/tests.

    private static byte[] golden(boolean compress) throws IOException {
        ByteArrayOutputStream file = new ByteArrayOutputStream();
        FrameWriter.writeFileHeader(file, compress, GOLDEN_HEADER);
        OutputStream body = FrameWriter.wrapBody(file, compress);
        FrameWriter writer = new FrameWriter();

        write(writer, body, 0x12, 1, 1000L, 0, 0, new RecordBuffer().str("start").toByteArray());
        write(writer, body, 0x14, 2, 2500L, 0, 1, new RecordBuffer().i64(1700000000123L).toByteArray());
        write(writer, body, 0x13, 3, 2400L, 1, 1, new RecordBuffer().str(GOLDEN_SCENARIO).toByteArray());
        // An id that no reader knows, and a seq gap: seq 4 was dropped.
        write(writer, body, 0x7E, 5, 1000000000L, 20, 300, bytes(0x00, 0x01, 0x02, 0xFF));
        write(writer, body, 0x01, 5, 1000000500L, 20, 300, new RecordBuffer()
                .uvarint(3).uvarint(17).uvarint(1).uvarint(12).uvarint(4).uvarint(77).uvarint(123456)
                .toByteArray());
        // AUTO_INPUT (0x15), one of each event, written by hand from FORMAT.md section 7.
        write(writer, body, 0x15, 6, 2000000000L, 21, 310, new RecordBuffer().u8(1).u8(0).uvarint(1)
                .uvarint(2).uvarint(12).uvarint(20).u8(1).f32(0.0f).u8(2).uvarint(2).svarint(300)
                .toByteArray());
        write(writer, body, 0x15, 7, 2000000100L, 21, 310,
                new RecordBuffer().u8(1).u8(1).uvarint(1).u8(1).u8(0).uvarint(1).toByteArray());
        write(writer, body, 0x15, 8, 2000000200L, 21, 310,
                new RecordBuffer().u8(1).u8(1).uvarint(1).u8(7).u8(1).uvarint(1).toByteArray());
        write(writer, body, 0x15, 9, 2000000300L, 22, 311, new RecordBuffer().u8(1).u8(2).uvarint(1)
                .svarint(300).f32(-90.5f).f32(12.25f).f32(720.0f).f32(-1.5f).toByteArray());
        write(writer, body, 0x15, 10, 3000000000L, 41, 600,
                new RecordBuffer().u8(1).u8(1).uvarint(1).u8(8).u8(2).uvarint(1).toByteArray());
        write(writer, body, 0x15, 11, 4000000000L, 54, 800, new RecordBuffer().u8(1).u8(3).uvarint(1)
                .uvarint(2).str("recording stopped").toByteArray());
        write(writer, body, 0x12, 12, 5000000000L, 100, 6000, new RecordBuffer().str("").toByteArray());
        write(writer, body, 0x02, 12, 5000000100L, 100, 6000,
                new RecordBuffer().str("stopped").uvarint(11).uvarint(1).toByteArray());
        body.close();
        return file.toByteArray();
    }

    @Test
    void goldenPlain() throws IOException {
        checkGolden("golden-v1-plain.prc", false);
    }

    /** Compares the inflated content: the compressed bytes depend on the zlib of the JVM. */
    @Test
    void goldenDeflate() throws IOException {
        checkGolden("golden-v1-deflate.prc", true);
    }

    // The body of a compressed file, inflated. The header is 8 fixed bytes and a str.
    private static byte[] inflateBody(byte[] file) throws IOException {
        int pos = 8;
        int headerLength = 0;
        int shift = 0;
        int b;
        do {
            b = file[pos++] & 0xFF;
            headerLength |= (b & 0x7F) << shift;
            shift += 7;
        } while (b >= 0x80);
        pos += headerLength;
        java.util.zip.Inflater inflater = new java.util.zip.Inflater();
        inflater.setInput(file, pos, file.length - pos);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        try {
            while (!inflater.finished()) {
                int n = inflater.inflate(chunk);
                if (n == 0 && inflater.needsInput()) {
                    break;
                }
                out.write(chunk, 0, n);
            }
        } catch (java.util.zip.DataFormatException e) {
            throw new IOException(e);
        } finally {
            inflater.end();
        }
        return out.toByteArray();
    }

    private static void checkGolden(String name, boolean compress) throws IOException {
        byte[] built = golden(compress);
        Path path = GOLDEN_DIR.resolve(name);
        if (Boolean.getBoolean("prc.updateGolden")) {
            Files.createDirectories(GOLDEN_DIR);
            Files.write(path, built);
        } else {
            assertTrue(Files.isRegularFile(path), "missing " + path.toAbsolutePath()
                    + "; run the tests with -Dprc.updateGolden=true to create it");
            if (compress) {
                // The compressed bytes depend on the zlib build of the JVM, the content does not.
                assertArrayEquals(inflateBody(Files.readAllBytes(path)), inflateBody(built),
                        name + " inflates to something else than what FrameWriter writes");
            } else {
                assertArrayEquals(Files.readAllBytes(path), built, name + " differs from what FrameWriter writes");
            }
        }
        assertGoldenContent(PrcTestReader.read(path), compress);
    }

    // Checks the file on disk against the values of the specification of the golden files,
    // through the independent reader.
    private static void assertGoldenContent(PrcTestReader file, boolean compress) throws IOException {
        assertEquals(1, file.formatVersion);
        assertEquals(compress ? 1 : 0, file.flags);
        assertEquals(GOLDEN_HEADER, file.headerJson);
        assertEquals(compress, file.zlibFinished);
        assertFalse(file.truncated);

        List<PrcTestReader.Frame> frames = file.frames;
        assertEquals(13, frames.size());
        assertFrame(frames.get(0), 0x12, 1, 1000L, 0, 0);
        assertEquals("start", frames.get(0).payloadCursor().str());
        assertFrame(frames.get(1), 0x14, 2, 2500L, 0, 1);
        assertEquals(1700000000123L, frames.get(1).payloadCursor().i64());
        assertFrame(frames.get(2), 0x13, 3, 2400L, 1, 1);
        assertEquals(GOLDEN_SCENARIO, frames.get(2).payloadCursor().str());
        byte[] scenario = frames.get(2).payload;
        assertEquals(1 + 11 + 5, scenario.length);
        assertEquals(16, scenario[0]);
        assertArrayEquals(bytes(0xC3, 0xBC, 0x6E, 0xC3, 0xAF), Arrays.copyOfRange(scenario, 12, 17));
        assertFrame(frames.get(3), 0x7E, 5, 1000000000L, 20, 300);
        assertArrayEquals(bytes(0x00, 0x01, 0x02, 0xFF), frames.get(3).payload);

        assertFrame(frames.get(4), 0x01, 5, 1000000500L, 20, 300);
        TestUtil.Stats stats = new TestUtil.Stats(frames.get(4));
        assertEquals(3, stats.queueDepth);
        assertEquals(17, stats.maxQueueDepth);
        assertEquals(1, stats.droppedRecords);
        assertEquals(12, stats.droppedBytes);
        assertEquals(4, stats.recordsWritten);
        assertEquals(77, stats.bytesWritten);
        assertEquals(123456, stats.oldestAgeNanos);

        assertAutoInput(frames);

        assertFrame(frames.get(11), 0x12, 12, 5000000000L, 100, 6000);
        assertArrayEquals(bytes(0x00), frames.get(11).payload);

        assertFrame(frames.get(12), 0x02, 12, 5000000100L, 100, 6000);
        TestUtil.End end = new TestUtil.End(frames.get(12));
        assertEquals("stopped", end.reason);
        assertEquals(11, end.recordsWritten);
        assertEquals(1, end.droppedRecords);
    }

    // Frames 5 to 10: the AUTO_INPUT samples, read back field by field.
    private static void assertAutoInput(List<PrcTestReader.Frame> frames) throws IOException {
        assertFrame(frames.get(5), 0x15, 6, 2000000000L, 21, 310);
        PrcTestReader.Cursor in = frames.get(5).payloadCursor();
        assertEquals(1, in.u8());
        assertEquals(0, in.u8());
        assertEquals(1, in.uvarint());
        assertEquals(2, in.uvarint());
        assertEquals(12, in.uvarint());
        assertEquals(20, in.uvarint());
        assertEquals(1, in.u8());
        assertEquals(0.0f, in.f32());
        assertEquals(2, in.u8());
        assertEquals(2, in.uvarint());
        assertEquals(300, in.svarint());
        assertEquals(0, in.remaining());
        assertArrayEquals(bytes(0x01, 0x00, 0x01, 0x02, 0x0C, 0x14, 0x01, 0, 0, 0, 0, 0x02, 0x02,
                0xD8, 0x04), frames.get(5).payload);

        int[][] keys = {{7, 1, 0, 1}, {8, 7, 1, 1}, {10, 8, 2, 1}};
        for (int[] key : keys) {
            PrcTestReader.Frame frame = frames.get(key[0] - 1);
            assertEquals(0x15, frame.typeId);
            assertEquals(key[0], frame.seq);
            assertArrayEquals(bytes(0x01, 0x01, 0x01, key[1], key[2], key[3]), frame.payload);
        }
        assertFrame(frames.get(9), 0x15, 10, 3000000000L, 41, 600);

        assertFrame(frames.get(8), 0x15, 9, 2000000300L, 22, 311);
        in = frames.get(8).payloadCursor();
        assertEquals(1, in.u8());
        assertEquals(2, in.u8());
        assertEquals(1, in.uvarint());
        assertEquals(300, in.svarint());
        assertEquals(-90.5f, in.f32());
        assertEquals(12.25f, in.f32());
        assertEquals(720.0f, in.f32());
        assertEquals(-1.5f, in.f32());
        assertEquals(0, in.remaining());

        assertFrame(frames.get(10), 0x15, 11, 4000000000L, 54, 800);
        in = frames.get(10).payloadCursor();
        assertEquals(1, in.u8());
        assertEquals(3, in.u8());
        assertEquals(1, in.uvarint());
        assertEquals(2, in.uvarint());
        assertEquals("recording stopped", in.str());
        assertEquals(0, in.remaining());
    }

    private static void assertFrame(PrcTestReader.Frame frame, int typeId, long seq, long t, long tick,
            long frameCounter) {
        assertEquals(typeId, frame.typeId);
        assertEquals(seq, frame.seq);
        assertEquals(t, frame.t);
        assertEquals(tick, frame.tick);
        assertEquals(frameCounter, frame.frame);
    }
}
