package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.netty.buffer.ByteBuf;
import io.netty.buffer.Unpooled;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.Random;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class PacketPolicyTest {

    private static final int DROP = PacketPolicy.DROP;
    private static final int WITHHELD = PacketPolicy.WITHHELD;

    // Different from every other limit, so that a wrong limit shows.
    private static final int LIMIT = 60000;
    private static final int LIST_LIMIT = 900000;
    private static final int PAYLOAD_LIMIT = 48;
    private static final int CHAT_LIMIT = 300;

    private static final int OWN = 77;
    private static final int PLAYER = 300;
    private static final int STRANGER = 999;

    private static final int[] ENTITY_PACKETS =
            {0x04, 0x0B, 0x12, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1C, 0x1D, 0x1E, 0x20};

    private CaptureConfig config;
    private Connection connection;

    @BeforeEach
    void setUp() {
        config = new CaptureConfig();
        config.maxPacketBytes = LIMIT;
        config.playerListBytes = LIST_LIMIT;
        config.customPayloadBytes = PAYLOAD_LIMIT;
        config.chatBytes = CHAT_LIMIT;
        connection = new Connection(null);
        connection.setOwnId(OWN);
        connection.tracked.add(PLAYER);
    }

    // Frame building.

    private static byte[] frame(int id, byte[]... parts) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(id);
        for (byte[] part : parts) {
            out.write(part, 0, part.length);
        }
        return out.toByteArray();
    }

    private static byte[] bytes(int... values) {
        byte[] result = new byte[values.length];
        for (int i = 0; i < values.length; i++) {
            result[i] = (byte) values[i];
        }
        return result;
    }

    /** A protocol varint in its shortest form: negative values take five bytes. */
    private static byte[] varInt(int value) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        while ((value & ~0x7F) != 0) {
            out.write((value & 0x7F) | 0x80);
            value >>>= 7;
        }
        out.write(value);
        return out.toByteArray();
    }

    private static byte[] i32(int value) {
        return bytes(value >>> 24, value >>> 16, value >>> 8, value);
    }

    private static byte[] string(String value) {
        byte[] utf8 = value.getBytes(StandardCharsets.UTF_8);
        return frameless(varInt(utf8.length), utf8);
    }

    private static byte[] frameless(byte[]... parts) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (byte[] part : parts) {
            out.write(part, 0, part.length);
        }
        return out.toByteArray();
    }

    private static byte[] cut(byte[] frame, int length) {
        return Arrays.copyOf(frame, length);
    }

    // Every decision is asked for a frame in the middle of a buffer. The bytes around it are
    // 0x01: read after the end of a frame that stops inside a varint, they would complete it to
    // an id that is not tracked, and the packet would be dropped instead of kept.

    private static final int BEFORE = 7;
    private static final int AFTER = 9;

    private static ByteBuf embed(byte[] frame) {
        byte[] all = new byte[BEFORE + frame.length + AFTER];
        Arrays.fill(all, (byte) 0x01);
        System.arraycopy(frame, 0, all, BEFORE, frame.length);
        ByteBuf buf = Unpooled.wrappedBuffer(all);
        buf.readerIndex(3);
        return buf;
    }

    private int clientbound(byte[] frame) {
        ByteBuf buf = embed(frame);
        int end = BEFORE + frame.length;
        int result = PacketPolicy.clientbound(buf, BEFORE, end, connection, config);
        assertEquals(3, buf.readerIndex());
        assertEquals(end + AFTER, buf.writerIndex());
        return result;
    }

    private int serverbound(byte[] frame) {
        ByteBuf buf = embed(frame);
        int result = PacketPolicy.serverbound(buf, BEFORE, BEFORE + frame.length, config);
        assertEquals(3, buf.readerIndex());
        return result;
    }

    // Clientbound.

    @Test
    void packetsWithoutConditionAreKept() {
        int[] ids = {0x00, 0x03, 0x06, 0x07, 0x08, 0x09, 0x1F, 0x27, 0x2B, 0x32, 0x39, 0x40, 0x41,
                0x42, 0x43, 0x46};
        for (int id : ids) {
            assertEquals(LIMIT, clientbound(frame(id, bytes(1, 2, 3))), "id " + id);
            assertEquals(LIMIT, clientbound(frame(id)), "id " + id + " without body");
        }
    }

    @Test
    void packetsWithoutRuleAreDropped() {
        int[] ids = {0x05, 0x0A, 0x0D, 0x10, 0x11, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x28, 0x2A,
                0x2C, 0x2D, 0x2E, 0x31, 0x33, 0x34, 0x35, 0x36, 0x37, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E,
                0x44, 0x45, 0x47, 0x48, 0x49, 0x4A, 0x7F, 0x80, 0xFF};
        for (int id : ids) {
            assertEquals(DROP, clientbound(frame(id, varInt(OWN), bytes(1, 2, 3))), "id " + id);
            assertEquals(DROP, clientbound(frame(id)), "id " + id + " without body");
        }
    }

    @Test
    void emptyFrameIsDropped() {
        ByteBuf buf = embed(new byte[0]);
        assertEquals(DROP, PacketPolicy.clientbound(buf, BEFORE, BEFORE, connection, config));
        assertEquals(DROP, PacketPolicy.serverbound(buf, BEFORE, BEFORE, config));
        config.recordEverything = true;
        assertEquals(DROP, PacketPolicy.clientbound(buf, BEFORE, BEFORE, connection, config));
    }

    @Test
    void joinGameSetsTheOwnIdAndForgetsTheEntities() {
        connection = new Connection(null);
        connection.tracked.add(5);
        // Without an own id nothing is the local player, not even id 0.
        assertEquals(DROP, clientbound(frame(0x12, varInt(0), bytes(0, 0, 0, 0, 0, 0))));

        byte[] join = frame(0x01, i32(123456), bytes(0, 0, 1, 20), string("default"), bytes(0));
        assertEquals(LIMIT, clientbound(join));
        assertEquals(0, connection.tracked.size());
        assertTrue(connection.isOwnId(123456));
        assertEquals(LIMIT, clientbound(frame(0x12, varInt(123456), bytes(0, 0, 0, 0, 0, 0))));
        assertEquals(DROP, clientbound(frame(0x12, varInt(5), bytes(0, 0, 0, 0, 0, 0))));

        // The id is a big-endian int, also when it is negative.
        assertEquals(LIMIT, clientbound(frame(0x01, i32(-2), bytes(0, 0, 1, 20))));
        assertTrue(connection.isOwnId(-2));
        assertFalse(connection.isOwnId(123456));
    }

    @Test
    void joinGameCutShortIsKeptAndLeavesNoOwnId() {
        assertEquals(LIMIT, clientbound(frame(0x01, bytes(0, 0, 0))));
        assertEquals(0, connection.tracked.size());
        assertFalse(connection.isOwnId(OWN));
        assertFalse(connection.isOwnId(0));
    }

    @Test
    void entityPacketsAreKeptForTrackedIdsOnly() {
        // Varints of one, two and five bytes.
        int[] trackedIds = {5, PLAYER, 70000, 0x7FFFFFFF, -1};
        for (int id : trackedIds) {
            connection.tracked.add(id);
        }
        for (int packet : ENTITY_PACKETS) {
            for (int id : trackedIds) {
                assertEquals(LIMIT, clientbound(frame(packet, varInt(id), bytes(1, 2, 3))),
                        "packet " + packet + " id " + id);
            }
            assertEquals(LIMIT, clientbound(frame(packet, varInt(OWN), bytes(1, 2, 3))),
                    "packet " + packet + " own id");
            for (int id : new int[] {6, STRANGER, 70001, 0x7FFFFFFE, -2}) {
                assertEquals(DROP, clientbound(frame(packet, varInt(id), bytes(1, 2, 3))),
                        "packet " + packet + " id " + id);
            }
            // The id is the last thing in the frame.
            assertEquals(LIMIT, clientbound(frame(packet, varInt(PLAYER))), "packet " + packet);
            assertEquals(DROP, clientbound(frame(packet, varInt(STRANGER))), "packet " + packet);
        }
        assertEquals(1, varInt(5).length);
        assertEquals(2, varInt(PLAYER).length);
        assertEquals(5, varInt(-1).length);
    }

    @Test
    void entityPacketCutInTheVarintIsKept() {
        for (int packet : ENTITY_PACKETS) {
            // No body at all.
            assertEquals(LIMIT, clientbound(frame(packet)), "packet " + packet);
            // The first byte of the two-byte id of an entity that is not tracked.
            assertEquals(LIMIT, clientbound(cut(frame(packet, varInt(STRANGER)), 2)),
                    "packet " + packet);
            // Four of the five bytes.
            assertEquals(LIMIT, clientbound(cut(frame(packet, varInt(-2)), 5)), "packet " + packet);
            // Five bytes that all announce another one.
            byte[] endless = frame(packet, bytes(0x80, 0x80, 0x80, 0x80, 0x80, 0));
            assertEquals(LIMIT, clientbound(endless), "packet " + packet);
        }
    }

    @Test
    void varintIsReadLikeTheGameReadsIt() {
        // Padded forms are valid, and the bits above 32 of the fifth byte are ignored.
        connection.tracked.add(1);
        assertEquals(LIMIT, clientbound(frame(0x12, bytes(0x81, 0x80, 0x00), bytes(9, 9))));
        byte[] fiveBytes = bytes(0x81, 0x80, 0x80, 0x80, 0x70);
        assertEquals(LIMIT, clientbound(frame(0x12, fiveBytes, bytes(9))));
        assertEquals(DROP, clientbound(frame(0x12, bytes(0x82, 0x80, 0x00), bytes(9, 9))));

        ByteBuf buf = Unpooled.wrappedBuffer(bytes(0x7F, 0xAC, 0x02, 0xFF, 0xFF, 0xFF, 0xFF, 0x0F));
        long one = PacketPolicy.readVarInt(buf, 0, 8);
        assertEquals(127, (int) one);
        assertEquals(1, PacketPolicy.varIntLength(one));
        long two = PacketPolicy.readVarInt(buf, 1, 8);
        assertEquals(300, (int) two);
        assertEquals(2, PacketPolicy.varIntLength(two));
        long five = PacketPolicy.readVarInt(buf, 3, 8);
        assertEquals(-1, (int) five);
        assertEquals(5, PacketPolicy.varIntLength(five));
        assertEquals(-1, PacketPolicy.readVarInt(buf, 1, 2));
        assertEquals(-1, PacketPolicy.readVarInt(buf, 3, 7));
        assertEquals(-1, PacketPolicy.readVarInt(buf, 8, 8));
    }

    @Test
    void entityStatusReadsAnInt() {
        assertEquals(LIMIT, clientbound(frame(0x1A, i32(PLAYER), bytes(2))));
        assertEquals(LIMIT, clientbound(frame(0x1A, i32(OWN), bytes(2))));
        assertEquals(DROP, clientbound(frame(0x1A, i32(STRANGER), bytes(2))));
        // As a varint the first byte would be the id 0.
        connection.tracked.add(0);
        assertEquals(DROP, clientbound(frame(0x1A, i32(STRANGER), bytes(2))));
        connection.tracked.add(-5);
        assertEquals(LIMIT, clientbound(frame(0x1A, i32(-5), bytes(2))));
        assertEquals(LIMIT, clientbound(frame(0x1A, bytes(0, 0, 3))));
        assertEquals(LIMIT, clientbound(frame(0x1A)));
    }

    @Test
    void entityAttachLooksAtBothEntities() {
        assertEquals(LIMIT, clientbound(frame(0x1B, i32(PLAYER), i32(STRANGER), bytes(0))));
        assertEquals(LIMIT, clientbound(frame(0x1B, i32(STRANGER), i32(PLAYER), bytes(0))));
        assertEquals(LIMIT, clientbound(frame(0x1B, i32(OWN), i32(-1), bytes(0))));
        assertEquals(LIMIT, clientbound(frame(0x1B, i32(STRANGER), i32(OWN), bytes(1))));
        assertEquals(DROP, clientbound(frame(0x1B, i32(STRANGER), i32(-1), bytes(0))));
        assertEquals(DROP, clientbound(frame(0x1B, i32(STRANGER), i32(STRANGER + 1))));
        // One int and a half.
        assertEquals(LIMIT, clientbound(frame(0x1B, i32(STRANGER), bytes(0, 0))));
        assertEquals(LIMIT, clientbound(frame(0x1B)));
    }

    @Test
    void spawnPlayerIsKeptAndTracked() {
        byte[] spawn = frame(0x0C, varInt(4242), new byte[16], i32(1), i32(2), i32(3),
                bytes(0, 0, 0, 0, 0x7F));
        assertEquals(DROP, clientbound(frame(0x12, varInt(4242), bytes(0, 0, 0, 0, 0, 0))));
        assertEquals(LIMIT, clientbound(spawn));
        assertTrue(connection.tracked.contains(4242));
        assertEquals(LIMIT, clientbound(frame(0x12, varInt(4242), bytes(0, 0, 0, 0, 0, 0))));

        int before = connection.tracked.size();
        assertEquals(LIMIT, clientbound(frame(0x0C)));
        assertEquals(LIMIT, clientbound(frame(0x0C, bytes(0x80))));
        assertEquals(before, connection.tracked.size());
    }

    @Test
    void spawnObjectIsKeptAndTrackedForProjectileTypes() {
        int id = 5000;
        for (int type : new int[] {50, 60, 61, 62, 63, 64, 65, 66, 73, 90}) {
            id++;
            assertEquals(LIMIT, clientbound(frame(0x0E, varInt(id), bytes(type), new byte[18])),
                    "type " + type);
            assertTrue(connection.tracked.contains(id), "type " + type);
        }
        for (int type : new int[] {0, 1, 2, 10, 49, 51, 59, 67, 70, 71, 72, 74, 75, 76, 77, 78, 89,
                91, -1, -128}) {
            id++;
            assertEquals(DROP, clientbound(frame(0x0E, varInt(id), bytes(type), new byte[18])),
                    "type " + type);
            assertFalse(connection.tracked.contains(id), "type " + type);
        }
    }

    @Test
    void spawnObjectCutShortIsKeptButNotTracked() {
        int before = connection.tracked.size();
        assertEquals(LIMIT, clientbound(frame(0x0E)));
        assertEquals(LIMIT, clientbound(frame(0x0E, bytes(0xAC))));
        // The id is complete, the type is missing.
        assertEquals(LIMIT, clientbound(frame(0x0E, varInt(6000))));
        assertEquals(before, connection.tracked.size());
        // The type is the last byte.
        assertEquals(LIMIT, clientbound(frame(0x0E, varInt(6000), bytes(60))));
        assertTrue(connection.tracked.contains(6000));
    }

    @Test
    void spawnMobFollowsRecordMobs() {
        byte[] spawn = frame(0x0F, varInt(7000), bytes(54), new byte[25], bytes(0x7F));
        assertEquals(DROP, clientbound(spawn));
        assertFalse(connection.tracked.contains(7000));

        config.recordMobs = true;
        assertEquals(LIMIT, clientbound(spawn));
        assertTrue(connection.tracked.contains(7000));
        assertEquals(LIMIT, clientbound(frame(0x0F, bytes(0x80))));
    }

    @Test
    void destroyEntitiesIsKeptIfOneWasTrackedAndRemovesAll() {
        connection.tracked.add(400);
        connection.tracked.add(70000);
        byte[] destroy = frame(0x13, varInt(4), varInt(STRANGER), varInt(70000), varInt(1),
                varInt(400));
        assertEquals(LIMIT, clientbound(destroy));
        assertFalse(connection.tracked.contains(400));
        assertFalse(connection.tracked.contains(70000));
        assertTrue(connection.tracked.contains(PLAYER));
        // Now none of them is tracked any more.
        assertEquals(DROP, clientbound(destroy));
        assertEquals(DROP, clientbound(frame(0x13, varInt(0))));
        assertEquals(DROP, clientbound(frame(0x13, varInt(1), varInt(STRANGER))));

        assertEquals(LIMIT, clientbound(frame(0x13, varInt(1), varInt(PLAYER))));
        assertEquals(0, connection.tracked.size());
    }

    @Test
    void destroyEntitiesNeverRemovesTheOwnId() {
        assertEquals(LIMIT, clientbound(frame(0x13, varInt(2), varInt(STRANGER), varInt(OWN))));
        assertTrue(connection.isTracked(OWN));
        assertEquals(LIMIT, clientbound(frame(0x13, varInt(1), varInt(OWN))));
        assertEquals(LIMIT, clientbound(frame(0x12, varInt(OWN), bytes(0, 0, 0, 0, 0, 0))));
    }

    @Test
    void destroyEntitiesCutShortIsKeptAndRemovesWhatIsThere() {
        connection.tracked.add(400);
        // Three ids announced; the second one stops in the middle.
        byte[] cut = frame(0x13, varInt(3), varInt(400), bytes(0xAC));
        assertEquals(LIMIT, clientbound(cut));
        assertFalse(connection.tracked.contains(400));
        assertTrue(connection.tracked.contains(PLAYER));

        assertEquals(LIMIT, clientbound(frame(0x13, varInt(2), varInt(STRANGER))));
        assertEquals(LIMIT, clientbound(frame(0x13)));
        assertEquals(LIMIT, clientbound(frame(0x13, bytes(0x80))));
        // A negative count, and one far beyond the frame.
        assertEquals(LIMIT, clientbound(frame(0x13, varInt(-1), varInt(PLAYER))));
        assertTrue(connection.tracked.contains(PLAYER));
        assertEquals(LIMIT, clientbound(frame(0x13, varInt(Integer.MAX_VALUE), varInt(STRANGER))));
    }

    @Test
    void chatIsWithheldUnlessRecordChat() {
        byte[] chat = frame(0x02, string("{\"text\":\"hello\"}"), bytes(0));
        assertEquals(WITHHELD, clientbound(chat));
        assertEquals(WITHHELD, clientbound(frame(0x02)));
        config.recordChat = true;
        assertEquals(CHAT_LIMIT, clientbound(chat));
    }

    private byte[] sound(String name) {
        return frame(0x29, string(name), i32(8), i32(16), i32(24), bytes(0x3F, 0x80, 0, 0, 63));
    }

    @Test
    void soundsFollowTheDefaultAllowList() {
        String[] allowed = {"game.player.hurt", "game.player.hurt.fall.big",
                "game.player.hurt.fall.small", "game.player.die", "game.neutral.hurt",
                "game.neutral.hurt.fall.big", "random.bow", "random.bowhit",
                "random.successful_hit"};
        for (String name : allowed) {
            assertEquals(LIMIT, clientbound(sound(name)), name);
        }
        String[] others = {"", "game.player.hur", "game.player.die.x", "game.player.di",
                "game.neutral.die", "game.hostile.hurt", "random.bo", "random.bow2",
                "random.bowhit2", "random.successful_hit.x", "random.successful_hi", "mob.cow.say",
                "xgame.player.hurt", "GAME.PLAYER.HURT"};
        for (String name : others) {
            assertEquals(DROP, clientbound(sound(name)), name);
        }
        // The name is the last thing in the frame.
        assertEquals(LIMIT, clientbound(frame(0x29, string("random.bow"))));
        assertEquals(DROP, clientbound(frame(0x29, string("random.bo"))));
    }

    @Test
    void soundAllowListCanBeReplaced() {
        config.setSounds(Arrays.asList("mob.cow.*", " note.harp ", "", null, "*"));
        assertEquals(Arrays.asList("mob.cow.*", "note.harp", "*"), config.sounds().patterns());
        assertEquals(LIMIT, clientbound(sound("anything")));
        config.setSounds(Arrays.asList("mob.cow.*", "note.harp"));
        assertEquals(LIMIT, clientbound(sound("mob.cow.say")));
        assertEquals(LIMIT, clientbound(sound("mob.cow.")));
        assertEquals(LIMIT, clientbound(sound("note.harp")));
        assertEquals(DROP, clientbound(sound("mob.cow")));
        assertEquals(DROP, clientbound(sound("note.harp2")));
        assertEquals(DROP, clientbound(sound("game.player.hurt")));
        config.setSounds(Collections.<String>emptyList());
        assertEquals(DROP, clientbound(sound("note.harp")));
        assertEquals(CaptureConfig.DEFAULT_SOUNDS, new CaptureConfig().sounds().patterns());
    }

    @Test
    void soundWithBrokenNameIsKept() {
        assertEquals(LIMIT, clientbound(frame(0x29)));
        assertEquals(LIMIT, clientbound(frame(0x29, bytes(0x80))));
        // The name is said to be longer than the frame; what is there matches nothing.
        assertEquals(LIMIT, clientbound(frame(0x29, varInt(20), bytes('m', 'o', 'b'))));
        assertEquals(LIMIT, clientbound(frame(0x29, varInt(-1), bytes('m', 'o', 'b'))));
        assertEquals(LIMIT, clientbound(frame(0x29, varInt(Integer.MAX_VALUE), bytes('m'))));
    }

    @Test
    void inventoryPacketsAreKeptForWindowZero() {
        for (int packet : new int[] {0x2F, 0x30}) {
            assertEquals(LIMIT, clientbound(frame(packet, bytes(0, 0, 36, 0xFF, 0xFF))));
            assertEquals(DROP, clientbound(frame(packet, bytes(1, 0, 36, 0xFF, 0xFF))));
            assertEquals(DROP, clientbound(frame(packet, bytes(0xFF, 0xFF, 0xFF, 0xFF, 0xFF))));
            assertEquals(LIMIT, clientbound(frame(packet)));
        }
    }

    @Test
    void playerListIsKeptExceptDisplayNames() {
        for (int action : new int[] {0, 1, 2, 4, 5, -1}) {
            assertEquals(LIST_LIMIT, clientbound(frame(0x38, varInt(action), varInt(0))),
                    "action " + action);
        }
        assertEquals(DROP, clientbound(frame(0x38, varInt(3), varInt(0))));
        assertEquals(DROP, clientbound(frame(0x38, varInt(3))));
        assertEquals(LIST_LIMIT, clientbound(frame(0x38)));
        assertEquals(LIST_LIMIT, clientbound(frame(0x38, bytes(0x83))));
    }

    @Test
    void customPayloadIsKeptInFullForTheBrand() {
        assertEquals(LIMIT, clientbound(frame(0x3F, string("MC|Brand"), string("vanilla"))));
        assertEquals(LIMIT, clientbound(frame(0x3F, string("MC|Brand"))));
        for (String channel : new String[] {"", "MC|Bran", "MC|Brand2", "mc|brand", "REGISTER",
                "MC|ItemName", "FML|HS"}) {
            assertEquals(PAYLOAD_LIMIT, clientbound(frame(0x3F, string(channel), new byte[200])),
                    channel);
        }
        assertEquals(LIMIT, clientbound(frame(0x3F)));
        assertEquals(LIMIT, clientbound(frame(0x3F, varInt(8), bytes('M', 'C', '|'))));
        assertEquals(LIMIT, clientbound(frame(0x3F, bytes(0x88))));
    }

    @Test
    void recordEverythingKeepsWhatWouldBeDropped() {
        config.recordEverything = true;
        connection.tracked.add(400);

        assertEquals(LIMIT, clientbound(frame(0x21, new byte[30])));
        assertEquals(LIMIT, clientbound(frame(0x7E)));
        assertEquals(LIMIT, clientbound(frame(0x12, varInt(STRANGER), bytes(0, 0, 0, 0, 0, 0))));
        assertEquals(LIMIT, clientbound(frame(0x1A, i32(STRANGER), bytes(2))));
        assertEquals(LIMIT, clientbound(frame(0x1B, i32(STRANGER), i32(-1), bytes(0))));
        assertEquals(LIMIT, clientbound(sound("mob.cow.say")));
        assertEquals(LIMIT, clientbound(frame(0x2F, bytes(3, 0, 1, 0xFF, 0xFF))));
        assertEquals(LIMIT, clientbound(frame(0x38, varInt(3), varInt(0))));
        // The limits of what is kept anyway stay.
        assertEquals(LIST_LIMIT, clientbound(frame(0x38, varInt(0), varInt(0))));
        assertEquals(PAYLOAD_LIMIT, clientbound(frame(0x3F, string("REGISTER"), new byte[200])));
        assertEquals(WITHHELD, clientbound(frame(0x02, string("{}"), bytes(0))));

        // The tracking is the same as without the switch.
        assertEquals(LIMIT, clientbound(frame(0x0E, varInt(8000), bytes(2), new byte[18])));
        assertFalse(connection.tracked.contains(8000));
        assertEquals(LIMIT, clientbound(frame(0x0E, varInt(8001), bytes(60), new byte[18])));
        assertTrue(connection.tracked.contains(8001));
        assertEquals(LIMIT, clientbound(frame(0x0F, varInt(8002), bytes(54), new byte[26])));
        assertFalse(connection.tracked.contains(8002));
        assertEquals(LIMIT, clientbound(frame(0x0C, varInt(8003), new byte[33])));
        assertTrue(connection.tracked.contains(8003));
        assertEquals(LIMIT, clientbound(frame(0x13, varInt(2), varInt(400), varInt(8003))));
        assertFalse(connection.tracked.contains(400));
        assertFalse(connection.tracked.contains(8003));
        assertEquals(LIMIT, clientbound(frame(0x13, varInt(1), varInt(STRANGER))));
        assertEquals(LIMIT, clientbound(frame(0x01, i32(9), bytes(0, 0, 1, 20))));
        assertEquals(0, connection.tracked.size());
        assertTrue(connection.isOwnId(9));

        config.recordChat = true;
        assertEquals(CHAT_LIMIT, clientbound(frame(0x02, string("{}"), bytes(0))));
    }

    @Test
    void limitsAreAtLeastOne() {
        config.maxPacketBytes = 0;
        config.playerListBytes = -5;
        config.customPayloadBytes = 0;
        config.chatBytes = Integer.MIN_VALUE;
        config.recordChat = true;
        assertEquals(1, clientbound(frame(0x00, varInt(1))));
        assertEquals(1, clientbound(frame(0x38, varInt(0))));
        assertEquals(1, clientbound(frame(0x3F, string("REGISTER"))));
        assertEquals(1, clientbound(frame(0x02, string("{}"))));
        assertEquals(1, serverbound(frame(0x0A)));
        assertEquals(1, serverbound(frame(0x01, string("hi"))));
        assertEquals(1, serverbound(frame(0x17, string("REGISTER"))));
        config.recordEverything = true;
        assertEquals(1, clientbound(frame(0x21)));
    }

    // Serverbound.

    @Test
    void serverboundPacketsAreKept() {
        for (int id = 0; id < 0x100; id++) {
            if (id == 0x01 || id == 0x12 || id == 0x14 || id == 0x17) {
                continue;
            }
            assertEquals(LIMIT, serverbound(frame(id, bytes(1, 2, 3))), "id " + id);
            assertEquals(LIMIT, serverbound(frame(id)), "id " + id + " without body");
        }
    }

    @Test
    void serverboundTextIsWithheldUnlessRecordChat() {
        byte[][] frames = {frame(0x01, string("/login secret")),
                frame(0x12, new byte[8], string("a")), frame(0x14, string("/msg someb"), bytes(0)),
                frame(0x01), frame(0x12), frame(0x14)};
        for (byte[] frame : frames) {
            assertEquals(WITHHELD, serverbound(frame));
        }
        config.recordEverything = true;
        for (byte[] frame : frames) {
            assertEquals(WITHHELD, serverbound(frame));
        }
        config.recordChat = true;
        for (byte[] frame : frames) {
            assertEquals(CHAT_LIMIT, serverbound(frame));
        }
    }

    @Test
    void serverboundCustomPayloadIsKeptInFullForTwoChannels() {
        assertEquals(LIMIT, serverbound(frame(0x17, string("MC|Brand"), string("vanilla"))));
        assertEquals(LIMIT, serverbound(frame(0x17, string("MC|ItemName"), string("Sword"))));
        assertEquals(LIMIT, serverbound(frame(0x17, string("MC|ItemName"))));
        for (String channel : new String[] {"", "MC|Bran", "MC|ItemNam", "MC|ItemName2", "REGISTER",
                "MC|BEdit", "MC|AdvCdm"}) {
            assertEquals(PAYLOAD_LIMIT, serverbound(frame(0x17, string(channel), new byte[200])),
                    channel);
        }
        assertEquals(LIMIT, serverbound(frame(0x17)));
        assertEquals(LIMIT, serverbound(frame(0x17, varInt(11), bytes('M', 'C', '|'))));
    }

    // Indexing.

    @Test
    void theFrameIsReadAtItsPlaceInTheBuffer() {
        // The same frame decides differently depending on what the absolute indices point at,
        // and neither index 0 nor the reader index is where the frame is.
        byte[] tracked = frame(0x12, varInt(PLAYER), bytes(0, 0, 0, 0, 0, 0));
        byte[] stranger = frame(0x12, varInt(STRANGER), bytes(0, 0, 0, 0, 0, 0));
        byte[] chat = frame(0x02, string("{}"), bytes(0));
        ByteBuf buf = Unpooled.wrappedBuffer(frameless(chat, tracked, stranger, chat));
        buf.readerIndex(1);
        int first = chat.length;
        int second = first + tracked.length;
        int third = second + stranger.length;
        assertEquals(LIMIT, PacketPolicy.clientbound(buf, first, second, connection, config));
        assertEquals(DROP, PacketPolicy.clientbound(buf, second, third, connection, config));
        assertEquals(WITHHELD, PacketPolicy.clientbound(buf, 0, first, connection, config));
        assertEquals(WITHHELD,
                PacketPolicy.clientbound(buf, third, third + chat.length, connection, config));
        assertEquals(1, buf.readerIndex());

        // A frame that ends inside the id of the next one: the bytes after the end are not the
        // frame's. Read on, the id would be the stranger's and the packet dropped.
        ByteBuf joined = Unpooled.wrappedBuffer(frameless(bytes(0x12, 0xE7), bytes(0x07, 0, 0)));
        assertEquals(DROP, PacketPolicy.clientbound(joined, 0, 5, connection, config));
        assertEquals(LIMIT, PacketPolicy.clientbound(joined, 0, 2, connection, config));
    }

    @Test
    void worksOnADirectBufferAndASlice() {
        byte[] tracked = frame(0x1A, i32(PLAYER), bytes(2));
        ByteBuf direct = Unpooled.directBuffer(64);
        try {
            direct.writeZero(11);
            direct.writeBytes(tracked);
            direct.writeZero(3);
            assertFalse(direct.hasArray());
            assertEquals(LIMIT,
                    PacketPolicy.clientbound(direct, 11, 11 + tracked.length, connection, config));
            ByteBuf slice = direct.slice(11, tracked.length);
            assertEquals(LIMIT,
                    PacketPolicy.clientbound(slice, 0, tracked.length, connection, config));
        } finally {
            direct.release();
        }
    }

    @Test
    void randomFramesNeverThrow() {
        Random random = new Random(47);
        int[] interesting = {0x01, 0x02, 0x0C, 0x0E, 0x0F, 0x12, 0x13, 0x1A, 0x1B, 0x29, 0x2F, 0x38,
                0x3F, 0x17, 0x14};
        for (int round = 0; round < 200000; round++) {
            byte[] frame = new byte[random.nextInt(24)];
            random.nextBytes(frame);
            if (frame.length > 0 && random.nextInt(4) != 0) {
                frame[0] = (byte) interesting[random.nextInt(interesting.length)];
            }
            config.recordEverything = random.nextInt(8) == 0;
            config.recordMobs = random.nextBoolean();
            // Exactly as long as the frame: a read past the end throws.
            ByteBuf buf = Unpooled.wrappedBuffer(frame);
            int in = PacketPolicy.clientbound(buf, 0, frame.length, connection, config);
            int out = PacketPolicy.serverbound(buf, 0, frame.length, config);
            assertTrue(in == DROP || in == WITHHELD || in >= 1);
            assertTrue(out == DROP || out == WITHHELD || out >= 1);
            assertEquals(frame.length == 0, out == DROP);
            assertEquals(0, buf.readerIndex());
        }
    }
}
