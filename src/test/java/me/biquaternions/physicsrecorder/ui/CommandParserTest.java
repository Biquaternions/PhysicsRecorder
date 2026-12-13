package me.biquaternions.physicsrecorder.ui;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.Arrays;
import java.util.Collections;
import me.biquaternions.physicsrecorder.ui.CommandParser.Action;
import me.biquaternions.physicsrecorder.ui.CommandParser.Parsed;
import org.junit.jupiter.api.Test;

class CommandParserTest {

    /** Splits like Forge's client command handler: the line after "/prc", at every space. */
    private static Parsed parse(String afterName) {
        String line = "prc" + afterName;
        String[] parts = line.split(" ");
        return CommandParser.parse(Arrays.copyOfRange(parts, 1, parts.length));
    }

    private static void assertUsage(Parsed parsed, String problem) {
        assertEquals(Action.USAGE, parsed.action, parsed.toString());
        assertTrue(parsed.text.contains(problem), parsed.text);
    }

    @Test
    void simpleSubcommands() {
        assertEquals(Action.START, parse(" start").action);
        assertEquals(Action.STOP, parse(" stop").action);
        assertEquals(Action.STATUS, parse(" status").action);
        assertEquals(Action.STATUS, parse(" STATUS").action);
        // Repeated spaces give empty arguments.
        assertEquals(Action.START, parse("   start  ").action);
        assertUsage(parse(" start now"), "start takes no arguments");
        assertUsage(parse(" stop x"), "stop takes no arguments");
        assertUsage(parse(" status x"), "status takes no arguments");
    }

    @Test
    void markAndScenarioTakeTheRestOfTheLine() {
        Parsed mark = parse(" mark hello world");
        assertEquals(Action.MARK, mark.action);
        assertEquals("hello world", mark.text);
        assertEquals("a  b", parse(" mark  a  b ").text);
        assertEquals("é😀 x", parse(" Mark é😀 x").text);
        assertUsage(parse(" mark"), "mark needs a text");
        assertUsage(parse(" mark   "), "mark needs a text");

        Parsed scenario = parse(" scenario s1");
        assertEquals(Action.SCENARIO, scenario.action);
        assertEquals("s1", scenario.text);
        assertEquals("sprint reset 2", parse(" scenario sprint reset 2").text);
        assertUsage(parse(" scenario"), "scenario needs a name");
    }

    @Test
    void everythingTakesOnOrOff() {
        Parsed on = parse(" everything on");
        assertEquals(Action.EVERYTHING, on.action);
        assertTrue(on.on);
        Parsed off = parse(" everything OFF");
        assertEquals(Action.EVERYTHING, off.action);
        assertFalse(off.on);
        assertUsage(parse(" everything"), "on or off");
        assertUsage(parse(" everything yes"), "on or off");
        assertUsage(parse(" everything on off"), "on or off");
    }

    @Test
    void autoSubcommands() {
        assertEquals(CommandParser.Auto.ENABLE, parse(" auto enable").auto);
        assertEquals(CommandParser.Auto.DISABLE, parse(" auto DISABLE").auto);
        assertEquals(CommandParser.Auto.STOP, parse(" auto  stop").auto);
        assertEquals(Action.AUTO, parse(" auto stop").action);
        assertUsage(parse(" auto"), "enable, disable, run or stop");
        assertUsage(parse(" auto go"), "unknown auto subcommand go");
        assertUsage(parse(" auto enable now"), "takes no arguments");
        assertUsage(parse(" auto run 10"), "count and cadenceTicks are needed");
        assertUsage(parse(" auto run 10 x"), "cadenceTicks must be a whole number");
        assertUsage(parse(" auto run 3 3 sprint=reset"), "cadenceTicks 4 or more");

        Parsed run = parse(" auto run 10 12 aim=offset:-15.5 sprint=reset start=40");
        assertEquals(Action.AUTO, run.action);
        assertEquals(CommandParser.Auto.RUN, run.auto);
        assertEquals(10, run.run.count);
        assertEquals(12, run.run.cadenceTicks);
        assertEquals(40, run.run.startTicks);
        assertEquals(-15.5F, run.run.aimOffsetDeg);
        assertEquals(2, run.run.resetLeadTicks);
        Parsed plain = parse(" auto run 5 20");
        assertEquals(20, plain.run.startTicks);
    }

    @Test
    void missingOrUnknownSubcommand() {
        assertUsage(parse(""), "missing");
        assertUsage(parse("   "), "missing");
        assertUsage(parse(" go"), "unknown subcommand go");
    }

    @Test
    void tabCompletion() {
        assertEquals(CommandParser.SUBCOMMANDS, CommandParser.complete(new String[] {""}));
        assertEquals(Arrays.asList("start", "stop", "status", "scenario"),
                CommandParser.complete(new String[] {"s"}));
        assertEquals(Arrays.asList("start", "stop", "status"),
                CommandParser.complete(new String[] {"ST"}));
        assertEquals(Arrays.asList("start", "status"),
                CommandParser.complete(new String[] {"sta"}));
        assertEquals(Collections.singletonList("everything"),
                CommandParser.complete(new String[] {"ev"}));
        assertEquals(Collections.emptyList(), CommandParser.complete(new String[] {"x"}));
        assertEquals(Arrays.asList("on", "off"),
                CommandParser.complete(new String[] {"everything", ""}));
        assertEquals(Collections.singletonList("off"),
                CommandParser.complete(new String[] {"everything", "of"}));
        assertEquals(Collections.emptyList(),
                CommandParser.complete(new String[] {"mark", ""}));
        assertEquals(Collections.emptyList(),
                CommandParser.complete(new String[] {"everything", "on", ""}));
        assertEquals(CommandParser.AUTO_SUBCOMMANDS,
                CommandParser.complete(new String[] {"auto", ""}));
        assertEquals(Collections.singletonList("run"),
                CommandParser.complete(new String[] {"AUTO", "r"}));
        assertEquals(Collections.emptyList(),
                CommandParser.complete(new String[] {"auto", "run", ""}));
        assertEquals(Collections.emptyList(),
                CommandParser.complete(new String[] {"auto", "run", "5", ""}));
        assertEquals(CommandParser.AUTO_RUN_OPTIONS,
                CommandParser.complete(new String[] {"auto", "run", "5", "20", ""}));
        assertEquals(Arrays.asList("sprint=off", "sprint=hold", "sprint=reset"),
                CommandParser.complete(new String[] {"auto", "run", "5", "20", "sp"}));
        assertEquals(Arrays.asList("sprint=off", "sprint=hold", "sprint=reset", "start="),
                CommandParser.complete(new String[] {"auto", "run", "5", "20", "aim=lock", ""}));
        assertEquals(Collections.singletonList("start="),
                CommandParser.complete(new String[] {"auto", "run", "5", "20", "aim=lock",
                        "sprint=hold", ""}));
        assertEquals(Collections.emptyList(),
                CommandParser.complete(new String[] {"auto", "stop", ""}));
    }
}
