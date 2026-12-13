package me.biquaternions.physicsrecorder.core;

/** Record type ids of the {@code .prc} format, docs/FORMAT.md section 5. Ids are stable. */
public enum RecordType {

    STATS(0x01, true),
    END(0x02, true),

    SELF_INFO(0x10),
    WORLD(0x11),
    MARKER(0x12),
    SCENARIO(0x13),
    CLOCK(0x14),
    AUTO_INPUT(0x15),
    SESSION_INFO(0x16),

    FRAME(0x20),
    TICK_START(0x21),
    TICK_END(0x22),

    PLAYER_PRE(0x30),
    PLAYER_POST(0x31),
    OTHER_PLAYER(0x32),
    PROJECTILE(0x33),
    ENTITY_JOIN(0x34),

    KEY(0x40),
    MOUSE_BUTTON(0x41),
    LOOK_DELTA(0x42),
    CLICK(0x43),
    ATTACK(0x44),
    ATTACK_RESULT(0x45),

    NET_RX(0x50),
    NET_TX(0x51),
    PKT_APPLY_BEGIN(0x53),
    PKT_APPLY_END(0x54);

    // The id is a u8 in the file, so a full table makes byId a plain array read.
    private static final RecordType[] BY_ID = new RecordType[256];

    static {
        for (RecordType type : values()) {
            BY_ID[type.id] = type;
        }
    }

    /** The value of the frame's {@code type} byte. */
    public final int id;

    /** True for records that the writer thread produces itself; they do not consume a seq. */
    public final boolean meta;

    RecordType(int id) {
        this(id, false);
    }

    RecordType(int id, boolean meta) {
        this.id = id;
        this.meta = meta;
    }

    /** Returns the type with this id, or null if the id is not known. */
    public static RecordType byId(int id) {
        return id >= 0 && id < BY_ID.length ? BY_ID[id] : null;
    }
}
