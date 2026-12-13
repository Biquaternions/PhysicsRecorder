package me.biquaternions.physicsrecorder.ui;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class HudFormatTest {

    private static final long SECOND = 1000000000L;
    private static final long MIB = 1024L * 1024L;

    @Test
    void theLineOfTheSpecification() {
        long elapsed = (12 * 60 + 31) * SECOND + 999999999L;
        assertEquals("● REC 00:12:31  q=12  drop=0  4.2 MB",
                HudFormat.line(false, elapsed, 12, 0, (long) (4.2 * MIB)));
        assertEquals("● ERR 00:00:00  q=0  drop=7  0.0 MB",
                HudFormat.line(true, 0, 0, 7, 0));
    }

    @Test
    void duration() {
        assertEquals("00:00:00", HudFormat.duration(0));
        assertEquals("00:00:00", HudFormat.duration(-5 * SECOND));
        assertEquals("00:00:59", HudFormat.duration(59 * SECOND + SECOND - 1));
        assertEquals("00:01:00", HudFormat.duration(60 * SECOND));
        assertEquals("01:00:00", HudFormat.duration(3600 * SECOND));
        assertEquals("99:59:59", HudFormat.duration((100 * 3600 - 1) * SECOND));
        assertEquals("100:00:00", HudFormat.duration(100 * 3600 * SECOND));
    }

    @Test
    void size() {
        assertEquals("0.0 MB", HudFormat.size(0));
        assertEquals("0.0 MB", HudFormat.size(-1));
        // 0.05 MiB is 52428.8 bytes.
        assertEquals("0.0 MB", HudFormat.size(52428));
        assertEquals("0.1 MB", HudFormat.size(52429));
        assertEquals("1.0 MB", HudFormat.size(MIB));
        assertEquals("1.5 MB", HudFormat.size(MIB + MIB / 2));
        assertEquals("512.0 MB", HudFormat.size(512 * MIB));
        assertEquals("10240.0 MB", HudFormat.size(10240 * MIB));
    }
}
