package me.biquaternions.physicsrecorder.ui;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import me.biquaternions.physicsrecorder.auto.AutoInputConfig;

/**
 * Parses the arguments of {@code /prc} as the client command handler passes them: the line after
 * the command name split at every single space, so repeated spaces give empty strings.
 */
public final class CommandParser {

    public static final String USAGE =
            "/prc start|stop|status|mark <text>|scenario <name>|everything on|off"
                    + "|auto enable|disable|run ...|stop";

    public static final List<String> SUBCOMMANDS = Collections.unmodifiableList(Arrays.asList(
            "start", "stop", "status", "mark", "scenario", "everything", "auto"));

    private static final List<String> ON_OFF = Collections.unmodifiableList(
            Arrays.asList("on", "off"));

    public static final List<String> AUTO_SUBCOMMANDS = Collections.unmodifiableList(
            Arrays.asList("enable", "disable", "run", "stop"));

    /** Completions of the options of {@code /prc auto run}, after count and cadence. */
    public static final List<String> AUTO_RUN_OPTIONS = Collections.unmodifiableList(
            Arrays.asList("aim=keep", "aim=lock", "aim=offset:", "sprint=off", "sprint=hold",
                    "sprint=reset", "start="));

    public static final String AUTO_USAGE = "/prc auto enable|disable|stop|run <count> "
            + "<cadenceTicks> [aim=keep|lock|offset:<deg>] [sprint=off|hold|reset] [start=<ticks>]";

    public enum Action {
        START, STOP, STATUS, MARK, SCENARIO, EVERYTHING, AUTO, USAGE
    }

    /** The subcommand of {@code /prc auto}. */
    public enum Auto {
        ENABLE, DISABLE, RUN, STOP
    }

    /** A parsed command line. */
    public static final class Parsed {

        public final Action action;
        /** Marker text or scenario name; for USAGE what was wrong. Otherwise empty. */
        public final String text;
        /** The on/off of {@code everything}. */
        public final boolean on;
        /** The subcommand of {@code auto}, null for other actions. */
        public final Auto auto;
        /** The parameters of {@code auto run}, null otherwise. */
        public final AutoInputConfig run;

        Parsed(Action action, String text, boolean on) {
            this(action, text, on, null, null);
        }

        Parsed(Action action, String text, boolean on, Auto auto, AutoInputConfig run) {
            this.action = action;
            this.text = text;
            this.on = on;
            this.auto = auto;
            this.run = run;
        }

        @Override
        public String toString() {
            return action + "(" + text + (action == Action.EVERYTHING ? ", " + on : "")
                    + (auto != null ? ", " + auto : "") + (run != null ? ", " + run : "") + ")";
        }
    }

    private CommandParser() {
    }

    public static Parsed parse(String[] args) {
        int at = firstWord(args, 0);
        if (at < 0) {
            return usage("a subcommand is missing");
        }
        String sub = args[at].toLowerCase(Locale.ROOT);
        String rest = join(args, at + 1);
        if (sub.equals("start")) {
            return rest.isEmpty() ? of(Action.START) : usage("start takes no arguments");
        } else if (sub.equals("stop")) {
            return rest.isEmpty() ? of(Action.STOP) : usage("stop takes no arguments");
        } else if (sub.equals("status")) {
            return rest.isEmpty() ? of(Action.STATUS) : usage("status takes no arguments");
        } else if (sub.equals("mark")) {
            return rest.isEmpty() ? usage("mark needs a text")
                    : new Parsed(Action.MARK, rest, false);
        } else if (sub.equals("scenario")) {
            return rest.isEmpty() ? usage("scenario needs a name")
                    : new Parsed(Action.SCENARIO, rest, false);
        } else if (sub.equals("everything")) {
            String value = rest.toLowerCase(Locale.ROOT);
            if (value.equals("on") || value.equals("off")) {
                return new Parsed(Action.EVERYTHING, "", value.equals("on"));
            }
            return usage("everything needs on or off");
        } else if (sub.equals("auto")) {
            return auto(args, at + 1);
        }
        return usage("unknown subcommand " + args[at]);
    }

    private static Parsed auto(String[] args, int from) {
        int at = firstWord(args, from);
        if (at < 0) {
            return usage("auto needs enable, disable, run or stop; " + AUTO_USAGE);
        }
        String sub = args[at].toLowerCase(Locale.ROOT);
        boolean more = firstWord(args, at + 1) >= 0;
        Auto auto;
        if (sub.equals("enable")) {
            auto = Auto.ENABLE;
        } else if (sub.equals("disable")) {
            auto = Auto.DISABLE;
        } else if (sub.equals("stop")) {
            auto = Auto.STOP;
        } else if (sub.equals("run")) {
            String[] words = Arrays.copyOfRange(args, at + 1, args.length);
            try {
                return new Parsed(Action.AUTO, "", false, Auto.RUN,
                        AutoInputConfig.parse(words));
            } catch (AutoInputConfig.InvalidException e) {
                return usage("auto run: " + e.getMessage() + "; " + AutoInputConfig.SYNTAX);
            }
        } else {
            return usage("unknown auto subcommand " + args[at] + "; " + AUTO_USAGE);
        }
        if (more) {
            return usage("auto " + sub + " takes no arguments");
        }
        return new Parsed(Action.AUTO, "", false, auto, null);
    }

    /** Tab completion of the last argument; never null. */
    public static List<String> complete(String[] args) {
        if (args.length == 1) {
            return matching(args[0], SUBCOMMANDS);
        }
        if (args.length == 2 && args[0].equalsIgnoreCase("everything")) {
            return matching(args[1], ON_OFF);
        }
        if (args.length >= 2 && args[0].equalsIgnoreCase("auto")) {
            if (args.length == 2) {
                return matching(args[1], AUTO_SUBCOMMANDS);
            }
            // auto run <count> <cadence> options...: options from the fourth word after run.
            if (args[1].equalsIgnoreCase("run") && args.length >= 5) {
                List<String> options = new ArrayList<String>();
                for (String option : AUTO_RUN_OPTIONS) {
                    if (!given(args, 4, args.length - 1, option)) {
                        options.add(option);
                    }
                }
                return matching(args[args.length - 1], options);
            }
        }
        return Collections.emptyList();
    }

    // True if one of args[from..to) sets the same option (the text before '=').
    private static boolean given(String[] args, int from, int to, String option) {
        String key = option.substring(0, option.indexOf('=') + 1);
        for (int i = from; i < to; i++) {
            if (args[i].regionMatches(true, 0, key, 0, key.length())) {
                return true;
            }
        }
        return false;
    }

    private static List<String> matching(String prefix, List<String> options) {
        List<String> result = new ArrayList<String>();
        for (String option : options) {
            if (option.regionMatches(true, 0, prefix, 0, prefix.length())) {
                result.add(option);
            }
        }
        return result;
    }

    private static int firstWord(String[] args, int from) {
        for (int i = from; i < args.length; i++) {
            if (!args[i].isEmpty()) {
                return i;
            }
        }
        return -1;
    }

    /** The arguments from {@code from} on as typed (single spaces between them), trimmed. */
    private static String join(String[] args, int from) {
        StringBuilder out = new StringBuilder();
        for (int i = from; i < args.length; i++) {
            if (i > from) {
                out.append(' ');
            }
            out.append(args[i]);
        }
        return out.toString().trim();
    }

    private static Parsed of(Action action) {
        return new Parsed(action, "", false);
    }

    private static Parsed usage(String problem) {
        return new Parsed(Action.USAGE, problem, false);
    }
}
