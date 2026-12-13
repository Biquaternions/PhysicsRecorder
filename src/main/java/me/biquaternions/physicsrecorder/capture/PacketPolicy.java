package me.biquaternions.physicsrecorder.capture;

import io.netty.buffer.ByteBuf;

/**
 * Decides from the raw frame of a play packet (one byte packet id, then the body in the encoding
 * of protocol 47) whether it is recorded, and how much of it. The rules are those of PLAN.md
 * section 6.
 *
 * <p>The buffer is only read with absolute indices; its reader index is never moved. A frame
 * that is too short for its rule, or malformed, is kept: the decision never throws for any
 * content between {@code start} and {@code end}.
 */
public final class PacketPolicy {

    /** The packet leaves no record. */
    public static final int DROP = -1;

    /** The packet is recorded with its id and length only; the content is left out for privacy. */
    public static final int WITHHELD = -2;

    private static final byte[] CHANNEL_BRAND = ascii("MC|Brand");
    private static final byte[] CHANNEL_ITEM_NAME = ascii("MC|ItemName");

    private static final int LIST_UPDATE_DISPLAY_NAME = 3;

    private PacketPolicy() {
    }

    /**
     * Decides about a clientbound frame and updates the entity tracking of the connection from
     * it. Must be called for every clientbound play packet of the connection, in order.
     *
     * @param start absolute index of the packet id byte
     * @param end absolute index after the last byte of the frame
     * @return {@link #DROP}, {@link #WITHHELD}, or the number of frame bytes to keep at most,
     *     which is at least 1
     */
    public static int clientbound(ByteBuf buf, int start, int end, Connection connection,
            CaptureConfig config) {
        if (end <= start) {
            return DROP;
        }
        int limit = atLeastOne(config.maxPacketBytes);
        int dropped = config.recordEverything ? limit : DROP;
        int body = start + 1;
        long id;
        switch (buf.getByte(start) & 0xFF) {
            case 0x00: // KeepAlive
            case 0x03: // TimeUpdate
            case 0x06: // UpdateHealth
            case 0x07: // Respawn
            case 0x08: // PlayerPosLook
            case 0x09: // HeldItemChange
            case 0x1F: // SetExperience
            case 0x27: // Explosion
            case 0x2B: // ChangeGameState
            case 0x32: // ConfirmTransaction
            case 0x39: // PlayerAbilities
            case 0x40: // Disconnect
            case 0x41: // ServerDifficulty
            case 0x42: // CombatEvent
            case 0x43: // Camera
            case 0x46: // SetCompression
                return limit;

            case 0x01: // JoinGame: a new world, so every entity known so far is gone
                connection.tracked.clear();
                if (end - body >= 4) {
                    connection.setOwnId(buf.getInt(body));
                } else {
                    connection.forgetOwnId();
                }
                return limit;

            case 0x04: // EntityEquipment
            case 0x0B: // Animation
            case 0x12: // EntityVelocity
            case 0x14: // Entity
            case 0x15: // EntityRelMove
            case 0x16: // EntityLook
            case 0x17: // EntityLookMove
            case 0x18: // EntityTeleport
            case 0x19: // EntityHeadLook
            case 0x1C: // EntityMetadata
            case 0x1D: // EntityEffect
            case 0x1E: // RemoveEntityEffect
            case 0x20: // EntityProperties
                id = readVarInt(buf, body, end);
                return id < 0 || connection.isTracked((int) id) ? limit : dropped;

            case 0x1A: // EntityStatus
                return end - body < 4 || connection.isTracked(buf.getInt(body)) ? limit : dropped;

            case 0x1B: // EntityAttach: the rider or leashed entity, then the vehicle or holder
                return end - body < 8 || connection.isTracked(buf.getInt(body))
                        || connection.isTracked(buf.getInt(body + 4)) ? limit : dropped;

            case 0x0C: // SpawnPlayer
                id = readVarInt(buf, body, end);
                if (id >= 0) {
                    connection.tracked.add((int) id);
                }
                return limit;

            case 0x0E: // SpawnObject
                id = readVarInt(buf, body, end);
                if (id < 0 || body + varIntLength(id) >= end) {
                    return limit;
                }
                if (isTrackedObjectType(buf.getByte(body + varIntLength(id)))) {
                    connection.tracked.add((int) id);
                    return limit;
                }
                return dropped;

            case 0x0F: // SpawnMob
                if (!config.recordMobs) {
                    return dropped;
                }
                id = readVarInt(buf, body, end);
                if (id >= 0) {
                    connection.tracked.add((int) id);
                }
                return limit;

            case 0x13: // DestroyEntities
                return destroyEntities(buf, body, end, connection) ? limit : dropped;

            case 0x02: // Chat
                return config.recordChat ? atLeastOne(config.chatBytes) : WITHHELD;

            case 0x29: { // SoundEffect
                long length = readVarInt(buf, body, end);
                if (!isStringInside(length, body, end)) {
                    return limit;
                }
                return config.sounds().matches(buf, body + varIntLength(length), (int) length)
                        ? limit : dropped;
            }

            case 0x2F: // SetSlot
            case 0x30: // WindowItems: window 0 is the player's inventory
                return end - body < 1 || buf.getByte(body) == 0 ? limit : dropped;

            case 0x38: { // PlayerListItem
                long action = readVarInt(buf, body, end);
                if (action >= 0 && (int) action == LIST_UPDATE_DISPLAY_NAME) {
                    return dropped;
                }
                return atLeastOne(config.playerListBytes);
            }

            case 0x3F: // CustomPayload
                return isChannel(buf, body, end, CHANNEL_BRAND, null)
                        ? limit : atLeastOne(config.customPayloadBytes);

            default:
                return dropped;
        }
    }

    /**
     * Decides about a serverbound frame. Never returns {@link #DROP} for a frame that is not
     * empty.
     *
     * @param start absolute index of the packet id byte
     * @param end absolute index after the last byte of the frame
     */
    public static int serverbound(ByteBuf buf, int start, int end, CaptureConfig config) {
        if (end <= start) {
            return DROP;
        }
        int limit = atLeastOne(config.maxPacketBytes);
        switch (buf.getByte(start) & 0xFF) {
            case 0x01: // ChatMessage: can be "/login <password>"
            case 0x12: // UpdateSign
            case 0x14: // TabComplete
                return config.recordChat ? atLeastOne(config.chatBytes) : WITHHELD;

            case 0x17: // CustomPayload
                return isChannel(buf, start + 1, end, CHANNEL_BRAND, CHANNEL_ITEM_NAME)
                        ? limit : atLeastOne(config.customPayloadBytes);

            default:
                return limit;
        }
    }

    /**
     * Reads a protocol varint at the absolute index {@code index}.
     *
     * @return the 32-bit value in the low half and the number of bytes it took in the high half
     *     (see {@link #varIntLength}); or -1 if the varint does not end before {@code end} or
     *     within five bytes
     */
    static long readVarInt(ByteBuf buf, int index, int end) {
        int value = 0;
        for (int i = 0; i < 5 && index + i < end; i++) {
            byte b = buf.getByte(index + i);
            // As the game reads it: the fifth byte contributes its low four bits only.
            value |= (b & 0x7F) << (7 * i);
            if (b >= 0) {
                return (long) (i + 1) << 32 | (value & 0xFFFFFFFFL);
            }
        }
        return -1;
    }

    /** The encoded length of a varint that {@link #readVarInt} returned. */
    static int varIntLength(long varInt) {
        return (int) (varInt >>> 32);
    }

    // The client's object types 50 primed TNT, 60 arrow, 61 snowball, 62 egg, 63 fireball,
    // 64 small fireball, 65 ender pearl, 66 wither skull, 73 potion, 90 fishing hook.
    private static boolean isTrackedObjectType(int type) {
        return type == 50 || (type >= 60 && type <= 66) || type == 73 || type == 90;
    }

    /**
     * Removes the listed ids from the tracking. Returns true if the packet is to be kept: one of
     * the ids was tracked, or the list is malformed.
     */
    private static boolean destroyEntities(ByteBuf buf, int body, int end, Connection connection) {
        long count = readVarInt(buf, body, end);
        if (count < 0 || (int) count < 0) {
            return true;
        }
        boolean keep = false;
        int index = body + varIntLength(count);
        // A count beyond the frame ends at the first id that is not there.
        for (int i = (int) count; i > 0; i--) {
            long id = readVarInt(buf, index, end);
            if (id < 0) {
                return true;
            }
            index += varIntLength(id);
            keep |= connection.isTracked((int) id);
            // The own id is not in the set, so the local player stays tracked.
            connection.tracked.remove((int) id);
        }
        return keep;
    }

    /** Whether a string with this length varint (read at {@code index}) ends before {@code end}. */
    private static boolean isStringInside(long length, int index, int end) {
        return length >= 0 && (int) length >= 0
                && (int) length <= end - index - varIntLength(length);
    }

    /**
     * Whether the frame body starts with one of the two channel names (the second can be null).
     * A body that does not start with a complete string counts as a match, so that it is kept.
     */
    private static boolean isChannel(ByteBuf buf, int body, int end, byte[] first, byte[] second) {
        long length = readVarInt(buf, body, end);
        if (!isStringInside(length, body, end)) {
            return true;
        }
        int text = body + varIntLength(length);
        return regionEquals(buf, text, (int) length, first)
                || (second != null && regionEquals(buf, text, (int) length, second));
    }

    private static boolean regionEquals(ByteBuf buf, int index, int length, byte[] expected) {
        if (length != expected.length) {
            return false;
        }
        for (int i = 0; i < length; i++) {
            if (buf.getByte(index + i) != expected[i]) {
                return false;
            }
        }
        return true;
    }

    private static int atLeastOne(int configured) {
        return Math.max(1, configured);
    }

    private static byte[] ascii(String text) {
        byte[] result = new byte[text.length()];
        for (int i = 0; i < result.length; i++) {
            result[i] = (byte) text.charAt(i);
        }
        return result;
    }
}
