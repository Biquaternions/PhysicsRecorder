package me.biquaternions.physicsrecorder.mixin.accessor;

import net.minecraft.client.entity.EntityPlayerSP;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

/**
 * Private fields of {@link EntityPlayerSP}: the state that the position packets of
 * {@code onUpdateWalkingPlayer} are computed from, and the sprint double-tap timer.
 */
@Mixin(EntityPlayerSP.class)
public interface AccessorEntityPlayerSP {

    @Accessor("lastReportedPosX")
    double physicsrecorder$getLastReportedPosX();

    @Accessor("lastReportedPosY")
    double physicsrecorder$getLastReportedPosY();

    @Accessor("lastReportedPosZ")
    double physicsrecorder$getLastReportedPosZ();

    @Accessor("lastReportedYaw")
    float physicsrecorder$getLastReportedYaw();

    @Accessor("lastReportedPitch")
    float physicsrecorder$getLastReportedPitch();

    @Accessor("serverSneakState")
    boolean physicsrecorder$getServerSneakState();

    @Accessor("serverSprintState")
    boolean physicsrecorder$getServerSprintState();

    @Accessor("positionUpdateTicks")
    int physicsrecorder$getPositionUpdateTicks();

    @Accessor("sprintToggleTimer")
    int physicsrecorder$getSprintToggleTimer();
}
