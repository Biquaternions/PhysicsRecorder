package me.biquaternions.physicsrecorder.auto;

import java.util.Locale;

/**
 * The parameters of one automated run (PLAN.md section 16.11), parsed from the words after
 * {@code /prc auto run}:
 * {@code <count> <cadenceTicks> [aim=keep|lock|offset:<deg>] [sprint=off|hold|reset] [start=<ticks>]}.
 * Immutable, no game classes.
 *
 * <p>Limits, and why:
 * <ul>
 *   <li>{@code count} 1 to {@value #MAX_COUNT}; {@code cadenceTicks} and {@code start} up to
 *       {@value #MAX_TICKS} (ten minutes);</li>
 *   <li>{@code aim=lock|offset} needs {@code start >= 1}: the aim is set from the run's first
 *       tick on and must be in place one tick before a click, so that the look packet the
 *       server has when it handles the attack already carries it;</li>
 *   <li>{@code sprint=reset} releases forward and sprint {@value #RESET_LEAD_TICKS} ticks before
 *       each click, presses them again one tick before it, holds them through the click's tick
 *       and returns them to the user the tick after. The click is handled in the tick's input
 *       block, before the player update that sends {@code C0B}, so with 2 the server sees
 *       {@code C0B STOP} (tick c-2, or earlier if the player was not running), {@code C0B START}
 *       (tick c-1), then the attack {@code C02} (tick c); with 1 the {@code C0B START} would
 *       follow the {@code C02}. It needs {@code start >= 2} and {@code cadenceTicks >= 4}, so
 *       that the window of a click (c-2 to c+1) does not overlap the next one's.</li>
 * </ul>
 */
public final class AutoInputConfig {

    public enum Aim {
        KEEP, LOCK, OFFSET
    }

    public enum Sprint {
        OFF, HOLD, RESET
    }

    public static final int MAX_COUNT = 10000;
    public static final int MAX_TICKS = 12000;
    public static final int DEFAULT_START = 20;
    /** Ticks before a click at which {@code sprint=reset} releases forward and sprint. */
    public static final int RESET_LEAD_TICKS = 2;
    public static final float MAX_OFFSET_DEG = 180.0F;

    public static final String SYNTAX = "/prc auto run <count> <cadenceTicks> "
            + "[aim=keep|lock|offset:<deg>] [sprint=off|hold|reset] [start=<ticks>]";

    public final int count;
    public final int cadenceTicks;
    public final int startTicks;
    public final Aim aim;
    /** Yaw offset in degrees; 0 unless {@link #aim} is {@link Aim#OFFSET}. */
    public final float aimOffsetDeg;
    public final Sprint sprint;
    /** {@link #RESET_LEAD_TICKS} for {@link Sprint#RESET}, else 0. */
    public final int resetLeadTicks;

    /** Thrown by {@link #parse} with a message for the user. */
    public static final class InvalidException extends Exception {
        private static final long serialVersionUID = 1L;

        InvalidException(String message) {
            super(message);
        }
    }

    public AutoInputConfig(int count, int cadenceTicks, int startTicks, Aim aim,
            float aimOffsetDeg, Sprint sprint) throws InvalidException {
        this.count = count;
        this.cadenceTicks = cadenceTicks;
        this.startTicks = startTicks;
        this.aim = aim;
        this.aimOffsetDeg = aim == Aim.OFFSET ? aimOffsetDeg : 0.0F;
        this.sprint = sprint;
        this.resetLeadTicks = sprint == Sprint.RESET ? RESET_LEAD_TICKS : 0;
        validate();
    }

    /**
     * Parses the words after {@code run}. Empty words (repeated spaces) are skipped; option
     * names and values are case-insensitive; each option may be given once.
     */
    public static AutoInputConfig parse(String[] words) throws InvalidException {
        int[] numbers = new int[2];
        int numbersSeen = 0;
        Aim aim = Aim.KEEP;
        float offset = 0.0F;
        Sprint sprint = Sprint.OFF;
        int start = DEFAULT_START;
        boolean aimSeen = false;
        boolean sprintSeen = false;
        boolean startSeen = false;
        for (String raw : words) {
            if (raw.isEmpty()) {
                continue;
            }
            String word = raw.toLowerCase(Locale.ROOT);
            int eq = word.indexOf('=');
            if (eq < 0) {
                if (numbersSeen == 2) {
                    throw new InvalidException("unexpected " + raw);
                }
                numbers[numbersSeen] = integer(raw, numbersSeen == 0 ? "count" : "cadenceTicks");
                numbersSeen++;
                continue;
            }
            if (numbersSeen < 2) {
                throw new InvalidException("count and cadenceTicks come first");
            }
            String key = word.substring(0, eq);
            String value = word.substring(eq + 1);
            if (key.equals("aim")) {
                if (aimSeen) {
                    throw new InvalidException("aim given twice");
                }
                aimSeen = true;
                if (value.equals("keep")) {
                    aim = Aim.KEEP;
                } else if (value.equals("lock")) {
                    aim = Aim.LOCK;
                } else if (value.startsWith("offset:")) {
                    aim = Aim.OFFSET;
                    offset = degrees(value.substring("offset:".length()));
                } else {
                    throw new InvalidException("aim must be keep, lock or offset:<deg>");
                }
            } else if (key.equals("sprint")) {
                if (sprintSeen) {
                    throw new InvalidException("sprint given twice");
                }
                sprintSeen = true;
                if (value.equals("off")) {
                    sprint = Sprint.OFF;
                } else if (value.equals("hold")) {
                    sprint = Sprint.HOLD;
                } else if (value.equals("reset")) {
                    sprint = Sprint.RESET;
                } else {
                    throw new InvalidException("sprint must be off, hold or reset");
                }
            } else if (key.equals("start")) {
                if (startSeen) {
                    throw new InvalidException("start given twice");
                }
                startSeen = true;
                start = integer(value, "start");
            } else {
                throw new InvalidException("unknown option " + raw);
            }
        }
        if (numbersSeen < 2) {
            throw new InvalidException("count and cadenceTicks are needed");
        }
        return new AutoInputConfig(numbers[0], numbers[1], start, aim, offset, sprint);
    }

    /** Tick of click {@code k} (from 1), counted from the run's first tick (0). */
    public int clickTick(int k) {
        return startTicks + (k - 1) * cadenceTicks;
    }

    /** Tick of the last click. */
    public int lastClickTick() {
        return clickTick(count);
    }

    /** The command that gives this run, for chat and logs. */
    public String describe() {
        StringBuilder out = new StringBuilder();
        out.append(count).append(" clicks every ").append(cadenceTicks).append(" ticks, aim=");
        out.append(aim == Aim.OFFSET ? "offset:" + aimOffsetDeg : aim.name().toLowerCase(Locale.ROOT));
        out.append(", sprint=").append(sprint.name().toLowerCase(Locale.ROOT));
        out.append(", start=").append(startTicks);
        return out.toString();
    }

    @Override
    public String toString() {
        return describe();
    }

    private void validate() throws InvalidException {
        if (count < 1 || count > MAX_COUNT) {
            throw new InvalidException("count must be 1 to " + MAX_COUNT);
        }
        if (cadenceTicks < 1 || cadenceTicks > MAX_TICKS) {
            throw new InvalidException("cadenceTicks must be 1 to " + MAX_TICKS);
        }
        if (startTicks < 0 || startTicks > MAX_TICKS) {
            throw new InvalidException("start must be 0 to " + MAX_TICKS);
        }
        if (aim == null || sprint == null) {
            throw new InvalidException("aim and sprint are needed");
        }
        if (!(Math.abs(aimOffsetDeg) <= MAX_OFFSET_DEG)) {
            throw new InvalidException("the aim offset must be -180 to 180 degrees");
        }
        if (aim != Aim.KEEP && startTicks < 1) {
            throw new InvalidException("aim=" + aim.name().toLowerCase(Locale.ROOT)
                    + " needs start=1 or more: the aim must be in place one tick before the "
                    + "first click");
        }
        if (sprint == Sprint.RESET) {
            if (cadenceTicks < RESET_LEAD_TICKS + 2) {
                throw new InvalidException("sprint=reset needs cadenceTicks "
                        + (RESET_LEAD_TICKS + 2) + " or more: forward and sprint are released "
                        + RESET_LEAD_TICKS + " ticks before each click and returned the tick "
                        + "after it, before the next click's release");
            }
            if (startTicks < RESET_LEAD_TICKS) {
                throw new InvalidException("sprint=reset needs start=" + RESET_LEAD_TICKS
                        + " or more: forward and sprint are released " + RESET_LEAD_TICKS
                        + " ticks before the first click");
            }
        }
    }

    private static int integer(String text, String name) throws InvalidException {
        try {
            return Integer.parseInt(text);
        } catch (NumberFormatException e) {
            throw new InvalidException(name + " must be a whole number: " + text);
        }
    }

    private static float degrees(String text) throws InvalidException {
        try {
            float value = Float.parseFloat(text);
            if (Float.isNaN(value) || Float.isInfinite(value)) {
                throw new NumberFormatException();
            }
            return value;
        } catch (NumberFormatException e) {
            throw new InvalidException("offset must be a number of degrees: " + text);
        }
    }
}
