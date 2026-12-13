package me.biquaternions.physicsrecorder.capture;

import io.netty.channel.Channel;

/**
 * What the capture knows about one connection in the play state: the entities whose packets are
 * recorded. Filled from the packet stream by {@link PacketPolicy}, for the whole life of the
 * connection, whether a recording is active or not.
 *
 * <p>Not thread-safe: used by the network thread of the channel only.
 */
public final class Connection {

    /** Null in tests that need no channel. */
    public final Channel channel;

    /** Other players and projectiles that the server has spawned for this client. */
    public final TrackedEntities tracked = new TrackedEntities();

    private boolean ownIdKnown;
    private int ownId;

    public Connection(Channel channel) {
        this.channel = channel;
    }

    /** Sets the entity id of the local player, from {@code S01}. */
    public void setOwnId(int id) {
        ownId = id;
        ownIdKnown = true;
    }

    public void forgetOwnId() {
        ownIdKnown = false;
    }

    /** Returns true if {@code id} is the local player. False until an {@code S01} was seen. */
    public boolean isOwnId(int id) {
        return ownIdKnown && ownId == id;
    }

    /** Returns true if packets about the entity {@code id} are recorded. */
    public boolean isTracked(int id) {
        return isOwnId(id) || tracked.contains(id);
    }
}
