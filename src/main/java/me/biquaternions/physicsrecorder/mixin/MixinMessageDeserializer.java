package me.biquaternions.physicsrecorder.mixin;

import io.netty.buffer.ByteBuf;
import io.netty.channel.ChannelHandlerContext;
import java.util.List;
import me.biquaternions.physicsrecorder.capture.PacketCapture;
import net.minecraft.network.EnumPacketDirection;
import net.minecraft.util.MessageDeserializer;
import org.spongepowered.asm.mixin.Final;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.Unique;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * Taps the packet decoder: when {@code decode} returns, the raw frame and the packet made from
 * it are both at hand. There is one decoder per connection, used by one thread.
 */
@Mixin(MessageDeserializer.class)
public abstract class MixinMessageDeserializer {

    @Shadow
    @Final
    private EnumPacketDirection direction;

    // Reader index at the start of the running decode call; -1 if this decoder is not a
    // client's. Set by every call before it is read, so a call that ended with an exception
    // leaves nothing behind.
    @Unique
    private int physicsrecorder$frameStart;

    // decode is a Netty method: it has the same name in the development and the released game.
    @Inject(method = "decode", at = @At("HEAD"), remap = false)
    private void physicsrecorder$beforeDecode(ChannelHandlerContext context, ByteBuf in,
            List<Object> out, CallbackInfo ci) {
        physicsrecorder$frameStart =
                direction == EnumPacketDirection.CLIENTBOUND ? in.readerIndex() : -1;
    }

    @Inject(method = "decode", at = @At("RETURN"), remap = false)
    private void physicsrecorder$afterDecode(ChannelHandlerContext context, ByteBuf in,
            List<Object> out, CallbackInfo ci) {
        int start = physicsrecorder$frameStart;
        if (start >= 0) {
            physicsrecorder$frameStart = -1;
            PacketCapture.onDecoded(context.channel(), in, start, out);
        }
    }
}
