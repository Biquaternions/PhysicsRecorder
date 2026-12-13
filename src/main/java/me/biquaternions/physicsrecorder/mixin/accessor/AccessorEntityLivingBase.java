package me.biquaternions.physicsrecorder.mixin.accessor;

import net.minecraft.entity.EntityLivingBase;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

/** Private fields of {@link EntityLivingBase}. */
@Mixin(EntityLivingBase.class)
public interface AccessorEntityLivingBase {

    @Accessor("jumpTicks")
    int physicsrecorder$getJumpTicks();

    @Accessor("isJumping")
    boolean physicsrecorder$getIsJumping();
}
