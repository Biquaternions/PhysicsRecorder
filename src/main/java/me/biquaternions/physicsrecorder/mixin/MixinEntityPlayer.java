package me.biquaternions.physicsrecorder.mixin;

import me.biquaternions.physicsrecorder.capture.CombatHooks;
import net.minecraft.entity.Entity;
import net.minecraft.entity.player.EntityPlayer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * Taps the end of the attack for {@code ATTACK_RESULT}: the attacker's motion and sprint flag
 * after the client-side slowdown and sprint reset. The method is shared with the server's player
 * class, so the hook filters by class before it looks at anything.
 */
@Mixin(EntityPlayer.class)
public abstract class MixinEntityPlayer {

    // Two returns in the Forge-patched method: after a vetoed attack event, and at the end.
    @Inject(method = "attackTargetEntityWithCurrentItem", at = @At("RETURN"), require = 2)
    private void physicsrecorder$afterAttackTarget(Entity target, CallbackInfo ci) {
        CombatHooks.afterAttack((EntityPlayer) (Object) this, target);
    }
}
