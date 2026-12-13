package me.biquaternions.physicsrecorder.selftest;

import java.util.ArrayList;
import java.util.List;
import me.biquaternions.physicsrecorder.PhysicsRecorder;
import me.biquaternions.physicsrecorder.auto.AutoInputConfig;
import me.biquaternions.physicsrecorder.auto.AutoInputGate;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.ui.ChatOutput;
import me.biquaternions.physicsrecorder.ui.RecorderUi;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.launchwrapper.Launch;
import net.minecraftforge.client.ClientCommandHandler;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.common.eventhandler.EventPriority;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;

/**
 * Runs {@code /prc auto enable}, {@code /prc auto run <args>} and, after the run,
 * {@code /prc auto disable} through the game's command handler, for the live test of the
 * automated inputs. Development only, like {@link CombatDriver}: it does something only when the
 * JVM has {@code -Dprc.selfTest.auto=<run arguments>} ({@code ./gradlew runClient
 * -PprcAutoTest="6 12 aim=lock sprint=reset"}) and the game runs deobfuscated. It never touches
 * a key or the camera itself: every input comes from the run that the command starts, through
 * the same gate as a user's command.
 *
 * <p>It starts {@value #WAIT_TICKS} ticks after a recording runs, no screen is open and another
 * player is within {@value #START_DISTANCE} blocks. It logs {@code auto: <step> tick=<n>} per
 * step with the chat lines printed, and ends with {@code auto self-test finished} or
 * {@code auto: aborted (...)}.
 */
public final class AutoDriver {

    public static final String PROPERTY = "prc.selfTest.auto";

    private static final int WAIT_TICKS = 40;
    private static final double START_DISTANCE = 5.0;
    private static final int SLACK_TICKS = 100;

    private final Minecraft mc = Minecraft.getMinecraft();
    private final CaptureController controller;
    private final String runArguments;
    private final List<String> chat = new ArrayList<String>();

    private boolean finished;
    private int waited;
    private int step = -1;
    private boolean runSeen;
    private int deadline;
    private boolean savedPauseOnLostFocus;

    private AutoDriver(CaptureController controller, String runArguments) {
        this.controller = controller;
        this.runArguments = runArguments;
    }

    /** Registers the driver if {@link #PROPERTY} is set and the game runs deobfuscated. */
    public static void install(CaptureController controller) {
        String arguments = System.getProperty(PROPERTY);
        if (arguments == null || arguments.trim().isEmpty()) {
            return;
        }
        Object deobfuscated = Launch.blackboard != null
                ? Launch.blackboard.get("fml.deobfuscatedEnvironment") : null;
        if (!Boolean.TRUE.equals(deobfuscated)) {
            PhysicsRecorder.LOGGER.warn("[PhysicsRecorder] auto: {} ignored outside the "
                    + "development environment", PROPERTY);
            return;
        }
        MinecraftForge.EVENT_BUS.register(new AutoDriver(controller, arguments.trim()));
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] auto: driver armed, run {}",
                arguments.trim());
    }

    // After the recorder's own tick handler, like the other drivers.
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
        EntityPlayerSP self = mc.thePlayer;
        boolean ready = controller.isRecording() && self != null && mc.theWorld != null
                && mc.currentScreen == null && partnerNear(self);
        waited = ready ? waited + 1 : 0;
        if (waited < WAIT_TICKS) {
            return;
        }
        RecorderUi ui = RecorderUi.installed();
        if (ui == null || ui.actions().auto() == null) {
            abort("the recorder UI is not installed", null);
            return;
        }
        // A pause menu (lost window focus) would end the run. Not saved.
        savedPauseOnLostFocus = mc.gameSettings.pauseOnLostFocus;
        mc.gameSettings.pauseOnLostFocus = false;
        ChatOutput.tap = chat;
        step = 0;
        command("/prc auto enable");
        command("/prc scenario auto " + runArguments);
        command("/prc auto run " + runArguments);
        log("run command", "");
        AutoInputGate gate = ui.actions().auto();
        if (gate.hud() == null) {
            abort("the run was not accepted", null);
            return;
        }
        try {
            deadline = AutoInputConfig.parse(runArguments.split(" ")).lastClickTick()
                    + SLACK_TICKS;
        } catch (AutoInputConfig.InvalidException e) {
            // Then the command was refused, which the check above has seen.
            deadline = SLACK_TICKS;
        }
    }

    private void runStep() {
        step++;
        AutoInputGate gate = RecorderUi.installed().actions().auto();
        String hud = gate.hud();
        if (hud != null) {
            runSeen = true;
            if (step > deadline) {
                abort("the run did not end", null);
            }
            return;
        }
        // The run has ended (its chat line says why).
        log("run ended", "");
        command("/prc auto disable");
        log("disabled", "registered=" + gate.isRegistered() + " autoInput="
                + controller.config().autoInput);
        stop();
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] auto self-test finished (run seen: {})",
                runSeen);
    }

    private boolean partnerNear(EntityPlayerSP self) {
        for (EntityPlayer other : mc.theWorld.playerEntities) {
            if (other != self && self.getDistanceToEntity(other) <= START_DISTANCE) {
                return true;
            }
        }
        return false;
    }

    private void command(String line) {
        int result = ClientCommandHandler.instance.executeCommand(mc.thePlayer, line);
        if (result != 1) {
            chat.add("(executeCommand " + line + " returned " + result + ")");
        }
    }

    private void log(String what, String details) {
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] auto: {} tick={}{} chat={}", what,
                controller.recorder().tick(), details.isEmpty() ? "" : " " + details, chat);
        chat.clear();
    }

    private void stop() {
        finished = true;
        if (ChatOutput.tap == chat) {
            ChatOutput.tap = null;
        }
        if (step >= 0) {
            mc.gameSettings.pauseOnLostFocus = savedPauseOnLostFocus;
        }
    }

    private void abort(String reason, Throwable error) {
        try {
            RecorderUi ui = RecorderUi.installed();
            if (ui != null && ui.actions().auto() != null && ui.actions().auto().isRegistered()) {
                command("/prc auto disable");
            }
            stop();
        } catch (Throwable t) {
            finished = true;
            PhysicsRecorder.LOGGER.error("[PhysicsRecorder] auto: cleanup failed", t);
        }
        String line = "[PhysicsRecorder] auto: aborted (" + reason + ") tick="
                + controller.recorder().tick() + " chat=" + chat;
        if (error != null) {
            PhysicsRecorder.LOGGER.error(line, error);
        } else {
            PhysicsRecorder.LOGGER.error(line);
        }
    }
}
