package me.biquaternions.physicsrecorder.capture;

import java.util.Arrays;

/**
 * A set of entity ids that does not box them: open addressing with linear probing.
 *
 * <p>Not thread-safe. Each connection has one, used by its network thread only.
 */
public final class TrackedEntities {

    private static final int INITIAL_CAPACITY = 64;

    // The capacity is a power of two and at least twice the size, so a probe always ends.
    private int[] keys = new int[INITIAL_CAPACITY];
    private boolean[] used = new boolean[INITIAL_CAPACITY];
    private int size;

    /** Returns true if the id was not in the set before. */
    public boolean add(int id) {
        int mask = keys.length - 1;
        int i = home(id, mask);
        while (used[i]) {
            if (keys[i] == id) {
                return false;
            }
            i = (i + 1) & mask;
        }
        keys[i] = id;
        used[i] = true;
        if (++size * 2 > keys.length) {
            grow();
        }
        return true;
    }

    /** Returns true if the id was in the set. */
    public boolean remove(int id) {
        int mask = keys.length - 1;
        int hole = home(id, mask);
        for (;;) {
            if (!used[hole]) {
                return false;
            }
            if (keys[hole] == id) {
                break;
            }
            hole = (hole + 1) & mask;
        }
        // Backward-shift deletion: every later entry of the run that may be reached through the
        // hole moves into it, so no lookup stops early at an empty slot.
        int i = hole;
        for (;;) {
            i = (i + 1) & mask;
            if (!used[i]) {
                break;
            }
            int distanceFromHome = (i - home(keys[i], mask)) & mask;
            int distanceFromHole = (i - hole) & mask;
            if (distanceFromHome >= distanceFromHole) {
                keys[hole] = keys[i];
                hole = i;
            }
        }
        used[hole] = false;
        size--;
        return true;
    }

    public boolean contains(int id) {
        int mask = keys.length - 1;
        int i = home(id, mask);
        while (used[i]) {
            if (keys[i] == id) {
                return true;
            }
            i = (i + 1) & mask;
        }
        return false;
    }

    /** Removes every id. The capacity is kept. */
    public void clear() {
        Arrays.fill(used, false);
        size = 0;
    }

    public int size() {
        return size;
    }

    /** The slot where the probe for {@code id} starts in a table with {@code mask + 1} slots. */
    static int home(int id, int mask) {
        // Entity ids are consecutive numbers; the multiplication spreads them over the table.
        int h = id * 0x9E3779B9;
        return (h ^ (h >>> 16)) & mask;
    }

    int capacity() {
        return keys.length;
    }

    private void grow() {
        int[] oldKeys = keys;
        boolean[] oldUsed = used;
        int capacity = oldKeys.length * 2;
        int mask = capacity - 1;
        keys = new int[capacity];
        used = new boolean[capacity];
        for (int old = 0; old < oldKeys.length; old++) {
            if (oldUsed[old]) {
                int i = home(oldKeys[old], mask);
                while (used[i]) {
                    i = (i + 1) & mask;
                }
                keys[i] = oldKeys[old];
                used[i] = true;
            }
        }
    }
}
