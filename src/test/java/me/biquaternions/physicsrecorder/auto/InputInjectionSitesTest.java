package me.biquaternions.physicsrecorder.auto;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;

/**
 * Every place in the mod that can inject input (key state, queued presses, the player's
 * rotation, packets sent by the mod) is in a known file: the gated runtime {@link AutoInput} and
 * the two development drivers, which are inert without their system property and outside the
 * deobfuscated environment. A new call site anywhere else fails this test and must be reviewed.
 */
class InputInjectionSitesTest {

    private static final Pattern INJECTION = Pattern.compile(
            "setKeyBindState\\s*\\(|KeyBinding\\.onTick\\s*\\(|\\.pressTime\\b"
                    + "|\\b(prevR|r)otation(Yaw|Pitch|YawHead)\\s*=[^=]|setAngles\\s*\\("
                    + "|setPositionAndRotation|setLocationAndAngles|addToSendQueue\\s*\\("
                    + "|\\.sendPacket\\s*\\(");

    private static final Path SOURCES = Paths.get(System.getProperty("prc.projectDir", "."),
            "src", "main", "java", "me", "biquaternions", "physicsrecorder");

    @Test
    void injectionSitesAreOnlyInTheReviewedFiles() throws IOException {
        TreeMap<String, List<String>> found = new TreeMap<String, List<String>>();
        try (Stream<Path> files = Files.walk(SOURCES)) {
            for (Path file : (Iterable<Path>) files.filter(p -> p.toString().endsWith(".java"))::iterator) {
                List<String> lines = Files.readAllLines(file, StandardCharsets.UTF_8);
                for (int i = 0; i < lines.size(); i++) {
                    String line = lines.get(i).trim();
                    if (line.startsWith("*") || line.startsWith("//") || line.startsWith("/*")) {
                        continue;
                    }
                    Matcher matcher = INJECTION.matcher(line);
                    if (matcher.find()) {
                        String name = SOURCES.relativize(file).toString().replace('\\', '/');
                        found.computeIfAbsent(name, k -> new ArrayList<String>())
                                .add((i + 1) + ": " + line);
                    }
                }
            }
        }
        assertTrue(Files.isDirectory(SOURCES), SOURCES.toString());
        // auto/AutoInput: the runtime, registered only by the gate (AutoInputGateTest).
        // mixin/MixinEntityRenderer: the redirected mouse look calls setAngles as the game would.
        // selftest/*: development drivers (system property + deobfuscated environment), and the
        // self-test's packets on its own EmbeddedChannel in the main menu.
        assertEquals(new TreeSet<String>(Arrays.asList("auto/AutoInput.java",
                "mixin/MixinEntityRenderer.java", "selftest/CombatDriver.java",
                "selftest/LifecycleDriver.java", "selftest/SelfTest.java")),
                found.keySet(), found.toString());
    }
}
