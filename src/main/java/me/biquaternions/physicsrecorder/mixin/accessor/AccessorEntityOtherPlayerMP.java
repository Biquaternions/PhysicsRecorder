package me.biquaternions.physicsrecorder.mixin.accessor;

import net.minecraft.client.entity.EntityOtherPlayerMP;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

/** The interpolation target of {@link EntityOtherPlayerMP}: the last position received. */
@Mixin(EntityOtherPlayerMP.class)
public interface AccessorEntityOtherPlayerMP {

    @Accessor("otherPlayerMPPosRotationIncrements")
    int physicsrecorder$getPosRotationIncrements();

    @Accessor("otherPlayerMPX")
    double physicsrecorder$getTargetX();

    @Accessor("otherPlayerMPY")
    double physicsrecorder$getTargetY();

    @Accessor("otherPlayerMPZ")
    double physicsrecorder$getTargetZ();

    @Accessor("otherPlayerMPYaw")
    double physicsrecorder$getTargetYaw();

    @Accessor("otherPlayerMPPitch")
    double physicsrecorder$getTargetPitch();
}
