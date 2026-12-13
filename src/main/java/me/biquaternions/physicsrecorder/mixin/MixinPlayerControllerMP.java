package me.biquaternions.physicsrecorder.mixin;

import me.biquaternions.physicsrecorder.capture.CombatHooks;
import net.minecraft.client.multiplayer.PlayerControllerMP;
import net.minecraft.entity.Entity;
import net.minecraft.entity.player.EntityPlayer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * Taps the entry of an attack for {@code ATTACK}: after the swing packet, before the held-item
 * sync and the {@code C02}, before the attack has changed anything.
 */
@Mixin(PlayerControllerMP.class)
public abstract class MixinPlayerControllerMP {

    @Inject(method = "attackEntity", at = @At("HEAD"), require = 1)
    private void physicsrecorder$onAttackEntity(EntityPlayer player, Entity target,
            CallbackInfo ci) {
        CombatHooks.onAttack(player, target);
    }
}
