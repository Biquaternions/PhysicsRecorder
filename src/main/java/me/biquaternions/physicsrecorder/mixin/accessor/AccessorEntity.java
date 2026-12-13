package me.biquaternions.physicsrecorder.mixin.accessor;

import net.minecraft.entity.Entity;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

/** Private fields of {@link Entity}. */
@Mixin(Entity.class)
public interface AccessorEntity {

    @Accessor("isInWeb")
    boolean physicsrecorder$getIsInWeb();
}
