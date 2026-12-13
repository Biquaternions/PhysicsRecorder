package me.biquaternions.physicsrecorder.ui;

/** Text of the HUD line and of {@code /prc status}. No game classes, no String.format. */
public final class HudFormat {

    /** The recording dot of the HUD line. */
    public static final String DOT = "●";

    private static final long NANOS_PER_SECOND = 1000000000L;
    private static final long MEBIBYTE = 1024L * 1024L;

    private HudFormat() {
    }

    /**
     * The HUD line, e.g. {@code ● REC 00:12:31  q=12  drop=0  4.2 MB}. A recording that stopped
     * on an error shows {@code ERR} in place of {@code REC} (the caller colours the line red).
     */
    public static String line(boolean error, long elapsedNanos, int queueDepth, long dropped,
            long fileBytes) {
        StringBuilder out = new StringBuilder(48);
        out.append(DOT).append(error ? " ERR " : " REC ");
        appendDuration(out, elapsedNanos);
        out.append("  q=").append(queueDepth).append("  drop=").append(dropped).append("  ");
        appendSize(out, fileBytes);
        return out.toString();
    }

    /** {@code hh:mm:ss}; hours have at least two digits and grow beyond 99. */
    public static String duration(long nanos) {
        StringBuilder out = new StringBuilder(8);
        appendDuration(out, nanos);
        return out.toString();
    }

    /** Size in MiB with one decimal, rounded half up, e.g. {@code 4.2 MB}. */
    public static String size(long bytes) {
        StringBuilder out = new StringBuilder(10);
        appendSize(out, bytes);
        return out.toString();
    }

    static void appendDuration(StringBuilder out, long nanos) {
        long seconds = Math.max(0, nanos) / NANOS_PER_SECOND;
        long hours = seconds / 3600;
        two(out, hours).append(':');
        two(out, seconds / 60 % 60).append(':');
        two(out, seconds % 60);
    }

    static void appendSize(StringBuilder out, long bytes) {
        long tenths = (Math.max(0, bytes) * 10 + MEBIBYTE / 2) / MEBIBYTE;
        out.append(tenths / 10).append('.').append(tenths % 10).append(" MB");
    }

    private static StringBuilder two(StringBuilder out, long value) {
        if (value < 10) {
            out.append('0');
        }
        return out.append(value);
    }
}
