package me.biquaternions.physicsrecorder.auto;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.List;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** The gate in front of the runtime: with autoInput off nothing is registered or started. */
class AutoInputGateTest {

    private final List<String> calls = new ArrayList<String>();
    private final List<Boolean> writes = new ArrayList<Boolean>();
    private CaptureConfig config;
    private boolean active;

    private final AutoInputGate.Runtime runtime = new AutoInputGate.Runtime() {
        @Override
        public void register() {
            calls.add("register");
        }

        @Override
        public void unregister() {
            calls.add("unregister");
            active = false;
        }

        @Override
        public String start(AutoInputConfig run) {
            calls.add("start " + run.count);
            active = true;
            return null;
        }

        @Override
        public boolean stop(String reason) {
            calls.add("stop " + reason);
            boolean was = active;
            active = false;
            return was;
        }

        @Override
        public boolean isActive() {
            return active;
        }

        @Override
        public int clicksDone() {
            return 1;
        }

        @Override
        public int count() {
            return 4;
        }
    };

    private AutoInputGate gate;

    @BeforeEach
    void setUp() {
        config = new CaptureConfig();
        gate = new AutoInputGate(config, writes::add, runtime);
    }

    private static AutoInputConfig run(int count) throws Exception {
        return new AutoInputConfig(count, 20, 20, AutoInputConfig.Aim.KEEP, 0,
                AutoInputConfig.Sprint.OFF);
    }

    @Test
    void offByDefaultNothingIsRegisteredAndRunsAreRefused() throws Exception {
        assertFalse(config.autoInput);
        gate.startup();
        assertFalse(gate.isRegistered());
        AutoInputGate.Result result = gate.run(run(3));
        assertTrue(result.error);
        assertTrue(result.lines.get(0).startsWith("Automated inputs are disabled"));
        assertFalse(gate.stop().error);
        assertNull(gate.hud());
        // The runtime was never touched: no listener registered, no input possible.
        assertTrue(calls.isEmpty(), calls.toString());
        assertTrue(writes.isEmpty());
    }

    @Test
    void disableWhileOffChangesNothing() {
        AutoInputGate.Result result = gate.disable();
        assertEquals("Automated inputs are already disabled.", result.lines.get(0));
        assertTrue(calls.isEmpty());
        assertTrue(writes.isEmpty());
    }

    @Test
    void theConfigurationSwitchAloneIsNotEnoughWithoutRegistration() throws Exception {
        // autoInput set behind the gate's back (not through startup or enable): still refused.
        config.autoInput = true;
        assertTrue(gate.run(run(3)).error);
        assertTrue(calls.isEmpty());
    }

    @Test
    void startupRegistersWhenTheFileSaysSo() throws Exception {
        config.autoInput = true;
        gate.startup();
        gate.startup();
        assertTrue(gate.isRegistered());
        assertEquals("[register]", calls.toString());
        AutoInputGate.Result result = gate.run(run(4));
        assertFalse(result.error);
        // First use of this game start: the notice comes with the run.
        assertTrue(result.lines.containsAll(AutoInputGate.NOTICE));
        assertEquals("AUTO 1/4", gate.hud());
    }

    @Test
    void enableRegistersOnceAndDisableStopsAndUnregisters() throws Exception {
        AutoInputGate.Result enabled = gate.enable();
        assertFalse(enabled.error);
        assertTrue(enabled.lines.containsAll(AutoInputGate.NOTICE));
        assertTrue(config.autoInput);
        assertEquals("[true]", writes.toString());
        AutoInputGate.Result again = gate.enable();
        assertEquals("Automated inputs are already enabled.", again.lines.get(0));
        assertFalse(again.lines.containsAll(AutoInputGate.NOTICE));
        assertEquals("[register]", calls.toString());

        assertFalse(gate.run(run(2)).error);
        assertEquals("AUTO 1/4", gate.hud());
        AutoInputGate.Result disabled = gate.disable();
        assertEquals("Automated run stopped. Automated inputs disabled (autoInput=false saved).",
                disabled.lines.get(0));
        assertEquals("[register, start 2, unregister]", calls.toString());
        assertFalse(gate.isRegistered());
        assertFalse(config.autoInput);
        assertEquals("[true, false]", writes.toString());
        assertTrue(gate.run(run(2)).error);
        assertNull(gate.hud());
        assertEquals(3, calls.size());
    }

    @Test
    void stopEndsTheRunWithReasonStopped() throws Exception {
        gate.enable();
        assertEquals("No automated run is active.", gate.stop().lines.get(0));
        gate.run(run(1));
        assertEquals("Automated run stopped.", gate.stop().lines.get(0));
        assertTrue(calls.contains("stop " + AutoInputGate.END_STOPPED));
    }
}
