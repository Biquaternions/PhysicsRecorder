package me.biquaternions.physicsrecorder.capture;

import static org.junit.jupiter.api.Assertions.assertEquals;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.util.Arrays;
import org.junit.jupiter.api.Test;

/** The {@code config} object of SESSION_INFO. */
class CaptureConfigTest {

    @Test
    void jsonHasEveryPublicFieldAndTheSounds() {
        CaptureConfig config = new CaptureConfig();
        config.snapshotRadius = 12.5;
        config.setSounds(Arrays.asList("random.bow", "game.player.hurt*"));

        // JsonObject equality does not depend on the order of the keys.
        JsonObject expected = new JsonParser().parse("{"
                + "\"autoStart\":true,\"compress\":true,\"recordChat\":false,"
                + "\"recordMobs\":false,\"recordEverything\":false,\"maxPacketBytes\":65536,"
                + "\"playerListBytes\":1048576,\"customPayloadBytes\":64,\"chatBytes\":512,"
                + "\"snapshotRadius\":12.5,\"snapshotMaxPlayers\":8,\"perFrameLook\":true,"
                + "\"rotateBytes\":536870912,\"autoInput\":false,"
                + "\"sounds\":[\"random.bow\",\"game.player.hurt*\"]}").getAsJsonObject();
        assertEquals(expected, config.toJson());
    }
}
