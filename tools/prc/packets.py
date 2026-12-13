"""Names of the play-state packets of protocol 47 (Minecraft 1.8.x).

A name is the wire id in two hex digits after the direction letter, then the MCP class name
without its `SxxPacket` / `CxxPacket` prefix. The id in the name is always the wire id, also
where the class name says otherwise (0x1A is the class `S19PacketEntityStatus`). The tables
follow docs/validation/network.md section F.
"""

from __future__ import annotations

from typing import Optional

# Clientbound: sent by the server, recorded as NET_RX.
CLIENTBOUND: dict[int, str] = {
    0x00: "S00 KeepAlive",
    0x01: "S01 JoinGame",
    0x02: "S02 Chat",
    0x03: "S03 TimeUpdate",
    0x04: "S04 EntityEquipment",
    0x05: "S05 SpawnPosition",
    0x06: "S06 UpdateHealth",
    0x07: "S07 Respawn",
    0x08: "S08 PlayerPosLook",
    0x09: "S09 HeldItemChange",
    0x0A: "S0A UseBed",
    0x0B: "S0B Animation",
    0x0C: "S0C SpawnPlayer",
    0x0D: "S0D CollectItem",
    0x0E: "S0E SpawnObject",
    0x0F: "S0F SpawnMob",
    0x10: "S10 SpawnPainting",
    0x11: "S11 SpawnExperienceOrb",
    0x12: "S12 EntityVelocity",
    0x13: "S13 DestroyEntities",
    0x14: "S14 Entity",
    0x15: "S15 EntityRelMove",  # 0x15 to 0x17 are nested classes of S14PacketEntity
    0x16: "S16 EntityLook",
    0x17: "S17 EntityLookMove",
    0x18: "S18 EntityTeleport",
    0x19: "S19 EntityHeadLook",
    0x1A: "S1A EntityStatus",  # the class is called S19PacketEntityStatus
    0x1B: "S1B EntityAttach",
    0x1C: "S1C EntityMetadata",
    0x1D: "S1D EntityEffect",
    0x1E: "S1E RemoveEntityEffect",
    0x1F: "S1F SetExperience",
    0x20: "S20 EntityProperties",
    0x21: "S21 ChunkData",
    0x22: "S22 MultiBlockChange",
    0x23: "S23 BlockChange",
    0x24: "S24 BlockAction",
    0x25: "S25 BlockBreakAnim",
    0x26: "S26 MapChunkBulk",
    0x27: "S27 Explosion",
    0x28: "S28 Effect",
    0x29: "S29 SoundEffect",
    0x2A: "S2A Particles",
    0x2B: "S2B ChangeGameState",
    0x2C: "S2C SpawnGlobalEntity",
    0x2D: "S2D OpenWindow",
    0x2E: "S2E CloseWindow",
    0x2F: "S2F SetSlot",
    0x30: "S30 WindowItems",
    0x31: "S31 WindowProperty",
    0x32: "S32 ConfirmTransaction",
    0x33: "S33 UpdateSign",
    0x34: "S34 Maps",
    0x35: "S35 UpdateTileEntity",
    0x36: "S36 SignEditorOpen",
    0x37: "S37 Statistics",
    0x38: "S38 PlayerListItem",
    0x39: "S39 PlayerAbilities",
    0x3A: "S3A TabComplete",
    0x3B: "S3B ScoreboardObjective",
    0x3C: "S3C UpdateScore",
    0x3D: "S3D DisplayScoreboard",
    0x3E: "S3E Teams",
    0x3F: "S3F CustomPayload",
    0x40: "S40 Disconnect",
    0x41: "S41 ServerDifficulty",
    0x42: "S42 CombatEvent",
    0x43: "S43 Camera",
    0x44: "S44 WorldBorder",
    0x45: "S45 Title",
    0x46: "S46 SetCompressionLevel",
    0x47: "S47 PlayerListHeaderFooter",
    0x48: "S48 ResourcePackSend",
    0x49: "S49 UpdateEntityNBT",
}

# Serverbound: sent by the client, recorded as NET_TX.
SERVERBOUND: dict[int, str] = {
    0x00: "C00 KeepAlive",
    0x01: "C01 ChatMessage",
    0x02: "C02 UseEntity",
    0x03: "C03 Player",
    0x04: "C04 PlayerPosition",  # 0x04 to 0x06 are nested classes of C03PacketPlayer
    0x05: "C05 PlayerLook",
    0x06: "C06 PlayerPosLook",
    0x07: "C07 PlayerDigging",
    0x08: "C08 PlayerBlockPlacement",
    0x09: "C09 HeldItemChange",
    0x0A: "C0A Animation",
    0x0B: "C0B EntityAction",
    0x0C: "C0C Input",
    0x0D: "C0D CloseWindow",
    0x0E: "C0E ClickWindow",
    0x0F: "C0F ConfirmTransaction",
    0x10: "C10 CreativeInventoryAction",
    0x11: "C11 EnchantItem",
    0x12: "C12 UpdateSign",
    0x13: "C13 PlayerAbilities",
    0x14: "C14 TabComplete",
    0x15: "C15 ClientSettings",
    0x16: "C16 ClientStatus",
    0x17: "C17 CustomPayload",
    0x18: "C18 Spectate",
    0x19: "C19 ResourcePackStatus",
}

# Clientbound packets the game handles on the network thread: they never have apply records
# (FORMAT.md section 8).
NETWORK_THREAD_IDS: frozenset[int] = frozenset({0x00, 0x40, 0x46, 0x47, 0x48})

_TABLES: dict[str, dict[int, str]] = {"S": CLIENTBOUND, "C": SERVERBOUND}


def packet_name(direction: str, packet_id: int) -> str:
    """Name of a play packet, e.g. "S12 EntityVelocity"; "S?? 0x7B" for an id without a name.

    direction is the letter the names start with: "S" for clientbound (sent by the server),
    "C" for serverbound.
    """
    table = _TABLES.get(direction)
    if table is None:
        raise ValueError(f"direction must be 'S' or 'C', not {direction!r}")
    name = table.get(packet_id)
    return name if name is not None else f"{direction}?? 0x{packet_id:02X}"


def read_packet_id(data: bytes) -> Optional[int]:
    """The packet id at the start of a protocol frame; None if the frame is empty or ends
    inside the id.

    The id is a protocol VarInt: 7 bits per byte, least significant group first, at most
    5 bytes. Every play-state id is below 0x80 and so takes one byte.
    """
    value = 0
    for i, b in enumerate(data[:5]):
        value |= (b & 0x7F) << (7 * i)
        if b < 0x80:
            return value
    return None
