package me.biquaternions.physicsrecorder.capture;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.util.Map;
import java.util.UUID;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntity;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntityLivingBase;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntityOtherPlayerMP;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorEntityPlayerSP;
import me.biquaternions.physicsrecorder.mixin.accessor.AccessorMinecraft;
import net.minecraft.block.Block;
import net.minecraft.block.state.IBlockState;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityOtherPlayerMP;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.client.multiplayer.PlayerControllerMP;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.WorldClient;
import net.minecraft.client.settings.GameSettings;
import net.minecraft.client.settings.KeyBinding;
import net.minecraft.enchantment.EnchantmentHelper;
import net.minecraft.entity.Entity;
import net.minecraft.entity.EntityLivingBase;
import net.minecraft.entity.EnumCreatureAttribute;
import net.minecraft.entity.SharedMonsterAttributes;
import net.minecraft.entity.item.EntityEnderPearl;
import net.minecraft.entity.item.EntityTNTPrimed;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.entity.projectile.EntityArrow;
import net.minecraft.entity.projectile.EntityEgg;
import net.minecraft.entity.projectile.EntityFireball;
import net.minecraft.entity.projectile.EntityFishHook;
import net.minecraft.entity.projectile.EntityPotion;
import net.minecraft.entity.projectile.EntitySnowball;
import net.minecraft.entity.projectile.EntityThrowable;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.potion.Potion;
import net.minecraft.potion.PotionEffect;
import net.minecraft.util.AxisAlignedBB;
import net.minecraft.util.BlockPos;
import net.minecraft.util.MathHelper;
import net.minecraft.util.MovingObjectPosition;
import net.minecraft.util.Timer;
import net.minecraft.util.Vec3;
import net.minecraft.world.World;
import net.minecraft.world.WorldSettings;
import net.minecraftforge.common.ForgeModContainer;
import net.minecraftforge.fml.common.Loader;
import net.minecraftforge.fml.common.ModContainer;
import org.lwjgl.opengl.Display;
import org.lwjgl.opengl.DisplayMode;

/**
 * Reads the game objects that the records of docs/FORMAT.md sections 9 and 10 describe and hands
 * the values to {@link Records}. Main thread only.
 */
final class GameRecords {

    private GameRecords() {
    }

    /** {@code TICK_START} or {@code TICK_END} for the game's current state. */
    static byte[] tick(Minecraft mc) {
        Timer timer = ((AccessorMinecraft) mc).physicsrecorder$getTimer();
        int flags = Records.tickFlags(mc.isGamePaused(), mc.currentScreen != null,
                mc.inGameHasFocus, mc.theWorld != null, mc.thePlayer != null,
                Display.isActive());
        return Records.tick(flags, timer.elapsedTicks, timer.renderPartialTicks,
                timer.timerSpeed);
    }

    /** {@code FRAME} at the end of a rendered frame. */
    static byte[] frame(Minecraft mc, float renderPartialTicks) {
        Timer timer = ((AccessorMinecraft) mc).physicsrecorder$getTimer();
        return Records.frame(renderPartialTicks, timer.elapsedTicks, Minecraft.getDebugFPS());
    }

    /** The JSON object of {@code SESSION_INFO}. */
    static String sessionInfo(Minecraft mc, CaptureConfig config) {
        JsonObject json = new JsonObject();
        json.addProperty("username", mc.getSession().getUsername());
        UUID uuid = mc.getSession().getProfile().getId();
        json.addProperty("uuid", uuid != null ? uuid.toString() : mc.getSession().getPlayerID());
        ServerData server = mc.getCurrentServerData();
        if (server != null) {
            json.addProperty("serverName", server.serverName);
            json.addProperty("serverIp", server.serverIP);
        }

        GameSettings options = mc.gameSettings;
        JsonObject settings = new JsonObject();
        settings.addProperty("mouseSensitivity", options.mouseSensitivity);
        settings.addProperty("fov", options.fovSetting);
        settings.addProperty("invertMouse", options.invertMouse);
        settings.addProperty("smoothCamera", options.smoothCamera);
        settings.addProperty("renderDistance", options.renderDistanceChunks);
        settings.addProperty("limitFramerate", options.limitFramerate);
        settings.addProperty("vsync", options.enableVsync);
        settings.addProperty("viewBobbing", options.viewBobbing);
        JsonObject keys = new JsonObject();
        for (KeyBinding binding : options.keyBindings) {
            keys.addProperty(binding.getKeyDescription(), binding.getKeyCode());
        }
        settings.add("keys", keys);
        json.add("settings", settings);

        JsonObject display = new JsonObject();
        display.addProperty("width", mc.displayWidth);
        display.addProperty("height", mc.displayHeight);
        // A window's display mode has no frequency: then the desktop's is the one that counts.
        DisplayMode mode = Display.getDisplayMode();
        int refreshRate = mode != null ? mode.getFrequency() : 0;
        if (refreshRate <= 0 && Display.getDesktopDisplayMode() != null) {
            refreshRate = Display.getDesktopDisplayMode().getFrequency();
        }
        display.addProperty("refreshRate", refreshRate);
        json.add("display", display);

        JsonArray mods = new JsonArray();
        for (ModContainer mod : Loader.instance().getActiveModList()) {
            JsonObject entry = new JsonObject();
            entry.addProperty("id", mod.getModId());
            entry.addProperty("version", mod.getVersion());
            mods.add(entry);
        }
        json.add("mods", mods);

        JsonObject forge = new JsonObject();
        forge.addProperty("fullBoundingBoxLadders", ForgeModContainer.fullBoundingBoxLadders);
        json.add("forge", forge);

        json.add("config", config.toJson());
        json.addProperty("java", System.getProperty("java.version") + " ("
                + System.getProperty("java.vendor") + ")");
        json.addProperty("os", System.getProperty("os.name") + " "
                + System.getProperty("os.version") + " (" + System.getProperty("os.arch") + ")");
        return json.toString();
    }

    /** {@code SELF_INFO} for the local player. */
    static byte[] selfInfo(Minecraft mc, EntityPlayerSP player) {
        UUID uuid = player.getUniqueID();
        int gameType = Records.GAME_TYPE_NOT_SET;
        if (mc.playerController != null) {
            WorldSettings.GameType type = mc.playerController.getCurrentGameType();
            if (type != null && type.getID() >= 0) {
                gameType = type.getID();
            }
        }
        World world = player.worldObj;
        int difficulty = world != null
                ? world.getDifficulty().getDifficultyId()
                : mc.gameSettings.difficulty.getDifficultyId();
        return Records.selfInfo(player.getEntityId(), uuid.getMostSignificantBits(),
                uuid.getLeastSignificantBits(), player.getName(), gameType, player.dimension,
                difficulty);
    }

    /** {@code WORLD} for {@code world}, which may be null. */
    static byte[] world(WorldClient world) {
        return Records.world(world != null,
                world != null ? world.provider.getDimensionId() : 0);
    }

    /** {@code ENTITY_JOIN} for a player that is already in the world. */
    static byte[] entityJoin(EntityPlayer player) {
        UUID uuid = player.getUniqueID();
        return Records.entityJoin(player.getEntityId(), uuid.getMostSignificantBits(),
                uuid.getLeastSignificantBits(), player.getName());
    }

    /** Fills the player state block from the local player. */
    static void readState(Records.PlayerState out, EntityPlayerSP p) {
        out.entityId = p.getEntityId();
        out.posX = p.posX;
        out.posY = p.posY;
        out.posZ = p.posZ;
        out.prevPosX = p.prevPosX;
        out.prevPosY = p.prevPosY;
        out.prevPosZ = p.prevPosZ;
        out.motionX = p.motionX;
        out.motionY = p.motionY;
        out.motionZ = p.motionZ;
        out.yaw = p.rotationYaw;
        out.pitch = p.rotationPitch;
        out.yawHead = p.rotationYawHead;
        out.prevYaw = p.prevRotationYaw;
        out.prevPitch = p.prevRotationPitch;
        AccessorEntityLivingBase living = (AccessorEntityLivingBase) p;
        out.flags = Records.bit(p.onGround, Records.PLAYER_ON_GROUND)
                | Records.bit(p.isCollidedHorizontally, Records.PLAYER_COLLIDED_HORIZONTALLY)
                | Records.bit(p.isCollidedVertically, Records.PLAYER_COLLIDED_VERTICALLY)
                | Records.bit(p.isSprinting(), Records.PLAYER_SPRINTING)
                | Records.bit(p.isSneaking(), Records.PLAYER_SNEAKING)
                | Records.bit(p.isAirBorne, Records.PLAYER_AIRBORNE)
                | Records.bit(p.isInWater(), Records.PLAYER_IN_WATER)
                | Records.bit(p.isOnLadder(), Records.PLAYER_ON_LADDER)
                | Records.bit(((AccessorEntity) p).physicsrecorder$getIsInWeb(),
                        Records.PLAYER_IN_WEB)
                | Records.bit(p.isUsingItem(), Records.PLAYER_USING_ITEM)
                | Records.bit(p.isBlocking(), Records.PLAYER_BLOCKING)
                | Records.bit(p.capabilities.isFlying, Records.PLAYER_FLYING)
                | Records.bit(p.ridingEntity != null, Records.PLAYER_RIDING)
                | Records.bit(p.isSwingInProgress, Records.PLAYER_SWING_IN_PROGRESS)
                | Records.bit(living.physicsrecorder$getIsJumping(), Records.PLAYER_JUMPING)
                | Records.bit(isDead(p), Records.PLAYER_DEAD)
                | Records.bit(p.isInLava(), Records.PLAYER_IN_LAVA)
                | Records.bit(p.isPlayerSleeping(), Records.PLAYER_SLEEPING)
                | Records.bit(p.capabilities.allowFlying, Records.PLAYER_ALLOW_FLYING);
        out.fallDistance = p.fallDistance;
        out.health = p.getHealth();
        out.hurtTime = p.hurtTime;
        out.maxHurtTime = p.maxHurtTime;
        out.hurtResistantTime = p.hurtResistantTime;
        out.jumpTicks = living.physicsrecorder$getJumpTicks();
        out.moveForward = p.moveForward;
        out.moveStrafing = p.moveStrafing;
    }

    /** Fills the part of {@code PLAYER_POST} after the player state block. */
    static void readPost(Records.PlayerPost out, Minecraft mc, EntityPlayerSP p) {
        AccessorEntityPlayerSP sp = (AccessorEntityPlayerSP) p;
        out.inputForward = p.movementInput.moveForward;
        out.inputStrafe = p.movementInput.moveStrafe;
        out.inputFlags = Records.bit(p.movementInput.jump, Records.INPUT_JUMP)
                | Records.bit(p.movementInput.sneak, Records.INPUT_SNEAK)
                | Records.bit(mc.gameSettings.keyBindSprint.isKeyDown(),
                        Records.INPUT_SPRINT_KEY);
        out.sprintToggleTimer = sp.physicsrecorder$getSprintToggleTimer();
        out.sprintingTicksLeft = p.sprintingTicksLeft;
        out.jumpMovementFactor = p.jumpMovementFactor;
        out.landMovementFactor = p.getAIMoveSpeed();
        out.movementSpeed =
                p.getEntityAttribute(SharedMonsterAttributes.movementSpeed).getAttributeValue();
        out.knockbackResistance = p.getEntityAttribute(SharedMonsterAttributes.knockbackResistance)
                .getAttributeValue();
        out.foodLevel = p.getFoodStats().getFoodLevel();
        out.stepHeight = p.stepHeight;
        AxisAlignedBB box = p.getEntityBoundingBox();
        out.bbMinY = box.minY;

        World world = p.worldObj;
        int x = MathHelper.floor_double(p.posX);
        int z = MathHelper.floor_double(p.posZ);
        IBlockState ground = world.getBlockState(
                new BlockPos(x, MathHelper.floor_double(box.minY) - 1, z));
        out.groundBlock = Block.getStateId(ground);
        out.groundSlipperiness = ground.getBlock().slipperiness;
        out.feetBlock = Block.getStateId(
                world.getBlockState(new BlockPos(x, MathHelper.floor_double(p.posY), z)));
        out.headBlock = Block.getStateId(world.getBlockState(
                new BlockPos(x, MathHelper.floor_double(p.posY + p.getEyeHeight()), z)));

        out.hotbarSlot = p.inventory.currentItem;
        out.clearLists();
        ItemStack held = p.getHeldItem();
        if (held != null && held.getItem() != null) {
            out.heldItemId = Item.getIdFromItem(held.getItem());
            out.heldItemDamage = held.getItemDamage();
            for (Map.Entry<Integer, Integer> enchantment
                    : EnchantmentHelper.getEnchantments(held).entrySet()) {
                out.addEnchantment(enchantment.getKey(), enchantment.getValue());
            }
        } else {
            out.heldItemId = -1;
            out.heldItemDamage = 0;
        }
        for (PotionEffect effect : p.getActivePotionEffects()) {
            out.addPotion(effect.getPotionID(), effect.getAmplifier(), effect.getDuration());
        }

        out.positionUpdateTicks = sp.physicsrecorder$getPositionUpdateTicks();
        out.lastReportedX = sp.physicsrecorder$getLastReportedPosX();
        out.lastReportedY = sp.physicsrecorder$getLastReportedPosY();
        out.lastReportedZ = sp.physicsrecorder$getLastReportedPosZ();
        out.lastReportedYaw = sp.physicsrecorder$getLastReportedYaw();
        out.lastReportedPitch = sp.physicsrecorder$getLastReportedPitch();
        out.serverFlags = Records.bit(sp.physicsrecorder$getServerSprintState(),
                Records.SERVER_SPRINT)
                | Records.bit(sp.physicsrecorder$getServerSneakState(), Records.SERVER_SNEAK);
        out.ridingEntityId = p.ridingEntity != null ? p.ridingEntity.getEntityId() : -1;
    }

    /**
     * Fills {@code OTHER_PLAYER} for another player. A player object that is not an
     * {@link EntityOtherPlayerMP} has no interpolation: its target is its position.
     */
    static void readOther(Records.OtherPlayer out, EntityPlayer p, MovingObjectPosition mouseOver,
            float distance) {
        out.entityId = p.getEntityId();
        out.posX = p.posX;
        out.posY = p.posY;
        out.posZ = p.posZ;
        out.prevPosX = p.prevPosX;
        out.prevPosY = p.prevPosY;
        out.prevPosZ = p.prevPosZ;
        out.yaw = p.rotationYaw;
        out.pitch = p.rotationPitch;
        out.yawHead = p.rotationYawHead;
        if (p instanceof EntityOtherPlayerMP) {
            AccessorEntityOtherPlayerMP other = (AccessorEntityOtherPlayerMP) p;
            out.targetX = other.physicsrecorder$getTargetX();
            out.targetY = other.physicsrecorder$getTargetY();
            out.targetZ = other.physicsrecorder$getTargetZ();
            out.targetYaw = (float) other.physicsrecorder$getTargetYaw();
            out.targetPitch = (float) other.physicsrecorder$getTargetPitch();
            out.incrementsLeft = other.physicsrecorder$getPosRotationIncrements();
        } else {
            out.targetX = p.posX;
            out.targetY = p.posY;
            out.targetZ = p.posZ;
            out.targetYaw = p.rotationYaw;
            out.targetPitch = p.rotationPitch;
            out.incrementsLeft = 0;
        }
        out.serverPosX = p.serverPosX;
        out.serverPosY = p.serverPosY;
        out.serverPosZ = p.serverPosZ;
        out.motionX = p.motionX;
        out.motionY = p.motionY;
        out.motionZ = p.motionZ;
        boolean underCrosshair = mouseOver != null
                && mouseOver.typeOfHit == MovingObjectPosition.MovingObjectType.ENTITY
                && mouseOver.entityHit == p;
        out.flags = Records.bit(p.onGround, Records.OTHER_ON_GROUND)
                | Records.bit(p.isSprinting(), Records.OTHER_SPRINTING)
                | Records.bit(p.isSneaking(), Records.OTHER_SNEAKING)
                | Records.bit(p.isUsingItem(), Records.OTHER_USING_ITEM)
                | Records.bit(p.isBlocking(), Records.OTHER_BLOCKING)
                | Records.bit(p.isSwingInProgress, Records.OTHER_SWING_IN_PROGRESS)
                | Records.bit(p.isInvisible(), Records.OTHER_INVISIBLE)
                | Records.bit(p.isBurning(), Records.OTHER_BURNING)
                | Records.bit(isDead(p), Records.OTHER_DEAD)
                | Records.bit(underCrosshair, Records.OTHER_UNDER_CROSSHAIR);
        out.hurtTime = p.hurtTime;
        out.health = p.getHealth();
        out.heldItemId = heldItemId(p);
        out.distance = distance;
    }

    /**
     * Fills {@code CLICK} at the entry of {@code clickMouse} or {@code rightClickMouse}. The hit
     * test is the one of the start of this tick, which every click of the tick uses.
     *
     * @param button {@link Records#BUTTON_LEFT} or {@link Records#BUTTON_RIGHT}
     */
    static void readClick(Records.Click out, Minecraft mc, EntityPlayerSP p, int button) {
        AccessorMinecraft access = (AccessorMinecraft) mc;
        PlayerControllerMP controller = mc.playerController;
        out.button = button;
        out.leftClickCounter = access.physicsrecorder$getLeftClickCounter();
        out.rightClickDelayTimer = access.physicsrecorder$getRightClickDelayTimer();
        // The guards at the top of the two methods.
        boolean actedOn = button == Records.BUTTON_LEFT
                ? out.leftClickCounter <= 0
                : !controller.getIsHittingBlock();
        out.flags = Records.clickFlags(actedOn, p.isUsingItem(), controller.extendedReach());

        MovingObjectPosition hit = mc.objectMouseOver;
        out.hitType = hitType(hit);
        out.hitEntityId = out.hitType == Records.HIT_ENTITY && hit.entityHit != null
                ? hit.entityHit.getEntityId() : -1;
        BlockPos pos = out.hitType == Records.HIT_BLOCK ? hit.getBlockPos() : null;
        if (pos != null) {
            out.blockX = pos.getX();
            out.blockY = pos.getY();
            out.blockZ = pos.getZ();
            out.blockSide = hit.sideHit != null ? hit.sideHit.getIndex() : Records.NO_BLOCK_SIDE;
        } else {
            out.blockX = 0;
            out.blockY = 0;
            out.blockZ = 0;
            out.blockSide = Records.NO_BLOCK_SIDE;
        }
        Vec3 hitVec = hit != null ? hit.hitVec : null;
        out.hitX = hitVec != null ? hitVec.xCoord : 0.0;
        out.hitY = hitVec != null ? hitVec.yCoord : 0.0;
        out.hitZ = hitVec != null ? hitVec.zCoord : 0.0;
        // What the tick's hit test started from: the position without interpolation.
        Vec3 eye = p.getPositionEyes(1.0F);
        out.eyeX = eye.xCoord;
        out.eyeY = eye.yCoord;
        out.eyeZ = eye.zCoord;
        out.yawHead = p.rotationYawHead;
        out.yaw = p.rotationYaw;
        out.pitch = p.rotationPitch;
        out.reach = controller.getBlockReachDistance();
    }

    /**
     * Fills {@code ATTACK} at the entry of {@code PlayerControllerMP.attackEntity}, before the
     * attack has changed anything. The hit vector and distance are those of {@code mouseOver}
     * if it is a hit on {@code target}, else 0.
     */
    static void readAttack(Records.Attack out, EntityPlayerSP p, Entity target,
            MovingObjectPosition mouseOver) {
        out.targetId = target.getEntityId();
        boolean living = target instanceof EntityLivingBase;
        out.targetKind = target instanceof EntityPlayer ? Records.TARGET_PLAYER
                : living ? Records.TARGET_LIVING : Records.TARGET_OTHER;

        boolean onGround = p.onGround;
        boolean inWater = p.isInWater();
        boolean onLadder = p.isOnLadder();
        boolean riding = p.ridingEntity != null;
        boolean blind = p.isPotionActive(Potion.blindness);
        // EntityPlayer.attackTargetEntityWithCurrentItem, in the same order.
        boolean critical = p.fallDistance > 0.0F && !onGround && !onLadder && !inWater && !blind
                && !riding && living;
        out.flags = Records.attackFlags(p.isSprinting(), onGround, inWater, onLadder, riding,
                blind, critical,
                ((AccessorEntityPlayerSP) p).physicsrecorder$getServerSprintState());
        out.motionX = p.motionX;
        out.motionY = p.motionY;
        out.motionZ = p.motionZ;
        out.fallDistance = p.fallDistance;
        out.yaw = p.rotationYaw;
        out.pitch = p.rotationPitch;

        ItemStack held = p.getHeldItem();
        if (held != null && held.getItem() != null) {
            out.heldItemId = Item.getIdFromItem(held.getItem());
            out.heldItemDamage = held.getItemDamage();
        } else {
            out.heldItemId = -1;
            out.heldItemDamage = 0;
        }
        // Both from the held item, without the sprint bonus.
        out.knockbackLevel = EnchantmentHelper.getKnockbackModifier(p);
        out.fireAspectLevel = EnchantmentHelper.getFireAspectModifier(p);
        out.attackDamage = (float) p.getEntityAttribute(SharedMonsterAttributes.attackDamage)
                .getAttributeValue();
        out.enchantDamage = EnchantmentHelper.getModifierForCreature(held, living
                ? ((EntityLivingBase) target).getCreatureAttribute()
                : EnumCreatureAttribute.UNDEFINED);

        out.targetX = target.posX;
        out.targetY = target.posY;
        out.targetZ = target.posZ;
        out.targetPrevX = target.prevPosX;
        out.targetPrevY = target.prevPosY;
        out.targetPrevZ = target.prevPosZ;
        if (target instanceof EntityOtherPlayerMP) {
            AccessorEntityOtherPlayerMP other = (AccessorEntityOtherPlayerMP) target;
            out.targetGoalX = other.physicsrecorder$getTargetX();
            out.targetGoalY = other.physicsrecorder$getTargetY();
            out.targetGoalZ = other.physicsrecorder$getTargetZ();
            out.targetIncrementsLeft = other.physicsrecorder$getPosRotationIncrements();
        } else {
            out.targetGoalX = target.posX;
            out.targetGoalY = target.posY;
            out.targetGoalZ = target.posZ;
            out.targetIncrementsLeft = 0;
        }
        out.targetHurtTime = living ? ((EntityLivingBase) target).hurtTime : 0;
        out.targetHurtResistantTime = target.hurtResistantTime;
        out.targetHealth = living ? ((EntityLivingBase) target).getHealth() : 0.0F;

        if (mouseOver != null && mouseOver.typeOfHit == MovingObjectPosition.MovingObjectType.ENTITY
                && mouseOver.entityHit == target && mouseOver.hitVec != null) {
            Vec3 hitVec = mouseOver.hitVec;
            out.hitX = hitVec.xCoord;
            out.hitY = hitVec.yCoord;
            out.hitZ = hitVec.zCoord;
            out.distance = p.getPositionEyes(1.0F).distanceTo(hitVec);
        } else {
            out.hitX = 0.0;
            out.hitY = 0.0;
            out.hitZ = 0.0;
            out.distance = 0.0;
        }
    }

    /** The {@code hitType} of {@code CLICK} for a hit test result, which may be null. */
    static int hitType(MovingObjectPosition hit) {
        MovingObjectPosition.MovingObjectType type = hit != null ? hit.typeOfHit : null;
        if (type == MovingObjectPosition.MovingObjectType.MISS) {
            return Records.HIT_MISS;
        }
        if (type == MovingObjectPosition.MovingObjectType.BLOCK) {
            return Records.HIT_BLOCK;
        }
        if (type == MovingObjectPosition.MovingObjectType.ENTITY) {
            return Records.HIT_ENTITY;
        }
        return Records.HIT_NONE;
    }

    /** The {@code kind} of {@code PROJECTILE}, or -1 if {@code entity} is not recorded. */
    static int projectileKind(Entity entity) {
        if (entity instanceof EntityArrow) {
            return Records.KIND_ARROW;
        }
        if (entity instanceof EntitySnowball) {
            return Records.KIND_SNOWBALL;
        }
        if (entity instanceof EntityEgg) {
            return Records.KIND_EGG;
        }
        if (entity instanceof EntityEnderPearl) {
            return Records.KIND_ENDER_PEARL;
        }
        if (entity instanceof EntityFishHook) {
            return Records.KIND_FISHING_HOOK;
        }
        if (entity instanceof EntityPotion) {
            return Records.KIND_POTION;
        }
        // Also the small fireball and the wither skull.
        if (entity instanceof EntityFireball) {
            return Records.KIND_FIREBALL;
        }
        if (entity instanceof EntityTNTPrimed) {
            return Records.KIND_TNT;
        }
        return -1;
    }

    /** {@code PROJECTILE} for an entity whose {@link #projectileKind} is {@code kind}. */
    static byte[] projectile(Entity entity, int kind) {
        Entity owner = null;
        if (entity instanceof EntityArrow) {
            owner = ((EntityArrow) entity).shootingEntity;
        } else if (entity instanceof EntityFishHook) {
            owner = ((EntityFishHook) entity).angler;
        } else if (entity instanceof EntityThrowable) {
            owner = ((EntityThrowable) entity).getThrower();
        } else if (entity instanceof EntityFireball) {
            owner = ((EntityFireball) entity).shootingEntity;
        }
        return Records.projectile(entity.getEntityId(), kind, entity.posX, entity.posY,
                entity.posZ, entity.motionX, entity.motionY, entity.motionZ,
                owner != null ? owner.getEntityId() : -1);
    }

    /**
     * Writes the key codes of the bindings that {@link Records#binding} distinguishes into
     * {@code codes}, which has {@link Records#BINDING_COUNT} entries.
     */
    static void bindingCodes(GameSettings options, int[] codes) {
        codes[0] = options.keyBindForward.getKeyCode();
        codes[1] = options.keyBindBack.getKeyCode();
        codes[2] = options.keyBindLeft.getKeyCode();
        codes[3] = options.keyBindRight.getKeyCode();
        codes[4] = options.keyBindJump.getKeyCode();
        codes[5] = options.keyBindSneak.getKeyCode();
        codes[6] = options.keyBindSprint.getKeyCode();
        codes[7] = options.keyBindAttack.getKeyCode();
        codes[8] = options.keyBindUseItem.getKeyCode();
        codes[9] = options.keyBindPickBlock.getKeyCode();
        codes[10] = options.keyBindDrop.getKeyCode();
        codes[11] = options.keyBindInventory.getKeyCode();
        for (int i = 0; i < 9; i++) {
            codes[12 + i] = options.keyBindsHotbar[i].getKeyCode();
        }
    }

    // Health 0 (from then on the game skips the movement step) or removed from the world.
    private static boolean isDead(EntityLivingBase entity) {
        return entity.isDead || entity.getHealth() <= 0.0F;
    }

    private static int heldItemId(EntityPlayer player) {
        ItemStack held = player.getHeldItem();
        return held != null && held.getItem() != null ? Item.getIdFromItem(held.getItem()) : -1;
    }
}
