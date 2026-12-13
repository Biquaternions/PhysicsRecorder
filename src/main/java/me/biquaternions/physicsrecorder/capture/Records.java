package me.biquaternions.physicsrecorder.capture;

import java.util.Arrays;
import me.biquaternions.physicsrecorder.core.RecordBuffer;

/**
 * Encodes the payloads of docs/FORMAT.md sections 9 and 10 from plain values. Nothing in here
 * reads game objects; {@link GameRecords} does that.
 *
 * <p>Fields that the format declares as {@code uvarint} but that the game holds as an
 * {@code int} are written as the unsigned 32-bit value of that int, so a negative value that
 * should not occur stays recognisable instead of becoming a ten-byte varint. Every method uses
 * the calling thread's {@link RecordBuffer} and returns a copy of the payload.
 */
public final class Records {

    /** The {@code version} byte of every record of sections 9 and 10. */
    public static final int VERSION = 1;

    // TICK_START / TICK_END flags.
    public static final int TICK_PAUSED = 1;
    public static final int TICK_SCREEN = 1 << 1;
    public static final int TICK_FOCUS = 1 << 2;
    public static final int TICK_WORLD = 1 << 3;
    public static final int TICK_PLAYER = 1 << 4;
    public static final int TICK_ACTIVE = 1 << 5;

    // Player state block flags.
    public static final int PLAYER_ON_GROUND = 1;
    public static final int PLAYER_COLLIDED_HORIZONTALLY = 1 << 1;
    public static final int PLAYER_COLLIDED_VERTICALLY = 1 << 2;
    public static final int PLAYER_SPRINTING = 1 << 3;
    public static final int PLAYER_SNEAKING = 1 << 4;
    public static final int PLAYER_AIRBORNE = 1 << 5;
    public static final int PLAYER_IN_WATER = 1 << 6;
    public static final int PLAYER_ON_LADDER = 1 << 7;
    public static final int PLAYER_IN_WEB = 1 << 8;
    public static final int PLAYER_USING_ITEM = 1 << 9;
    public static final int PLAYER_BLOCKING = 1 << 10;
    public static final int PLAYER_FLYING = 1 << 11;
    public static final int PLAYER_RIDING = 1 << 12;
    public static final int PLAYER_SWING_IN_PROGRESS = 1 << 13;
    public static final int PLAYER_JUMPING = 1 << 14;
    public static final int PLAYER_DEAD = 1 << 15;
    public static final int PLAYER_IN_LAVA = 1 << 16;
    public static final int PLAYER_SLEEPING = 1 << 17;
    public static final int PLAYER_ALLOW_FLYING = 1 << 18;

    // PLAYER_POST inputFlags and serverFlags.
    public static final int INPUT_JUMP = 1;
    public static final int INPUT_SNEAK = 1 << 1;
    public static final int INPUT_SPRINT_KEY = 1 << 2;
    public static final int SERVER_SPRINT = 1;
    public static final int SERVER_SNEAK = 1 << 1;

    // OTHER_PLAYER flags.
    public static final int OTHER_ON_GROUND = 1;
    public static final int OTHER_SPRINTING = 1 << 1;
    public static final int OTHER_SNEAKING = 1 << 2;
    public static final int OTHER_USING_ITEM = 1 << 3;
    public static final int OTHER_BLOCKING = 1 << 4;
    public static final int OTHER_SWING_IN_PROGRESS = 1 << 5;
    public static final int OTHER_INVISIBLE = 1 << 6;
    public static final int OTHER_BURNING = 1 << 7;
    public static final int OTHER_DEAD = 1 << 8;
    public static final int OTHER_UNDER_CROSSHAIR = 1 << 9;

    // PROJECTILE kinds.
    public static final int KIND_OTHER = 0;
    public static final int KIND_ARROW = 1;
    public static final int KIND_SNOWBALL = 2;
    public static final int KIND_EGG = 3;
    public static final int KIND_ENDER_PEARL = 4;
    public static final int KIND_FISHING_HOOK = 5;
    public static final int KIND_POTION = 6;
    public static final int KIND_FIREBALL = 7;
    public static final int KIND_TNT = 8;

    // CLICK buttons.
    public static final int BUTTON_LEFT = 0;
    public static final int BUTTON_RIGHT = 1;

    // CLICK flags.
    public static final int CLICK_ACTED_ON = 1;
    public static final int CLICK_USING_ITEM = 1 << 1;
    public static final int CLICK_EXTENDED_REACH = 1 << 2;

    // CLICK hitType.
    public static final int HIT_NONE = 0;
    public static final int HIT_MISS = 1;
    public static final int HIT_BLOCK = 2;
    public static final int HIT_ENTITY = 3;

    /** The {@code blockSide} of {@code CLICK} unless the hit is a block. */
    public static final int NO_BLOCK_SIDE = 255;

    // ATTACK targetKind.
    public static final int TARGET_OTHER = 0;
    public static final int TARGET_PLAYER = 1;
    public static final int TARGET_LIVING = 2;

    // ATTACK flags.
    public static final int ATTACK_SPRINTING = 1;
    public static final int ATTACK_ON_GROUND = 1 << 1;
    public static final int ATTACK_IN_WATER = 1 << 2;
    public static final int ATTACK_ON_LADDER = 1 << 3;
    public static final int ATTACK_RIDING = 1 << 4;
    public static final int ATTACK_BLIND = 1 << 5;
    public static final int ATTACK_CRITICAL = 1 << 6;
    public static final int ATTACK_SERVER_SPRINT = 1 << 7;

    // ATTACK_RESULT flags.
    public static final int RESULT_SPRINTING = 1;

    /** The {@code gameType} of {@code SELF_INFO} when the game type is not set. */
    public static final int GAME_TYPE_NOT_SET = 255;

    /** Number of key bindings that {@link #binding} distinguishes. */
    public static final int BINDING_COUNT = 21;

    private Records() {
    }

    /** The player state block of {@code PLAYER_PRE} and {@code PLAYER_POST}. */
    public static final class PlayerState {
        public int entityId;
        public double posX;
        public double posY;
        public double posZ;
        public double prevPosX;
        public double prevPosY;
        public double prevPosZ;
        public double motionX;
        public double motionY;
        public double motionZ;
        public float yaw;
        public float pitch;
        public float yawHead;
        public float prevYaw;
        public float prevPitch;
        /** {@code PLAYER_} bits. */
        public int flags;
        public float fallDistance;
        public float health;
        public int hurtTime;
        public int maxHurtTime;
        public int hurtResistantTime;
        public int jumpTicks;
        public float moveForward;
        public float moveStrafing;
    }

    /** The fields that {@code PLAYER_POST} has after the player state block. */
    public static final class PlayerPost {
        public float inputForward;
        public float inputStrafe;
        /** {@code INPUT_} bits. */
        public int inputFlags;
        public int sprintToggleTimer;
        public int sprintingTicksLeft;
        public float jumpMovementFactor;
        public float landMovementFactor;
        public double movementSpeed;
        public double knockbackResistance;
        public int foodLevel;
        public float stepHeight;
        public double bbMinY;
        public int groundBlock;
        public float groundSlipperiness;
        public int feetBlock;
        public int headBlock;
        public int hotbarSlot;
        public int heldItemId;
        public int heldItemDamage;
        public int enchantCount;
        public int[] enchantIds = new int[4];
        public int[] enchantLevels = new int[4];
        public int potionCount;
        public int[] potionIds = new int[4];
        public int[] potionAmplifiers = new int[4];
        public int[] potionDurations = new int[4];
        public int positionUpdateTicks;
        public double lastReportedX;
        public double lastReportedY;
        public double lastReportedZ;
        public float lastReportedYaw;
        public float lastReportedPitch;
        /** {@code SERVER_} bits. */
        public int serverFlags;
        public int ridingEntityId;

        /** Empties the enchantment and potion lists. */
        public void clearLists() {
            enchantCount = 0;
            potionCount = 0;
        }

        public void addEnchantment(int id, int level) {
            if (enchantCount == enchantIds.length) {
                enchantIds = Arrays.copyOf(enchantIds, enchantCount * 2);
                enchantLevels = Arrays.copyOf(enchantLevels, enchantCount * 2);
            }
            enchantIds[enchantCount] = id;
            enchantLevels[enchantCount] = level;
            enchantCount++;
        }

        public void addPotion(int id, int amplifier, int duration) {
            if (potionCount == potionIds.length) {
                potionIds = Arrays.copyOf(potionIds, potionCount * 2);
                potionAmplifiers = Arrays.copyOf(potionAmplifiers, potionCount * 2);
                potionDurations = Arrays.copyOf(potionDurations, potionCount * 2);
            }
            potionIds[potionCount] = id;
            potionAmplifiers[potionCount] = amplifier;
            potionDurations[potionCount] = duration;
            potionCount++;
        }
    }

    /** The fields of {@code OTHER_PLAYER}. */
    public static final class OtherPlayer {
        public int entityId;
        public double posX;
        public double posY;
        public double posZ;
        public double prevPosX;
        public double prevPosY;
        public double prevPosZ;
        public float yaw;
        public float pitch;
        public float yawHead;
        public double targetX;
        public double targetY;
        public double targetZ;
        public float targetYaw;
        public float targetPitch;
        public int incrementsLeft;
        public int serverPosX;
        public int serverPosY;
        public int serverPosZ;
        public double motionX;
        public double motionY;
        public double motionZ;
        /** {@code OTHER_} bits. */
        public int flags;
        public int hurtTime;
        public float health;
        public int heldItemId;
        public float distance;
    }

    /** The fields of {@code CLICK}. */
    public static final class Click {
        /** {@link #BUTTON_LEFT} or {@link #BUTTON_RIGHT}. */
        public int button;
        /** {@code CLICK_} bits. */
        public int flags;
        public int leftClickCounter;
        public int rightClickDelayTimer;
        /** {@code HIT_} value. */
        public int hitType;
        public int hitEntityId;
        /** Written only if {@link #hitType} is {@link #HIT_BLOCK}. */
        public int blockX;
        public int blockY;
        public int blockZ;
        public int blockSide;
        public double hitX;
        public double hitY;
        public double hitZ;
        public double eyeX;
        public double eyeY;
        public double eyeZ;
        public float yawHead;
        public float yaw;
        public float pitch;
        public float reach;
    }

    /** The fields of {@code ATTACK}. */
    public static final class Attack {
        public int targetId;
        /** {@code TARGET_} value. */
        public int targetKind;
        /** {@code ATTACK_} bits. */
        public int flags;
        public double motionX;
        public double motionY;
        public double motionZ;
        public float fallDistance;
        public float yaw;
        public float pitch;
        public int heldItemId;
        public int heldItemDamage;
        public int knockbackLevel;
        public int fireAspectLevel;
        public float attackDamage;
        public float enchantDamage;
        public double targetX;
        public double targetY;
        public double targetZ;
        public double targetPrevX;
        public double targetPrevY;
        public double targetPrevZ;
        public double targetGoalX;
        public double targetGoalY;
        public double targetGoalZ;
        public int targetIncrementsLeft;
        public int targetHurtTime;
        public int targetHurtResistantTime;
        public float targetHealth;
        public double hitX;
        public double hitY;
        public double hitZ;
        public double distance;
    }

    /** {@code TICK_START} and {@code TICK_END}. */
    public static byte[] tick(int flags, int elapsedTicks, float renderPartialTicks,
            float timerSpeed) {
        return RecordBuffer.local().u8(VERSION).uvarint(u32(flags)).uvarint(u32(elapsedTicks))
                .f32(renderPartialTicks).f32(timerSpeed).toByteArray();
    }

    /** The {@code flags} of {@link #tick}. */
    public static int tickFlags(boolean paused, boolean screen, boolean focus, boolean world,
            boolean player, boolean active) {
        return bit(paused, TICK_PAUSED) | bit(screen, TICK_SCREEN) | bit(focus, TICK_FOCUS)
                | bit(world, TICK_WORLD) | bit(player, TICK_PLAYER) | bit(active, TICK_ACTIVE);
    }

    /** {@code FRAME}. */
    public static byte[] frame(float renderPartialTicks, int elapsedTicks, int fps) {
        return RecordBuffer.local().u8(VERSION).f32(renderPartialTicks)
                .uvarint(u32(elapsedTicks)).uvarint(u32(fps)).toByteArray();
    }

    /** {@code MARKER} (section 7): the text only, no version byte. */
    public static byte[] marker(String text) {
        return RecordBuffer.local().str(text).toByteArray();
    }

    /** {@code SCENARIO} (section 7): the name only, no version byte. */
    public static byte[] scenario(String name) {
        return RecordBuffer.local().str(name).toByteArray();
    }

    /** {@code CLOCK} (section 7). */
    public static byte[] clock(long unixMs) {
        return RecordBuffer.local().i64(unixMs).toByteArray();
    }

    // AUTO_INPUT (section 7).
    public static final int AUTO_RUN_START = 0;
    public static final int AUTO_KEY = 1;
    public static final int AUTO_AIM = 2;
    public static final int AUTO_RUN_END = 3;
    public static final int AUTO_AIM_KEEP = 0;
    public static final int AUTO_AIM_LOCK = 1;
    public static final int AUTO_AIM_OFFSET = 2;
    public static final int AUTO_SPRINT_OFF = 0;
    public static final int AUTO_SPRINT_HOLD = 1;
    public static final int AUTO_SPRINT_RESET = 2;
    public static final int AUTO_KEY_RELEASED = 0;
    public static final int AUTO_KEY_PRESSED = 1;
    public static final int AUTO_KEY_CLICK = 2;
    public static final int AUTO_KEY_RETURNED = 3;
    /** {@code binding} values of {@code KEY} (section 9) used by {@code AUTO_INPUT}. */
    public static final int BINDING_FORWARD = 1;
    public static final int BINDING_SPRINT = 7;
    public static final int BINDING_ATTACK = 8;

    /** {@code AUTO_INPUT} {@code RUN_START}. */
    public static byte[] autoRunStart(int runId, int count, int cadenceTicks, int startTicks,
            int aimMode, float aimOffsetDeg, int sprintMode, int resetLeadTicks, int targetId) {
        return RecordBuffer.local().u8(VERSION).u8(AUTO_RUN_START).uvarint(u32(runId))
                .uvarint(u32(count)).uvarint(u32(cadenceTicks)).uvarint(u32(startTicks))
                .u8(aimMode).f32(aimOffsetDeg).u8(sprintMode).uvarint(u32(resetLeadTicks))
                .svarint(targetId).toByteArray();
    }

    /** {@code AUTO_INPUT} {@code KEY}. */
    public static byte[] autoKey(int runId, int binding, int action, int clickIndex) {
        return RecordBuffer.local().u8(VERSION).u8(AUTO_KEY).uvarint(u32(runId))
                .u8(binding).u8(action).uvarint(u32(clickIndex)).toByteArray();
    }

    /** {@code AUTO_INPUT} {@code AIM}. */
    public static byte[] autoAim(int runId, int targetId, float yaw, float pitch, float fromYaw,
            float fromPitch) {
        return RecordBuffer.local().u8(VERSION).u8(AUTO_AIM).uvarint(u32(runId))
                .svarint(targetId).f32(yaw).f32(pitch).f32(fromYaw).f32(fromPitch)
                .toByteArray();
    }

    /** {@code AUTO_INPUT} {@code RUN_END}. */
    public static byte[] autoRunEnd(int runId, int clicksDone, String reason) {
        return RecordBuffer.local().u8(VERSION).u8(AUTO_RUN_END).uvarint(u32(runId))
                .uvarint(u32(clicksDone)).str(reason).toByteArray();
    }

    /** {@code SESSION_INFO}. */
    public static byte[] sessionInfo(String json) {
        return RecordBuffer.local().u8(VERSION).str(json).toByteArray();
    }

    /**
     * {@code SELF_INFO}.
     *
     * @param gameType 0 to 3, or {@link #GAME_TYPE_NOT_SET}
     */
    public static byte[] selfInfo(int entityId, long uuidMost, long uuidLeast, String name,
            int gameType, int dimension, int difficulty) {
        return RecordBuffer.local().u8(VERSION).svarint(entityId).i64(uuidMost).i64(uuidLeast)
                .str(name).u8(gameType).svarint(dimension).u8(difficulty).toByteArray();
    }

    /** {@code WORLD}; {@code dimension} is ignored and written as 0 if there is no world. */
    public static byte[] world(boolean present, int dimension) {
        return RecordBuffer.local().u8(VERSION).bool(present).svarint(present ? dimension : 0)
                .toByteArray();
    }

    /** {@code ENTITY_JOIN}. */
    public static byte[] entityJoin(int entityId, long uuidMost, long uuidLeast, String name) {
        return RecordBuffer.local().u8(VERSION).svarint(entityId).i64(uuidMost).i64(uuidLeast)
                .str(name).toByteArray();
    }

    /** {@code PLAYER_PRE}. */
    public static byte[] playerPre(PlayerState state) {
        RecordBuffer out = RecordBuffer.local().u8(VERSION);
        playerState(out, state);
        return out.toByteArray();
    }

    /** {@code PLAYER_POST}. */
    public static byte[] playerPost(PlayerState state, PlayerPost post) {
        RecordBuffer out = RecordBuffer.local().u8(VERSION);
        playerState(out, state);
        out.f32(post.inputForward).f32(post.inputStrafe).uvarint(u32(post.inputFlags))
                .svarint(post.sprintToggleTimer).svarint(post.sprintingTicksLeft)
                .f32(post.jumpMovementFactor).f32(post.landMovementFactor)
                .f64(post.movementSpeed).f64(post.knockbackResistance)
                .svarint(post.foodLevel).f32(post.stepHeight).f64(post.bbMinY)
                .uvarint(u32(post.groundBlock)).f32(post.groundSlipperiness)
                .uvarint(u32(post.feetBlock)).uvarint(u32(post.headBlock))
                .u8(post.hotbarSlot).svarint(post.heldItemId).svarint(post.heldItemDamage);
        out.uvarint(post.enchantCount);
        for (int i = 0; i < post.enchantCount; i++) {
            out.svarint(post.enchantIds[i]).svarint(post.enchantLevels[i]);
        }
        out.uvarint(post.potionCount);
        for (int i = 0; i < post.potionCount; i++) {
            out.u8(post.potionIds[i]).svarint(post.potionAmplifiers[i])
                    .uvarint(u32(post.potionDurations[i]));
        }
        out.svarint(post.positionUpdateTicks)
                .f64(post.lastReportedX).f64(post.lastReportedY).f64(post.lastReportedZ)
                .f32(post.lastReportedYaw).f32(post.lastReportedPitch)
                .uvarint(u32(post.serverFlags)).svarint(post.ridingEntityId);
        return out.toByteArray();
    }

    /** {@code OTHER_PLAYER}. */
    public static byte[] otherPlayer(OtherPlayer other) {
        return RecordBuffer.local().u8(VERSION).svarint(other.entityId)
                .f64(other.posX).f64(other.posY).f64(other.posZ)
                .f64(other.prevPosX).f64(other.prevPosY).f64(other.prevPosZ)
                .f32(other.yaw).f32(other.pitch).f32(other.yawHead)
                .f64(other.targetX).f64(other.targetY).f64(other.targetZ)
                .f32(other.targetYaw).f32(other.targetPitch)
                .uvarint(u32(other.incrementsLeft))
                .svarint(other.serverPosX).svarint(other.serverPosY).svarint(other.serverPosZ)
                .f64(other.motionX).f64(other.motionY).f64(other.motionZ)
                .uvarint(u32(other.flags)).uvarint(u32(other.hurtTime)).f32(other.health)
                .svarint(other.heldItemId).f32(other.distance)
                .toByteArray();
    }

    /** {@code PROJECTILE}. */
    public static byte[] projectile(int entityId, int kind, double posX, double posY, double posZ,
            double motionX, double motionY, double motionZ, int ownerId) {
        return RecordBuffer.local().u8(VERSION).svarint(entityId).u8(kind)
                .f64(posX).f64(posY).f64(posZ).f64(motionX).f64(motionY).f64(motionZ)
                .svarint(ownerId).toByteArray();
    }

    /** {@code KEY}. */
    public static byte[] key(int keyCode, boolean pressed, boolean repeat, char character,
            long eventNanos, int binding) {
        return RecordBuffer.local().u8(VERSION).svarint(keyCode).bool(pressed).bool(repeat)
                .u16(character).i64(eventNanos).u8(binding).toByteArray();
    }

    /** {@code MOUSE_BUTTON}; {@code button} is -1 for a wheel-only event. */
    public static byte[] mouseButton(int button, boolean pressed, int dwheel, long eventNanos,
            int binding) {
        return RecordBuffer.local().u8(VERSION).svarint(button).bool(pressed).svarint(dwheel)
                .i64(eventNanos).u8(binding).toByteArray();
    }

    /** {@code LOOK_DELTA}. */
    public static byte[] lookDelta(int dx, int dy, float yaw, float pitch) {
        return RecordBuffer.local().u8(VERSION).svarint(dx).svarint(dy).f32(yaw).f32(pitch)
                .toByteArray();
    }

    /**
     * {@code CLICK}. Unless {@code hitType} is {@link #HIT_BLOCK}, the block position is written
     * as 0 and the side as {@link #NO_BLOCK_SIDE}, whatever the holder contains.
     */
    public static byte[] click(Click c) {
        boolean block = c.hitType == HIT_BLOCK;
        return RecordBuffer.local().u8(VERSION).u8(c.button).uvarint(u32(c.flags))
                .svarint(c.leftClickCounter).svarint(c.rightClickDelayTimer)
                .u8(c.hitType).svarint(c.hitEntityId)
                .svarint(block ? c.blockX : 0).svarint(block ? c.blockY : 0)
                .svarint(block ? c.blockZ : 0).u8(block ? c.blockSide : NO_BLOCK_SIDE)
                .f64(c.hitX).f64(c.hitY).f64(c.hitZ)
                .f64(c.eyeX).f64(c.eyeY).f64(c.eyeZ)
                .f32(c.yawHead).f32(c.yaw).f32(c.pitch).f32(c.reach)
                .toByteArray();
    }

    /** The {@code flags} of {@link #click}. */
    public static int clickFlags(boolean actedOn, boolean usingItem, boolean extendedReach) {
        return bit(actedOn, CLICK_ACTED_ON) | bit(usingItem, CLICK_USING_ITEM)
                | bit(extendedReach, CLICK_EXTENDED_REACH);
    }

    /** {@code ATTACK}. */
    public static byte[] attack(Attack a) {
        return RecordBuffer.local().u8(VERSION).svarint(a.targetId).u8(a.targetKind)
                .uvarint(u32(a.flags))
                .f64(a.motionX).f64(a.motionY).f64(a.motionZ)
                .f32(a.fallDistance).f32(a.yaw).f32(a.pitch)
                .svarint(a.heldItemId).svarint(a.heldItemDamage)
                .svarint(a.knockbackLevel).svarint(a.fireAspectLevel)
                .f32(a.attackDamage).f32(a.enchantDamage)
                .f64(a.targetX).f64(a.targetY).f64(a.targetZ)
                .f64(a.targetPrevX).f64(a.targetPrevY).f64(a.targetPrevZ)
                .f64(a.targetGoalX).f64(a.targetGoalY).f64(a.targetGoalZ)
                .uvarint(u32(a.targetIncrementsLeft)).uvarint(u32(a.targetHurtTime))
                .uvarint(u32(a.targetHurtResistantTime)).f32(a.targetHealth)
                .f64(a.hitX).f64(a.hitY).f64(a.hitZ).f64(a.distance)
                .toByteArray();
    }

    /**
     * The {@code flags} of {@link #attack}. {@code critical} is the game's own condition, which
     * also needs a living target; it is not derived from the other arguments.
     */
    public static int attackFlags(boolean sprinting, boolean onGround, boolean inWater,
            boolean onLadder, boolean riding, boolean blind, boolean critical,
            boolean serverSprintState) {
        return bit(sprinting, ATTACK_SPRINTING) | bit(onGround, ATTACK_ON_GROUND)
                | bit(inWater, ATTACK_IN_WATER) | bit(onLadder, ATTACK_ON_LADDER)
                | bit(riding, ATTACK_RIDING) | bit(blind, ATTACK_BLIND)
                | bit(critical, ATTACK_CRITICAL) | bit(serverSprintState, ATTACK_SERVER_SPRINT);
    }

    /** {@code ATTACK_RESULT}. */
    public static byte[] attackResult(int targetId, double motionX, double motionY,
            double motionZ, boolean sprinting) {
        return RecordBuffer.local().u8(VERSION).svarint(targetId)
                .f64(motionX).f64(motionY).f64(motionZ)
                .uvarint(bit(sprinting, RESULT_SPRINTING)).toByteArray();
    }

    /**
     * The {@code binding} of {@code KEY} and {@code MOUSE_BUTTON}: 1 + the index of the first
     * entry of {@code codes} that equals {@code code}, or 0 if none does. Entries that are 0
     * (unbound) never match.
     *
     * @param codes the key codes of the bindings in the order of the format: forward, back,
     *     left, right, jump, sneak, sprint, attack, use, pick block, drop, inventory, hotbar 1
     *     to 9; mouse buttons as {@code button - 100}
     */
    public static int binding(int code, int[] codes) {
        if (code == 0) {
            return 0;
        }
        for (int i = 0; i < codes.length; i++) {
            if (codes[i] == code) {
                return i + 1;
            }
        }
        return 0;
    }

    /** {@code set} if {@code value} is true, else 0. */
    public static int bit(boolean value, int set) {
        return value ? set : 0;
    }

    private static void playerState(RecordBuffer out, PlayerState s) {
        out.svarint(s.entityId)
                .f64(s.posX).f64(s.posY).f64(s.posZ)
                .f64(s.prevPosX).f64(s.prevPosY).f64(s.prevPosZ)
                .f64(s.motionX).f64(s.motionY).f64(s.motionZ)
                .f32(s.yaw).f32(s.pitch).f32(s.yawHead)
                .f32(s.prevYaw).f32(s.prevPitch)
                .uvarint(u32(s.flags)).f32(s.fallDistance).f32(s.health)
                .uvarint(u32(s.hurtTime)).uvarint(u32(s.maxHurtTime))
                .uvarint(u32(s.hurtResistantTime)).svarint(s.jumpTicks)
                .f32(s.moveForward).f32(s.moveStrafing);
    }

    private static long u32(int value) {
        return value & 0xFFFFFFFFL;
    }
}
