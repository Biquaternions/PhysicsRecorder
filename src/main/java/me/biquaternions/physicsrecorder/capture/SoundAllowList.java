package me.biquaternions.physicsrecorder.capture;

import io.netty.buffer.ByteBuf;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * The sound names of {@code S29} packets that are recorded, compiled to byte patterns so that
 * the network thread can match the name inside the received frame without creating a string.
 * A pattern that ends with {@code *} matches every name that starts with the text before it;
 * any other pattern matches that name only. Immutable.
 */
public final class SoundAllowList {

    private final List<String> patterns;
    private final byte[][] bytes;
    private final boolean[] prefix;

    /** Null and empty entries are ignored. */
    public SoundAllowList(List<String> patterns) {
        List<String> kept = new ArrayList<String>();
        for (String pattern : patterns) {
            if (pattern != null && !pattern.trim().isEmpty()) {
                kept.add(pattern.trim());
            }
        }
        this.patterns = Collections.unmodifiableList(kept);
        this.bytes = new byte[kept.size()][];
        this.prefix = new boolean[kept.size()];
        for (int i = 0; i < bytes.length; i++) {
            String pattern = kept.get(i);
            prefix[i] = pattern.endsWith("*");
            String text = prefix[i] ? pattern.substring(0, pattern.length() - 1) : pattern;
            // Sound names are ASCII. The match is on bytes, so UTF-8 is right for anything else.
            bytes[i] = text.getBytes(StandardCharsets.UTF_8);
        }
    }

    /** The patterns as they were given. */
    public List<String> patterns() {
        return patterns;
    }

    /**
     * Returns true if the {@code length} bytes of {@code buf} from the absolute index
     * {@code index} are an allowed name. Does not move the reader index.
     */
    public boolean matches(ByteBuf buf, int index, int length) {
        for (int i = 0; i < bytes.length; i++) {
            byte[] pattern = bytes[i];
            if (prefix[i] ? length >= pattern.length : length == pattern.length) {
                if (startsWith(buf, index, pattern)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static boolean startsWith(ByteBuf buf, int index, byte[] pattern) {
        for (int i = 0; i < pattern.length; i++) {
            if (buf.getByte(index + i) != pattern[i]) {
                return false;
            }
        }
        return true;
    }
}
