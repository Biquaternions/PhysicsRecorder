package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import org.junit.jupiter.api.Test;

/**
 * The payload layouts of docs/FORMAT.md section 9, against bytes computed by hand (short
 * records) or by an encoder of this test that does not share code with RecordBuffer (the
 * snapshot records).
 */
class RecordsTest {

    private static byte[] hex(String text) {
        String digits = text.replace(" ", "");
        byte[] result = new byte[digits.length() / 2];
        for (int i = 0; i < result.length; i++) {
            result[i] = (byte) Integer.parseInt(digits.substring(2 * i, 2 * i + 2), 16);
        }
        return result;
    }

    @Test
    void tick() {
        assertArrayEquals(hex("01 2a 03 0000003f 0000803f"), Records.tick(42, 3, 0.5f, 1.0f));
        // Bits 0, 2 and 4.
        assertEquals(21, Records.tickFlags(true, false, true, false, true, false));
        assertEquals(0x3F, Records.tickFlags(true, true, true, true, true, true));
        assertEquals(0, Records.tickFlags(false, false, false, false, false, false));
    }

    @Test
    void frame() {
        assertArrayEquals(hex("01 0000803e 00 ac02"), Records.frame(0.25f, 0, 300));
    }

    @Test
    void clock() {
        assertArrayEquals(hex("7b68e5cf8b010000"), Records.clock(1700000000123L));
    }

    @Test
    void sessionInfo() {
        assertArrayEquals(hex("01 02 7b7d"), Records.sessionInfo("{}"));
    }

    @Test
    void selfInfo() {
        assertArrayEquals(
                hex("01 9a01 8877665544332211 00ffeeddccbbaa99 05 5374657665 ff 01 02"),
                Records.selfInfo(77, 0x1122334455667788L, 0x99AABBCCDDEEFF00L, "Steve",
                        Records.GAME_TYPE_NOT_SET, -1, 2));
    }

    @Test
    void world() {
        assertArrayEquals(hex("01 01 01"), Records.world(true, -1));
        assertArrayEquals(hex("01 01 02"), Records.world(true, 1));
        // The dimension of a missing world is 0, whatever is passed.
        assertArrayEquals(hex("01 00 00"), Records.world(false, 5));
    }

    @Test
    void entityJoin() {
        assertArrayEquals(hex("01 d804 0100000000000000 feffffffffffffff 03 416c78"),
                Records.entityJoin(300, 1, -2, "Alx"));
    }

    @Test
    void key() {
        assertArrayEquals(hex("01 3c 01 00 6100 15cd5b0700000000 03"),
                Records.key(30, true, false, 'a', 123456789L, 3));
        // Code 0 with character U+00E1: the game's code is 0xE1 + 256 = 481.
        assertArrayEquals(hex("01 c207 00 01 e100 ffffffffffffffff 00"),
                Records.key(481, false, true, '\u00e1', -1L, 0));
    }

    @Test
    void mouseButton() {
        assertArrayEquals(hex("01 01 00 ef01 0500000000000000 00"),
                Records.mouseButton(-1, false, -120, 5, 0));
        assertArrayEquals(hex("01 00 01 00 0000000000000001 08"),
                Records.mouseButton(0, true, 0, 0x0100000000000000L, 8));
    }

    @Test
    void lookDelta() {
        assertArrayEquals(hex("01 06 03 0000b542 000020c1"), Records.lookDelta(3, -2, 90.5f, -10f));
    }

    @Test
    void projectile() {
        assertArrayEquals(hex("01 a006 01 000000000000f83f 0000000000005040 00000000000002c0"
                        + " 000000000000e03f 000000000000d0bf 0000000000000000 01"),
                Records.projectile(400, Records.KIND_ARROW, 1.5, 64.0, -2.25, 0.5, -0.25, 0.0,
                        -1));
    }

    @Test
    void binding() {
        int[] codes = new int[Records.BINDING_COUNT];
        codes[0] = 17;
        codes[6] = 29;
        codes[7] = -100;
        codes[8] = -99;
        // Same key as forward: the first binding in the format's order wins.
        codes[12] = 17;
        assertEquals(1, Records.binding(17, codes));
        assertEquals(7, Records.binding(29, codes));
        assertEquals(8, Records.binding(-100, codes));
        assertEquals(9, Records.binding(-99, codes));
        assertEquals(0, Records.binding(42, codes));
        // Unbound entries are 0 and never match.
        assertEquals(0, Records.binding(0, codes));
    }

    @Test
    void playerPre() {
        Records.PlayerState state = sampleState();
        Expected expected = new Expected().u8(1);
        expectState(expected, state);
        assertArrayEquals(expected.bytes(), Records.playerPre(state));
    }

    @Test
    void playerPost() {
        Records.PlayerState state = sampleState();
        Records.PlayerPost post = new Records.PlayerPost();
        post.inputForward = 0.98f;
        post.inputStrafe = -0.3f;
        post.inputFlags = Records.INPUT_JUMP | Records.INPUT_SPRINT_KEY;
        post.sprintToggleTimer = 7;
        post.sprintingTicksLeft = 600;
        post.jumpMovementFactor = 0.026f;
        post.landMovementFactor = 0.13f;
        post.movementSpeed = 0.13000000312924387;
        post.knockbackResistance = 0.0;
        post.foodLevel = 20;
        post.stepHeight = 0.6f;
        post.bbMinY = 63.0;
        post.groundBlock = 2 | 0 << 12;
        post.groundSlipperiness = 0.6f;
        post.feetBlock = 0;
        post.headBlock = 35 | 14 << 12;
        post.hotbarSlot = 8;
        post.heldItemId = 276;
        post.heldItemDamage = 3;
        post.clearLists();
        // More than the initial capacity of the lists.
        for (int i = 0; i < 6; i++) {
            post.addEnchantment(16 + i, i + 1);
            post.addPotion(1 + i, i, 200 * i);
        }
        post.positionUpdateTicks = 20;
        post.lastReportedX = 1.25;
        post.lastReportedY = 63.0;
        post.lastReportedZ = -7.5;
        post.lastReportedYaw = 181.5f;
        post.lastReportedPitch = -3.0f;
        post.serverFlags = Records.SERVER_SPRINT | Records.SERVER_SNEAK;
        post.ridingEntityId = -1;

        Expected expected = new Expected().u8(1);
        expectState(expected, state);
        expected.f32(0.98f).f32(-0.3f).uvarint(5).svarint(7).svarint(600)
                .f32(0.026f).f32(0.13f).f64(0.13000000312924387).f64(0.0)
                .svarint(20).f32(0.6f).f64(63.0)
                .uvarint(2).f32(0.6f).uvarint(0).uvarint(35 | 14 << 12)
                .u8(8).svarint(276).svarint(3);
        expected.uvarint(6);
        for (int i = 0; i < 6; i++) {
            expected.svarint(16 + i).svarint(i + 1);
        }
        expected.uvarint(6);
        for (int i = 0; i < 6; i++) {
            expected.u8(1 + i).svarint(i).uvarint(200 * i);
        }
        expected.svarint(20).f64(1.25).f64(63.0).f64(-7.5).f32(181.5f).f32(-3.0f)
                .uvarint(3).svarint(-1);
        assertArrayEquals(expected.bytes(), Records.playerPost(state, post));

        // Empty lists after clearing: 6 enchantments of 2 bytes and 6 effects of 3 bytes, the
        // last five with a two-byte duration, are gone; the counts stay one byte each.
        post.clearLists();
        byte[] cleared = Records.playerPost(state, post);
        assertEquals(expected.bytes().length - 6 * 2 - (6 * 3 + 5), cleared.length);
    }

    @Test
    void otherPlayer() {
        Records.OtherPlayer o = new Records.OtherPlayer();
        o.entityId = 300;
        o.posX = 10.5;
        o.posY = 64.0;
        o.posZ = -3.25;
        o.prevPosX = 10.25;
        o.prevPosY = 64.0;
        o.prevPosZ = -3.0;
        o.yaw = -720.5f;
        o.pitch = 12.0f;
        o.yawHead = -719.0f;
        o.targetX = 10.59375;
        o.targetY = 64.0;
        o.targetZ = -3.5;
        o.targetYaw = 359.0f;
        o.targetPitch = 11.25f;
        o.incrementsLeft = 2;
        o.serverPosX = 339;
        o.serverPosY = 2048;
        o.serverPosZ = -112;
        o.motionX = 0.0;
        o.motionY = -0.0784000015258789;
        o.motionZ = 0.4;
        o.flags = Records.OTHER_SPRINTING | Records.OTHER_UNDER_CROSSHAIR;
        o.hurtTime = 10;
        o.health = 17.5f;
        o.heldItemId = -1;
        o.distance = 2.75f;

        Expected expected = new Expected().u8(1).svarint(300)
                .f64(10.5).f64(64.0).f64(-3.25).f64(10.25).f64(64.0).f64(-3.0)
                .f32(-720.5f).f32(12.0f).f32(-719.0f)
                .f64(10.59375).f64(64.0).f64(-3.5).f32(359.0f).f32(11.25f)
                .uvarint(2).svarint(339).svarint(2048).svarint(-112)
                .f64(0.0).f64(-0.0784000015258789).f64(0.4)
                .uvarint(0x202).uvarint(10).f32(17.5f).svarint(-1).f32(2.75f);
        assertArrayEquals(expected.bytes(), Records.otherPlayer(o));
    }

    @Test
    void clickBlockHitWithAllFlags() {
        Records.Click c = new Records.Click();
        c.button = Records.BUTTON_RIGHT;
        c.flags = Records.clickFlags(true, true, true);
        c.leftClickCounter = -1;
        c.rightClickDelayTimer = 4;
        c.hitType = Records.HIT_BLOCK;
        c.hitEntityId = -1;
        c.blockX = 10;
        c.blockY = 64;
        c.blockZ = -3;
        c.blockSide = 1;
        c.hitX = 10.5;
        c.hitY = 65.0;
        c.hitZ = -2.0;
        c.eyeX = 10.25;
        c.eyeY = 65.62;
        c.eyeZ = -4.5;
        c.yawHead = 450.0f;
        c.yaw = 451.5f;
        c.pitch = -12.25f;
        c.reach = 5.0f;
        assertArrayEquals(hex("01 01 07 01 08 02 01 14 8001 05 01"
                        + " 0000000000002540 0000000000405040 00000000000000c0"
                        + " 0000000000802440 48e17a14ae675040 00000000000012c0"
                        + " 0000e143 00c0e143 000044c1 0000a040"),
                Records.click(c));
    }

    @Test
    void clickEntityHitWritesNoBlock() {
        Records.Click c = new Records.Click();
        c.button = Records.BUTTON_LEFT;
        c.flags = Records.CLICK_ACTED_ON;
        c.hitType = Records.HIT_ENTITY;
        c.hitEntityId = 300;
        // Left over from an earlier block hit: not written.
        c.blockX = 7;
        c.blockY = 8;
        c.blockZ = 9;
        c.blockSide = 3;
        c.hitX = 1.5;
        c.hitY = 64.5;
        c.hitZ = -2.25;
        c.eyeX = 0.5;
        c.eyeY = 65.62;
        c.eyeZ = -0.5;
        c.yawHead = -90.0f;
        c.yaw = -89.5f;
        c.pitch = 0.0f;
        c.reach = 4.5f;
        assertArrayEquals(hex("01 00 01 00 00 03 d804 00 00 00 ff"
                        + " 000000000000f83f 0000000000205040 00000000000002c0"
                        + " 000000000000e03f 48e17a14ae675040 000000000000e0bf"
                        + " 0000b4c2 0000b3c2 00000000 00009040"),
                Records.click(c));
    }

    @Test
    void clickWithoutHit() {
        Records.Click c = new Records.Click();
        c.button = Records.BUTTON_LEFT;
        // Not acted on: the miss cooldown runs.
        c.flags = Records.clickFlags(false, false, false);
        c.leftClickCounter = 10;
        c.rightClickDelayTimer = 3;
        c.hitType = Records.HIT_NONE;
        c.hitEntityId = -1;
        c.blockSide = 0;
        c.eyeX = 0.5;
        c.eyeY = 65.62;
        c.eyeZ = -0.5;
        c.pitch = 90.0f;
        c.reach = 4.5f;
        assertArrayEquals(hex("01 00 00 14 06 00 01 00 00 00 ff"
                        + " 0000000000000000 0000000000000000 0000000000000000"
                        + " 000000000000e03f 48e17a14ae675040 000000000000e0bf"
                        + " 00000000 00000000 0000b442 00009040"),
                Records.click(c));

        // A miss has a hit vector and no block either.
        c.hitType = Records.HIT_MISS;
        c.hitX = 1.5;
        byte[] miss = Records.click(c);
        assertEquals(1, miss[5]);
        assertArrayEquals(hex("01 00 00 00 ff 000000000000f83f"),
                Arrays.copyOfRange(miss, 6, 6 + 13));
    }

    @Test
    void clickFlagBits() {
        assertEquals(0, Records.clickFlags(false, false, false));
        assertEquals(1, Records.clickFlags(true, false, false));
        assertEquals(2, Records.clickFlags(false, true, false));
        assertEquals(4, Records.clickFlags(false, false, true));
        assertEquals(Records.CLICK_ACTED_ON | Records.CLICK_USING_ITEM
                | Records.CLICK_EXTENDED_REACH, Records.clickFlags(true, true, true));
        assertEquals(0, Records.BUTTON_LEFT);
        assertEquals(1, Records.BUTTON_RIGHT);
        assertEquals(0, Records.HIT_NONE);
        assertEquals(1, Records.HIT_MISS);
        assertEquals(2, Records.HIT_BLOCK);
        assertEquals(3, Records.HIT_ENTITY);
    }

    @Test
    void attack() {
        Records.Attack a = sampleAttack();
        Expected expected = new Expected().u8(1).svarint(300).u8(1).uvarint(0xC9)
                .f64(0.2).f64(-0.0784000015258789).f64(0.25)
                .f32(0.0f).f32(-45.5f).f32(10.0f)
                .svarint(276).svarint(12).svarint(2).svarint(1)
                .f32(7.0f).f32(1.25f)
                .f64(2.5).f64(64.0).f64(-1.5)
                .f64(2.375).f64(64.0).f64(-1.25)
                .f64(2.59375).f64(64.0).f64(-1.71875)
                .uvarint(3).uvarint(0).uvarint(0).f32(20.0f)
                .f64(2.2).f64(65.5).f64(-1.4).f64(2.4625);
        byte[] payload = Records.attack(a);
        assertArrayEquals(expected.bytes(), payload);
        // By hand: version, target 300, player, flags 0xC9 as a two-byte uvarint.
        assertArrayEquals(hex("01 d804 01 c901"), Arrays.copyOf(payload, 6));
        assertEquals(6 + 3 * 8 + 3 * 4 + 5 + 2 * 4 + 9 * 8 + 3 + 4 + 4 * 8, payload.length);
    }

    @Test
    void attackOnNonLivingTargetWithEmptyHandAndNoHit() {
        Records.Attack a = new Records.Attack();
        a.targetId = -5;
        a.targetKind = Records.TARGET_OTHER;
        a.flags = 0;
        a.heldItemId = -1;
        a.heldItemDamage = 0;
        a.attackDamage = 1.0f;
        // Not expected from the game: written as the unsigned 32-bit value.
        a.targetIncrementsLeft = -1;
        byte[] payload = Records.attack(a);
        assertArrayEquals(hex("01 09 00 00"), Arrays.copyOf(payload, 4));
        Expected expected = new Expected().u8(1).svarint(-5).u8(0).uvarint(0)
                .f64(0).f64(0).f64(0).f32(0).f32(0).f32(0)
                .svarint(-1).svarint(0).svarint(0).svarint(0).f32(1.0f).f32(0)
                .f64(0).f64(0).f64(0).f64(0).f64(0).f64(0).f64(0).f64(0).f64(0)
                .uvarint(0xFFFFFFFFL).uvarint(0).uvarint(0).f32(0)
                .f64(0).f64(0).f64(0).f64(0);
        assertArrayEquals(expected.bytes(), payload);
    }

    @Test
    void attackFlagBits() {
        boolean[] args = new boolean[8];
        for (int bit = 0; bit < 8; bit++) {
            Arrays.fill(args, false);
            args[bit] = true;
            assertEquals(1 << bit, Records.attackFlags(args[0], args[1], args[2], args[3],
                    args[4], args[5], args[6], args[7]), "bit " + bit);
        }
        assertEquals(0xFF, Records.attackFlags(true, true, true, true, true, true, true, true));
        assertEquals(Records.ATTACK_SPRINTING | Records.ATTACK_ON_GROUND
                        | Records.ATTACK_IN_WATER | Records.ATTACK_ON_LADDER
                        | Records.ATTACK_RIDING | Records.ATTACK_BLIND | Records.ATTACK_CRITICAL
                        | Records.ATTACK_SERVER_SPRINT,
                Records.attackFlags(true, true, true, true, true, true, true, true));
        assertEquals(0, Records.TARGET_OTHER);
        assertEquals(1, Records.TARGET_PLAYER);
        assertEquals(2, Records.TARGET_LIVING);
    }

    @Test
    void autoInputRunStart() {
        assertArrayEquals(hex("01 00 01 05 0c 14 02 000078c1 02 02 d804"),
                Records.autoRunStart(1, 5, 12, 20, Records.AUTO_AIM_OFFSET, -15.5f,
                        Records.AUTO_SPRINT_RESET, 2, 300));
        assertArrayEquals(hex("01 00 81 01 01 01 00 00 00000000 00 00 01"),
                Records.autoRunStart(129, 1, 1, 0, Records.AUTO_AIM_KEEP, 0.0f,
                        Records.AUTO_SPRINT_OFF, 0, -1));
    }

    @Test
    void autoInputKey() {
        assertArrayEquals(hex("01 01 01 08 02 03"),
                Records.autoKey(1, Records.BINDING_ATTACK, Records.AUTO_KEY_CLICK, 3));
        assertArrayEquals(hex("01 01 02 07 01 01"),
                Records.autoKey(2, Records.BINDING_SPRINT, Records.AUTO_KEY_PRESSED, 1));
        assertArrayEquals(hex("01 01 02 01 00 06"),
                Records.autoKey(2, Records.BINDING_FORWARD, Records.AUTO_KEY_RELEASED, 6));
        assertArrayEquals(hex("01 01 02 07 03 07"),
                Records.autoKey(2, Records.BINDING_SPRINT, Records.AUTO_KEY_RETURNED, 7));
    }

    @Test
    void autoInputAim() {
        assertArrayEquals(hex("01 02 02 01 0000b542 000044c1 00000000 0000c03f"),
                Records.autoAim(2, -1, 90.5f, -12.25f, 0.0f, 1.5f));
    }

    @Test
    void autoInputRunEnd() {
        assertArrayEquals(hex("01 03 01 05 09 636f6d706c65746564"),
                Records.autoRunEnd(1, 5, "completed"));
    }

    @Test
    void autoInputConstantsAreTheFormatValues() {
        assertEquals(0, Records.AUTO_RUN_START);
        assertEquals(1, Records.AUTO_KEY);
        assertEquals(2, Records.AUTO_AIM);
        assertEquals(3, Records.AUTO_RUN_END);
        assertEquals(1, Records.AUTO_AIM_LOCK);
        assertEquals(3, Records.AUTO_KEY_RETURNED);
        assertEquals(1, Records.AUTO_SPRINT_HOLD);
        assertEquals(1, Records.BINDING_FORWARD);
        assertEquals(7, Records.BINDING_SPRINT);
        assertEquals(8, Records.BINDING_ATTACK);
    }

    @Test
    void attackResult() {
        assertArrayEquals(hex("01 d804 9a9999999999b93f 295c8fc20512b4bf 000000000000e0bf 00"),
                Records.attackResult(300, 0.1, -0.0784000015258789, -0.5, false));
        assertArrayEquals(hex("01 01 0000000000000000 0000000000000000 0000000000000000 01"),
                Records.attackResult(-1, 0.0, 0.0, 0.0, true));
        assertEquals(1, Records.RESULT_SPRINTING);
    }

    private static Records.Attack sampleAttack() {
        Records.Attack a = new Records.Attack();
        a.targetId = 300;
        a.targetKind = Records.TARGET_PLAYER;
        // Sprinting, critical, server sprint state; bit 3 (on ladder) too.
        a.flags = Records.attackFlags(true, false, false, true, false, false, true, true);
        a.motionX = 0.2;
        a.motionY = -0.0784000015258789;
        a.motionZ = 0.25;
        a.fallDistance = 0.0f;
        a.yaw = -45.5f;
        a.pitch = 10.0f;
        a.heldItemId = 276;
        a.heldItemDamage = 12;
        a.knockbackLevel = 2;
        a.fireAspectLevel = 1;
        a.attackDamage = 7.0f;
        a.enchantDamage = 1.25f;
        a.targetX = 2.5;
        a.targetY = 64.0;
        a.targetZ = -1.5;
        a.targetPrevX = 2.375;
        a.targetPrevY = 64.0;
        a.targetPrevZ = -1.25;
        a.targetGoalX = 2.59375;
        a.targetGoalY = 64.0;
        a.targetGoalZ = -1.71875;
        a.targetIncrementsLeft = 3;
        a.targetHurtTime = 0;
        a.targetHurtResistantTime = 0;
        a.targetHealth = 20.0f;
        a.hitX = 2.2;
        a.hitY = 65.5;
        a.hitZ = -1.4;
        a.distance = 2.4625;
        return a;
    }

    @Test
    void negativeUnsignedFieldsAreWrittenAsUnsigned32() {
        Records.PlayerState state = sampleState();
        state.hurtTime = -1;
        byte[] payload = Records.playerPre(state);
        Expected expected = new Expected().u8(1);
        expectState(expected, state);
        assertArrayEquals(expected.bytes(), payload);
        assertArrayEquals(hex("ffffffff0f"), new Expected().uvarint(0xFFFFFFFFL).bytes());
    }

    private static Records.PlayerState sampleState() {
        Records.PlayerState s = new Records.PlayerState();
        s.entityId = 77;
        s.posX = 0.5;
        s.posY = 64.0;
        s.posZ = -0.5;
        s.prevPosX = 0.375;
        s.prevPosY = 64.125;
        s.prevPosZ = -0.25;
        s.motionX = 0.1;
        s.motionY = -0.0784000015258789;
        s.motionZ = -1e-300;
        s.yaw = 450.25f;
        s.pitch = -90.0f;
        s.yawHead = 449.0f;
        s.prevYaw = 450.0f;
        s.prevPitch = -89.5f;
        s.flags = Records.PLAYER_ON_GROUND | Records.PLAYER_SPRINTING | Records.PLAYER_ALLOW_FLYING;
        s.fallDistance = 0.0f;
        s.health = 20.0f;
        s.hurtTime = 9;
        s.maxHurtTime = 10;
        s.hurtResistantTime = 19;
        s.jumpTicks = 0;
        s.moveForward = 0.98f;
        s.moveStrafing = 0.0f;
        return s;
    }

    private static void expectState(Expected e, Records.PlayerState s) {
        e.svarint(s.entityId).f64(s.posX).f64(s.posY).f64(s.posZ)
                .f64(s.prevPosX).f64(s.prevPosY).f64(s.prevPosZ)
                .f64(s.motionX).f64(s.motionY).f64(s.motionZ)
                .f32(s.yaw).f32(s.pitch).f32(s.yawHead).f32(s.prevYaw).f32(s.prevPitch)
                .uvarint(s.flags & 0xFFFFFFFFL).f32(s.fallDistance).f32(s.health)
                .uvarint(s.hurtTime & 0xFFFFFFFFL).uvarint(s.maxHurtTime & 0xFFFFFFFFL)
                .uvarint(s.hurtResistantTime & 0xFFFFFFFFL).svarint(s.jumpTicks)
                .f32(s.moveForward).f32(s.moveStrafing);
    }

    /** An encoder of the primitives of FORMAT.md section 1, written for this test only. */
    private static final class Expected {

        private final ByteArrayOutputStream out = new ByteArrayOutputStream();

        Expected u8(int value) {
            out.write(value);
            return this;
        }

        Expected f32(float value) {
            return put(ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putFloat(value));
        }

        Expected f64(double value) {
            return put(ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putDouble(value));
        }

        Expected uvarint(long value) {
            do {
                long group = value & 0x7F;
                value >>>= 7;
                out.write((int) (value != 0 ? group | 0x80 : group));
            } while (value != 0);
            return this;
        }

        Expected svarint(long value) {
            return uvarint(value >= 0 ? 2 * value : -2 * value - 1);
        }

        Expected str(String value) {
            byte[] utf8 = value.getBytes(StandardCharsets.UTF_8);
            uvarint(utf8.length);
            out.write(utf8, 0, utf8.length);
            return this;
        }

        byte[] bytes() {
            return out.toByteArray();
        }

        private Expected put(ByteBuffer buffer) {
            out.write(buffer.array(), 0, buffer.capacity());
            return this;
        }
    }
}
