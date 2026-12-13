package me.biquaternions.physicsrecorder;

import me.biquaternions.physicsrecorder.auto.AutoInput;
import me.biquaternions.physicsrecorder.auto.AutoInputGate;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import me.biquaternions.physicsrecorder.capture.PacketCapture;
import me.biquaternions.physicsrecorder.capture.TickHooks;
import me.biquaternions.physicsrecorder.config.ConfigFile;
import me.biquaternions.physicsrecorder.selftest.AutoDriver;
import me.biquaternions.physicsrecorder.selftest.CombatDriver;
import me.biquaternions.physicsrecorder.selftest.LifecycleDriver;
import me.biquaternions.physicsrecorder.selftest.SelfTest;
import me.biquaternions.physicsrecorder.ui.RecorderActions;
import me.biquaternions.physicsrecorder.ui.RecorderUi;
import net.minecraft.client.Minecraft;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.event.FMLInitializationEvent;
import net.minecraftforge.fml.common.event.FMLLoadCompleteEvent;
import net.minecraftforge.fml.common.event.FMLPreInitializationEvent;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

@Mod(modid = PhysicsRecorder.MODID, name = PhysicsRecorder.NAME, version = PhysicsRecorder.VERSION,
        clientSideOnly = true, acceptedMinecraftVersions = "[1.8.9]")
public class PhysicsRecorder {

    public static final String MODID = "physicsrecorder";
    public static final String NAME = "PhysicsRecorder";
    public static final String VERSION = BuildInfo.VERSION;

    public static final Logger LOGGER = LogManager.getLogger(NAME);

    // Null if the file could not be used; the defaults apply then.
    private static volatile ConfigFile configFile;

    /** The loaded configuration file, null before preInit or if it could not be used. */
    public static ConfigFile configFile() {
        return configFile;
    }

    @Mod.EventHandler
    public void preInit(FMLPreInitializationEvent event) {
        LOGGER.info("PhysicsRecorder {} pre-initialization", VERSION);
        CaptureController controller =
                new CaptureController(Minecraft.getMinecraft().mcDataDir, VERSION);
        // Before the hooks are installed: the first connection already uses the loaded values.
        configFile = ConfigFile.load(event.getSuggestedConfigurationFile(), controller.config());
        controller.recorder().installShutdownHook();
        PacketCapture.install(controller);
    }

    @Mod.EventHandler
    public void init(FMLInitializationEvent event) {
        LOGGER.info("PhysicsRecorder {} initialization", VERSION);
        final CaptureController controller = PacketCapture.controller();
        TickHooks.install(controller);
        // Automated inputs (PLAN §16.11): registered on the event bus only while autoInput is on.
        AutoInputGate auto = new AutoInputGate(controller.config(), on -> {
            ConfigFile file = configFile;
            if (file != null) {
                file.setAutoInput(on);
            } else {
                controller.config().autoInput = on;
            }
        }, new AutoInput(controller));
        auto.startup();
        RecorderActions actions = new RecorderActions(controller, on -> {
            ConfigFile file = configFile;
            if (file != null) {
                file.setRecordEverything(on);
            } else {
                controller.config().recordEverything = on;
            }
        }, auto);
        RecorderUi.install(controller, actions);
    }

    @Mod.EventHandler
    public void loadComplete(FMLLoadCompleteEvent event) {
        // Development aid, see SelfTest. The class is not even loaded without the property.
        if (Boolean.getBoolean("prc.selfTest")) {
            SelfTest.start();
        }
        // Development aid for the live combat test, see CombatDriver; same rule.
        if (System.getProperty("prc.selfTest.combat") != null) {
            CombatDriver.install(PacketCapture.controller());
        }
        // Development aids for the live lifecycle test, see LifecycleDriver; same rule.
        if (Boolean.getBoolean(LifecycleDriver.PROPERTY)
                || System.getProperty(LifecycleDriver.ROTATE_PROPERTY) != null) {
            LifecycleDriver.install(PacketCapture.controller());
        }
        // Development aid for the live test of the automated inputs, see AutoDriver; same rule.
        if (System.getProperty(AutoDriver.PROPERTY) != null) {
            AutoDriver.install(PacketCapture.controller());
        }
    }
}
