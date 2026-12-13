package me.biquaternions.physicsrecorder.capture;

import io.netty.buffer.ByteBuf;
import me.biquaternions.physicsrecorder.core.RecordBuffer;
import me.biquaternions.physicsrecorder.core.RecordType;
import me.biquaternions.physicsrecorder.core.Recorder;

/**
 * Builds the packet records of docs/FORMAT.md section 8 and submits them into the recorder
 * session with the number given ({@link Recorder#submit(int, RecordType, byte[])}). Every method
 * returns the seq of the record, or 0 if nothing was recorded.
 */
public final class PacketRecords {

    /** Flag bit 0: the data is the beginning of the frame only. */
    public static final int FLAG_CUT = 1;

    /** Flag bit 1: the content was left out; the data is the packet id byte. */
    public static final int FLAG_WITHHELD = 2;

    public static final int THREAD_CLIENT = 0;
    public static final int THREAD_NETWORK = 1;
    public static final int THREAD_OTHER = 2;

    private PacketRecords() {
    }

    /**
     * Writes a {@code NET_RX} record for the frame in {@code buf} from the absolute index
     * {@code start} to {@code end}. The bytes are copied; the reader index is not moved.
     *
     * @param keep the result of {@link PacketPolicy#clientbound}
     */
    public static long rx(Recorder recorder, int session, ByteBuf buf, int start, int end, int keep) {
        int length = end - start;
        if (length <= 0 || !isKept(keep)) {
            return 0;
        }
        int kept = keptLength(length, keep);
        RecordBuffer record = RecordBuffer.local();
        record.u8(flags(length, keep)).uvarint(length).uvarint(kept);
        // reserve() can replace the array, so array() is asked for after it.
        int at = record.reserve(kept);
        buf.getBytes(start, record.array(), at, kept);
        return recorder.submit(session, RecordType.NET_RX, record.toByteArray());
    }

    /**
     * Writes a {@code NET_TX} record for the frame of {@code length} bytes at {@code offset} in
     * {@code frame}. The bytes are copied.
     *
     * @param keep the result of {@link PacketPolicy#serverbound}
     * @param thread one of the {@code THREAD_} constants, see {@link #threadKind}
     */
    public static long tx(Recorder recorder, int session, byte[] frame, int offset, int length, int keep,
            int thread) {
        if (length <= 0 || !isKept(keep)) {
            return 0;
        }
        RecordBuffer record = RecordBuffer.local();
        record.u8(flags(length, keep)).u8(thread).uvarint(length)
                .bytes(frame, offset, keptLength(length, keep));
        return recorder.submit(session, RecordType.NET_TX, record.toByteArray());
    }

    /** Writes {@code PKT_APPLY_BEGIN} for the packet whose {@code NET_RX} has the seq given. */
    public static long applyBegin(Recorder recorder, int session, long rxSeq) {
        return apply(recorder, session, RecordType.PKT_APPLY_BEGIN, rxSeq);
    }

    /** Writes {@code PKT_APPLY_END} for the packet whose {@code NET_RX} has the seq given. */
    public static long applyEnd(Recorder recorder, int session, long rxSeq) {
        return apply(recorder, session, RecordType.PKT_APPLY_END, rxSeq);
    }

    /**
     * The {@code thread} value of a {@code NET_TX} record for a packet sent by a thread with
     * this name.
     *
     * @param clientThread whether that thread is the game's main thread
     */
    public static int threadKind(boolean clientThread, String threadName) {
        if (clientThread) {
            return THREAD_CLIENT;
        }
        // All event loop threads of the client are named "Netty ... IO #n".
        return threadName.startsWith("Netty ") ? THREAD_NETWORK : THREAD_OTHER;
    }

    private static long apply(Recorder recorder, int session, RecordType type, long rxSeq) {
        return recorder.submit(session, type, RecordBuffer.local().uvarint(rxSeq).toByteArray());
    }

    private static boolean isKept(int keep) {
        return keep >= 1 || keep == PacketPolicy.WITHHELD;
    }

    private static int keptLength(int length, int keep) {
        return keep == PacketPolicy.WITHHELD ? 1 : Math.min(length, keep);
    }

    private static int flags(int length, int keep) {
        if (keep == PacketPolicy.WITHHELD) {
            return FLAG_WITHHELD;
        }
        return keep < length ? FLAG_CUT : 0;
    }
}
