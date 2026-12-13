package me.biquaternions.physicsrecorder.capture;

import io.netty.buffer.ByteBuf;
import io.netty.buffer.Unpooled;
import io.netty.channel.Channel;
import java.util.List;
import net.minecraft.client.Minecraft;
import net.minecraft.network.EnumConnectionState;
import net.minecraft.network.EnumPacketDirection;
import net.minecraft.network.NetworkManager;
import net.minecraft.network.Packet;
import net.minecraft.network.PacketBuffer;

/**
 * Entry points of the Mixins in the game's network code (PLAN.md section 5.2). Nothing that goes
 * wrong in here reaches the game: it ends in {@link CaptureController#fail}.
 */
public final class PacketCapture {

    /**
     * Links the packet that a network thread has just recorded to the task that will apply it:
     * the game hands that task to the main thread in the same call chain, before the thread
     * decodes its next packet.
     */
    private static final class ApplySlot {
        Object packet;
        long rxSeq;
        int session;
    }

    private static final ThreadLocal<ApplySlot> APPLY_SLOT = new ThreadLocal<ApplySlot>() {
        @Override
        protected ApplySlot initialValue() {
            return new ApplySlot();
        }
    };

    private static final int TX_BUFFER_INITIAL = 256;
    private static final int TX_BUFFER_RETAIN_LIMIT = 1 << 20;

    private static final ThreadLocal<PacketBuffer> TX_BUFFER = new ThreadLocal<PacketBuffer>();

    private static volatile CaptureController controller;

    private PacketCapture() {
    }

    /** Sets the controller that the hooks work for. Until then they do nothing. */
    public static void install(CaptureController installed) {
        controller = installed;
    }

    /** Returns the installed controller, null before the mod is initialized. */
    public static CaptureController controller() {
        return controller;
    }

    /**
     * Called on the network thread when the packet decoder returns.
     *
     * @param in the buffer that was decoded; the frame is from {@code start} to its reader index
     * @param start reader index of {@code in} when the decoder was entered
     * @param out the decoder's output, whose last element is the packet if one was decoded
     */
    public static void onDecoded(Channel channel, ByteBuf in, int start, List<Object> out) {
        CaptureController capture = controller;
        if (capture == null) {
            return;
        }
        try {
            int end = in.readerIndex();
            if (end <= start || out.isEmpty()) {
                return;
            }
            EnumConnectionState state = channel.attr(NetworkManager.attrKeyConnectionState).get();
            if (state != EnumConnectionState.PLAY) {
                return;
            }
            ApplySlot slot = APPLY_SLOT.get();
            slot.packet = null;
            Connection connection = capture.connection(channel);
            if (connection == null) {
                return;
            }
            // Always, also while nothing is recorded: the policy keeps track of the entities.
            int keep = PacketPolicy.clientbound(in, start, end, connection, capture.config());
            if (keep == PacketPolicy.DROP) {
                return;
            }
            // The record goes into this recording or nowhere, and so do its apply records:
            // a recording started in between gets none of them (CaptureController).
            int session = capture.recordingSession(channel);
            if (session == 0) {
                return;
            }
            long seq = PacketRecords.rx(capture.recorder(), session, in, start, end, keep);
            if (seq != 0) {
                slot.packet = out.get(out.size() - 1);
                slot.rxSeq = seq;
                slot.session = session;
            }
        } catch (Throwable t) {
            capture.fail(t);
        }
    }

    /**
     * Called on the sending thread when the client's connection is about to hand
     * {@code packet} to its channel.
     */
    public static void onDispatch(Channel channel, Packet<?> packet) {
        CaptureController capture = controller;
        if (capture == null) {
            return;
        }
        try {
            int session = capture.recordingSession(channel);
            if (session == 0) {
                return;
            }
            // Also false for Forge's FMLProxyPacket, which is not a registered packet.
            if (EnumConnectionState.getFromPacket(packet) != EnumConnectionState.PLAY) {
                return;
            }
            Integer id =
                    EnumConnectionState.PLAY.getPacketId(EnumPacketDirection.SERVERBOUND, packet);
            if (id == null) {
                return;
            }
            PacketBuffer frame = txBuffer();
            frame.writeVarIntToBuffer(id);
            try {
                packet.writePacketData(frame);
            } catch (Throwable t) {
                // The fault is the packet's. The game's encoder runs into the same error later
                // and reports it; there is no frame to record.
                return;
            }
            int length = frame.writerIndex();
            int keep = PacketPolicy.serverbound(frame, 0, length, capture.config());
            int thread = PacketRecords.threadKind(
                    Minecraft.getMinecraft().isCallingFromMinecraftThread(),
                    Thread.currentThread().getName());
            PacketRecords.tx(capture.recorder(), session, frame.array(), frame.arrayOffset(), length, keep,
                    thread);
        } catch (Throwable t) {
            capture.fail(t);
        }
    }

    /**
     * Called on the network thread when the game hands the task that applies {@code packet} to
     * the main thread. If the packet is the one this thread has just recorded, the returned task
     * writes the apply records around {@code task}; otherwise it is {@code task} itself.
     */
    public static Runnable wrapApply(Packet<?> packet, Runnable task) {
        CaptureController capture = controller;
        if (capture == null) {
            return task;
        }
        try {
            ApplySlot slot = APPLY_SLOT.get();
            if (packet == null || slot.packet != packet) {
                return task;
            }
            slot.packet = null;
            return new ApplyTask(capture, task, slot.rxSeq, slot.session);
        } catch (Throwable t) {
            capture.fail(t);
            return task;
        }
    }

    // A heap buffer, so that the frame can be handed on as an array.
    private static PacketBuffer txBuffer() {
        PacketBuffer buffer = TX_BUFFER.get();
        if (buffer == null || buffer.capacity() > TX_BUFFER_RETAIN_LIMIT) {
            buffer = new PacketBuffer(Unpooled.buffer(TX_BUFFER_INITIAL));
            TX_BUFFER.set(buffer);
        }
        buffer.clear();
        return buffer;
    }

    /** Runs on the main thread. */
    private static final class ApplyTask implements Runnable {

        private final CaptureController capture;
        private final Runnable task;
        private final long rxSeq;
        private final int session;

        ApplyTask(CaptureController capture, Runnable task, long rxSeq, int session) {
            this.capture = capture;
            this.task = task;
            this.rxSeq = rxSeq;
            this.session = session;
        }

        @Override
        public void run() {
            mark(true);
            try {
                task.run();
            } finally {
                mark(false);
            }
        }

        // Only while the recording that holds the NET_RX record is still the active one: the
        // recorder drops a record for a session that is not.
        private void mark(boolean begin) {
            try {
                if (begin) {
                    PacketRecords.applyBegin(capture.recorder(), session, rxSeq);
                } else {
                    PacketRecords.applyEnd(capture.recorder(), session, rxSeq);
                }
            } catch (Throwable t) {
                capture.fail(t);
            }
        }
    }
}
