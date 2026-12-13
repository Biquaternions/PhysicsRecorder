package me.biquaternions.physicsrecorder.auto;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.List;
import me.biquaternions.physicsrecorder.auto.AutoInputConfig.Aim;
import me.biquaternions.physicsrecorder.auto.AutoInputConfig.Sprint;
import org.junit.jupiter.api.Test;

class AutoRunTest {

    /** One tick of a run as AutoInput applies it. */
    private static final class Step {
        final int tick;
        final int click;
        final List<String> changes = new ArrayList<String>();

        Step(int tick, int click) {
            this.tick = tick;
            this.click = click;
        }
    }

    // Runs to completion like AutoInput.tickStart and returns every tick before completion.
    private static List<Step> simulate(AutoRun run) {
        List<Step> steps = new ArrayList<Step>();
        for (int guard = 0; guard < 100000; guard++) {
            run.advance();
            if (run.completed()) {
                return steps;
            }
            int next = run.nextClick();
            Step step = new Step(run.tick(), 0);
            for (int key = 0; key < AutoRun.KEY_COUNT; key++) {
                int change = run.change(key);
                if (change != AutoRun.NO_CHANGE) {
                    step.changes.add((key == AutoRun.FORWARD ? "forward" : "sprint")
                            + (change == AutoRun.PRESSED ? "+"
                                    : change == AutoRun.RELEASED ? "-" : "~") + next);
                }
            }
            int click = run.clickNow();
            if (click > 0) {
                run.clickDone();
            }
            Step withClick = new Step(step.tick, click);
            withClick.changes.addAll(step.changes);
            steps.add(withClick);
        }
        throw new AssertionError("the run never completed");
    }

    private static List<Integer> clickTicks(List<Step> steps) {
        List<Integer> ticks = new ArrayList<Integer>();
        for (Step step : steps) {
            if (step.click > 0) {
                assertEquals(ticks.size() + 1, step.click);
                ticks.add(step.tick);
            }
        }
        return ticks;
    }

    @Test
    void nClicksAtCadenceCAreExactlyNClicksCTicksApart() throws Exception {
        int[][] cases = {{1, 1, 0}, {5, 20, 20}, {7, 3, 2}, {10, 12, 1}, {3, 1, 5}, {100, 11, 40},
                {9, 4, 2}, {6, 12, 20}};
        int resetCases = 0;
        for (int[] c : cases) for (Sprint sprint : Sprint.values()) {
            if (sprint == Sprint.RESET && (c[1] < 4 || c[2] < 2)) {
                continue;
            }
            resetCases += sprint == Sprint.RESET ? 1 : 0;
            AutoRun run = new AutoRun(new AutoInputConfig(c[0], c[1], c[2], Aim.KEEP, 0,
                    sprint));
            List<Integer> ticks = clickTicks(simulate(run));
            assertEquals(c[0], ticks.size());
            assertEquals(c[0], run.clicksDone());
            assertEquals(c[2], (int) ticks.get(0));
            for (int i = 1; i < ticks.size(); i++) {
                assertEquals(c[1], ticks.get(i) - ticks.get(i - 1));
            }
            // Completes at the tick after the last click.
            assertEquals(ticks.get(ticks.size() - 1) + 1, run.tick());
            assertTrue(run.completed());
        }
        assertEquals(4, resetCases);
    }

    // The changes and clicks of a run, one "tick[changes]clickN" entry per tick with any.
    private static String log(List<Step> steps) {
        StringBuilder log = new StringBuilder();
        for (Step step : steps) {
            if (!step.changes.isEmpty() || step.click > 0) {
                log.append(step.tick).append(step.changes)
                        .append(step.click > 0 ? "click" + step.click : "").append(' ');
            }
        }
        return log.toString();
    }

    @Test
    void sprintOffHoldsTheSprintKeyUpAndHoldHoldsItDown() throws Exception {
        AutoRun off = new AutoRun(new AutoInputConfig(2, 5, 1, Aim.KEEP, 0, Sprint.OFF));
        List<Step> steps = simulate(off);
        assertEquals("0[sprint-1] 1[]click1 6[]click2 ", log(steps));
        assertTrue(off.asserts(AutoRun.SPRINT));
        assertFalse(off.holdsDown(AutoRun.SPRINT));
        assertFalse(off.asserts(AutoRun.FORWARD));
        AutoRun hold = new AutoRun(new AutoInputConfig(2, 5, 1, Aim.KEEP, 0, Sprint.HOLD));
        assertEquals("0[sprint+1] 1[]click1 6[]click2 ", log(simulate(hold)));
        assertTrue(hold.holdsDown(AutoRun.SPRINT));
        assertFalse(hold.drives(AutoRun.FORWARD));
        assertFalse(hold.asserts(AutoRun.FORWARD));
        // At the end AutoInput returns every key the run still asserts.
        hold.returned(AutoRun.SPRINT);
        assertFalse(hold.asserts(AutoRun.SPRINT));
        assertFalse(hold.holdsDown(AutoRun.SPRINT));
    }

    @Test
    void sprintResetDrivesForwardAndSprintOnlyAroundEachClick() throws Exception {
        AutoInputConfig config = new AutoInputConfig(3, 6, 4, Aim.LOCK, 0, Sprint.RESET);
        AutoRun run = new AutoRun(config);
        List<Step> steps = simulate(run);
        assertEquals(java.util.Arrays.asList(4, 10, 16), clickTicks(steps));
        // Per click c: up at c-2, down at c-1, still down at c, returned to the user at c+1
        // ("~", with the next click's number). Nothing in between: the keys follow the user.
        // The last click's return is AutoInput's, at the run's end (tick 17).
        assertEquals("2[forward-1, sprint-1] 3[forward+1, sprint+1] 4[]click1 "
                + "5[forward~2, sprint~2] "
                + "8[forward-2, sprint-2] 9[forward+2, sprint+2] 10[]click2 "
                + "11[forward~3, sprint~3] "
                + "14[forward-3, sprint-3] 15[forward+3, sprint+3] 16[]click3 ",
                log(steps));
        assertTrue(run.holdsDown(AutoRun.FORWARD));
        assertTrue(run.holdsDown(AutoRun.SPRINT));
        for (Step step : steps) {
            int t = step.tick;
            boolean inWindow = (t >= 2 && t <= 4) || (t >= 8 && t <= 10) || (t >= 14 && t <= 16);
            for (int key = 0; key < AutoRun.KEY_COUNT; key++) {
                assertEquals(inWindow, AutoRun.wanted(config, key, t) != AutoRun.USER,
                        "tick " + t);
            }
        }
    }

    @Test
    void resetWithTheSmallestStartAndCadence() throws Exception {
        AutoInputConfig config = new AutoInputConfig(3, 4, 2, Aim.KEEP, 0, Sprint.RESET);
        StringBuilder log = new StringBuilder();
        for (Step step : simulate(new AutoRun(config))) {
            log.append(step.tick).append(step.changes).append(step.click).append(' ');
        }
        // The return after one click and the release before the next are in adjacent ticks.
        assertEquals("0[forward-1, sprint-1]0 1[forward+1, sprint+1]0 2[]1 "
                + "3[forward~2, sprint~2]0 "
                + "4[forward-2, sprint-2]0 5[forward+2, sprint+2]0 6[]2 "
                + "7[forward~3, sprint~3]0 "
                + "8[forward-3, sprint-3]0 9[forward+3, sprint+3]0 10[]3 ", log.toString());
    }

    @Test
    void scheduleFunctions() throws Exception {
        AutoInputConfig config = new AutoInputConfig(3, 10, 5, Aim.KEEP, 0, Sprint.RESET);
        assertEquals(0, AutoRun.clickAt(config, 4));
        assertEquals(1, AutoRun.clickAt(config, 5));
        assertEquals(0, AutoRun.clickAt(config, 6));
        assertEquals(3, AutoRun.clickAt(config, 25));
        assertEquals(0, AutoRun.clickAt(config, 35));
        assertEquals(1, AutoRun.nextClickAt(config, 0));
        assertEquals(1, AutoRun.nextClickAt(config, 5));
        assertEquals(2, AutoRun.nextClickAt(config, 6));
        assertEquals(2, AutoRun.nextClickAt(config, 15));
        assertEquals(3, AutoRun.nextClickAt(config, 16));
        assertEquals(4, AutoRun.nextClickAt(config, 26));
        assertEquals(4, AutoRun.nextClickAt(config, 1000));
        assertEquals(AutoRun.USER, AutoRun.wanted(config, AutoRun.FORWARD, 2));
        assertEquals(AutoRun.RELEASED, AutoRun.wanted(config, AutoRun.FORWARD, 3));
        assertEquals(AutoRun.PRESSED, AutoRun.wanted(config, AutoRun.FORWARD, 4));
        assertEquals(AutoRun.PRESSED, AutoRun.wanted(config, AutoRun.FORWARD, 5));
        assertEquals(AutoRun.USER, AutoRun.wanted(config, AutoRun.FORWARD, 6));
        assertEquals(AutoRun.USER, AutoRun.wanted(config, AutoRun.SPRINT, 12));
        assertEquals(AutoRun.RELEASED, AutoRun.wanted(config, AutoRun.SPRINT, 13));
        assertEquals(AutoRun.PRESSED, AutoRun.wanted(config, AutoRun.SPRINT, 14));
        assertEquals(AutoRun.PRESSED, AutoRun.wanted(config, AutoRun.SPRINT, 25));
        assertEquals(AutoRun.USER, AutoRun.wanted(config, AutoRun.SPRINT, 26));
        AutoInputConfig hold = new AutoInputConfig(3, 10, 5, Aim.KEEP, 0, Sprint.HOLD);
        assertEquals(AutoRun.USER, AutoRun.wanted(hold, AutoRun.FORWARD, 5));
        assertEquals(AutoRun.PRESSED, AutoRun.wanted(hold, AutoRun.SPRINT, 0));
    }

    @Test
    void aKeyNotDrivenNeverChanges() throws Exception {
        AutoRun run = new AutoRun(new AutoInputConfig(1, 1, 0, Aim.KEEP, 0, Sprint.HOLD));
        run.advance();
        assertEquals(AutoRun.NO_CHANGE, run.change(AutoRun.FORWARD));
        assertEquals(AutoRun.PRESSED, run.change(AutoRun.SPRINT));
        assertEquals(AutoRun.NO_CHANGE, run.change(AutoRun.SPRINT));
    }
}
