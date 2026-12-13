package me.biquaternions.physicsrecorder.capture;

import me.biquaternions.physicsrecorder.core.RecordType;
import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.entity.Entity;
import net.minecraft.entity.player.EntityPlayer;

/**
 * Writes the combat records of docs/FORMAT.md section 10 from the click and attack Mixins. Only
 * the local player's clicks and attacks are recorded, only inside a client tick of the running
 * recording (see {@link TickHooks#inRecordedTick}), and every failure ends in
 * {@link CaptureController#fail}. Nothing is kept from one call to the next but primitive values.
 */
public final class CombatHooks {

    private static volatile CombatHooks installed;

    private final CaptureController controller;
    private final Minecraft mc;
    private final TickHooks ticks;

    // Reused from call to call; main thread only.
    private final Records.Click click = new Records.Click();
    private final Records.Attack attack = new Records.Attack();

    private CombatHooks(CaptureController controller, Minecraft mc, TickHooks ticks) {
        this.controller = controller;
        this.mc = mc;
        this.ticks = ticks;
    }

    static void install(CaptureController controller, TickHooks ticks) {
        installed = new CombatHooks(controller, Minecraft.getMinecraft(), ticks);
    }

    /**
     * Called by the Mixin at the entry of {@code Minecraft.clickMouse} or
     * {@code rightClickMouse}.
     *
     * @param button {@link Records#BUTTON_LEFT} or {@link Records#BUTTON_RIGHT}
     */
    public static void onClick(int button) {
        CombatHooks hooks = installed;
        if (hooks != null) {
            hooks.writeClick(button);
        }
    }

    /** Called by the Mixin at the entry of {@code PlayerControllerMP.attackEntity}. */
    public static void onAttack(EntityPlayer player, Entity target) {
        CombatHooks hooks = installed;
        if (hooks != null) {
            hooks.writeAttack(player, target);
        }
    }

    /**
     * Called by the Mixin at every return of {@code EntityPlayer.attackTargetEntityWithCurrentItem}.
     */
    public static void afterAttack(EntityPlayer player, Entity target) {
        // The method also runs on the integrated server's thread, for its own player class:
        // nothing else is looked at before this test.
        if (!(player instanceof EntityPlayerSP)) {
            return;
        }
        CombatHooks hooks = installed;
        if (hooks != null) {
            hooks.writeAttackResult((EntityPlayerSP) player, target);
        }
    }

    private void writeClick(int button) {
        try {
            EntityPlayerSP player = mc.thePlayer;
            if (player == null || mc.playerController == null || !ticks.inRecordedTick()) {
                return;
            }
            GameRecords.readClick(click, mc, player, button);
            ticks.submit(RecordType.CLICK, Records.click(click));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    private void writeAttack(EntityPlayer player, Entity target) {
        try {
            if (player != mc.thePlayer || target == null || !ticks.inRecordedTick()) {
                return;
            }
            GameRecords.readAttack(attack, (EntityPlayerSP) player, target, mc.objectMouseOver);
            ticks.submit(RecordType.ATTACK, Records.attack(attack));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    private void writeAttackResult(EntityPlayerSP player, Entity target) {
        try {
            if (player != mc.thePlayer || target == null || !ticks.inRecordedTick()) {
                return;
            }
            ticks.submit(RecordType.ATTACK_RESULT, Records.attackResult(target.getEntityId(),
                    player.motionX, player.motionY, player.motionZ, player.isSprinting()));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }
}
