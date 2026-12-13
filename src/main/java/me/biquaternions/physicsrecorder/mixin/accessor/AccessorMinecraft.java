package me.biquaternions.physicsrecorder.mixin.accessor;

import net.minecraft.client.Minecraft;
import net.minecraft.util.Timer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

/**
 * Private fields of {@link Minecraft}. The field names are given explicitly: Mixin 0.7 remaps
 * only an explicit name through the refmap.
 */
@Mixin(Minecraft.class)
public interface AccessorMinecraft {

    @Accessor("leftClickCounter")
    int physicsrecorder$getLeftClickCounter();

    @Accessor("rightClickDelayTimer")
    int physicsrecorder$getRightClickDelayTimer();

    @Accessor("timer")
    Timer physicsrecorder$getTimer();
}
