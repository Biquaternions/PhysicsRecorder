package me.biquaternions.physicsrecorder.config;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;
import org.junit.jupiter.api.Test;

class ConfigSchemaTest {

    /** Values as a file would hold them, keyed by "category.key". */
    private static final class MapSource implements ConfigSchema.Source {

        final Map<String, String> texts = new HashMap<String, String>();
        final Map<String, String[]> lists = new HashMap<String, String[]>();

        MapSource put(String category, String key, String text) {
            texts.put(category + "." + key, text);
            return this;
        }

        @Override
        public String text(String category, String key) {
            return texts.get(category + "." + key);
        }

        @Override
        public String[] list(String category, String key) {
            return lists.get(category + "." + key);
        }
    }

    private static List<String> keys(List<ConfigSchema.Entry> entries) {
        List<String> keys = new ArrayList<String>();
        for (ConfigSchema.Entry entry : entries) {
            keys.add(entry.key);
        }
        return keys;
    }

    @Test
    void anEmptyFileGivesTheDefaultsOfCaptureConfig() {
        CaptureConfig loaded = new CaptureConfig();
        // Something else first, so that the load has to set every value.
        loaded.autoStart = false;
        loaded.compress = false;
        loaded.recordEverything = true;
        loaded.perFrameLook = false;
        loaded.autoInput = true;
        loaded.rotateBytes = 5;
        loaded.snapshotRadius = 3;
        loaded.maxPacketBytes = 9;
        loaded.setSounds(Arrays.asList("x"));

        assertTrue(ConfigSchema.load(new MapSource(), loaded).isEmpty());
        assertEquals(new CaptureConfig().toJson(), loaded.toJson());
    }

    @Test
    void defaultsMatchTheSpecifiedValues() {
        CaptureConfig defaults = new CaptureConfig();
        ConfigSchema.applyDefaults(defaults);
        assertTrue(defaults.autoStart);
        assertTrue(defaults.compress);
        assertTrue(defaults.perFrameLook);
        assertFalse(defaults.recordChat);
        assertFalse(defaults.recordMobs);
        assertFalse(defaults.recordEverything);
        assertFalse(defaults.autoInput);
        assertEquals(512L * 1024 * 1024, defaults.rotateBytes);
        assertEquals(16.0, defaults.snapshotRadius);
        assertEquals(8, defaults.snapshotMaxPlayers);
        assertEquals(CaptureConfig.DEFAULT_SOUNDS, defaults.sounds().patterns());
        assertEquals(new CaptureConfig().toJson(), defaults.toJson());
    }

    @Test
    void keysAreUniqueAndCoverEveryConfigField() {
        Set<String> keys = new HashSet<String>();
        for (ConfigSchema.Entry entry : ConfigSchema.ENTRIES) {
            assertTrue(keys.add(entry.key), entry.key);
            assertNotNull(entry.comment);
            assertFalse(entry.defaultText().isEmpty());
        }
        // Every value of the SESSION_INFO config object comes from the file; rotateBytes is
        // written as rotateMegabytes.
        for (Map.Entry<String, com.google.gson.JsonElement> value
                : new CaptureConfig().toJson().entrySet()) {
            String field = value.getKey();
            String key = field.equals("rotateBytes") ? "rotateMegabytes" : field;
            assertTrue(keys.contains(key), field);
        }
    }

    @Test
    void validValuesAreApplied() {
        MapSource source = new MapSource()
                .put("general", "autoStart", "false")
                .put("general", "compress", " FALSE ")
                .put("general", "rotateMegabytes", "0")
                .put("general", "autoInput", "true")
                .put("capture", "recordEverything", "true")
                .put("capture", "recordChat", "True")
                .put("capture", "recordMobs", "true")
                .put("capture", "perFrameLook", "false")
                .put("capture", "snapshotRadius", "24.5")
                .put("capture", "snapshotMaxPlayers", "0")
                .put("limits", "maxPacketBytes", "1")
                .put("limits", "playerListBytes", "2097152")
                .put("limits", "customPayloadBytes", "128")
                .put("limits", "chatBytes", "256");
        source.lists.put("capture.sounds", new String[] {"random.bow", " ", "mob.*"});
        CaptureConfig loaded = new CaptureConfig();

        assertTrue(ConfigSchema.load(source, loaded).isEmpty());
        assertFalse(loaded.autoStart);
        assertFalse(loaded.compress);
        assertEquals(0, loaded.rotateBytes);
        assertTrue(loaded.autoInput);
        assertTrue(loaded.recordEverything);
        assertTrue(loaded.recordChat);
        assertTrue(loaded.recordMobs);
        assertFalse(loaded.perFrameLook);
        assertEquals(24.5, loaded.snapshotRadius);
        assertEquals(0, loaded.snapshotMaxPlayers);
        assertEquals(1, loaded.maxPacketBytes);
        assertEquals(2097152, loaded.playerListBytes);
        assertEquals(128, loaded.customPayloadBytes);
        assertEquals(256, loaded.chatBytes);
        assertEquals(Arrays.asList("random.bow", "mob.*"), loaded.sounds().patterns());

        CaptureConfig mb = new CaptureConfig();
        ConfigSchema.load(new MapSource().put("general", "rotateMegabytes", "3"), mb);
        assertEquals(3L * 1024 * 1024, mb.rotateBytes);
    }

    @Test
    void invalidValuesFallBackToTheirDefaults() {
        MapSource source = new MapSource()
                .put("general", "autoStart", "yes")
                .put("general", "rotateMegabytes", "-1")
                .put("capture", "recordEverything", "1")
                .put("capture", "snapshotRadius", "NaN")
                .put("capture", "snapshotMaxPlayers", "8.5")
                .put("limits", "maxPacketBytes", "0")
                .put("limits", "playerListBytes", "2097153")
                .put("limits", "chatBytes", "")
                .put("capture", "recordChat", "true");
        CaptureConfig loaded = new CaptureConfig();
        loaded.autoStart = false;
        loaded.snapshotRadius = 1;

        List<ConfigSchema.Entry> invalid = ConfigSchema.load(source, loaded);
        assertEquals(Arrays.asList("autoStart", "rotateMegabytes", "recordEverything",
                "snapshotRadius", "snapshotMaxPlayers", "maxPacketBytes", "playerListBytes",
                "chatBytes"), keys(invalid));
        CaptureConfig expected = new CaptureConfig();
        // The one valid value is applied.
        expected.recordChat = true;
        assertEquals(expected.toJson(), loaded.toJson());

        // Out of range on the other side, and a number that is not finite.
        CaptureConfig other = new CaptureConfig();
        assertEquals(Arrays.asList("rotateMegabytes", "snapshotRadius"), keys(ConfigSchema.load(
                new MapSource().put("general", "rotateMegabytes", "99999999999")
                        .put("capture", "snapshotRadius", "Infinity"), other)));
        assertEquals(new CaptureConfig().toJson(), other.toJson());
    }
}
