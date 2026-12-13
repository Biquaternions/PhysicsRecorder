package me.biquaternions.physicsrecorder.mixin;

import io.netty.channel.Channel;
import io.netty.util.concurrent.Future;
import io.netty.util.concurrent.GenericFutureListener;
import me.biquaternions.physicsrecorder.capture.PacketCapture;
import net.minecraft.network.EnumPacketDirection;
import net.minecraft.network.NetworkManager;
import net.minecraft.network.Packet;
import org.spongepowered.asm.mixin.Final;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * Taps outgoing packets at the one method that every send ends in, on the thread that sends.
 */
@Mixin(NetworkManager.class)
public abstract class MixinNetworkManager {

    @Shadow
    @Final
    private EnumPacketDirection direction;

    @Shadow
    private Channel channel;

    @Inject(method = "dispatchPacket", at = @At("HEAD"))
    private void physicsrecorder$onDispatch(Packet<?> packet,
            GenericFutureListener<? extends Future<? super Void>>[] listeners, CallbackInfo ci) {
        // A client's connection receives clientbound packets. The integrated server's
        // connections have the other direction.
        if (direction == EnumPacketDirection.CLIENTBOUND) {
            PacketCapture.onDispatch(channel, packet);
        }
    }
}
