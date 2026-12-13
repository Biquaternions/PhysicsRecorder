package me.biquaternions.physicsrecorder.config;

import java.io.File;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;
import net.minecraftforge.common.config.ConfigCategory;
import net.minecraftforge.common.config.Configuration;
import net.minecraftforge.common.config.Property;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

/**
 * {@code config/physicsrecorder.cfg}: loads it into a {@link CaptureConfig} (see
 * {@link ConfigSchema} for the keys) and writes the values that the commands change back.
 *
 * <p>Forge's {@code Configuration} is not thread safe. It is loaded on the calling thread (in
 * preInit); after that every access goes through one background thread, so that a command never
 * waits for the disk on the main thread.
 */
public final class ConfigFile {

    private static final Logger LOGGER = LogManager.getLogger("PhysicsRecorder");

    private final Configuration forge;
    private final CaptureConfig target;
    private final List<String> invalid = new ArrayList<String>();
    private ExecutorService io;

    private ConfigFile(Configuration forge, CaptureConfig target) {
        this.forge = forge;
        this.target = target;
    }

    /**
     * Loads {@code file} into {@code target}, creating the file with every key if it is missing.
     * Invalid values are replaced by their defaults, in {@code target} and in the file, and
     * reported in one log line. If the file cannot be used at all, {@code target} gets the
     * defaults and null is returned.
     */
    public static ConfigFile load(File file, CaptureConfig target) {
        try {
            ConfigFile config = new ConfigFile(new Configuration(file), target);
            config.read();
            return config;
        } catch (Throwable t) {
            ConfigSchema.applyDefaults(target);
            LOGGER.error("[PhysicsRecorder] config: cannot use " + file + ", using the defaults", t);
            return null;
        }
    }

    /** The {@code key=value} texts of the invalid values found by the load. */
    public List<String> invalidValues() {
        return invalid;
    }

    public File file() {
        return forge.getConfigFile();
    }

    private void read() {
        // The raw texts first: Forge's typed getters below replace unreadable values silently.
        final Map<ConfigSchema.Entry, String> texts = new HashMap<ConfigSchema.Entry, String>();
        List<ConfigSchema.Entry> rejected = ConfigSchema.load(new ConfigSchema.Source() {
            @Override
            public String text(String category, String key) {
                Property property = raw(category, key);
                if (property == null) {
                    return null;
                }
                texts.put(ConfigSchema.entry(key), property.getString());
                return property.getString();
            }

            @Override
            public String[] list(String category, String key) {
                Property property = raw(category, key);
                if (property == null) {
                    return null;
                }
                String[] values = property.isList() ? property.getStringList()
                        : new String[] {property.getString()};
                return values == null ? new String[0] : values;
            }
        }, target);

        for (ConfigSchema.Entry entry : ConfigSchema.ENTRIES) {
            Property property = define(entry);
            if (rejected.contains(entry)) {
                if (entry instanceof ConfigSchema.SoundsEntry) {
                    property.set(((ConfigSchema.SoundsEntry) entry).defaultValues());
                } else {
                    property.set(entry.defaultText());
                }
                invalid.add(entry.key + "=" + texts.get(entry));
            }
        }
        if (!invalid.isEmpty()) {
            LOGGER.warn("[PhysicsRecorder] config: invalid values replaced by their defaults: {}",
                    invalid);
        }
        if (forge.hasChanged()) {
            forge.save();
        }
    }

    private Property raw(String category, String key) {
        if (!forge.hasKey(category, key)) {
            return null;
        }
        ConfigCategory values = forge.getCategory(category);
        return values.get(key);
    }

    // Creates the property if it is missing, and sets its comment, default and range.
    private Property define(ConfigSchema.Entry entry) {
        String comment = entry.comment;
        if (entry instanceof ConfigSchema.BooleanEntry) {
            ConfigSchema.BooleanEntry e = (ConfigSchema.BooleanEntry) entry;
            return forge.get(e.category, e.key, e.defaultValue, comment);
        }
        if (entry instanceof ConfigSchema.IntEntry) {
            ConfigSchema.IntEntry e = (ConfigSchema.IntEntry) entry;
            return forge.get(e.category, e.key, e.defaultValue, comment, e.min, e.max);
        }
        if (entry instanceof ConfigSchema.DoubleEntry) {
            ConfigSchema.DoubleEntry e = (ConfigSchema.DoubleEntry) entry;
            return forge.get(e.category, e.key, e.defaultValue, comment, e.min, e.max);
        }
        ConfigSchema.SoundsEntry e = (ConfigSchema.SoundsEntry) entry;
        return forge.get(e.category, e.key, e.defaultValues(), comment);
    }

    /**
     * Sets {@code recordEverything} in the capture configuration at once and in the file in the
     * background.
     */
    public void setRecordEverything(final boolean on) {
        target.recordEverything = on;
        final ConfigSchema.Entry entry = ConfigSchema.entry(ConfigSchema.KEY_RECORD_EVERYTHING);
        background(new Runnable() {
            @Override
            public void run() {
                define(entry).set(on);
                forge.save();
            }
        });
    }

    /**
     * Sets {@code autoInput} in the capture configuration at once and in the file in the
     * background ({@code /prc auto enable|disable}).
     */
    public void setAutoInput(final boolean on) {
        target.autoInput = on;
        final ConfigSchema.Entry entry = ConfigSchema.entry(ConfigSchema.KEY_AUTO_INPUT);
        background(new Runnable() {
            @Override
            public void run() {
                define(entry).set(on);
                forge.save();
            }
        });
    }

    /**
     * Waits until the writes queued so far are done, for at most {@code timeoutMillis}. For
     * tests and the shutdown of a test.
     */
    public boolean awaitWrites(long timeoutMillis) throws InterruptedException {
        final CountDownLatch done = new CountDownLatch(1);
        background(done::countDown);
        return done.await(timeoutMillis, TimeUnit.MILLISECONDS);
    }

    private synchronized void background(final Runnable task) {
        if (io == null) {
            io = Executors.newSingleThreadExecutor(runnable -> {
                Thread thread = new Thread(runnable, "PhysicsRecorder-Config");
                thread.setDaemon(true);
                return thread;
            });
        }
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    task.run();
                } catch (Throwable t) {
                    LOGGER.error("[PhysicsRecorder] config: cannot write " + forge.getConfigFile(), t);
                }
            }
        });
    }
}
