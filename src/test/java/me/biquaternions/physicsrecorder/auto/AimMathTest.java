package me.biquaternions.physicsrecorder.auto;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class AimMathTest {

    @Test
    void yawFollowsTheGameConvention() {
        // Yaw 0 looks toward +Z, 90 toward -X, -90 (= 270) toward +X, 180 toward -Z.
        assertEquals(0.0F, AimMath.yaw(0, 1), 1e-4);
        assertEquals(90.0F, AimMath.yaw(-1, 0), 1e-4);
        assertEquals(-90.0F, AimMath.yaw(1, 0), 1e-4);
        assertEquals(180.0F, AimMath.wrap180(AimMath.yaw(0, -1)) + 360.0F, 1e-4);
    }

    @Test
    void pitchIsPositiveDownward() {
        assertEquals(0.0F, AimMath.pitch(3, 0, 0), 1e-4);
        assertEquals(45.0F, AimMath.pitch(0, -1, 1), 1e-4);
        assertEquals(-45.0F, AimMath.pitch(1, 1, 0), 1e-4);
        assertEquals(90.0F, AimMath.pitch(0, -1, 0), 1e-4);
    }

    @Test
    void wrapIsMathHelperWrapAngleTo180() {
        assertEquals(0.0F, AimMath.wrap180(360.0F));
        assertEquals(-180.0F, AimMath.wrap180(180.0F));
        assertEquals(-180.0F, AimMath.wrap180(-180.0F));
        assertEquals(179.0F, AimMath.wrap180(-181.0F));
        assertEquals(-170.0F, AimMath.wrap180(190.0F));
        assertEquals(10.0F, AimMath.wrap180(-710.0F));
    }

    @Test
    void continuousYawStaysNearTheCurrentOne() {
        assertEquals(725.0F, AimMath.continuous(720.0F, 5.0F), 1e-3);
        assertEquals(-365.0F, AimMath.continuous(-350.0F, -5.0F), 1e-3);
        assertEquals(350.0F, AimMath.continuous(10.0F, -10.0F) + 360.0F, 1e-3);
        assertEquals(90.0F, AimMath.continuous(80.0F, 90.0F), 1e-3);
    }
}
