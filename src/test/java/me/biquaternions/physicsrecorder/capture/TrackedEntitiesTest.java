package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Random;
import java.util.Set;
import org.junit.jupiter.api.Test;

class TrackedEntitiesTest {

    @Test
    void addRemoveContains() {
        TrackedEntities set = new TrackedEntities();
        assertEquals(0, set.size());
        assertFalse(set.contains(0));
        assertFalse(set.remove(0));

        assertTrue(set.add(0));
        assertTrue(set.add(-1));
        assertTrue(set.add(Integer.MIN_VALUE));
        assertTrue(set.add(Integer.MAX_VALUE));
        assertFalse(set.add(0));
        assertEquals(4, set.size());
        assertTrue(set.contains(0));
        assertTrue(set.contains(-1));
        assertTrue(set.contains(Integer.MIN_VALUE));
        assertTrue(set.contains(Integer.MAX_VALUE));
        assertFalse(set.contains(1));

        assertTrue(set.remove(0));
        assertFalse(set.remove(0));
        assertFalse(set.contains(0));
        assertEquals(3, set.size());
    }

    @Test
    void clearEmptiesTheSetAndItStaysUsable() {
        TrackedEntities set = new TrackedEntities();
        for (int id = 0; id < 1000; id++) {
            set.add(id);
        }
        set.clear();
        assertEquals(0, set.size());
        for (int id = 0; id < 1000; id++) {
            assertFalse(set.contains(id));
        }
        assertTrue(set.add(7));
        assertTrue(set.contains(7));
        assertEquals(1, set.size());
    }

    @Test
    void growsBeyondTheInitialCapacity() {
        TrackedEntities set = new TrackedEntities();
        int initial = set.capacity();
        for (int id = 0; id < 10 * initial; id++) {
            assertTrue(set.add(id * 31));
        }
        assertEquals(10 * initial, set.size());
        assertTrue(set.capacity() >= 2 * set.size());
        for (int id = 0; id < 10 * initial; id++) {
            assertTrue(set.contains(id * 31));
        }
        assertFalse(set.contains(1));
    }

    /** Ids that start their probe at the same slot of a table of the initial capacity. */
    private static List<Integer> idsWithTheSameHome(int count) {
        int mask = new TrackedEntities().capacity() - 1;
        int home = TrackedEntities.home(1, mask);
        List<Integer> ids = new ArrayList<Integer>();
        for (int id = 1; ids.size() < count; id++) {
            if (TrackedEntities.home(id, mask) == home) {
                ids.add(id);
            }
        }
        return ids;
    }

    @Test
    void removingFromTheMiddleOfAProbeRunKeepsTheRestReachable() {
        // Few enough that the table does not grow: all of them are one run.
        List<Integer> ids = idsWithTheSameHome(12);
        for (int removed = 0; removed < ids.size(); removed++) {
            TrackedEntities set = new TrackedEntities();
            for (int id : ids) {
                set.add(id);
            }
            assertTrue(set.remove(ids.get(removed)));
            for (int i = 0; i < ids.size(); i++) {
                assertEquals(i != removed, set.contains(ids.get(i)), "after removing #" + removed);
            }
            assertEquals(ids.size() - 1, set.size());
        }
    }

    @Test
    void randomOperationsMatchHashSet() {
        Random random = new Random(20261212);
        List<Integer> colliding = idsWithTheSameHome(24);
        TrackedEntities set = new TrackedEntities();
        Set<Integer> expected = new HashSet<Integer>();
        for (int op = 0; op < 300000; op++) {
            int id;
            int kind = random.nextInt(4);
            if (kind == 0) {
                id = colliding.get(random.nextInt(colliding.size()));
            } else if (kind == 1) {
                // A dense range, like the ids of one server.
                id = 1000 + random.nextInt(400);
            } else if (kind == 2) {
                // Multiples of a power of two: the same low bits.
                id = random.nextInt(200) << 12;
            } else {
                id = random.nextInt();
            }
            int action = random.nextInt(100);
            if (action < 45) {
                assertEquals(expected.add(id), set.add(id));
            } else if (action < 85) {
                assertEquals(expected.remove(id), set.remove(id));
            } else if (action < 99 || expected.size() < 2000) {
                assertEquals(expected.contains(id), set.contains(id));
            } else {
                set.clear();
                expected.clear();
            }
            assertEquals(expected.size(), set.size());
        }
        for (int id : expected) {
            assertTrue(set.contains(id));
        }
        for (int id : colliding) {
            assertEquals(expected.contains(id), set.contains(id));
        }
    }
}
