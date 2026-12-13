package me.biquaternions.physicsrecorder.auto;

/**
 * The angles of {@code aim=lock|offset}, without the game. Angles are in degrees as the game
 * holds them: yaw 0 looks toward +Z, 90 toward -X; pitch is positive downward.
 */
public final class AimMath {

    private AimMath() {
    }

    /** Yaw that looks along the horizontal direction ({@code dx}, {@code dz}). */
    public static float yaw(double dx, double dz) {
        return (float) (Math.atan2(dz, dx) * 180.0 / Math.PI) - 90.0F;
    }

    /** Pitch that looks along ({@code dx}, {@code dy}, {@code dz}); between -90 and 90. */
    public static float pitch(double dx, double dy, double dz) {
        return (float) -(Math.atan2(dy, Math.sqrt(dx * dx + dz * dz)) * 180.0 / Math.PI);
    }

    /** {@code MathHelper.wrapAngleTo180_float}: the angle in [-180, 180). */
    public static float wrap180(float degrees) {
        float value = degrees % 360.0F;
        if (value >= 180.0F) {
            value -= 360.0F;
        }
        if (value < -180.0F) {
            value += 360.0F;
        }
        return value;
    }

    /**
     * The yaw equal to {@code target} modulo 360 that is nearest to {@code current}: the game does
     * not wrap the yaw, and a jump of 360 degrees would show in the interpolation.
     */
    public static float continuous(float current, float target) {
        return current + wrap180(target - current);
    }
}
