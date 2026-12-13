package me.biquaternions.physicsrecorder.config;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import me.biquaternions.physicsrecorder.capture.CaptureConfig;

/**
 * The keys of {@code config/physicsrecorder.cfg}: category, name, default, valid range and how a
 * value is applied to {@link CaptureConfig}. Knows nothing about Forge, so that the parsing rules
 * can be tested on their own; {@link ConfigFile} connects it to Forge's {@code Configuration}.
 */
public final class ConfigSchema {

    public static final String GENERAL = "general";
    public static final String CAPTURE = "capture";
    public static final String LIMITS = "limits";

    /** Largest frame of protocol 47 (a three-byte length prefix). */
    static final int MAX_FRAME = 2097152;
    private static final int MAX_ROTATE_MEGABYTES = 1048576;
    private static final long MEGABYTE = 1024L * 1024L;

    public static final String KEY_RECORD_EVERYTHING = "recordEverything";
    public static final String KEY_AUTO_INPUT = "autoInput";

    /** One key of the file. */
    public abstract static class Entry {

        public final String category;
        public final String key;
        public final String comment;

        Entry(String category, String key, String comment) {
            this.category = category;
            this.key = key;
            this.comment = comment;
        }

        /**
         * Applies the value as written in the file.
         *
         * @return false if the text is not a valid value; nothing is applied then
         */
        abstract boolean apply(CaptureConfig target, String text);

        abstract void applyDefault(CaptureConfig target);

        /** The default as it is written in the file. */
        public abstract String defaultText();
    }

    static final class BooleanEntry extends Entry {

        interface Setter {
            void set(CaptureConfig target, boolean value);
        }

        final boolean defaultValue;
        private final Setter setter;

        BooleanEntry(String category, String key, boolean defaultValue, String comment,
                Setter setter) {
            super(category, key, comment);
            this.defaultValue = defaultValue;
            this.setter = setter;
        }

        @Override
        boolean apply(CaptureConfig target, String text) {
            String value = text.trim().toLowerCase(Locale.ROOT);
            if (!value.equals("true") && !value.equals("false")) {
                return false;
            }
            setter.set(target, value.equals("true"));
            return true;
        }

        @Override
        void applyDefault(CaptureConfig target) {
            setter.set(target, defaultValue);
        }

        @Override
        public String defaultText() {
            return Boolean.toString(defaultValue);
        }
    }

    static final class IntEntry extends Entry {

        interface Setter {
            void set(CaptureConfig target, int value);
        }

        final int defaultValue;
        final int min;
        final int max;
        private final Setter setter;

        IntEntry(String category, String key, int defaultValue, int min, int max, String comment,
                Setter setter) {
            super(category, key, comment);
            this.defaultValue = defaultValue;
            this.min = min;
            this.max = max;
            this.setter = setter;
        }

        @Override
        boolean apply(CaptureConfig target, String text) {
            int value;
            try {
                value = Integer.parseInt(text.trim());
            } catch (NumberFormatException e) {
                return false;
            }
            if (value < min || value > max) {
                return false;
            }
            setter.set(target, value);
            return true;
        }

        @Override
        void applyDefault(CaptureConfig target) {
            setter.set(target, defaultValue);
        }

        @Override
        public String defaultText() {
            return Integer.toString(defaultValue);
        }
    }

    static final class DoubleEntry extends Entry {

        interface Setter {
            void set(CaptureConfig target, double value);
        }

        final double defaultValue;
        final double min;
        final double max;
        private final Setter setter;

        DoubleEntry(String category, String key, double defaultValue, double min, double max,
                String comment, Setter setter) {
            super(category, key, comment);
            this.defaultValue = defaultValue;
            this.min = min;
            this.max = max;
            this.setter = setter;
        }

        @Override
        boolean apply(CaptureConfig target, String text) {
            double value;
            try {
                value = Double.parseDouble(text.trim());
            } catch (NumberFormatException e) {
                return false;
            }
            // Also false for NaN.
            if (!(value >= min && value <= max)) {
                return false;
            }
            setter.set(target, value);
            return true;
        }

        @Override
        void applyDefault(CaptureConfig target) {
            setter.set(target, defaultValue);
        }

        @Override
        public String defaultText() {
            return Double.toString(defaultValue);
        }
    }

    /** The sound allow-list. Every list is valid; blank entries are ignored. */
    static final class SoundsEntry extends Entry {

        SoundsEntry(String comment) {
            super(CAPTURE, "sounds", comment);
        }

        boolean apply(CaptureConfig target, String[] values) {
            target.setSounds(Arrays.asList(values));
            return true;
        }

        @Override
        boolean apply(CaptureConfig target, String text) {
            return apply(target, new String[] {text});
        }

        @Override
        void applyDefault(CaptureConfig target) {
            target.setSounds(CaptureConfig.DEFAULT_SOUNDS);
        }

        @Override
        public String defaultText() {
            return CaptureConfig.DEFAULT_SOUNDS.toString();
        }

        String[] defaultValues() {
            return CaptureConfig.DEFAULT_SOUNDS.toArray(new String[0]);
        }
    }

    static final SoundsEntry SOUNDS = new SoundsEntry("Sound names of S29 packets that are "
            + "recorded. A name ending in * matches every sound that starts with the text before "
            + "it.");

    /** Every key, in file order. */
    public static final List<Entry> ENTRIES = Collections.unmodifiableList(entries());

    private ConfigSchema() {
    }

    private static List<Entry> entries() {
        List<Entry> list = new ArrayList<Entry>();
        list.add(new BooleanEntry(GENERAL, "autoStart", true,
                "Start recording when a connection to a server reaches the play state. When off, "
                        + "nothing is recorded until /prc start.",
                (c, v) -> c.autoStart = v));
        list.add(new BooleanEntry(GENERAL, "compress", true,
                "Write the body of new recordings as a zlib stream (about 4 times smaller).",
                (c, v) -> c.compress = v));
        list.add(new IntEntry(GENERAL, "rotateMegabytes", 512, 0, MAX_ROTATE_MEGABYTES,
                "File size in MiB (as on disk) after which the recording continues in a new file "
                        + "on the same connection. 0: never.",
                (c, v) -> c.rotateBytes = v * MEGABYTE));
        list.add(new BooleanEntry(GENERAL, KEY_AUTO_INPUT, false,
                "Allow the automated attacker inputs (/prc auto run: clicks, aim, forward and "
                        + "sprint for a test partner; only on servers where automated input is "
                        + "permitted). Off: nothing of it is active and runs are refused. Also "
                        + "set by /prc auto enable|disable.",
                (c, v) -> c.autoInput = v));

        list.add(new BooleanEntry(CAPTURE, KEY_RECORD_EVERYTHING, false,
                "Record every packet that the packet policy would drop (debugging; large files). "
                        + "Chat still follows recordChat. Also set by /prc everything on|off.",
                (c, v) -> c.recordEverything = v));
        list.add(new BooleanEntry(CAPTURE, "recordChat", false,
                "Record the text of chat, tab-completion and sign packets instead of leaving it "
                        + "out.",
                (c, v) -> c.recordChat = v));
        list.add(new BooleanEntry(CAPTURE, "recordMobs", false,
                "Record mob spawns and track mobs like players.",
                (c, v) -> c.recordMobs = v));
        list.add(new BooleanEntry(CAPTURE, "perFrameLook", true,
                "Write a LOOK_DELTA record for every frame in which the mouse turned the player.",
                (c, v) -> c.perFrameLook = v));
        list.add(new DoubleEntry(CAPTURE, "snapshotRadius", 16.0, 0.0, 256.0,
                "Distance in blocks within which other players and projectiles are recorded "
                        + "every tick.",
                (c, v) -> c.snapshotRadius = v));
        list.add(new IntEntry(CAPTURE, "snapshotMaxPlayers", 8, 0, 1024,
                "Most other players recorded per tick, the nearest ones.",
                (c, v) -> c.snapshotMaxPlayers = v));
        list.add(SOUNDS);

        list.add(new IntEntry(LIMITS, "maxPacketBytes", 65536, 1, MAX_FRAME,
                "Kept bytes of a packet that has no limit of its own.",
                (c, v) -> c.maxPacketBytes = v));
        list.add(new IntEntry(LIMITS, "playerListBytes", 1048576, 1, MAX_FRAME,
                "Kept bytes of an S38 player list packet.",
                (c, v) -> c.playerListBytes = v));
        list.add(new IntEntry(LIMITS, "customPayloadBytes", 64, 1, MAX_FRAME,
                "Kept bytes of a custom payload on a channel that is not recorded in full.",
                (c, v) -> c.customPayloadBytes = v));
        list.add(new IntEntry(LIMITS, "chatBytes", 512, 1, MAX_FRAME,
                "Kept bytes of a chat packet when recordChat is on.",
                (c, v) -> c.chatBytes = v));
        return list;
    }

    /** The values as they are written in a file. */
    public interface Source {

        /** The text of a single value, null if the key is not in the file. */
        String text(String category, String key);

        /** The entries of a list value, null if the key is not in the file. */
        String[] list(String category, String key);
    }

    /**
     * Applies every value of {@code source} to {@code target}. A key that is missing gets its
     * default; so does a key whose value is invalid, and that key is in the result.
     *
     * @return the entries whose value was invalid, in file order
     */
    public static List<Entry> load(Source source, CaptureConfig target) {
        List<Entry> invalid = new ArrayList<Entry>();
        for (Entry entry : ENTRIES) {
            boolean valid;
            if (entry instanceof SoundsEntry) {
                String[] values = source.list(entry.category, entry.key);
                valid = values == null || ((SoundsEntry) entry).apply(target, values);
                if (values == null) {
                    entry.applyDefault(target);
                }
            } else {
                String text = source.text(entry.category, entry.key);
                valid = text == null || entry.apply(target, text);
                if (text == null) {
                    entry.applyDefault(target);
                }
            }
            if (!valid) {
                entry.applyDefault(target);
                invalid.add(entry);
            }
        }
        return invalid;
    }

    /** Sets every value of {@code target} to its default. */
    public static void applyDefaults(CaptureConfig target) {
        for (Entry entry : ENTRIES) {
            entry.applyDefault(target);
        }
    }

    /** Returns the entry of {@code key}, null if there is none. */
    public static Entry entry(String key) {
        for (Entry entry : ENTRIES) {
            if (entry.key.equals(key)) {
                return entry;
            }
        }
        return null;
    }
}
