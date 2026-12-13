package me.biquaternions.physicsrecorder.mixin;

import me.biquaternions.physicsrecorder.auto.MouseLock;
import me.biquaternions.physicsrecorder.capture.TickHooks;
import net.minecraft.client.entity.EntityPlayerSP;
import net.minecraft.client.renderer.EntityRenderer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.Redirect;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * Brackets the per-frame mouse look, and lets an automated run with a locked aim ignore it.
 * {@code setAngles} is declared in {@code Entity}, but both call sites (normal and smooth
 * camera) name {@code EntityPlayerSP} as the owner (docs/validation/client.md G.2).
 *
 * <p>The redirect and the two injections share the two invokes: the "before" injection runs
 * right before the (redirected) call, the "after" injection right after it. While
 * {@link MouseLock} is set the call is skipped, the angles stay as the run set them, and so no
 * {@code LOOK_DELTA} is written for those frames ({@code LOOK_DELTA} only records changes made
 * by the mouse).
 */
@Mixin(EntityRenderer.class)
public abstract class MixinEntityRenderer {

    // Unshifted: an INVOKE injection already runs right before the call, after its arguments
    // have been computed.
    @Inject(method = "updateCameraAndRender", require = 2, at = @At(value = "INVOKE",
            target = "Lnet/minecraft/client/entity/EntityPlayerSP;setAngles(FF)V"))
    private void physicsrecorder$beforeLook(float partialTicks, long nanoTime, CallbackInfo ci) {
        TickHooks.beforeLook();
    }

    @Inject(method = "updateCameraAndRender", require = 2, at = @At(value = "INVOKE",
            target = "Lnet/minecraft/client/entity/EntityPlayerSP;setAngles(FF)V",
            shift = At.Shift.AFTER))
    private void physicsrecorder$afterLook(float partialTicks, long nanoTime, CallbackInfo ci) {
        TickHooks.afterLook();
    }

    @Redirect(method = "updateCameraAndRender", require = 2, at = @At(value = "INVOKE",
            target = "Lnet/minecraft/client/entity/EntityPlayerSP;setAngles(FF)V"))
    private void physicsrecorder$mouseLook(EntityPlayerSP player, float yaw, float pitch) {
        if (!MouseLock.isLocked()) {
            player.setAngles(yaw, pitch);
        }
    }
}
