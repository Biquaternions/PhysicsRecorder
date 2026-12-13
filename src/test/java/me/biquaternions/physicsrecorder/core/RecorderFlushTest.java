package me.biquaternions.physicsrecorder.core;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class RecorderFlushTest {

    @TempDir
    Path dir;

    /** A file that is still being written decodes up to the last MARKER, also when compressed. */
    @ParameterizedTest(name = "compress={0}")
    @ValueSource(booleans = {true, false})
    void markerIsOnDiskWithoutStopping(boolean compress) throws Exception {
        final File file = dir.resolve("live.prc").toFile();
        Recorder recorder = new Recorder();
        recorder.start(file, TestUtil.HEADER, compress);
        final int before = 50;
        for (int i = 0; i < before; i++) {
            recorder.submit(RecordType.PLAYER_PRE, TestUtil.payload(i));
        }
        final byte[] marker = new RecordBuffer().str("checkpoint").toByteArray();
        recorder.submit(RecordType.MARKER, marker);

        // The file as it is on disk at one moment, as a crash would leave it.
        final AtomicReference<PrcTestReader> snapshot = new AtomicReference<PrcTestReader>();
        TestUtil.await("the MARKER in the file on disk", 3000, () -> {
            PrcTestReader read;
            try {
                read = PrcTestReader.parse(Files.readAllBytes(file.toPath()));
            } catch (IOException notThereYet) {
                return false;
            }
            List<PrcTestReader.Frame> data = read.dataFrames();
            if (data.size() <= before) {
                return false;
            }
            snapshot.set(read);
            return true;
        });
        assertTrue(recorder.isRecording());

        PrcTestReader read = snapshot.get();
        assertEquals(TestUtil.HEADER, read.headerJson);
        assertFalse(read.zlibFinished);
        assertNull(read.firstOfType(PrcTestReader.TYPE_END));
        List<PrcTestReader.Frame> data = read.dataFrames();
        assertEquals(before + 1, data.size());
        for (int i = 0; i < before; i++) {
            assertEquals(i + 1, data.get(i).seq);
            assertEquals(i, TestUtil.payloadValue(data.get(i).payload));
        }
        PrcTestReader.Frame last = data.get(before);
        assertEquals(RecordType.MARKER.id, last.typeId);
        assertEquals(before + 1, last.seq);
        assertArrayEquals(marker, last.payload);

        assertTrue(recorder.stopAndWait("stopped", 10000));
        assertEquals("stopped", new TestUtil.End(PrcTestReader.read(file.toPath()).lastFrame()).reason);
    }
}
