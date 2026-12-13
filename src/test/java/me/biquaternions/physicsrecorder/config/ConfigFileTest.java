package me.biquaternions.physicsrecorder.config;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.File;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;
import net.minecraftforge.fml.relauncher.FMLInjectionData;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** The file through Forge's {@code Configuration}, as the game uses it. */
class ConfigFileTest {

    @TempDir
    Path dir;

    // Configuration takes the game directory from FML, which only the launcher sets.
    @BeforeAll
    static void gameDirectory() throws Exception {
        Field home = FMLInjectionData.class.getDeclaredField("minecraftHome");
        home.setAccessible(true);
        if (home.get(null) == null) {
            home.set(null, new File(".").getAbsoluteFile());
        }
    }

    private static String read(Path file) throws Exception {
        return new String(Files.readAllBytes(file), StandardCharsets.UTF_8);
    }

    @Test
    void aMissingFileIsCreatedWithTheDefaults() throws Exception {
        Path file = dir.resolve("physicsrecorder.cfg");
        CaptureConfig loaded = new CaptureConfig();
        loaded.autoStart = false;

        ConfigFile config = ConfigFile.load(file.toFile(), loaded);
        assertNotNull(config);
        assertTrue(config.invalidValues().isEmpty());
        assertEquals(new CaptureConfig().toJson(), loaded.toJson());
        String text = read(file);
        for (String line : new String[] {"general {", "capture {", "limits {",
                "B:autoStart=true", "B:compress=true", "I:rotateMegabytes=512",
                "B:autoInput=false", "B:recordEverything=false", "B:perFrameLook=true",
                "D:snapshotRadius=16.0", "I:snapshotMaxPlayers=8", "S:sounds <",
                "game.player.hurt*", "I:maxPacketBytes=65536", "I:chatBytes=512"}) {
            assertTrue(text.contains(line), line + " not in\n" + text);
        }
    }

    @Test
    void invalidValuesAreReplacedInTheConfigAndInTheFile() throws Exception {
        Path file = dir.resolve("physicsrecorder.cfg");
        Files.write(file, Arrays.asList(
                "general {",
                "    B:autoStart=maybe",
                "    I:rotateMegabytes=-5",
                "    B:compress=false",
                "}",
                "capture {",
                "    D:snapshotRadius=12.0",
                "    I:snapshotMaxPlayers=lots",
                "    S:sounds <",
                "        random.bow",
                "     >",
                "}"), StandardCharsets.UTF_8);
        CaptureConfig loaded = new CaptureConfig();

        ConfigFile config = ConfigFile.load(file.toFile(), loaded);
        assertEquals(Arrays.asList("autoStart=maybe", "rotateMegabytes=-5",
                "snapshotMaxPlayers=lots"), config.invalidValues());
        assertTrue(loaded.autoStart);
        assertEquals(512L * 1024 * 1024, loaded.rotateBytes);
        assertEquals(8, loaded.snapshotMaxPlayers);
        // The valid ones are kept.
        assertFalse(loaded.compress);
        assertEquals(12.0, loaded.snapshotRadius);
        assertEquals(Arrays.asList("random.bow"), loaded.sounds().patterns());

        String text = read(file);
        assertTrue(text.contains("B:autoStart=true"), text);
        assertTrue(text.contains("I:rotateMegabytes=512"), text);
        assertTrue(text.contains("I:snapshotMaxPlayers=8"), text);
        assertTrue(text.contains("B:compress=false"), text);
        assertTrue(text.contains("D:snapshotRadius=12.0"), text);

        // A second load finds nothing to complain about.
        CaptureConfig again = new CaptureConfig();
        assertTrue(ConfigFile.load(file.toFile(), again).invalidValues().isEmpty());
        assertEquals(loaded.toJson(), again.toJson());
    }

    @Test
    void recordEverythingIsWrittenBack() throws Exception {
        Path file = dir.resolve("physicsrecorder.cfg");
        CaptureConfig loaded = new CaptureConfig();
        ConfigFile config = ConfigFile.load(file.toFile(), loaded);

        config.setRecordEverything(true);
        // At once in memory, in the file in the background.
        assertTrue(loaded.recordEverything);
        assertTrue(config.awaitWrites(10000));
        assertTrue(read(file).contains("B:recordEverything=true"));

        CaptureConfig reloaded = new CaptureConfig();
        ConfigFile.load(file.toFile(), reloaded);
        assertTrue(reloaded.recordEverything);
        loaded.recordEverything = true;
        assertEquals(loaded.toJson(), reloaded.toJson());

        config.setRecordEverything(false);
        assertTrue(config.awaitWrites(10000));
        CaptureConfig off = new CaptureConfig();
        ConfigFile.load(file.toFile(), off);
        assertFalse(off.recordEverything);
    }
}
