package me.biquaternions.physicsrecorder.selftest;

import io.netty.buffer.ByteBuf;
import io.netty.buffer.Unpooled;
import io.netty.channel.Channel;
import io.netty.channel.ChannelInitializer;
import io.netty.channel.embedded.EmbeddedChannel;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.InputStream;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import me.biquaternions.physicsrecorder.PhysicsRecorder;
import me.biquaternions.physicsrecorder.auto.AutoInputGate;
import me.biquaternions.physicsrecorder.auto.MouseLock;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.capture.PacketCapture;
import me.biquaternions.physicsrecorder.capture.Records;
import me.biquaternions.physicsrecorder.config.ConfigFile;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.core.RecorderStats;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntity;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntityLivingBase;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntityOtherPlayerMP;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntityPlayerSP;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorMinecraft;
import me.biquaternions.physicsrecorder.ui.ChatOutput;
import me.biquaternions.physicsrecorder.ui.PrcCommand;
import me.biquaternions.physicsrecorder.ui.RecorderUi;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityOtherPlayerMP;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.client.gui.GuiMainMenu;
import net.minecraft.client.multiplayer.PlayerControllerMP;
import net.minecraft.client.renderer.EntityRenderer;
import net.minecraft.client.settings.KeyBinding;
import net.minecraft.entity.Entity;
import net.minecraft.entity.EntityLivingBase;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.network.EnumConnectionState;
import net.minecraft.network.EnumPacketDirection;
import net.minecraft.network.NetworkManager;
import net.minecraft.network.Packet;
import net.minecraft.network.PacketBuffer;
import net.minecraft.network.PacketThreadUtil;
import net.minecraft.network.play.INetHandlerPlayClient;
import net.minecraft.network.play.client.C00PacketKeepAlive;
import net.minecraft.network.play.client.C01PacketChatMessage;
import net.minecraft.network.play.client.C02PacketUseEntity;
import net.minecraft.network.play.client.C03PacketPlayer;
import net.minecraft.network.play.client.C0APacketAnimation;
import net.minecraft.network.play.client.C17PacketCustomPayload;
import net.minecraft.network.play.server.S00PacketKeepAlive;
import net.minecraft.util.MessageDeserializer;
import net.minecraft.util.MessageSerializer;
import net.minecraft.util.Timer;
import net.minecraftforge.client.ClientCommandHandler;
import net.minecraftforge.client.event.GuiOpenEvent;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.common.eventhandler.Event;
import net.minecraftforge.fml.common.eventhandler.EventBus;
import net.minecraftforge.fml.common.eventhandler.IEventListener;
import net.minecraftforge.fml.common.gameevent.TickEvent;
import org.objectweb.asm.AnnotationVisitor;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassVisitor;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.Type;

/**
 * Checks the packet hooks inside the running development client, without a server: the game's
 * own decoder, encoder and connection class are put into an in-memory channel, hand-made frames
 * are fed to it and packets are sent through it. While that recording runs, the main menu ticks
 * and renders, which exercises the tick and frame hooks as far as they work without a world.
 * The test then reads the file back and checks it by record type; the tools can show the rest.
 * Before all that it loads every Mixin target class, so that a Mixin which does not apply fails
 * here.
 *
 * <p>Runs only when the JVM has {@code -Dprc.selfTest=true}
 * ({@code ./gradlew runClient -PprcSelfTest}). The last log line is
 * {@code self-test finished: <file>} or {@code self-test FAILED: <why>}.
 */
public final class SelfTest implements Runnable {

    private static final long TIMEOUT_SECONDS = 180;

    private static final String MIXIN_CONFIG = "mixins.physicsrecorder.json";
    private static final String MIXIN_ANNOTATION = "Lorg/spongepowered/asm/mixin/Mixin;";

    // At 20 ticks per second: a little more than one second of the menu.
    private static final int MIN_TICKS = 25;
    private static final int MIN_FRAMES = 5;

    private static final String MARKER_TEXT = "self-test marker \u00e9\uD83D\uDE00";
    private static final String SCENARIO_NAME = "self-test";

    private static final Set<RecordType> MAIN_THREAD_TYPES = EnumSet.of(RecordType.TICK_START,
            RecordType.TICK_END, RecordType.FRAME, RecordType.SESSION_INFO, RecordType.WORLD,
            RecordType.CLOCK, RecordType.PKT_APPLY_BEGIN, RecordType.PKT_APPLY_END);

    private final Minecraft mc = Minecraft.getMinecraft();
    private final CaptureController capture = PacketCapture.controller();
    private final NetworkManager manager = new NetworkManager(EnumPacketDirection.CLIENTBOUND);

    // Calls of the packet handler's methods, and those that got past the thread check.
    private final AtomicInteger handlerCalls = new AtomicInteger();
    private final AtomicInteger handlerApplies = new AtomicInteger();

    private EmbeddedChannel channel;

    // What the recording must contain if the hooks work.
    private int fed;
    private int fedOnNetworkThread;
    private int expectedRx;
    private int expectedApplies;
    private int sent;

    private SelfTest() {
    }

    /** Starts the test on its own thread. It begins when the main menu is shown. */
    public static void start() {
        Thread thread = new Thread(new SelfTest(), "PhysicsRecorder-SelfTest");
        thread.setDaemon(true);
        thread.start();
    }

    @Override
    public void run() {
        try {
            File file = execute();
            PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test finished: {}",
                    file.getAbsolutePath());
        } catch (Throwable t) {
            PhysicsRecorder.LOGGER.error("[PhysicsRecorder] self-test FAILED: " + t, t);
        }
    }

    private File execute() throws Exception {
        awaitMainMenu();
        checkMixins();
        checkUi();
        checkAutoInputGate();
        openChannel();

        feed(joinGame(77), true);
        check(capture.isRecording(channel), "no recording after the first play packet");
        // The command path, as the chat screen takes it (the sender is null without a player).
        runOnMainThread(new Runnable() {
            @Override
            public void run() {
                for (String line : new String[] {"/prc status", "/prc mark " + MARKER_TEXT,
                        "/prc scenario " + SCENARIO_NAME, "prc  status"}) {
                    int result = ClientCommandHandler.instance.executeCommand(mc.thePlayer, line);
                    check(result == 1, line + ": executeCommand returned " + result);
                }
            }
        });
        feedKeepAlive(4242);
        feed(timeUpdate(), true);
        feed(spawnPlayer(300), true);
        feed(entityVelocity(77), true);
        feed(entityVelocity(300), true);
        feed(entityVelocity(999), false);

        send(new C0APacketAnimation());
        send(useEntity(300));

        feed(entityRelMove(300), true);
        feed(entityRelMove(999), false);
        feed(entityStatus(300), true);

        runOnMainThread(new Runnable() {
            @Override
            public void run() {
                manager.sendPacket(new C0APacketAnimation());
                manager.sendPacket(new C03PacketPlayer.C06PacketPlayerPosLook(
                        1.5, 64.0, -2.25, 90.0f, -10.0f, true));
            }
        });
        collectSent(2);

        feed(spawnObject(400, 60), true);
        feed(spawnObject(401, 2), false);
        feed(entityVelocity(400), true);
        feed(entityVelocity(401), false);
        feed(destroyEntities(300), true);
        feed(entityVelocity(300), false);

        sendFromThreadNamed("Netty Client IO #selftest", new C00PacketKeepAlive(4242));

        feed(chunkData(), false);
        feed(chat("{\"text\":\"a line of somebody else\"}"), true);
        feed(soundEffect("game.player.hurt"), true);
        feed(soundEffect("mob.cow.say"), false);
        feed(customPayload("MC|Brand", brand()), true);
        feed(customPayload("SelfTest", new byte[100]), true);

        send(new C01PacketChatMessage("/login secret"));
        send(new C17PacketCustomPayload("MC|Brand",
                new PacketBuffer(Unpooled.wrappedBuffer(brand()))));

        // Tasks run in the order they were queued: after this one, every packet is applied.
        runOnMainThread(new Runnable() {
            @Override
            public void run() {
            }
        });
        int rescheduled = fed - fedOnNetworkThread;
        check(handlerApplies.get() == fed,
                handlerApplies.get() + " packets applied, " + fed + " fed");
        check(handlerCalls.get() == 2 * rescheduled + fedOnNetworkThread,
                handlerCalls.get() + " handler calls for " + rescheduled + " re-scheduled packets");
        check(!capture.isDisabled(), "the capture disabled itself");
        check(capture.isRecording(channel), "the recording ended before the channel was closed");

        // The main menu ticks and renders without a world: let the tick hooks record a while,
        // long enough for a second CLOCK.
        awaitCounters(MIN_TICKS, MIN_FRAMES);
        check(capture.isRecording(channel), "the recording ended while the menu ticked");

        channel.close();
        channel.runPendingTasks();
        check(!capture.isRecording(), "closing the channel did not stop the recording");
        check(capture.recorder().stopAndWait("self-test", 10000), "the writer did not finish");

        RecorderStats stats = capture.recorder().stats();
        check(!stats.failed, "the writer failed: " + stats.error);
        check(stats.droppedRecords == 0, stats.droppedRecords + " records dropped");
        check(stats.file != null && stats.file.isFile(), "no file " + stats.file);
        checkFile(PrcFile.read(stats.file), stats.recordsWritten);
        return stats.file;
    }

    /**
     * Loads every target class of the Mixin config, so that a Mixin that does not apply fails
     * here and not when a world is joined, and checks the accessors as far as that is possible
     * without a world.
     */
    private void checkMixins() throws Exception {
        ClassLoader loader = mc.getClass().getClassLoader();
        Set<String> targets = mixinTargets(loader);
        check(!targets.isEmpty(), "no targets in " + MIXIN_CONFIG);
        for (String target : targets) {
            // A Mixin that cannot be applied makes the load fail (defaultRequire is 1).
            Class.forName(target, false, loader);
        }
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: Mixin targets loaded: {}",
                targets);

        checkAccessor(AccessorMinecraft.class, Minecraft.class);
        checkAccessor(AccessorEntity.class, Entity.class);
        checkAccessor(AccessorEntityLivingBase.class, EntityLivingBase.class);
        checkAccessor(AccessorEntityPlayerSP.class, EntityPlayerSP.class);
        checkAccessor(AccessorEntityOtherPlayerMP.class, EntityOtherPlayerMP.class);

        // The combat hooks: with require set, a target without its injection does not load,
        // so these only confirm what the loads above did.
        checkHandler(Minecraft.class, "physicsrecorder$onClickMouse");
        checkHandler(Minecraft.class, "physicsrecorder$onRightClickMouse");
        checkHandler(PlayerControllerMP.class, "physicsrecorder$onAttackEntity");
        checkHandler(EntityPlayer.class, "physicsrecorder$afterAttackTarget");
        // The look bracket and the mouse-look redirect on the same two invokes.
        checkHandler(EntityRenderer.class, "physicsrecorder$beforeLook");
        checkHandler(EntityRenderer.class, "physicsrecorder$afterLook");
        checkHandler(EntityRenderer.class, "physicsrecorder$mouseLook");

        // The only accessor object there is without a world.
        runOnMainThread(new Runnable() {
            @Override
            public void run() {
                AccessorMinecraft accessor = (AccessorMinecraft) mc;
                int left = accessor.physicsrecorder$getLeftClickCounter();
                int right = accessor.physicsrecorder$getRightClickDelayTimer();
                Timer timer = accessor.physicsrecorder$getTimer();
                check(timer != null, "Minecraft.timer is null");
                check(timer.elapsedTicks >= 0 && timer.elapsedTicks <= 10,
                        "timer.elapsedTicks " + timer.elapsedTicks);
                check(timer.renderPartialTicks >= 0 && timer.renderPartialTicks < 1,
                        "timer.renderPartialTicks " + timer.renderPartialTicks);
                check(timer.timerSpeed == 1.0f, "timer.timerSpeed " + timer.timerSpeed);
                PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: leftClickCounter {}, "
                        + "rightClickDelayTimer {}, timer elapsedTicks {} renderPartialTicks {} "
                        + "timerSpeed {}", left, right, timer.elapsedTicks,
                        timer.renderPartialTicks, timer.timerSpeed);
            }
        });
    }

    /**
     * The target classes of all Mixins of the config, from the {@code @Mixin} annotations in
     * their class files. Mixin keeps no list of its own once the config is applied, and a Mixin
     * class must not be loaded.
     */
    private static Set<String> mixinTargets(ClassLoader loader) throws Exception {
        JsonObject config = new JsonParser()
                .parse(new String(resource(loader, MIXIN_CONFIG), StandardCharsets.UTF_8))
                .getAsJsonObject();
        String mixinPackage = config.get("package").getAsString();
        Set<String> targets = new TreeSet<String>();
        for (String section : new String[] {"mixins", "client", "server"}) {
            if (!config.has(section)) {
                continue;
            }
            for (JsonElement name : config.getAsJsonArray(section)) {
                String className = mixinPackage + "." + name.getAsString();
                final List<String> found = new ArrayList<String>();
                new ClassReader(resource(loader, className.replace('.', '/') + ".class"))
                        .accept(new ClassVisitor(Opcodes.ASM5) {
                            @Override
                            public AnnotationVisitor visitAnnotation(String desc, boolean visible) {
                                return MIXIN_ANNOTATION.equals(desc) ? new TargetCollector(found)
                                        : null;
                            }
                        }, ClassReader.SKIP_CODE);
                check(!found.isEmpty(), className + " has no target");
                targets.addAll(found);
            }
        }
        return targets;
    }

    private static byte[] resource(ClassLoader loader, String name) throws Exception {
        InputStream in = loader.getResourceAsStream(name);
        check(in != null, "no resource " + name);
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            for (int n; (n = in.read(buffer)) > 0; ) {
                out.write(buffer, 0, n);
            }
            return out.toByteArray();
        } finally {
            in.close();
        }
    }

    // Every method of the accessor must have been generated in the target class.
    private static void checkAccessor(Class<?> accessor, Class<?> target) throws Exception {
        check(accessor.isAssignableFrom(target),
                target.getName() + " does not implement " + accessor.getSimpleName());
        for (Method method : accessor.getDeclaredMethods()) {
            Method generated = target.getDeclaredMethod(method.getName());
            check(!Modifier.isAbstract(generated.getModifiers())
                            && generated.getReturnType() == method.getReturnType(),
                    "accessor " + method.getName() + " not generated in " + target.getName());
        }
    }

    // The injector's handler method must have been merged into the target. Mixin 0.7 renames
    // it to handler$<name>$<suffix>.
    private static void checkHandler(Class<?> target, String handler) {
        for (Method method : target.getDeclaredMethods()) {
            if (method.getName().contains("$" + handler + "$")) {
                PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: {} has {}",
                        target.getSimpleName(), method.getName());
                return;
            }
        }
        throw new IllegalStateException("handler " + handler + " not merged into "
                + target.getName());
    }

    private void awaitCounters(int ticks, int frames) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(TIMEOUT_SECONDS);
        while (capture.recorder().tick() < ticks || capture.recorder().frame() < frames) {
            check(System.nanoTime() - deadline < 0, "tick " + capture.recorder().tick()
                    + " and frame " + capture.recorder().frame() + " after the timeout");
            Thread.sleep(50);
        }
    }

    /** Checks the recording by record type. */
    private void checkFile(PrcFile file, long recordsWritten) throws Exception {
        int[] counts = new int[256];
        List<PrcFile.Frame> mainThread = new ArrayList<PrcFile.Frame>();
        int data = 0;
        for (PrcFile.Frame frame : file.frames) {
            if (frame.type < 0x10) {
                continue;
            }
            data++;
            counts[frame.type]++;
            if (MAIN_THREAD_TYPES.contains(RecordType.byId(frame.type))) {
                mainThread.add(frame);
            }
        }
        check(data == recordsWritten, data + " data records in the file, " + recordsWritten
                + " written");

        // Packet hooks.
        expectCount(counts, RecordType.NET_RX, expectedRx);
        expectCount(counts, RecordType.NET_TX, sent);
        expectCount(counts, RecordType.PKT_APPLY_BEGIN, expectedApplies);
        expectCount(counts, RecordType.PKT_APPLY_END, expectedApplies);

        // Nothing that needs a world or a player.
        for (RecordType type : new RecordType[] {RecordType.SELF_INFO, RecordType.ENTITY_JOIN,
                RecordType.PLAYER_PRE, RecordType.PLAYER_POST, RecordType.OTHER_PLAYER,
                RecordType.PROJECTILE, RecordType.LOOK_DELTA, RecordType.CLICK,
                RecordType.ATTACK, RecordType.ATTACK_RESULT}) {
            expectCount(counts, type, 0);
        }
        expectCount(counts, RecordType.SESSION_INFO, 1);
        expectCount(counts, RecordType.MARKER, 1);
        expectCount(counts, RecordType.SCENARIO, 1);
        for (PrcFile.Frame frame : file.frames) {
            if (frame.type == RecordType.MARKER.id || frame.type == RecordType.SCENARIO.id) {
                PrcFile.Cursor in = frame.payload();
                String text = in.str();
                check(in.remaining() == 0, "MARKER/SCENARIO length");
                check(text.equals(frame.type == RecordType.MARKER.id ? MARKER_TEXT
                        : SCENARIO_NAME), "MARKER/SCENARIO text " + text);
            }
        }
        expectCount(counts, RecordType.WORLD, 1);
        check(counts[RecordType.TICK_START.id] >= MIN_TICKS, counts[RecordType.TICK_START.id]
                + " TICK_START records");
        check(counts[RecordType.FRAME.id] >= MIN_FRAMES, counts[RecordType.FRAME.id]
                + " FRAME records");
        check(counts[RecordType.CLOCK.id] >= 2, counts[RecordType.CLOCK.id] + " CLOCK records");

        // Counters: every record of the main thread carries the number of TICK_START and FRAME
        // records before it (FRAME and TICK_START count themselves).
        long ticks = 0;
        long frames = 0;
        boolean inTick = false;
        long lastClock = 0;
        RecordType previous = null;
        for (PrcFile.Frame frame : mainThread) {
            RecordType type = RecordType.byId(frame.type);
            if (type == RecordType.TICK_START) {
                check(!inTick, "TICK_START " + (ticks + 1) + " inside a tick");
                inTick = true;
                ticks++;
                checkTickPayload(frame);
            } else if (type == RecordType.TICK_END) {
                check(inTick, "TICK_END of tick " + ticks + " without its start");
                inTick = false;
                checkTickPayload(frame);
            } else if (type == RecordType.FRAME) {
                frames++;
                PrcFile.Cursor in = frame.payload();
                check(in.u8() == 1, "FRAME version");
                float partialTicks = in.f32();
                check(partialTicks >= 0 && partialTicks < 1, "FRAME partial ticks "
                        + partialTicks);
                check(in.uvarint() <= 10, "FRAME elapsedTicks");
                in.uvarint();
                check(in.remaining() == 0, "FRAME length");
            } else if (type == RecordType.SESSION_INFO) {
                check(previous == RecordType.TICK_START && ticks == 1,
                        "SESSION_INFO not right after the first TICK_START");
                checkSessionInfo(frame);
            } else if (type == RecordType.WORLD) {
                check(previous == RecordType.SESSION_INFO, "WORLD not after SESSION_INFO");
                check(Arrays.equals(frame.payload, new byte[] {1, 0, 0}), "WORLD payload");
            } else if (type == RecordType.PKT_APPLY_BEGIN || type == RecordType.PKT_APPLY_END) {
                // Packets are applied before the ticks of a frame.
                check(!inTick, type + " inside tick " + ticks);
            } else if (type == RecordType.CLOCK) {
                check(inTick, "CLOCK outside a tick");
                PrcFile.Cursor in = frame.payload();
                long unixMs = in.i64();
                check(Math.abs(unixMs - System.currentTimeMillis()) < 600000,
                        "CLOCK " + unixMs);
                check(lastClock == 0 || unixMs - lastClock >= 990, "CLOCK interval "
                        + (unixMs - lastClock) + " ms");
                lastClock = unixMs;
            }
            check(frame.tick == ticks && frame.frame == frames, type + " seq " + frame.seq
                    + " has tick " + frame.tick + " frame " + frame.frame + ", expected "
                    + ticks + " and " + frames);
            if (type == RecordType.TICK_END) {
                check(previous == RecordType.TICK_START || previous == RecordType.CLOCK
                        || previous == RecordType.WORLD, "TICK_END after " + previous);
            }
            previous = type;
        }
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: {} ticks, {} frames, "
                + "{} CLOCK records", ticks, frames, counts[RecordType.CLOCK.id]);
    }

    private static void checkTickPayload(PrcFile.Frame frame) throws Exception {
        PrcFile.Cursor in = frame.payload();
        check(in.u8() == 1, "tick record version");
        long flags = in.uvarint();
        // The main menu is a screen; there is no world and no player.
        check((flags & Records.TICK_SCREEN) != 0, "tick flags " + flags + ": no screen");
        check((flags & (Records.TICK_WORLD | Records.TICK_PLAYER)) == 0,
                "tick flags " + flags + ": world or player");
        check(in.uvarint() <= 10, "tick elapsedTicks");
        float partialTicks = in.f32();
        check(partialTicks >= 0 && partialTicks < 1, "tick partial ticks " + partialTicks);
        check(in.f32() == 1.0f, "tick timer speed");
        check(in.remaining() == 0, "tick record length");
    }

    /** The configuration, the command and the key bindings of the recorder are in place. */
    private void checkUi() throws Exception {
        ConfigFile config = PhysicsRecorder.configFile();
        check(config != null && config.file().isFile(), "no configuration file");
        check(config.invalidValues().isEmpty(), "invalid configuration values "
                + config.invalidValues());
        check(capture.config().autoStart, "autoStart is off in " + config.file()
                + "; the self-test needs it");
        Object command = ClientCommandHandler.instance.getCommands().get(PrcCommand.NAME);
        check(command instanceof PrcCommand, "/prc is not registered: " + command);
        int found = 0;
        for (KeyBinding binding : mc.gameSettings.keyBindings) {
            if (RecorderUi.CATEGORY.equals(binding.getKeyCategory())
                    && (RecorderUi.TOGGLE_DESCRIPTION.equals(binding.getKeyDescription())
                    || RecorderUi.MARKER_DESCRIPTION.equals(binding.getKeyDescription()))) {
                found++;
            }
        }
        check(found == 2, found + " key bindings of the recorder registered, expected 2");
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: config {} loaded, /prc and "
                + "2 key bindings registered", config.file());
    }

    /**
     * With {@code autoInput=false} (the default) nothing of {@code auto/} is on the event bus and
     * {@code /prc auto run} refuses; {@code enable} registers it, {@code disable} takes it off
     * again and saves the option as off.
     */
    private void checkAutoInputGate() throws Exception {
        final ConfigFile config = PhysicsRecorder.configFile();
        check(!capture.config().autoInput, "autoInput is on in " + config.file()
                + "; the self-test needs it off");
        final AutoInputGate gate = RecorderUi.installed().actions().auto();
        check(gate != null, "no automated-input gate");
        checkAutoRegistered(gate, false, "with autoInput off");
        final List<String> chat = new ArrayList<String>();
        runOnMainThread(new Runnable() {
            @Override
            public void run() {
                ChatOutput.tap = chat;
                try {
                    autoCommand("/prc auto run 3 20", chat, "Automated inputs are disabled");
                    checkAutoRegistered(gate, false, "after a refused run");
                    autoCommand("/prc auto stop", chat, "No automated run is active");
                    autoCommand("/prc auto enable", chat, "Automated inputs enabled");
                    check(chat.contains(AutoInputGate.NOTICE.get(1)), "no notice: " + chat);
                    checkAutoRegistered(gate, true, "after enable");
                    // Not in a world and not recording: refused by the runtime.
                    autoCommand("/prc auto run 3 20 aim=lock", chat, "Automated run refused");
                    check(gate.hud() == null, "a run is active: " + gate.hud());
                    autoCommand("/prc auto disable", chat, "Automated inputs disabled");
                    checkAutoRegistered(gate, false, "after disable");
                    check(!capture.config().autoInput, "autoInput still on after disable");
                } finally {
                    ChatOutput.tap = null;
                }
            }
        });
        check(config.awaitWrites(10000), "the configuration was not written");
        String text = new String(java.nio.file.Files.readAllBytes(config.file().toPath()),
                StandardCharsets.UTF_8);
        check(text.contains("B:autoInput=false"), "autoInput=false not saved in "
                + config.file());
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: automated inputs off by "
                + "default, nothing of auto/ registered; enable/run refused/disable as expected");
    }

    private static void autoCommand(String line, List<String> chat, String expected) {
        chat.clear();
        int result = ClientCommandHandler.instance.executeCommand(Minecraft.getMinecraft().thePlayer,
                line);
        check(result == 1, line + ": executeCommand returned " + result);
        check(!chat.isEmpty() && chat.get(0).startsWith(expected), line + ": " + chat);
    }

    // Registration of the runtime: the gate, the stop listener and the event bus agree.
    private void checkAutoRegistered(AutoInputGate gate, boolean expected, String when)
            throws RuntimeException {
        check(gate.isRegistered() == expected, "gate registered=" + gate.isRegistered() + " "
                + when);
        check((capture.stopListener() != null) == expected, "stop listener "
                + capture.stopListener() + " " + when);
        check(!MouseLock.isLocked(), "the mouse is locked " + when);
        int found = autoListeners(new TickEvent.ClientTickEvent(TickEvent.Phase.START))
                + autoListeners(new TickEvent.PlayerTickEvent(TickEvent.Phase.START, null))
                + autoListeners(new GuiOpenEvent(null));
        check(found == (expected ? 3 : 0), found + " listeners of auto/ on the event bus " + when);
    }

    // Listeners of auto/ classes registered on the Forge bus for the event's type.
    private static int autoListeners(Event event) {
        try {
            java.lang.reflect.Field busId = EventBus.class.getDeclaredField("busID");
            busId.setAccessible(true);
            int id = busId.getInt(MinecraftForge.EVENT_BUS);
            int found = 0;
            for (IEventListener listener : event.getListenerList().getListeners(id)) {
                if (String.valueOf(listener).contains("physicsrecorder.auto.")) {
                    found++;
                }
            }
            return found;
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("cannot read the event bus", e);
        }
    }

    private void checkSessionInfo(PrcFile.Frame frame) throws Exception {
        PrcFile.Cursor in = frame.payload();
        check(in.u8() == 1, "SESSION_INFO version");
        String text = in.str();
        check(in.remaining() == 0, "SESSION_INFO length");
        JsonObject json = new JsonParser().parse(text).getAsJsonObject();
        for (String key : new String[] {"username", "uuid", "settings", "display", "mods",
                "forge", "config", "java", "os"}) {
            check(json.has(key), "SESSION_INFO has no " + key);
        }
        check(json.getAsJsonObject("settings").getAsJsonObject("keys").has("key.attack"),
                "SESSION_INFO has no key bindings");
        check(json.getAsJsonObject("config").equals(capture.config().toJson()),
                "SESSION_INFO config is not the loaded configuration");
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test: SESSION_INFO {}", text);
    }

    private static void expectCount(int[] counts, RecordType type, int expected) {
        check(counts[type.id] == expected, counts[type.id] + " " + type + " records, expected "
                + expected);
    }

    private void awaitMainMenu() throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(TIMEOUT_SECONDS);
        while (!(mc.currentScreen instanceof GuiMainMenu)) {
            check(System.nanoTime() - deadline < 0, "no main menu");
            Thread.sleep(100);
        }
        // The game loop runs: it has taken a task.
        runOnMainThread(new Runnable() {
            @Override
            public void run() {
            }
        });
    }

    // The client's pipeline without the layers below the packet codec, and with the same names.
    private void openChannel() {
        channel = new EmbeddedChannel(new ChannelInitializer<Channel>() {
            @Override
            protected void initChannel(Channel ch) {
                ch.pipeline()
                        .addLast("decoder",
                                new MessageDeserializer(EnumPacketDirection.CLIENTBOUND))
                        .addLast("encoder",
                                new MessageSerializer(EnumPacketDirection.SERVERBOUND))
                        .addLast("packet_handler", manager);
            }
        });
        check(manager.channel() == channel, "the connection did not become active");
        manager.setNetHandler(newHandler());
        manager.setConnectionState(EnumConnectionState.PLAY);
    }

    /**
     * A packet handler that does what the game's does with every packet: pass it to the main
     * thread when called on another one. Keep-alive packets are handled where they arrive, as
     * in the game.
     */
    private INetHandlerPlayClient newHandler() {
        return (INetHandlerPlayClient) Proxy.newProxyInstance(
                INetHandlerPlayClient.class.getClassLoader(),
                new Class<?>[] {INetHandlerPlayClient.class},
                new InvocationHandler() {
                    @Override
                    public Object invoke(Object proxy, Method method, Object[] args) {
                        if (method.getDeclaringClass() == Object.class) {
                            return invokeObjectMethod(proxy, method, args);
                        }
                        if (args != null && args.length == 1 && args[0] instanceof Packet) {
                            handle((Packet<?>) args[0], (INetHandlerPlayClient) proxy);
                        }
                        // What is left is onDisconnect.
                        return null;
                    }
                });
    }

    @SuppressWarnings({"unchecked", "rawtypes"})
    private void handle(Packet<?> packet, INetHandlerPlayClient handler) {
        handlerCalls.incrementAndGet();
        if (!(packet instanceof S00PacketKeepAlive)) {
            // Off the main thread this queues the packet and leaves with an exception.
            PacketThreadUtil.checkThreadAndEnqueue((Packet) packet, handler, mc);
        }
        handlerApplies.incrementAndGet();
    }

    private static Object invokeObjectMethod(Object proxy, Method method, Object[] args) {
        if (method.getName().equals("equals")) {
            return proxy == args[0];
        }
        if (method.getName().equals("hashCode")) {
            return System.identityHashCode(proxy);
        }
        return "SelfTest handler";
    }

    /**
     * Passes one frame to the decoder, as the frame splitter of a real connection does.
     *
     * @param recorded whether the packet policy keeps this packet
     */
    private void feed(byte[] frame, boolean recorded) {
        channel.writeInbound(Unpooled.wrappedBuffer(frame));
        // The connection closes its channel when the decoder throws.
        check(channel.isOpen(), "the decoder rejected the frame " + hex(frame));
        fed++;
        if (recorded) {
            expectedRx++;
            expectedApplies++;
        }
    }

    // Recorded, but applied by the handler at once: no apply records.
    private void feedKeepAlive(int id) {
        channel.writeInbound(Unpooled.wrappedBuffer(frame(0x00).varInt(id).done()));
        check(channel.isOpen(), "the decoder rejected the keep-alive frame");
        fed++;
        fedOnNetworkThread++;
        expectedRx++;
    }

    private void send(Packet<?> packet) {
        manager.sendPacket(packet);
        collectSent(1);
    }

    private void sendFromThreadNamed(String name, final Packet<?> packet) throws Exception {
        final AtomicReference<Throwable> failure = new AtomicReference<Throwable>();
        Thread thread = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    manager.sendPacket(packet);
                } catch (Throwable t) {
                    failure.set(t);
                }
            }
        }, name);
        thread.setDaemon(true);
        thread.start();
        thread.join(TimeUnit.SECONDS.toMillis(TIMEOUT_SECONDS));
        check(!thread.isAlive(), "the thread " + name + " did not end");
        if (failure.get() != null) {
            throw new IllegalStateException("send on the thread " + name, failure.get());
        }
        collectSent(1);
    }

    /** Takes the frames that the encoder has written and logs them for the comparison. */
    private void collectSent(int count) {
        for (int i = 0; i < count; i++) {
            Object written = channel.readOutbound();
            check(written instanceof ByteBuf, "the encoder wrote " + written);
            ByteBuf buffer = (ByteBuf) written;
            byte[] bytes = new byte[buffer.readableBytes()];
            buffer.readBytes(bytes);
            buffer.release();
            sent++;
            PhysicsRecorder.LOGGER.info("[PhysicsRecorder] self-test sent: {}", hex(bytes));
        }
        check(channel.readOutbound() == null, "the encoder wrote more than " + count + " frames");
    }

    // The embedded channel does its work on the calling thread and is not thread-safe: this
    // thread waits while the main thread uses it.
    private void runOnMainThread(Runnable task) throws Exception {
        mc.addScheduledTask(task).get(TIMEOUT_SECONDS, TimeUnit.SECONDS);
    }

    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new IllegalStateException(message);
        }
    }

    // Frames, written field by field after the layouts of docs/validation/network.md section J.

    private static byte[] joinGame(int ownId) {
        return frame(0x01).i32(ownId).u8(0).u8(0).u8(1).u8(20).string("default").u8(0).done();
    }

    private static byte[] timeUpdate() {
        return frame(0x03).i64(1000).i64(6000).done();
    }

    private static byte[] spawnPlayer(int id) {
        return frame(0x0C).varInt(id).i64(0x1122334455667788L).i64(0x99AABBCCDDEEFF00L)
                .i32(320).i32(2048).i32(-640).u8(64).u8(0).i16(0).u8(0x7F).done();
    }

    private static byte[] spawnObject(int id, int type) {
        return frame(0x0E).varInt(id).u8(type).i32(0).i32(2048).i32(0).u8(0).u8(0).i32(0).done();
    }

    private static byte[] entityVelocity(int id) {
        return frame(0x12).varInt(id).i16(3200).i16(2880).i16(-1600).done();
    }

    private static byte[] destroyEntities(int id) {
        return frame(0x13).varInt(1).varInt(id).done();
    }

    private static byte[] entityRelMove(int id) {
        return frame(0x15).varInt(id).u8(4).u8(0).u8(-4).u8(1).done();
    }

    private static byte[] entityStatus(int id) {
        return frame(0x1A).i32(id).u8(2).done();
    }

    private static byte[] chunkData() {
        return frame(0x21).i32(3).i32(-3).u8(1).i16(0).varInt(0).done();
    }

    private static byte[] chat(String json) {
        return frame(0x02).string(json).u8(0).done();
    }

    private static byte[] soundEffect(String name) {
        return frame(0x29).string(name).i32(80).i32(512).i32(-80).f32(1.0f).u8(63).done();
    }

    private static byte[] customPayload(String channelName, byte[] data) {
        return frame(0x3F).string(channelName).raw(data).done();
    }

    private static byte[] brand() {
        return new FrameBuilder().string("vanilla").done();
    }

    private static C02PacketUseEntity useEntity(int id) throws Exception {
        // The constructors want an Entity. Target id, then action 1 (attack).
        C02PacketUseEntity packet = new C02PacketUseEntity();
        byte[] body = new FrameBuilder().varInt(id).varInt(1).done();
        packet.readPacketData(new PacketBuffer(Unpooled.wrappedBuffer(body)));
        return packet;
    }

    private static FrameBuilder frame(int packetId) {
        return new FrameBuilder().u8(packetId);
    }

    private static String hex(byte[] bytes) {
        StringBuilder result = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            result.append(Character.forDigit((b >> 4) & 0xF, 16));
            result.append(Character.forDigit(b & 0xF, 16));
        }
        return result.toString();
    }

    /** Collects the {@code value} (classes) and {@code targets} (names) of a {@code @Mixin}. */
    private static final class TargetCollector extends AnnotationVisitor {

        private final List<String> found;

        TargetCollector(List<String> found) {
            super(Opcodes.ASM5);
            this.found = found;
        }

        @Override
        public AnnotationVisitor visitArray(String element) {
            if (!"value".equals(element) && !"targets".equals(element)) {
                return null;
            }
            return new AnnotationVisitor(Opcodes.ASM5) {
                @Override
                public void visit(String unused, Object value) {
                    found.add(value instanceof Type ? ((Type) value).getClassName()
                            : ((String) value).replace('/', '.'));
                }
            };
        }
    }

    /** Writes the protocol's encodings; numbers are big-endian. */
    private static final class FrameBuilder {

        private final PacketBuffer buffer = new PacketBuffer(Unpooled.buffer());

        FrameBuilder u8(int value) {
            buffer.writeByte(value);
            return this;
        }

        FrameBuilder i16(int value) {
            buffer.writeShort(value);
            return this;
        }

        FrameBuilder i32(int value) {
            buffer.writeInt(value);
            return this;
        }

        FrameBuilder i64(long value) {
            buffer.writeLong(value);
            return this;
        }

        FrameBuilder f32(float value) {
            buffer.writeFloat(value);
            return this;
        }

        FrameBuilder varInt(int value) {
            buffer.writeVarIntToBuffer(value);
            return this;
        }

        FrameBuilder string(String value) {
            buffer.writeString(value);
            return this;
        }

        FrameBuilder raw(byte[] bytes) {
            buffer.writeBytes(bytes);
            return this;
        }

        byte[] done() {
            byte[] result = new byte[buffer.readableBytes()];
            buffer.readBytes(result);
            return result;
        }
    }
}
