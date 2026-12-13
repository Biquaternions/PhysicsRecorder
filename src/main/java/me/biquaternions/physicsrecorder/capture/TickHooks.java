package me.biquaternions.physicsrecorder.capture;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.core.Recorder;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.client.multiplayer.WorldClient;
import net.minecraft.entity.Entity;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraftforge.client.event.MouseEvent;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.InputEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;
import org.lwjgl.input.Keyboard;

/**
 * Writes the tick, frame, player and input records of docs/FORMAT.md section 9 from Forge events
 * and from the mouse-look Mixin, and keeps the tick counter that {@link CombatHooks} uses.
 * Everything runs on the main thread and ends in {@link CaptureController#fail} if it goes wrong.
 *
 * <p>The state kept here belongs to one recording: when
 * {@link CaptureController#recordingSession} shows a new one, the tick and frame counters restart
 * at 0 and the once-per-recording records are due again (also after a size rotation, which
 * {@link CaptureController#tick} performs at the start of a client tick, before this class looks
 * at it). Every record is submitted with the session number read at the start of the event, so a
 * recording that starts in the middle of an event gets none of that event's records.
 * A recording can start in the middle of a client tick; the rest of that tick
 * (player records, {@code TICK_END} and what comes with it) is left out, so every
 * {@code TICK_END} of a file follows its {@code TICK_START}. A stop that the user asks for
 * during a tick takes effect after the tick's {@code TICK_END}
 * ({@link CaptureController#requestStop}, {@link CaptureController#tickEnd}).
 */
public final class TickHooks {

    private static final long CLOCK_INTERVAL_NANOS = 1000000000L;

    private static volatile TickHooks installed;

    private final CaptureController controller;
    private final Recorder recorder;
    private final Minecraft mc;

    // Per recording. bound is false while nothing is recorded; game objects are then released.
    private boolean bound;
    // Recorder session number of the recording the state belongs to.
    private int generation;
    private int tick;
    private int frame;
    private boolean sessionInfoWritten;
    private boolean entitiesJoined;
    private boolean worldSeen;
    private WorldClient lastWorld;
    private EntityPlayerSP lastPlayer;
    private boolean clockWritten;
    private long lastClockNanos;

    // Reused from tick to tick.
    private final Records.PlayerState playerState = new Records.PlayerState();
    private final Records.PlayerPost playerPost = new Records.PlayerPost();
    private final Records.OtherPlayer otherPlayer = new Records.OtherPlayer();
    private final List<EntityPlayer> nearby = new ArrayList<EntityPlayer>();
    private final DistanceOrder byDistance = new DistanceOrder();
    private final int[] bindingCodes = new int[Records.BINDING_COUNT];

    // Rotation before the setAngles call that the renderer is about to make.
    private boolean lookArmed;
    private float lookYaw;
    private float lookPitch;

    private TickHooks(CaptureController controller, Minecraft mc) {
        this.controller = controller;
        this.recorder = controller.recorder();
        this.mc = mc;
    }

    /** Registers the hooks on the Forge event bus and for the Mixins. Call once, in init. */
    public static void install(CaptureController controller) {
        TickHooks hooks = new TickHooks(controller, Minecraft.getMinecraft());
        MinecraftForge.EVENT_BUS.register(hooks);
        installed = hooks;
        CombatHooks.install(controller, hooks);
    }

    /**
     * True if records are to be written and the tick counter of this recording runs, i.e. the
     * records of the running client tick belong to the file. For hooks that run inside a tick;
     * starts the state of a new recording like the event handlers do.
     */
    boolean inRecordedTick() {
        return begin() && tick > 0;
    }

    @SubscribeEvent
    public void onClientTick(TickEvent.ClientTickEvent event) {
        boolean end = event.phase == TickEvent.Phase.END;
        try {
            if (!end) {
                // Rotation and the check of the writer happen here, between two ticks.
                controller.tick();
            } else {
                // A stop asked for during the tick: its listener still writes into the file.
                controller.beforeTickEnd();
            }
            if (!begin()) {
                return;
            }
            if (!end) {
                tickStart();
            } else if (tick > 0) {
                tickEnd();
            }
        } catch (Throwable t) {
            controller.fail(t);
        } finally {
            if (end) {
                endTick();
            }
        }
    }

    // After TICK_END: the stop that the user asked for during the tick takes effect now.
    private void endTick() {
        try {
            controller.tickEnd();
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    @SubscribeEvent
    public void onPlayerTick(TickEvent.PlayerTickEvent event) {
        // Fires for every player, and in singleplayer also on the server thread: only the local
        // player passes, and nothing else is looked at before that.
        if (event.player != mc.thePlayer) {
            return;
        }
        try {
            if (!begin() || tick == 0) {
                return;
            }
            EntityPlayerSP player = (EntityPlayerSP) event.player;
            GameRecords.readState(playerState, player);
            if (event.phase == TickEvent.Phase.START) {
                submit(RecordType.PLAYER_PRE, Records.playerPre(playerState));
            } else {
                GameRecords.readPost(playerPost, mc, player);
                submit(RecordType.PLAYER_POST,
                        Records.playerPost(playerState, playerPost));
            }
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    @SubscribeEvent
    public void onRenderTick(TickEvent.RenderTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        try {
            if (!begin()) {
                return;
            }
            frame++;
            recorder.setFrame(frame);
            submit(RecordType.FRAME, GameRecords.frame(mc, event.renderTickTime));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    @SubscribeEvent
    public void onKeyInput(InputEvent.KeyInputEvent event) {
        try {
            if (!begin()) {
                return;
            }
            int key = Keyboard.getEventKey();
            char character = Keyboard.getEventCharacter();
            // As Minecraft.runTick computes it.
            int code = key == 0 ? character + 256 : key;
            GameRecords.bindingCodes(mc.gameSettings, bindingCodes);
            submit(RecordType.KEY, Records.key(code, Keyboard.getEventKeyState(),
                    Keyboard.isRepeatEvent(), character, Keyboard.getEventNanoseconds(),
                    Records.binding(code, bindingCodes)));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    @SubscribeEvent
    public void onMouse(MouseEvent event) {
        if (event.button < 0 && event.dwheel == 0) {
            return;
        }
        try {
            if (!begin()) {
                return;
            }
            int binding = 0;
            if (event.button >= 0) {
                GameRecords.bindingCodes(mc.gameSettings, bindingCodes);
                // Mouse bindings hold button - 100.
                binding = Records.binding(event.button - 100, bindingCodes);
            }
            submit(RecordType.MOUSE_BUTTON, Records.mouseButton(event.button,
                    event.buttonstate, event.dwheel, event.nanoseconds, binding));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    /** Called by the renderer Mixin right before the mouse look is applied to the player. */
    public static void beforeLook() {
        TickHooks hooks = installed;
        if (hooks != null) {
            hooks.rememberLook();
        }
    }

    /** Called by the renderer Mixin right after the mouse look was applied to the player. */
    public static void afterLook() {
        TickHooks hooks = installed;
        if (hooks != null) {
            hooks.writeLook();
        }
    }

    private void rememberLook() {
        try {
            EntityPlayerSP player = mc.thePlayer;
            lookArmed = player != null;
            if (lookArmed) {
                lookYaw = player.rotationYaw;
                lookPitch = player.rotationPitch;
            }
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    private void writeLook() {
        try {
            if (!lookArmed) {
                return;
            }
            lookArmed = false;
            EntityPlayerSP player = mc.thePlayer;
            if (!begin() || player == null || !controller.config().perFrameLook) {
                return;
            }
            if (player.rotationYaw != lookYaw || player.rotationPitch != lookPitch) {
                submit(RecordType.LOOK_DELTA, Records.lookDelta(mc.mouseHelper.deltaX,
                        mc.mouseHelper.deltaY, player.rotationYaw, player.rotationPitch));
            }
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    private void tickStart() {
        tick++;
        recorder.setTick(tick);
        submit(RecordType.TICK_START, GameRecords.tick(mc));
        if (!sessionInfoWritten) {
            sessionInfoWritten = true;
            submit(RecordType.SESSION_INFO,
                    Records.sessionInfo(GameRecords.sessionInfo(mc, controller.config())));
        }
        EntityPlayerSP player = mc.thePlayer;
        if (player != null && player != lastPlayer) {
            lastPlayer = player;
            submit(RecordType.SELF_INFO, GameRecords.selfInfo(mc, player));
        }
        WorldClient world = mc.theWorld;
        if (!worldSeen || world != lastWorld) {
            worldSeen = true;
            lastWorld = world;
            submit(RecordType.WORLD, GameRecords.world(world));
        }
        if (!entitiesJoined && world != null) {
            entitiesJoined = true;
            List<EntityPlayer> players = world.playerEntities;
            for (int i = 0; i < players.size(); i++) {
                EntityPlayer other = players.get(i);
                if (other != player) {
                    submit(RecordType.ENTITY_JOIN, GameRecords.entityJoin(other));
                }
            }
        }
    }

    private void tickEnd() {
        EntityPlayerSP player = mc.thePlayer;
        WorldClient world = mc.theWorld;
        if (player != null && world != null) {
            double radius = controller.config().snapshotRadius;
            double radiusSq = radius * radius;
            otherPlayers(player, world, radiusSq);
            projectiles(player, world, radiusSq);
        }
        long now = System.nanoTime();
        if (!clockWritten || now - lastClockNanos >= CLOCK_INTERVAL_NANOS) {
            clockWritten = true;
            lastClockNanos = now;
            submit(RecordType.CLOCK, now, Records.clock(System.currentTimeMillis()));
        }
        submit(RecordType.TICK_END, GameRecords.tick(mc));
    }

    private void otherPlayers(EntityPlayerSP self, WorldClient world, double radiusSq) {
        int max = controller.config().snapshotMaxPlayers;
        if (max <= 0) {
            return;
        }
        List<EntityPlayer> players = world.playerEntities;
        for (int i = 0; i < players.size(); i++) {
            EntityPlayer other = players.get(i);
            if (other != self && other.getDistanceSqToEntity(self) <= radiusSq) {
                nearby.add(other);
            }
        }
        try {
            byDistance.origin = self;
            Collections.sort(nearby, byDistance);
            int count = Math.min(max, nearby.size());
            for (int i = 0; i < count; i++) {
                EntityPlayer other = nearby.get(i);
                float distance = (float) Math.sqrt(other.getDistanceSqToEntity(self));
                GameRecords.readOther(otherPlayer, other, mc.objectMouseOver, distance);
                submit(RecordType.OTHER_PLAYER, Records.otherPlayer(otherPlayer));
            }
        } finally {
            // No game objects are kept from one tick to the next.
            nearby.clear();
            byDistance.origin = null;
        }
    }

    private void projectiles(EntityPlayerSP self, WorldClient world, double radiusSq) {
        List<Entity> entities = world.loadedEntityList;
        for (int i = 0; i < entities.size(); i++) {
            Entity entity = entities.get(i);
            int kind = GameRecords.projectileKind(entity);
            if (kind >= 0 && entity.getDistanceSqToEntity(self) <= radiusSq) {
                submit(RecordType.PROJECTILE, GameRecords.projectile(entity, kind));
            }
        }
    }

    /**
     * Returns true if records are to be written, after starting the state of a new recording if
     * one has started since the last call. The records that follow go into that recording only.
     */
    private boolean begin() {
        int current = controller.recordingSession();
        if (current == 0) {
            if (bound) {
                release();
            }
            return false;
        }
        if (!bound || current != generation) {
            reset(current);
        }
        return true;
    }

    /** Submits into the recording that the last {@link #begin} found. */
    long submit(RecordType type, byte[] payload) {
        return recorder.submit(generation, type, payload);
    }

    private long submit(RecordType type, long nanoTime, byte[] payload) {
        return recorder.submit(generation, type, nanoTime, payload);
    }

    private void reset(int newGeneration) {
        bound = true;
        generation = newGeneration;
        tick = 0;
        frame = 0;
        recorder.setTick(0);
        recorder.setFrame(0);
        sessionInfoWritten = false;
        entitiesJoined = false;
        worldSeen = false;
        lastWorld = null;
        lastPlayer = null;
        clockWritten = false;
        lookArmed = false;
    }

    // Lets the world and player of the last recording go.
    private void release() {
        bound = false;
        lastWorld = null;
        lastPlayer = null;
    }

    /** Nearest to {@link #origin} first. */
    private static final class DistanceOrder implements Comparator<Entity> {

        Entity origin;

        @Override
        public int compare(Entity a, Entity b) {
            return Double.compare(a.getDistanceSqToEntity(origin), b.getDistanceSqToEntity(origin));
        }
    }
}
