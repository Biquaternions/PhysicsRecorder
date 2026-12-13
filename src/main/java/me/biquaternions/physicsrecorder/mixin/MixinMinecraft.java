package me.biquaternions.physicsrecorder.mixin;

import me.biquaternions.physicsrecorder.PhysicsRecorder;
import me.biquaternions.physicsrecorder.capture.CombatHooks;
import me.biquaternions.physicsrecorder.capture.Records;
import net.minecraft.client.Minecraft;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * Logs one line when the game has started (proof that Mixin is wired), and taps the entry of the
 * left and right click handling for {@code CLICK}. Both are reached even when the click is then
 * ignored (miss cooldown, block breaking); the hit test they use was done at the tick start.
 */
@Mixin(Minecraft.class)
public class MixinMinecraft {

    @Inject(method = "startGame", at = @At("RETURN"))
    private void physicsrecorder$onStartGame(CallbackInfo ci) {
        PhysicsRecorder.LOGGER.info("[PhysicsRecorder] Mixin active");
    }

    @Inject(method = "clickMouse", at = @At("HEAD"), require = 1)
    private void physicsrecorder$onClickMouse(CallbackInfo ci) {
        CombatHooks.onClick(Records.BUTTON_LEFT);
    }

    @Inject(method = "rightClickMouse", at = @At("HEAD"), require = 1)
    private void physicsrecorder$onRightClickMouse(CallbackInfo ci) {
        CombatHooks.onClick(Records.BUTTON_RIGHT);
    }
}
