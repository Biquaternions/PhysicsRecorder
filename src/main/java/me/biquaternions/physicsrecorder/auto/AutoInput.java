package me.biquaternions.physicsrecorder.auto;

import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.capture.Records;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.core.Recorder;
import me.biquaternions.physicsrecorder.ui.ChatOutput;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.client.gui.GuiGameOver;
import net.minecraft.client.multiplayer.WorldClient;
import net.minecraft.client.settings.GameSettings;
import net.minecraft.client.settings.KeyBinding;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraftforge.client.event.GuiOpenEvent;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.common.eventhandler.EventPriority;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;
import org.lwjgl.input.Keyboard;
import org.lwjgl.input.Mouse;

/**
 * Performs the attacker's inputs of a run (PLAN.md section 16.11) and writes its
 * {@code AUTO_INPUT} records (docs/FORMAT.md section 7). Registered on the event bus only by
 * {@link AutoInputGate}, i.e. only while {@code autoInput} is on. Main thread only.
 *
 * <p>Input goes only through the game's own key bindings (docs/validation/client.md K.3); no
 * packet is built or sent here:
 * <ul>
 *   <li>a click is one queued press of the attack binding ({@link KeyBinding#onTick}) at
 *       {@code ClientTickEvent(START)}, which the same tick's input handling turns into
 *       {@code clickMouse}. The attack key is never set down, so the game's
 *       {@code sendClickBlockToController(false)} clears the miss cooldown at the end of every
 *       tick and no click is swallowed;</li>
 *   <li>held keys (forward, sprint) are set with {@link KeyBinding#setKeyBindState} at
 *       {@code ClientTickEvent(START)} and set again at the local player's
 *       {@code PlayerTickEvent(START)}, after the tick's hardware events and before the movement
 *       input is read. A key the run stops driving is returned: its binding is set to the
 *       physical key's state (as {@link GameSettings#isKeyDown}) and left to the game, so a
 *       held key keeps working and a released one stops;</li>
 *   <li>the aim ({@code lock}/{@code offset}) sets {@code rotationYaw}, {@code rotationPitch},
 *       {@code rotationYawHead} and their previous values at {@code ClientTickEvent(START)},
 *       before the tick's hit test, from the run's first tick on; while it is active the mouse
 *       look is ignored ({@link MouseLock}, the renderer Mixin).</li>
 * </ul>
 *
 * <p>The tick listener runs at low priority, after the recorder's own ({@code TICK_START}, and
 * a rotation or writer check before it), so every record of a tick follows its
 * {@code TICK_START}, and a click's {@code KEY} record precedes the game's {@code CLICK}.
 *
 * <p>A run is accepted by {@link #start} (from the command, in the middle of a tick) and begins
 * at the start of the next client tick with {@code RUN_START}. It ends after its last click, on
 * {@code /prc auto stop} or {@code disable}, when a screen opens, on death, world change,
 * disconnect, when the partner of {@code lock}/{@code offset} leaves the world, and when its
 * recording stops or rotates ({@link CaptureController.StopListener}: the {@code RUN_END} still
 * goes into the old file). Every key the run still drives is returned to the user first.
 */
public final class AutoInput implements AutoInputGate.Runtime, CaptureController.StopListener {

    private static final Logger LOGGER = LogManager.getLogger("PhysicsRecorder");

    private final Minecraft mc;
    private final CaptureController controller;
    private final Recorder recorder;
    private boolean registered;

    // The accepted or active run; null if none. Game objects are let go when it ends.
    private AutoRun run;
    private int session;
    private int runId;
    private WorldClient world;
    private EntityPlayerSP player;
    private EntityPlayer target;
    private int targetId = -1;
    // Key codes at acceptance: forward, sprint (indexes of AutoRun), attack.
    private final int[] codes = new int[3];
    private static final int ATTACK = 2;
    private boolean aimWritten;
    private float lastAimYaw;
    private float lastAimPitch;

    // Run numbers restart with every file (docs/FORMAT.md section 7).
    private int runIdSession;
    private int lastRunId;

    public AutoInput(CaptureController controller) {
        this.mc = Minecraft.getMinecraft();
        this.controller = controller;
        this.recorder = controller.recorder();
    }

    // ---- AutoInputGate.Runtime ----

    @Override
    public void register() {
        if (!registered) {
            MinecraftForge.EVENT_BUS.register(this);
            controller.setStopListener(this);
            registered = true;
        }
    }

    @Override
    public void unregister() {
        stop(AutoInputGate.END_DISABLED);
        if (controller.stopListener() == this) {
            controller.setStopListener(null);
        }
        if (registered) {
            MinecraftForge.EVENT_BUS.unregister(this);
            registered = false;
        }
        MouseLock.set(false);
    }

    @Override
    public String start(AutoInputConfig config) {
        if (!registered) {
            return "automated inputs are disabled";
        }
        if (run != null) {
            return "a run is already active (" + run.clicksDone() + "/" + config().count
                    + "); /prc auto stop first";
        }
        int recording = controller.recordingSession();
        if (recording == 0) {
            return "nothing is being recorded; start a recording first (/prc start)";
        }
        if (controller.isStopPending()) {
            return "the recording stops at the end of this tick";
        }
        EntityPlayerSP self = mc.thePlayer;
        WorldClient currentWorld = mc.theWorld;
        if (self == null || currentWorld == null) {
            return "not in a world";
        }
        if (dead(self)) {
            return "the player is dead";
        }
        GameSettings options = mc.gameSettings;
        String problem = keyProblem(options.keyBindAttack, "attack");
        if (problem == null) {
            problem = keyProblem(options.keyBindSprint, "sprint");
        }
        if (problem == null && config.sprint == AutoInputConfig.Sprint.RESET) {
            problem = keyProblem(options.keyBindForward, "forward");
        }
        if (problem != null) {
            return problem;
        }
        EntityPlayer partner = null;
        if (config.aim != AutoInputConfig.Aim.KEEP) {
            partner = nearestOther(self, currentWorld);
            if (partner == null) {
                return "aim=" + (config.aim == AutoInputConfig.Aim.LOCK ? "lock" : "offset")
                        + " needs another player in the world";
            }
        }
        codes[AutoRun.FORWARD] = options.keyBindForward.getKeyCode();
        codes[AutoRun.SPRINT] = options.keyBindSprint.getKeyCode();
        codes[ATTACK] = options.keyBindAttack.getKeyCode();
        run = new AutoRun(config);
        session = recording;
        world = currentWorld;
        player = self;
        target = partner;
        targetId = partner != null ? partner.getEntityId() : -1;
        aimWritten = false;
        return null;
    }

    @Override
    public boolean stop(String reason) {
        if (run == null) {
            return false;
        }
        end(reason);
        return true;
    }

    @Override
    public boolean isActive() {
        return run != null;
    }

    @Override
    public int clicksDone() {
        AutoRun current = run;
        return current != null ? current.clicksDone() : 0;
    }

    @Override
    public int count() {
        AutoRun current = run;
        return current != null ? current.config().count : 0;
    }

    // ---- CaptureController.StopListener ----

    @Override
    public void beforeStop(int stoppingSession, String reason) {
        try {
            if (run != null && session == stoppingSession) {
                end(AutoInputGate.END_RECORDING_STOPPED);
            }
        } catch (Throwable t) {
            abort(t);
        }
    }

    // ---- Forge events ----

    // After the recorder's own handler (normal priority): TICK_START is written, a rotation is
    // done, and the tick counter is this tick's.
    @SubscribeEvent(priority = EventPriority.LOW)
    public void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.START || run == null) {
            return;
        }
        try {
            tickStart();
        } catch (Throwable t) {
            abort(t);
        }
    }

    @SubscribeEvent(priority = EventPriority.LOW)
    public void onPlayerTick(TickEvent.PlayerTickEvent event) {
        // Fires for every player, and in singleplayer on the server thread too: the local player
        // of an active run only, and nothing else is looked at before that.
        if (run == null || event.phase != TickEvent.Phase.START || event.player != player
                || run.tick() < 0) {
            return;
        }
        try {
            String reason = endReason();
            if (reason != null) {
                end(reason);
                return;
            }
            // The tick's hardware events have been handled; the movement input is read next.
            for (int key = 0; key < AutoRun.KEY_COUNT; key++) {
                if (run.asserts(key)) {
                    KeyBinding.setKeyBindState(codes[key], run.holdsDown(key));
                }
            }
        } catch (Throwable t) {
            abort(t);
        }
    }

    @SubscribeEvent
    public void onGuiOpen(GuiOpenEvent event) {
        if (run == null || event.gui == null) {
            return;
        }
        try {
            end(event.gui instanceof GuiGameOver ? AutoInputGate.END_DEATH
                    : AutoInputGate.END_SCREEN);
        } catch (Throwable t) {
            abort(t);
        }
    }

    // ---- The run ----

    private void tickStart() {
        String reason = endReason();
        if (reason != null) {
            end(reason);
            return;
        }
        run.advance();
        if (run.tick() == 0) {
            begin();
        }
        if (run.completed()) {
            end(AutoInputGate.END_COMPLETED);
            return;
        }
        aim();
        int next = run.nextClick();
        for (int key = 0; key < AutoRun.KEY_COUNT; key++) {
            int change = run.change(key);
            if (change == AutoRun.RETURNED) {
                giveBack(key);
                submit(Records.autoKey(runId, binding(key), Records.AUTO_KEY_RETURNED, next));
            } else if (change != AutoRun.NO_CHANGE) {
                boolean down = change == AutoRun.PRESSED;
                KeyBinding.setKeyBindState(codes[key], down);
                submit(Records.autoKey(runId, binding(key),
                        down ? Records.AUTO_KEY_PRESSED : Records.AUTO_KEY_RELEASED, next));
            }
        }
        int click = run.clickNow();
        if (click > 0) {
            submit(Records.autoKey(runId, Records.BINDING_ATTACK, Records.AUTO_KEY_CLICK, click));
            // One press that this tick's input handling consumes (clickMouse).
            KeyBinding.onTick(codes[ATTACK]);
            run.clickDone();
        }
    }

    private void begin() {
        if (runIdSession != session) {
            runIdSession = session;
            lastRunId = 0;
        }
        runId = ++lastRunId;
        AutoInputConfig config = run.config();
        submit(Records.autoRunStart(runId, config.count, config.cadenceTicks, config.startTicks,
                aimMode(config.aim), config.aimOffsetDeg, sprintMode(config.sprint),
                config.resetLeadTicks, targetId));
        MouseLock.set(config.aim != AutoInputConfig.Aim.KEEP);
        LOGGER.info("[PhysicsRecorder] automated run {} started: {}, target {}", runId,
                config.describe(), targetId);
    }

    /** Why the run must end now, or null. */
    private String endReason() {
        if (!controller.isConnected() || mc.theWorld == null) {
            return AutoInputGate.END_DISCONNECT;
        }
        if (mc.theWorld != world || mc.thePlayer != player) {
            return AutoInputGate.END_WORLD_CHANGE;
        }
        if (dead(player)) {
            return AutoInputGate.END_DEATH;
        }
        if (mc.currentScreen != null) {
            return mc.currentScreen instanceof GuiGameOver ? AutoInputGate.END_DEATH
                    : AutoInputGate.END_SCREEN;
        }
        if (controller.recordingSession() != session) {
            return AutoInputGate.END_RECORDING_STOPPED;
        }
        if (target != null && (target.isDead || world.getEntityByID(targetId) != target)) {
            return AutoInputGate.END_PARTNER_LOST;
        }
        return null;
    }

    private void aim() {
        AutoInputConfig config = run.config();
        if (config.aim == AutoInputConfig.Aim.KEEP) {
            return;
        }
        EntityPlayerSP self = player;
        double dx = target.posX - self.posX;
        double dy = target.posY + target.getEyeHeight() - (self.posY + self.getEyeHeight());
        double dz = target.posZ - self.posZ;
        float fromYaw = self.rotationYaw;
        float fromPitch = self.rotationPitch;
        float yaw = AimMath.continuous(fromYaw, AimMath.yaw(dx, dz) + config.aimOffsetDeg);
        float pitch = AimMath.pitch(dx, dy, dz);
        self.rotationYaw = yaw;
        self.prevRotationYaw = yaw;
        // The hit test of this tick reads the head yaw.
        self.rotationYawHead = yaw;
        self.prevRotationYawHead = yaw;
        self.rotationPitch = pitch;
        self.prevRotationPitch = pitch;
        if (!aimWritten || yaw != lastAimYaw || pitch != lastAimPitch) {
            aimWritten = true;
            lastAimYaw = yaw;
            lastAimPitch = pitch;
            submit(Records.autoAim(runId, targetId, yaw, pitch, fromYaw, fromPitch));
        }
    }

    /**
     * Returns the keys the run still drives, writes {@code RUN_END} (if the run had begun) and
     * forgets it.
     */
    private void end(String reason) {
        AutoRun ending = run;
        if (ending == null) {
            return;
        }
        boolean begun = ending.tick() >= 0;
        try {
            int next = ending.nextClick();
            for (int key = 0; key < AutoRun.KEY_COUNT; key++) {
                if (ending.asserts(key)) {
                    giveBack(key);
                    ending.returned(key);
                    if (begun) {
                        submit(Records.autoKey(runId, binding(key), Records.AUTO_KEY_RETURNED,
                                next));
                    }
                }
            }
            if (begun) {
                submit(Records.autoRunEnd(runId, ending.clicksDone(), reason));
            }
        } finally {
            forget();
        }
        String line = begun
                ? "Automated run ended: " + reason + " (" + ending.clicksDone() + "/"
                        + ending.config().count + " clicks)."
                : "Automated run cancelled before it began: " + reason + ".";
        LOGGER.info("[PhysicsRecorder] {}", line);
        ChatOutput.print(line, false);
    }

    // A failure inside the run: let go of everything, keep the recorder running.
    private void abort(Throwable error) {
        AutoRun failed = run;
        try {
            if (failed != null) {
                for (int key = 0; key < AutoRun.KEY_COUNT; key++) {
                    if (failed.asserts(key)) {
                        giveBack(key);
                    }
                }
            }
        } catch (Throwable t) {
            LOGGER.error("[PhysicsRecorder] automated run: releasing the keys failed", t);
        } finally {
            forget();
        }
        LOGGER.error("[PhysicsRecorder] automated run failed", error);
        try {
            ChatOutput.print("Automated run failed: " + error, true);
        } catch (Throwable ignored) {
            // The log has it.
        }
    }

    /**
     * Hands key {@code key} back to the user: its binding takes the physical key's state, read
     * as {@link GameSettings#isKeyDown} does (a mouse button is bound as its number - 100).
     * From here the game's own input handling updates it.
     */
    private void giveBack(int key) {
        int code = codes[key];
        boolean down = code != 0 && (code < 0 ? Mouse.isButtonDown(code + 100)
                : Keyboard.isKeyDown(code));
        KeyBinding.setKeyBindState(code, down);
    }

    private void forget() {
        run = null;
        world = null;
        player = null;
        target = null;
        targetId = -1;
        MouseLock.set(false);
    }

    private void submit(byte[] payload) {
        // Lands in the run's own recording only (session isolation, CaptureController).
        recorder.submit(session, RecordType.AUTO_INPUT, payload);
    }

    private AutoInputConfig config() {
        return run.config();
    }

    private String keyProblem(KeyBinding binding, String name) {
        int code = binding.getKeyCode();
        if (code == 0) {
            return "the " + name + " key is unbound";
        }
        // KeyBinding finds a binding by its code; of two bindings on one key only one gets it.
        for (KeyBinding other : mc.gameSettings.keyBindings) {
            if (other != binding && other.getKeyCode() == code) {
                return "the " + name + " key is also bound to " + other.getKeyDescription()
                        + "; rebind one of them";
            }
        }
        return null;
    }

    private static EntityPlayer nearestOther(EntityPlayerSP self, WorldClient world) {
        EntityPlayer best = null;
        double bestDistance = Double.MAX_VALUE;
        for (EntityPlayer other : world.playerEntities) {
            if (other == self || dead(other)) {
                continue;
            }
            double distance = other.getDistanceSqToEntity(self);
            if (distance < bestDistance) {
                bestDistance = distance;
                best = other;
            }
        }
        return best;
    }

    private static boolean dead(EntityPlayer player) {
        return player.isDead || player.getHealth() <= 0.0F;
    }

    private static int binding(int key) {
        return key == AutoRun.FORWARD ? Records.BINDING_FORWARD : Records.BINDING_SPRINT;
    }

    private static int aimMode(AutoInputConfig.Aim aim) {
        switch (aim) {
            case LOCK:
                return Records.AUTO_AIM_LOCK;
            case OFFSET:
                return Records.AUTO_AIM_OFFSET;
            default:
                return Records.AUTO_AIM_KEEP;
        }
    }

    private static int sprintMode(AutoInputConfig.Sprint sprint) {
        switch (sprint) {
            case HOLD:
                return Records.AUTO_SPRINT_HOLD;
            case RESET:
                return Records.AUTO_SPRINT_RESET;
            default:
                return Records.AUTO_SPRINT_OFF;
        }
    }
}
