package me.biquaternions.physicsrecorder.mixin;

import com.google.common.util.concurrent.ListenableFuture;
import me.biquaternions.physicsrecorder.capture.PacketCapture;
import net.minecraft.network.INetHandler;
import net.minecraft.network.Packet;
import net.minecraft.network.PacketThreadUtil;
import net.minecraft.util.IThreadListener;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Redirect;

/**
 * Taps the hand-over of a received packet from the network thread to the main thread, to mark
 * the moment the main thread applies it.
 */
@Mixin(PacketThreadUtil.class)
public abstract class MixinPacketThreadUtil {

    // The parameters after the first two are the arguments of checkThreadAndEnqueue itself.
    @Redirect(method = "checkThreadAndEnqueue", at = @At(value = "INVOKE",
            target = "Lnet/minecraft/util/IThreadListener;addScheduledTask(Ljava/lang/Runnable;)"
                    + "Lcom/google/common/util/concurrent/ListenableFuture;"))
    private static ListenableFuture<Object> physicsrecorder$enqueue(IThreadListener target,
            Runnable task, Packet<?> packet, INetHandler handler, IThreadListener listener) {
        return target.addScheduledTask(PacketCapture.wrapApply(packet, task));
    }
}
