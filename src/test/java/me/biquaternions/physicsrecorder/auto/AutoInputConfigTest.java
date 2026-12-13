package me.biquaternions.physicsrecorder.auto;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import me.biquaternions.physicsrecorder.auto.AutoInputConfig.Aim;
import me.biquaternions.physicsrecorder.auto.AutoInputConfig.Sprint;
import org.junit.jupiter.api.Test;

class AutoInputConfigTest {

    private static AutoInputConfig parse(String words) throws Exception {
        return AutoInputConfig.parse(words.split(" "));
    }

    private static void assertInvalid(String words, String problem) {
        AutoInputConfig.InvalidException e = assertThrows(AutoInputConfig.InvalidException.class,
                () -> parse(words));
        assertTrue(e.getMessage().contains(problem), e.getMessage());
    }

    @Test
    void defaults() throws Exception {
        AutoInputConfig config = parse("5 20");
        assertEquals(5, config.count);
        assertEquals(20, config.cadenceTicks);
        assertEquals(AutoInputConfig.DEFAULT_START, config.startTicks);
        assertEquals(Aim.KEEP, config.aim);
        assertEquals(0.0F, config.aimOffsetDeg);
        assertEquals(Sprint.OFF, config.sprint);
        assertEquals(0, config.resetLeadTicks);
        assertEquals("5 clicks every 20 ticks, aim=keep, sprint=off, start=20", config.describe());
    }

    @Test
    void everyOption() throws Exception {
        AutoInputConfig config = parse("10  12 AIM=Offset:-22.5 sprint=reset start=2");
        assertEquals(10, config.count);
        assertEquals(12, config.cadenceTicks);
        assertEquals(Aim.OFFSET, config.aim);
        assertEquals(-22.5F, config.aimOffsetDeg);
        assertEquals(Sprint.RESET, config.sprint);
        assertEquals(AutoInputConfig.RESET_LEAD_TICKS, config.resetLeadTicks);
        assertEquals(2, config.resetLeadTicks);
        assertEquals(2, config.startTicks);
        assertEquals(Aim.LOCK, parse("1 1 aim=lock start=1").aim);
        assertEquals(Sprint.HOLD, parse("1 1 sprint=hold").sprint);
        assertEquals(0, parse("1 1 start=0").startTicks);
        assertEquals(180.0F, parse("1 1 aim=offset:180").aimOffsetDeg);
    }

    @Test
    void clickTicks() throws Exception {
        AutoInputConfig config = parse("4 7 start=3");
        assertEquals(3, config.clickTick(1));
        assertEquals(10, config.clickTick(2));
        assertEquals(24, config.lastClickTick());
    }

    @Test
    void invalid() throws Exception {
        assertInvalid("", "count and cadenceTicks are needed");
        assertInvalid("5", "count and cadenceTicks are needed");
        assertInvalid("5 x", "cadenceTicks must be a whole number");
        assertInvalid("5 20 30", "unexpected 30");
        assertInvalid("aim=lock 5 20", "come first");
        assertInvalid("0 20", "count must be 1 to 10000");
        assertInvalid("10001 20", "count must be 1 to 10000");
        assertInvalid("5 0", "cadenceTicks must be 1 to 12000");
        assertInvalid("5 12001", "cadenceTicks must be 1 to 12000");
        assertInvalid("5 20 start=-1", "start must be 0 to 12000");
        assertInvalid("5 20 aim=near", "aim must be keep, lock or offset:<deg>");
        assertInvalid("5 20 aim=offset:abc", "offset must be a number");
        assertInvalid("5 20 aim=offset:NaN", "offset must be a number");
        assertInvalid("5 20 aim=offset:180.5", "-180 to 180");
        assertInvalid("5 20 sprint=fast", "sprint must be off, hold or reset");
        assertInvalid("5 20 sprint=off sprint=hold", "sprint given twice");
        assertInvalid("5 20 aim=lock aim=keep", "aim given twice");
        assertInvalid("5 20 start=1 start=2", "start given twice");
        assertInvalid("5 20 speed=2", "unknown option speed=2");
        assertInvalid("5 20 aim=lock start=0", "needs start=1 or more");
        assertInvalid("5 20 aim=offset:10 start=0", "needs start=1 or more");
        assertInvalid("5 2 sprint=reset", "needs cadenceTicks 4 or more");
        assertInvalid("5 3 sprint=reset", "needs cadenceTicks 4 or more");
        assertEquals(4, parse("5 4 sprint=reset start=2").cadenceTicks);
        assertInvalid("5 20 sprint=reset start=1", "needs start=2 or more");
    }

    @Test
    void offsetIsZeroUnlessTheAimIsOffset() throws Exception {
        assertEquals(0.0F, new AutoInputConfig(1, 1, 1, Aim.LOCK, 30.0F, Sprint.OFF).aimOffsetDeg);
        assertEquals(30.0F,
                new AutoInputConfig(1, 1, 1, Aim.OFFSET, 30.0F, Sprint.OFF).aimOffsetDeg);
    }
}
