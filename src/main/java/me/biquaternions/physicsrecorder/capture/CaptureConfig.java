package me.biquaternions.physicsrecorder.capture;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonPrimitive;
import java.lang.reflect.Field;
import java.lang.reflect.Modifier;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/**
 * Settings of the capture. The fields are read by the game and network threads for every packet
 * and tick and can be changed at any time; a change applies from the next packet or tick on.
 */
public final class CaptureConfig {

    public static final List<String> DEFAULT_SOUNDS = Collections.unmodifiableList(Arrays.asList(
            "game.player.hurt*",
            "game.player.die",
            "game.neutral.hurt*",
            "random.bow",
            "random.bowhit",
            "random.successful_hit"));

    /** Start a recording when a connection reaches the play state. */
    public volatile boolean autoStart = true;

    /** Write the body of new recordings as a zlib stream. */
    public volatile boolean compress = true;

    /** Record the text of chat, tab-completion and sign packets instead of withholding it. */
    public volatile boolean recordChat = false;

    /** Record mob spawns and track mobs like players. */
    public volatile boolean recordMobs = false;

    /** Keep every packet that the policy would drop. Chat still follows {@link #recordChat}. */
    public volatile boolean recordEverything = false;

    /** Kept bytes of a packet that has no limit of its own. */
    public volatile int maxPacketBytes = 65536;

    /** Kept bytes of an {@code S38} player list packet. */
    public volatile int playerListBytes = 1048576;

    /** Kept bytes of a custom payload on a channel that is not recorded in full. */
    public volatile int customPayloadBytes = 64;

    /** Kept bytes of a chat packet when {@link #recordChat} is set. */
    public volatile int chatBytes = 512;

    /** Distance from the local player within which other players and projectiles are recorded. */
    public volatile double snapshotRadius = 16.0;

    /** Most other players recorded per tick, the nearest ones. */
    public volatile int snapshotMaxPlayers = 8;

    /** Write a {@code LOOK_DELTA} record for every frame in which the mouse turned the player. */
    public volatile boolean perFrameLook = true;

    /**
     * File size in bytes (as on disk, so compressed if the body is) after which a recording is
     * ended and continued in a new file on the same connection; 0 or less: never.
     */
    public volatile long rotateBytes = 512L * 1024 * 1024;

    /**
     * Whether the automated attacker inputs of PLAN.md section 16.11 may be used. While false,
     * nothing of {@code auto/} is registered and {@code /prc auto run} refuses
     * ({@code auto.AutoInputGate}).
     */
    public volatile boolean autoInput = false;

    private volatile SoundAllowList sounds = new SoundAllowList(DEFAULT_SOUNDS);

    public SoundAllowList sounds() {
        return sounds;
    }

    /** Replaces the sound allow-list as a whole. See {@link SoundAllowList} for the patterns. */
    public void setSounds(List<String> patterns) {
        sounds = new SoundAllowList(patterns);
    }

    /**
     * Returns the settings as a JSON object: every public field under its own name, and the
     * sound patterns as {@code sounds}.
     */
    public JsonObject toJson() {
        JsonObject json = new JsonObject();
        try {
            for (Field field : CaptureConfig.class.getFields()) {
                if (Modifier.isStatic(field.getModifiers())) {
                    continue;
                }
                Object value = field.get(this);
                if (value instanceof Boolean) {
                    json.addProperty(field.getName(), (Boolean) value);
                } else if (value instanceof Number) {
                    json.addProperty(field.getName(), (Number) value);
                } else {
                    json.addProperty(field.getName(), String.valueOf(value));
                }
            }
        } catch (IllegalAccessException e) {
            // Public fields of this class.
            throw new AssertionError(e);
        }
        JsonArray patterns = new JsonArray();
        for (String pattern : sounds.patterns()) {
            patterns.add(new JsonPrimitive(pattern));
        }
        json.add("sounds", patterns);
        return json;
    }
}
