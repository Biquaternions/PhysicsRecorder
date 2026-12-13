package me.biquaternions.physicsrecorder.ui;

import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.core.RecorderStats;
import net.minecraft.client.Minecraft;
import net.minecraft.client.settings.KeyBinding;
import net.minecraft.util.EnumChatFormatting;
import net.minecraftforge.client.ClientCommandHandler;
import net.minecraftforge.client.event.RenderGameOverlayEvent;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.client.registry.ClientRegistry;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import net.minecraftforge.fml.common.gameevent.TickEvent;

/**
 * Key bindings, the {@code /prc} command, the HUD line and the chat line after an error. All of
 * it runs on the main thread; every handler ends in {@link CaptureController#fail} if something
 * goes wrong. The HUD line ends with {@code AUTO n/count} while an automated run is active.
 */
public final class RecorderUi {

    public static final String CATEGORY = "PhysicsRecorder";
    public static final String TOGGLE_DESCRIPTION = "Toggle recording";
    public static final String MARKER_DESCRIPTION = "Insert marker";

    private static final long HUD_REFRESH_NANOS = 250000000L;

    private static volatile RecorderUi installed;

    private final Minecraft mc = Minecraft.getMinecraft();
    private final CaptureController controller;
    private final RecorderActions actions;
    private final KeyBinding toggleKey = new KeyBinding(TOGGLE_DESCRIPTION, 0, CATEGORY);
    private final KeyBinding markerKey = new KeyBinding(MARKER_DESCRIPTION, 0, CATEGORY);

    private int errorsSeen;

    // The HUD line is rebuilt at most every HUD_REFRESH_NANOS and when the state changes.
    private String hudLine;
    private long hudBuiltAt;
    // 0 idle, -1 stopped on error, otherwise the session number of the recording.
    private int hudState;
    // The AUTO part of the line when it was built; null without a run.
    private String hudAuto;

    private RecorderUi(CaptureController controller, RecorderActions actions) {
        this.controller = controller;
        this.actions = actions;
        this.errorsSeen = controller.errorCount();
    }

    /** Registers key bindings, the command and the event handlers. Call once, in init. */
    public static RecorderUi install(CaptureController controller, RecorderActions actions) {
        RecorderUi ui = new RecorderUi(controller, actions);
        ClientRegistry.registerKeyBinding(ui.toggleKey);
        ClientRegistry.registerKeyBinding(ui.markerKey);
        ClientCommandHandler.instance.registerCommand(new PrcCommand(controller, actions));
        MinecraftForge.EVENT_BUS.register(ui);
        installed = ui;
        return ui;
    }

    /** The installed instance, null before init. */
    public static RecorderUi installed() {
        return installed;
    }

    public RecorderActions actions() {
        return actions;
    }

    public KeyBinding toggleKey() {
        return toggleKey;
    }

    public KeyBinding markerKey() {
        return markerKey;
    }

    @SubscribeEvent
    public void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        try {
            // Presses are counted by this tick's input handling. While a screen is open they are
            // thrown away, so that none fires later.
            boolean active = mc.currentScreen == null;
            while (toggleKey.isPressed()) {
                if (active) {
                    ChatOutput.print(actions.toggle());
                }
            }
            while (markerKey.isPressed()) {
                if (active) {
                    ChatOutput.print(actions.mark(RecorderActions.KEY_MARKER_TEXT));
                }
            }
            RecorderActions.Reply stopped = actions.afterTick();
            if (stopped != null) {
                ChatOutput.print(stopped);
            }
            int errors = controller.errorCount();
            if (errors != errorsSeen) {
                errorsSeen = errors;
                ChatOutput.print("Recorder stopped on an error: " + controller.lastError(), true);
            }
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    @SubscribeEvent
    public void onOverlayText(RenderGameOverlayEvent.Text event) {
        try {
            int session = controller.recordingSession();
            int state = session != 0 ? session : controller.error() != null ? -1 : 0;
            if (state == 0) {
                hudState = 0;
                return;
            }
            long now = System.nanoTime();
            String auto = actions.auto() != null ? actions.auto().hud() : null;
            boolean autoChanged = auto == null ? hudAuto != null : !auto.equals(hudAuto);
            if (state != hudState || hudLine == null || autoChanged
                    || now - hudBuiltAt >= HUD_REFRESH_NANOS) {
                RecorderStats stats = controller.recorder().stats();
                String line = HudFormat.line(state < 0, stats.elapsedNanos, stats.queueDepth,
                        stats.droppedRecords, stats.fileBytes);
                if (auto != null) {
                    line = line + "  " + auto;
                }
                hudAuto = auto;
                hudLine = state < 0 ? EnumChatFormatting.RED + line : line;
                hudState = state;
                hudBuiltAt = now;
            }
            event.left.add(hudLine);
        } catch (Throwable t) {
            controller.fail(t);
        }
    }
}
