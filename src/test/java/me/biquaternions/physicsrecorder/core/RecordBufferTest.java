package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertSame;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class RecordBufferTest {

    private static byte[] bytes(int... values) {
        byte[] result = new byte[values.length];
        for (int i = 0; i < values.length; i++) {
            result[i] = (byte) values[i];
        }
        return result;
    }

    private static RecordBuffer buffer() {
        return RecordBuffer.local();
    }

    // The capacity of the thread's buffer depends on what ran before on that thread.
    private static void onFreshThread(Runnable body) throws InterruptedException {
        final AtomicReference<Throwable> failure = new AtomicReference<Throwable>();
        Thread thread = new Thread(() -> {
            try {
                body.run();
            } catch (Throwable t) {
                failure.set(t);
            }
        });
        thread.start();
        thread.join(30000);
        assertFalse(thread.isAlive(), "test body did not finish");
        if (failure.get() != null) {
            throw new AssertionError(failure.get());
        }
    }

    @Test
    void uvarint() {
        assertArrayEquals(bytes(0x00), buffer().uvarint(0).toByteArray());
        assertArrayEquals(bytes(0x01), buffer().uvarint(1).toByteArray());
        assertArrayEquals(bytes(0x7F), buffer().uvarint(127).toByteArray());
        assertArrayEquals(bytes(0x80, 0x01), buffer().uvarint(128).toByteArray());
        assertArrayEquals(bytes(0xAC, 0x02), buffer().uvarint(300).toByteArray());
        assertArrayEquals(bytes(0x80, 0x80, 0x80, 0x80, 0x10), buffer().uvarint(1L << 32).toByteArray());
        assertArrayEquals(
                bytes(0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x7F),
                buffer().uvarint(Long.MAX_VALUE).toByteArray());
        // -1 is the unsigned value 2^64 - 1: ten bytes.
        assertArrayEquals(
                bytes(0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01),
                buffer().uvarint(-1L).toByteArray());
    }

    @Test
    void svarint() {
        assertArrayEquals(bytes(0x00), buffer().svarint(0).toByteArray());
        assertArrayEquals(bytes(0x01), buffer().svarint(-1).toByteArray());
        assertArrayEquals(bytes(0x02), buffer().svarint(1).toByteArray());
        assertArrayEquals(bytes(0x03), buffer().svarint(-2).toByteArray());
        assertArrayEquals(bytes(0xC7, 0x01), buffer().svarint(-100).toByteArray());
        assertArrayEquals(
                bytes(0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01),
                buffer().svarint(Long.MIN_VALUE).toByteArray());
        assertArrayEquals(
                bytes(0xFE, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01),
                buffer().svarint(Long.MAX_VALUE).toByteArray());
    }

    @Test
    void fixedWidthIsLittleEndian() {
        assertArrayEquals(bytes(0xAB), buffer().u8(0xAB).toByteArray());
        assertArrayEquals(bytes(0xFF), buffer().u8(0x1FF).toByteArray());
        assertArrayEquals(bytes(0x01, 0x00), buffer().bool(true).bool(false).toByteArray());
        assertArrayEquals(bytes(0x34, 0x12), buffer().u16(0x1234).toByteArray());
        assertArrayEquals(bytes(0xFF, 0xFF), buffer().u16(0xFFFF).toByteArray());
        assertArrayEquals(bytes(0x78, 0x56, 0x34, 0x12), buffer().i32(0x12345678).toByteArray());
        assertArrayEquals(bytes(0xFE, 0xFF, 0xFF, 0xFF), buffer().i32(-2).toByteArray());
        assertArrayEquals(
                bytes(0x08, 0x07, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01),
                buffer().i64(0x0102030405060708L).toByteArray());
        assertArrayEquals(
                bytes(0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x7F),
                buffer().i64(Long.MAX_VALUE).toByteArray());
    }

    @Test
    void floatsAreRawIeeeBits() {
        // 1.0f = 0x3F800000, 1.0 = 0x3FF0000000000000, -2.5 = 0xC004000000000000
        assertArrayEquals(bytes(0x00, 0x00, 0x80, 0x3F), buffer().f32(1.0f).toByteArray());
        assertArrayEquals(
                bytes(0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xF0, 0x3F), buffer().f64(1.0).toByteArray());
        assertArrayEquals(
                bytes(0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x04, 0xC0), buffer().f64(-2.5).toByteArray());
        assertArrayEquals(bytes(0x00, 0x00, 0x00, 0x80), buffer().f32(-0.0f).toByteArray());
        // A NaN keeps its payload: the canonical NaN would be 0x7FC00000.
        assertArrayEquals(
                bytes(0x45, 0x23, 0xC1, 0x7F),
                buffer().f32(Float.intBitsToFloat(0x7FC12345)).toByteArray());
        assertArrayEquals(
                bytes(0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0xF8, 0x7F),
                buffer().f64(Double.longBitsToDouble(0x7FF8000000000001L)).toByteArray());
    }

    @Test
    void bytesAndRaw() {
        byte[] src = bytes(1, 2, 3);
        assertArrayEquals(bytes(3, 1, 2, 3), buffer().bytes(src).toByteArray());
        assertArrayEquals(bytes(2, 2, 3), buffer().bytes(src, 1, 2).toByteArray());
        assertArrayEquals(bytes(0), buffer().bytes(new byte[0]).toByteArray());
        assertArrayEquals(bytes(2, 3), buffer().raw(src, 1, 2).toByteArray());
        assertArrayEquals(bytes(), buffer().raw(src, 0, 0).toByteArray());
    }

    @Test
    void str() {
        assertArrayEquals(bytes(0x03, 'a', 'b', 'c'), buffer().str("abc").toByteArray());
        assertArrayEquals(bytes(0x00), buffer().str("").toByteArray());
        assertArrayEquals(bytes(0x00), buffer().str(null).toByteArray());
        // u-umlaut, n, i-diaeresis, euro sign: 2 + 1 + 2 + 3 bytes
        assertArrayEquals(
                bytes(0x08, 0xC3, 0xBC, 0x6E, 0xC3, 0xAF, 0xE2, 0x82, 0xAC),
                buffer().str("\u00FCn\u00EF\u20AC").toByteArray());
        // U+1F600 as a surrogate pair is one 4-byte sequence.
        assertArrayEquals(
                bytes(0x06, 'a', 0xF0, 0x9F, 0x98, 0x80, 'b'),
                buffer().str("a\uD83D\uDE00b").toByteArray());
        // Boundaries of the 1-, 2- and 3-byte ranges.
        assertArrayEquals(
                bytes(0x0B, 0x7F, 0xC2, 0x80, 0xDF, 0xBF, 0xE0, 0xA0, 0x80, 0xEF, 0xBF, 0xBF, 0x00),
                buffer().str("\u007F\u0080\u07FF\u0800\uFFFF").u8(0).toByteArray());
    }

    @Test
    void strWritesUnpairedSurrogatesLikeGetBytes() {
        assertArrayEquals(bytes(0x02, '?', 'x'), buffer().str("\uD83Dx").toByteArray());
        assertArrayEquals(bytes(0x01, '?'), buffer().str("\uDE00").toByteArray());
        assertArrayEquals(bytes(0x01, '?'), buffer().str("\uD83D").toByteArray());
        assertArrayEquals(bytes(0x02, '?', '?'), buffer().str("\uDE00\uD83D").toByteArray());
    }

    @Test
    void strMatchesJdkEncoderOverAllPlanes() throws Exception {
        StringBuilder text = new StringBuilder();
        for (int codePoint = 0; codePoint <= Character.MAX_CODE_POINT; codePoint += 257) {
            if (codePoint < Character.MIN_SURROGATE || codePoint > Character.MAX_SURROGATE) {
                text.appendCodePoint(codePoint);
            }
        }
        String value = text.toString();
        byte[] expected = value.getBytes(StandardCharsets.UTF_8);

        byte[] actual = buffer().str(value).toByteArray();

        PrcTestReader.Cursor in = new PrcTestReader.Cursor(actual, 0, actual.length);
        assertArrayEquals(expected, in.bytes());
        assertEquals(0, in.remaining());
    }

    @Test
    void growsBeyondInitialCapacity() throws Exception {
        onFreshThread(() -> {
            RecordBuffer buffer = buffer();
            assertEquals(512, buffer.capacity());
            for (int i = 0; i < 1000; i++) {
                buffer.i32(i);
            }
            assertEquals(4000, buffer.size());
            assertEquals(4096, buffer.capacity());
            byte[] result = buffer.toByteArray();
            assertEquals(4000, result.length);
            for (int i = 0; i < 1000; i++) {
                assertEquals(i, TestUtil.payloadValue(Arrays.copyOfRange(result, 4 * i, 4 * i + 4)));
            }
        });
    }

    @Test
    void growsForOneLargeWrite() {
        byte[] big = new byte[3000];
        Arrays.fill(big, (byte) 0x5A);
        byte[] result = buffer().u8(1).raw(big, 0, big.length).u8(2).toByteArray();
        assertEquals(3002, result.length);
        assertEquals(1, result[0]);
        assertEquals(0x5A, result[1]);
        assertEquals(0x5A, result[3000]);
        assertEquals(2, result[3001]);
    }

    @Test
    void sizeResetAndWriteTo() throws Exception {
        RecordBuffer buffer = buffer().u8(1).u8(2).u8(3);
        assertEquals(3, buffer.size());
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        buffer.writeTo(out);
        assertArrayEquals(bytes(1, 2, 3), out.toByteArray());

        assertSame(buffer, buffer.reset());
        assertEquals(0, buffer.size());
        assertArrayEquals(bytes(9), buffer.u8(9).toByteArray());
    }

    @Test
    void localReturnsTheSameBufferReset() {
        RecordBuffer first = RecordBuffer.local().i64(42);
        RecordBuffer second = RecordBuffer.local();
        assertSame(first, second);
        assertEquals(0, second.size());
    }

    @Test
    void localIsPerThread() throws Exception {
        final AtomicReference<RecordBuffer> other = new AtomicReference<RecordBuffer>();
        Thread thread = new Thread(() -> other.set(RecordBuffer.local()));
        thread.start();
        thread.join(5000);
        assertNotSame(RecordBuffer.local(), other.get());
    }

    @Test
    void localDropsABufferThatGrewBeyondOneMebibyte() throws Exception {
        onFreshThread(() -> {
            RecordBuffer.local().raw(new byte[600 * 1024], 0, 600 * 1024);
            // 1 MiB exactly is still kept.
            assertEquals(1 << 20, RecordBuffer.local().capacity());

            RecordBuffer.local().raw(new byte[(1 << 20) + 1], 0, (1 << 20) + 1);
            assertEquals(512, RecordBuffer.local().capacity());
        });
    }
}
