package me.biquaternions.physicsrecorder.selftest;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import me.biquaternions.physicsrecorder.PhysicsRecorder;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.ui.ChatOutput;
import me.biquaternions.physicsrecorder.ui.RecorderUi;
import net.minecraft.client.Minecraft;
import net.minecraft.client.settings.KeyBinding;
import net.minecraft.launchwrapper.Launch;
import net.minecraftforge.client.ClientCommandHandler;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.common.eventhandler.EventPriority;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;
import org.lwjgl.input.Keyboard;

/**
 * Runs the commands and the toggle key of the recorder through the game's own paths, for the live
 * test of the lifecycle. Development only, like {@link CombatDriver}: nothing happens outside the
 * deobfuscated development environment.
 *
 * <ul>
 *   <li>{@code -Dprc.selfTest.lifecycle=true} ({@code ./gradlew runClient -PprcLifecycleTest})
 *       arms the script. It starts {@value #WAIT_TICKS} ticks after a recording runs in a world
 *       with no screen open, and runs {@code /prc status}, {@code mark hello world},
 *       {@code scenario s1}, {@code stop}, waits 40 ticks, {@code status}, {@code start}, waits
 *       60 ticks, presses the toggle key twice (stop, start), then {@code everything on} and
 *       {@code everything off}. Commands go through {@link ClientCommandHandler#executeCommand},
 *       key presses through {@link KeyBinding#onTick}; an unbound toggle key is bound to a free
 *       key for the run and restored afterwards (not saved). One log line per step,
 *       {@code lifecycle: <step> ...} with the state after it and the chat lines it printed,
 *       and at the end {@code lifecycle self-test finished}.</li>
 *   <li>{@code -Dprc.selfTest.rotateBytes=<n>} ({@code -PprcRotateBytes=<n>}) sets the rotation
 *       limit to {@code n} bytes for this run, in place of the configured size.</li>
 * </ul>
 */
public final class LifecycleDriver {

    public static final String PROPERTY = "prc.selfTest.lifecycle";
    public static final String ROTATE_PROPERTY = "prc.selfTest.rotateBytes";

    private static final int WAIT_TICKS = 40;

    private static final int[] FREE_KEY_CANDIDATES = {Keyboard.KEY_F19, Keyboard.KEY_F18,
            Keyboard.KEY_F17, Keyboard.KEY_F16, Keyboard.KEY_F15, Keyboard.KEY_F14,
            Keyboard.KEY_F13};

    private enum Expect {
        ANY, RECORDING, IDLE, EVERYTHING_ON, EVERYTHING_OFF
    }

    private static final class Step {
        final int at;
        final String command;
        final String name;
        final Expect expect;

        Step(int at, String command, String name, Expect expect) {
            this.at = at;
            this.command = command;
            this.name = name;
            this.expect = expect;
        }
    }

    private static final Step[] STEPS = {
        command(0, "/prc status", Expect.RECORDING),
        command(2, "/prc mark hello world", Expect.RECORDING),
        command(4, "/prc scenario s1", Expect.RECORDING),
        command(6, "/prc stop", Expect.IDLE),
        command(46, "/prc status", Expect.IDLE),
        command(48, "/prc start", Expect.RECORDING),
        new Step(108, null, "toggle key (stops)", Expect.IDLE),
        new Step(112, null, "toggle key (starts)", Expect.RECORDING),
        command(116, "/prc everything on", Expect.EVERYTHING_ON),
        command(118, "/prc everything off", Expect.EVERYTHING_OFF),
    };
    private static final int FINISH = 122;

    private final Minecraft mc = Minecraft.getMinecraft();
    private final CaptureController controller;
    private final List<String> chat = new ArrayList<String>();

    private boolean finished;
    private int waited;
    private int step = -1;
    private int next;
    private Step pending;
    private int unexpected;
    private KeyBinding toggle;
    private int savedToggleCode;

    private LifecycleDriver(CaptureController controller) {
        this.controller = controller;
    }

    private static Step command(int at, String command, Expect expect) {
        return new Step(at, command, command, expect);
    }

    /** Applies the rotation override and arms the script, as the system properties say. */
    public static void install(CaptureController controller) {
        Object deobfuscated = Launch.blackboard != null
                ? Launch.blackboard.get("fml.deobfuscatedEnvironment") : null;
        if (!Boolean.TRUE.equals(deobfuscated)) {
            PhysicsRecorder.LOGGER.warn("[PhysicsRecorder] lifecycle: {} and {} ignored outside "
                    + "the development environment", PROPERTY, ROTATE_PROPERTY);
            return;
        }
        String rotate = System.getProperty(ROTATE_PROPERTY);
        if (rotate != null) {
            try {
                long bytes = Long.parseLong(rotate.trim());
                controller.config().rotateBytes = bytes;
                PhysicsRecorder.LOGGER.info("[PhysicsRecorder] lifecycle: rotation at {} bytes",
                        bytes);
            } catch (NumberFormatException e) {
                PhysicsRecorder.LOGGER.warn("[PhysicsRecorder] lifecycle: {}={} is not a number",
                        ROTATE_PROPERTY, rotate);
            }
        }
        if (Boolean.getBoolean(PROPERTY)) {
            MinecraftForge.EVENT_BUS.register(new LifecycleDriver(controller));
            PhysicsRecorder.LOGGER.info("[PhysicsRecorder] lifecycle: driver armed");
        }
    }

    // After the recorder's own tick handler, like the combat driver.
    @SubscribeEvent(priority = EventPriority.LOW)
    public void onClientTick(TickEvent.ClientTickEvent event) {
        if (finished || event.phase != TickEvent.Phase.START) {
            return;
        }
        try {
            if (step < 0) {
                awaitStart();
            } else {
                runStep();
            }
        } catch (Throwable t) {
            abort("error: " + t, t);
        }
    }

    private void awaitStart() {
        boolean ready = controller.isRecording() && mc.theWorld != null && mc.thePlayer != null
                && mc.currentScreen == null;
        waited = ready ? waited + 1 : 0;
        if (waited < WAIT_TICKS) {
            return;
        }
        RecorderUi ui = RecorderUi.installed();
        if (ui == null) {
            abort("the recorder UI is not installed", null);
            return;
        }
        toggle = ui.toggleKey();
        savedToggleCode = toggle.getKeyCode();
        if (savedToggleCode == 0) {
            int code = freeKey();
            if (code == 0) {
                abort("no free key for the toggle binding", null);
                return;
            }
            toggle.setKeyCode(code);
            KeyBinding.resetKeyBindingArrayAndHash();
        }
        ChatOutput.tap = chat;
        step = 0;
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] lifecycle: start, file {}, toggle key {}",
                name(controller.recordingFile()), Keyboard.getKeyName(toggle.getKeyCode()));
        runStep();
    }

    private void runStep() {
        if (mc.thePlayer == null || mc.theWorld == null) {
            abort("left the world", null);
            return;
        }
        int r = step++;
        if (pending != null) {
            // The step of an earlier tick has had its effect, also the key press, which the
            // recorder's key handler turns into an action at the end of that tick.
            report(pending);
            pending = null;
        }
        if (r == FINISH) {
            stop();
            PhysicsRecorder.LOGGER.info("[PhysicsRecorder] lifecycle self-test finished ({})",
                    unexpected == 0 ? "every step as expected"
                            : unexpected + " steps with an unexpected state");
            return;
        }
        if (next < STEPS.length && STEPS[next].at == r) {
            Step current = STEPS[next++];
            if (current.command != null) {
                int result = ClientCommandHandler.instance.executeCommand(mc.thePlayer,
                        current.command);
                if (result != 1) {
                    chat.add("(executeCommand returned " + result + ")");
                }
            } else {
                KeyBinding.onTick(toggle.getKeyCode());
            }
            pending = current;
        }
    }

    private void report(Step done) {
        boolean recording = controller.isRecording();
        boolean everything = controller.config().recordEverything;
        boolean expected;
        switch (done.expect) {
            case RECORDING:
                expected = recording;
                break;
            case IDLE:
                expected = !recording;
                break;
            case EVERYTHING_ON:
                expected = everything;
                break;
            case EVERYTHING_OFF:
                expected = !everything;
                break;
            default:
                expected = true;
                break;
        }
        if (!expected) {
            unexpected++;
        }
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] lifecycle: {} tick={} recording={} "
                + "file={} everything={}{} chat={}", done.name, controller.recorder().tick(),
                recording, name(controller.recordingFile()), everything,
                expected ? "" : " UNEXPECTED (wanted " + done.expect + ")", chat);
        chat.clear();
    }

    private int freeKey() {
        for (int candidate : FREE_KEY_CANDIDATES) {
            boolean used = false;
            for (KeyBinding binding : mc.gameSettings.keyBindings) {
                used |= binding.getKeyCode() == candidate;
            }
            if (!used) {
                return candidate;
            }
        }
        return 0;
    }

    private void stop() {
        finished = true;
        if (ChatOutput.tap == chat) {
            ChatOutput.tap = null;
        }
        if (toggle != null && toggle.getKeyCode() != savedToggleCode) {
            toggle.setKeyCode(savedToggleCode);
            KeyBinding.resetKeyBindingArrayAndHash();
        }
    }

    private void abort(String reason, Throwable error) {
        try {
            stop();
        } catch (Throwable t) {
            finished = true;
            PhysicsRecorder.LOGGER.error("[PhysicsRecorder] lifecycle: cleanup failed", t);
        }
        String line = "[PhysicsRecorder] lifecycle: aborted (" + reason + ")";
        if (error != null) {
            PhysicsRecorder.LOGGER.error(line, error);
        } else {
            PhysicsRecorder.LOGGER.error(line);
        }
    }

    private static String name(File file) {
        return file == null ? "-" : file.getName();
    }
}
