package me.biquaternions.physicsrecorder.auto;

/**
 * Whether the mouse look is to be ignored: true only while a run with {@code aim=lock} or
 * {@code aim=offset} is active, set by {@link AutoInput}. Read by the renderer Mixin every frame.
 * With automated inputs disabled nothing ever sets it.
 */
public final class MouseLock {

    private static volatile boolean locked;

    private MouseLock() {
    }

    public static boolean isLocked() {
        return locked;
    }

    static void set(boolean value) {
        locked = value;
    }
}
