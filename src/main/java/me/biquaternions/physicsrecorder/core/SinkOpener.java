package me.biquaternions.physicsrecorder.core;

import java.io.IOException;
import java.io.OutputStream;

/** Opens the destination of a session. Called on the writer thread, never on a game thread. */
interface SinkOpener {

    OutputStream open() throws IOException;
}
