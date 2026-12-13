package me.biquaternions.physicsrecorder.selftest;

import me.biquaternions.physicsrecorder.PhysicsRecorder;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorMinecraft;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.client.settings.GameSettings;
import net.minecraft.client.settings.KeyBinding;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.launchwrapper.Launch;
import net.minecraft.util.MathHelper;
import net.minecraft.world.World;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.common.eventhandler.EventPriority;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;

/**
 * Drives a fixed sequence of clicks against one other player, for the live test of the combat
 * records. Development only: it does something only when the JVM has
 * {@code -Dprc.selfTest.combat=<player name>} ({@code ./gradlew runClient -PprcCombatTarget=<name>})
 * and the game runs deobfuscated; otherwise {@link #install} registers nothing.
 *
 * <p>All input goes through the game's own key bindings (docs/validation/client.md K.3): a click
 * is a queued press ({@link KeyBinding#onTick}) in {@code ClientTickEvent(START)}, which the
 * same tick's input handling turns into {@code clickMouse}/{@code rightClickMouse}; held keys are
 * set with {@link KeyBinding#setKeyBindState} there and again in the local player's
 * {@code PlayerTickEvent(START)}, so that a hardware event of the tick cannot undo them. The aim
 * is written into the player's rotation at every tick start of the script, so the look packet
 * of the tick before a click already carries it.
 *
 * <p>The script starts when a recording runs, no screen is open and the target is loaded within
 * {@value #START_DISTANCE} blocks, {@value #WAIT_TICKS} ticks after that became true. It logs
 * {@code combat: <step> tick=<n>} per step, with the recording's tick number, and ends with
 * {@code combat self-test finished}, or {@code combat: aborted (...)} after releasing its keys.
 */
public final class CombatDriver {

    /** The system property with the target player's name. */
    public static final String PROPERTY = "prc.selfTest.combat";

    private static final int WAIT_TICKS = 40;
    private static final double START_DISTANCE = 5.0;

    // The script, in ticks after its start. Hits on the target are 20 or more ticks apart, well
    // outside the server's hurt resistance (a new hit counts once hurtResistantTime, 20 after a
    // hit, is down to 10).
    private static final int[] STANDING_CLICKS = {2, 22, 42};
    private static final int SPRINT_FIRST = 62;
    private static final int SPRINT_PERIOD = 24;
    private static final int SPRINT_COUNT = 3;
    /** Ticks with forward and sprint down before the click. */
    private static final int SPRINT_RUN_UP = 4;
    /** Ticks with forward and sprint still down after the click tick. */
    private static final int SPRINT_FOLLOW = 2;
    /** Ticks with forward down in all: run-up, the click tick, follow-through. */
    private static final int SPRINT_FORWARD_TICKS = SPRINT_RUN_UP + 1 + SPRINT_FOLLOW;
    // Last sprint click at 62 + 2 * 24 + 4 = 114; its back step ends at 110 + 14 = 124.
    private static final int MISS_TURN = 132;
    private static final int MISS_CLICK = 134;
    private static final int BLOCKED_CLICK = MISS_CLICK + 3;
    private static final int MISS_RELEASE = BLOCKED_CLICK + 1;
    private static final int RIGHT_TARGET = 154;
    private static final int RIGHT_AIR_TURN = 160;
    private static final int RIGHT_AIR = 164;
    private static final int FINISH = 170;

    /** Yaw offset and pitch of the "away" aim: a quarter turn, and up, away from the ground. */
    private static final float AWAY_YAW = 90.0F;
    private static final float AWAY_PITCH = -30.0F;

    private final Minecraft mc = Minecraft.getMinecraft();
    private final CaptureController controller;
    private final String targetName;

    private boolean finished;
    private int waited;
    /** Ticks since the start of the script, -1 before. */
    private int step = -1;
    private int selfId;
    private boolean aimAway;
    private boolean savedPauseOnLostFocus;

    // Wanted state of the keys the driver holds; held[i] says the driver controls key i.
    private static final int KEY_FORWARD = 0;
    private static final int KEY_BACK = 1;
    private static final int KEY_SPRINT = 2;
    private static final int KEY_ATTACK = 3;
    private static final String[] KEY_NAMES = {"forward", "back", "sprint", "attack"};
    private final boolean[] controlled = new boolean[4];
    private final boolean[] down = new boolean[4];

    private CombatDriver(CaptureController controller, String targetName) {
        this.controller = controller;
        this.targetName = targetName;
    }

    /**
     * Registers the driver if {@link #PROPERTY} names a player and the game runs in the
     * development environment.
     */
    public static void install(CaptureController controller) {
        String target = System.getProperty(PROPERTY);
        if (target == null || target.trim().isEmpty()) {
            return;
        }
        Object deobfuscated = Launch.blackboard != null
                ? Launch.blackboard.get("fml.deobfuscatedEnvironment") : null;
        if (!Boolean.TRUE.equals(deobfuscated)) {
            PhysicsRecorder.LOGGER.warn("[PhysicsRecorder] combat: {} ignored outside the "
                    + "development environment", PROPERTY);
            return;
        }
        MinecraftForge.EVENT_BUS.register(new CombatDriver(controller, target.trim()));
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] combat: driver armed, target {}",
                target.trim());
    }

    // After the recorder's own tick handler, so that its tick number is this tick's.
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

    @SubscribeEvent(priority = EventPriority.LOW)
    public void onPlayerTick(TickEvent.PlayerTickEvent event) {
        // Fires for every player and on the integrated server's thread too: the local player only.
        if (finished || step < 0 || event.phase != TickEvent.Phase.START
                || event.player != mc.thePlayer) {
            return;
        }
        try {
            applyKeys();
        } catch (Throwable t) {
            abort("error: " + t, t);
        }
    }

    private void awaitStart() {
        EntityPlayerSP self = mc.thePlayer;
        EntityPlayer target = self != null && mc.theWorld != null ? findTarget(mc.theWorld) : null;
        boolean ready = controller.isRecording() && mc.currentScreen == null && target != null
                && target != self && self.getDistanceToEntity(target) <= START_DISTANCE;
        waited = ready ? waited + 1 : 0;
        if (waited < WAIT_TICKS) {
            return;
        }
        int[] codes = codes(mc.gameSettings);
        for (int i = 0; i < codes.length; i++) {
            if (codes[i] == 0) {
                abort("the " + KEY_NAMES[i] + " key is unbound", null);
                return;
            }
        }
        if (mc.gameSettings.keyBindUseItem.getKeyCode() == 0) {
            abort("the use key is unbound", null);
            return;
        }
        step = 0;
        selfId = self.getEntityId();
        // A pause menu would end the script whenever the window loses focus. Not saved.
        savedPauseOnLostFocus = mc.gameSettings.pauseOnLostFocus;
        mc.gameSettings.pauseOnLostFocus = false;
        for (int i = 0; i < controlled.length; i++) {
            controlled[i] = i != KEY_ATTACK;
            down[i] = false;
        }
        log("start", "target=" + target.getName() + " id=" + target.getEntityId()
                + " distance=" + distance(self, target) + " focus=" + mc.inGameHasFocus);
        runStep();
    }

    private void runStep() {
        EntityPlayerSP self = mc.thePlayer;
        World world = mc.theWorld;
        if (!controller.isRecording()) {
            abort("the recording stopped", null);
            return;
        }
        if (self == null || world == null || self.getEntityId() != selfId) {
            abort("no world or another player object", null);
            return;
        }
        if (mc.currentScreen != null) {
            abort("a screen opened: " + mc.currentScreen.getClass().getName(), null);
            return;
        }
        EntityPlayer target = findTarget(world);
        if (target == null || target == self) {
            abort("target " + targetName + " not loaded", null);
            return;
        }

        int r = step++;
        script(r, self, target);
        if (finished) {
            return;
        }
        aim(self, target);
        applyKeys();
    }

    private void script(int r, EntityPlayerSP self, EntityPlayer target) {
        GameSettings options = mc.gameSettings;
        for (int i = 0; i < STANDING_CLICKS.length; i++) {
            if (r == STANDING_CLICKS[i]) {
                KeyBinding.onTick(options.keyBindAttack.getKeyCode());
                log("standing hit " + (i + 1), "distance=" + distance(self, target));
            }
        }
        for (int i = 0; i < SPRINT_COUNT; i++) {
            int base = SPRINT_FIRST + i * SPRINT_PERIOD;
            if (r == base) {
                down[KEY_FORWARD] = true;
                down[KEY_SPRINT] = true;
                log("sprint " + (i + 1) + " forward+sprint down", "");
            } else if (r == base + SPRINT_RUN_UP) {
                KeyBinding.onTick(options.keyBindAttack.getKeyCode());
                log("sprint hit " + (i + 1), "distance=" + distance(self, target)
                        + " sprinting=" + self.isSprinting());
            } else if (r == base + SPRINT_FORWARD_TICKS) {
                down[KEY_FORWARD] = false;
                down[KEY_SPRINT] = false;
                down[KEY_BACK] = true;
                log("sprint " + (i + 1) + " forward+sprint up, back down", "");
            } else if (r == base + 2 * SPRINT_FORWARD_TICKS) {
                down[KEY_BACK] = false;
                log("sprint " + (i + 1) + " back up", "");
            }
        }
        if (r == MISS_TURN) {
            aimAway = true;
            log("turn away", "");
        } else if (r == MISS_CLICK) {
            // Held from here to the blocked click: with the attack key up, the end of every
            // tick's input handling would clear the miss cooldown (client.md B.4).
            controlled[KEY_ATTACK] = true;
            down[KEY_ATTACK] = true;
            KeyBinding.onTick(options.keyBindAttack.getKeyCode());
            log("miss click", "leftClickCounter=" + leftClickCounter());
        } else if (r == BLOCKED_CLICK) {
            KeyBinding.onTick(options.keyBindAttack.getKeyCode());
            // Before this tick's decrement: the click itself sees one less.
            log("blocked click", "leftClickCounter=" + leftClickCounter()
                    + " focus=" + mc.inGameHasFocus);
        } else if (r == MISS_RELEASE) {
            down[KEY_ATTACK] = false;
            aimAway = false;
            log("attack up, aim at target", "leftClickCounter=" + leftClickCounter());
        } else if (r == RIGHT_TARGET) {
            KeyBinding.onTick(options.keyBindUseItem.getKeyCode());
            log("right click target", "distance=" + distance(self, target));
        } else if (r == RIGHT_AIR_TURN) {
            aimAway = true;
            log("turn away", "usingItem=" + self.isUsingItem());
        } else if (r == RIGHT_AIR) {
            KeyBinding.onTick(options.keyBindUseItem.getKeyCode());
            log("right click air", "");
        } else if (r == FINISH) {
            stop();
            log("finished", "usingItem=" + self.isUsingItem());
            PhysicsRecorder.LOGGER.info("[PhysicsRecorder] combat self-test finished");
        }
    }

    /** Turns the player toward the target's eyes, or a quarter turn away from them, and up. */
    private void aim(EntityPlayerSP self, EntityPlayer target) {
        double dx = target.posX - self.posX;
        double dy = target.posY + target.getEyeHeight() - (self.posY + self.getEyeHeight());
        double dz = target.posZ - self.posZ;
        float yaw = (float) (Math.atan2(dz, dx) * 180.0 / Math.PI) - 90.0F;
        float pitch = (float) -(Math.atan2(dy, Math.sqrt(dx * dx + dz * dz)) * 180.0 / Math.PI);
        if (aimAway) {
            yaw += AWAY_YAW;
            pitch = AWAY_PITCH;
        }
        // The game does not wrap the yaw: keep it continuous.
        yaw = self.rotationYaw + MathHelper.wrapAngleTo180_float(yaw - self.rotationYaw);
        self.rotationYaw = yaw;
        self.prevRotationYaw = yaw;
        self.rotationYawHead = yaw;
        self.prevRotationYawHead = yaw;
        self.rotationPitch = pitch;
        self.prevRotationPitch = pitch;
    }

    private void applyKeys() {
        int[] codes = codes(mc.gameSettings);
        for (int i = 0; i < codes.length; i++) {
            if (controlled[i]) {
                KeyBinding.setKeyBindState(codes[i], down[i]);
            }
        }
    }

    private void stop() {
        finished = true;
        int[] codes = codes(mc.gameSettings);
        for (int i = 0; i < codes.length; i++) {
            if (controlled[i]) {
                KeyBinding.setKeyBindState(codes[i], false);
                controlled[i] = false;
                down[i] = false;
            }
        }
        if (step >= 0) {
            mc.gameSettings.pauseOnLostFocus = savedPauseOnLostFocus;
        }
    }

    private void abort(String reason, Throwable error) {
        try {
            stop();
        } catch (Throwable t) {
            finished = true;
            PhysicsRecorder.LOGGER.error("[PhysicsRecorder] combat: releasing the keys failed", t);
        }
        String line = "[PhysicsRecorder] combat: aborted (" + reason + ") tick="
                + controller.recorder().tick();
        if (error != null) {
            PhysicsRecorder.LOGGER.error(line, error);
        } else {
            PhysicsRecorder.LOGGER.error(line);
        }
    }

    private EntityPlayer findTarget(World world) {
        return world.getPlayerEntityByName(targetName);
    }

    private int leftClickCounter() {
        return ((AccessorMinecraft) mc).physicsrecorder$getLeftClickCounter();
    }

    private void log(String what, String details) {
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] combat: {} tick={}{}", what,
                controller.recorder().tick(), details.isEmpty() ? "" : " " + details);
    }

    private static String distance(EntityPlayerSP self, EntityPlayer target) {
        return String.format("%.3f", self.getDistanceToEntity(target));
    }

    private static int[] codes(GameSettings options) {
        return new int[] {options.keyBindForward.getKeyCode(), options.keyBindBack.getKeyCode(),
                options.keyBindSprint.getKeyCode(), options.keyBindAttack.getKeyCode()};
    }
}
