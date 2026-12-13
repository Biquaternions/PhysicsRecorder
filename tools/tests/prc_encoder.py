"""Test-only .prc encoder, written from docs/FORMAT.md.

Deliberately shares no code with tools/prc: an error in the reader must not be mirrored here.
"""

from __future__ import annotations

import struct
import zlib
from typing import Iterable, NamedTuple, Optional, Sequence

MAGIC = b"PRC1"
FLAG_COMPRESSED = 1


class F(NamedTuple):
    """One frame as the tests describe it: absolute time, raw payload."""
    type_id: int
    seq: int
    t_ns: int
    tick: int
    frame: int
    payload: bytes


def uvarint(value: int) -> bytes:
    if not 0 <= value < 1 << 64:
        raise ValueError(f"uvarint out of range: {value}")
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def svarint(value: int) -> bytes:
    if not -(1 << 63) <= value < 1 << 63:
        raise ValueError(f"svarint out of range: {value}")
    # (v << 1) ^ (v >> 63) on a 64-bit value
    return uvarint(((value << 1) ^ (value >> 63)) & ((1 << 64) - 1))


def bytes_(data: bytes) -> bytes:
    return uvarint(len(data)) + data


def str_(text: str) -> bytes:
    return bytes_(text.encode("utf-8"))


def i64(value: int) -> bytes:
    return struct.pack("<q", value)


def file_header(header_json: str, compressed: bool = False, *, magic: bytes = MAGIC,
                version: int = 1, flags: Optional[int] = None) -> bytes:
    if flags is None:
        flags = FLAG_COMPRESSED if compressed else 0
    return magic + struct.pack("<HH", version, flags) + str_(header_json)


def frame_bytes(type_id: int, seq: int, dt_ns: int, tick: int, frame: int, payload: bytes) -> bytes:
    body = bytes([type_id]) + uvarint(seq) + svarint(dt_ns) + uvarint(tick) + uvarint(frame) + payload
    return uvarint(len(body)) + body


def encode_frames(frames: Iterable[F]) -> list[bytes]:
    """Encodes each frame separately; dtNanos is taken against the previous frame (0 at first)."""
    out = []
    prev_t = 0
    for f in frames:
        out.append(frame_bytes(f.type_id, f.seq, f.t_ns - prev_t, f.tick, f.frame, f.payload))
        prev_t = f.t_ns
    return out


def deflate_body(encoded_frames: Sequence[bytes], *, sync_flush_after: Iterable[int] = (),
                 finish: bool = True, level: int = 6) -> tuple[bytes, dict[int, int]]:
    """Wraps the frames in one zlib stream.

    sync_flush_after: indexes of frames after which a sync flush is done.
    finish=False omits the final block and the trailer, like a writer that was killed.
    Returns the stream and, per flushed frame index, the stream length right after that flush.
    """
    flush_after = set(sync_flush_after)
    compressor = zlib.compressobj(level)
    out = bytearray()
    flushed_at: dict[int, int] = {}
    for i, data in enumerate(encoded_frames):
        out += compressor.compress(data)
        if i in flush_after:
            out += compressor.flush(zlib.Z_SYNC_FLUSH)
            flushed_at[i] = len(out)
    if finish:
        out += compressor.flush(zlib.Z_FINISH)
    return bytes(out), flushed_at


def build_file(header_json: str, frames: Iterable[F], *, compressed: bool = False,
               sync_flush_after: Iterable[int] = (), finish: bool = True) -> bytes:
    encoded = encode_frames(frames)
    head = file_header(header_json, compressed)
    if not compressed:
        return head + b"".join(encoded)
    body, _ = deflate_body(encoded, sync_flush_after=sync_flush_after, finish=finish)
    return head + body


# Payloads of the record types FORMAT.md defines so far.

def stats_payload(queue_depth: int, max_queue_depth: int, dropped_records: int, dropped_bytes: int,
                  records_written: int, bytes_written: int, oldest_age_nanos: int) -> bytes:
    return b"".join(uvarint(v) for v in (
        queue_depth, max_queue_depth, dropped_records, dropped_bytes,
        records_written, bytes_written, oldest_age_nanos))


def end_payload(reason: str, records_written: int, dropped_records: int) -> bytes:
    return str_(reason) + uvarint(records_written) + uvarint(dropped_records)


# Packet records (FORMAT.md section 8). `data` is the protocol frame: packet id, then the body.

NET_RX, NET_TX, PKT_APPLY_BEGIN, PKT_APPLY_END = 0x50, 0x51, 0x53, 0x54
FLAG_CUT, FLAG_WITHHELD = 0x01, 0x02
THREAD_CLIENT, THREAD_NETWORK, THREAD_OTHER = 0, 1, 2


def net_rx_payload(data: bytes, *, flags: int = 0, original_length: Optional[int] = None) -> bytes:
    """original_length defaults to the length of data, as for a packet that was not cut."""
    if original_length is None:
        original_length = len(data)
    return bytes([flags]) + uvarint(original_length) + bytes_(data)


def net_tx_payload(data: bytes, *, thread: int = THREAD_CLIENT, flags: int = 0,
                   original_length: Optional[int] = None) -> bytes:
    if original_length is None:
        original_length = len(data)
    return bytes([flags, thread]) + uvarint(original_length) + bytes_(data)


def apply_payload(rx_seq: int) -> bytes:
    """Payload of PKT_APPLY_BEGIN and of PKT_APPLY_END."""
    return uvarint(rx_seq)


# Records of FORMAT.md sections 9 and 10. Every builder takes the fields by their FORMAT.md name
# and writes them in the order of the layout there; `version` defaults to 1. A builder does not
# check values, so that a test can write what the writer must never write.

SESSION_INFO, SELF_INFO, WORLD, FRAME, TICK_START, TICK_END = 0x16, 0x10, 0x11, 0x20, 0x21, 0x22
PLAYER_PRE, PLAYER_POST, OTHER_PLAYER, PROJECTILE, ENTITY_JOIN = 0x30, 0x31, 0x32, 0x33, 0x34
KEY, MOUSE_BUTTON, LOOK_DELTA, CLICK, ATTACK, ATTACK_RESULT = 0x40, 0x41, 0x42, 0x43, 0x44, 0x45


def u8(value: int) -> bytes:
    return bytes([value])


def u16(value: int) -> bytes:
    return struct.pack("<H", value)


def f32(value: float) -> bytes:
    return struct.pack("<f", value)


def f64(value: float) -> bytes:
    return struct.pack("<d", value)


def bool_(value: bool) -> bytes:
    return b"\x01" if value else b"\x00"


def flag_bits(*bits: int) -> int:
    """The value of a flag set with these bit numbers set."""
    value = 0
    for bit in bits:
        value |= 1 << bit
    return value


def _f64s(*values: float) -> bytes:
    return b"".join(f64(v) for v in values)


def session_info_payload(json_text: str, *, version: int = 1) -> bytes:
    return u8(version) + str_(json_text)


def self_info_payload(entity_id: int, uuid_most: int, uuid_least: int, name: str, game_type: int,
                      dimension: int, difficulty: int, *, version: int = 1) -> bytes:
    return (u8(version) + svarint(entity_id) + i64(uuid_most) + i64(uuid_least) + str_(name)
            + u8(game_type) + svarint(dimension) + u8(difficulty))


def world_payload(present: bool, dimension: int, *, version: int = 1) -> bytes:
    return u8(version) + bool_(present) + svarint(dimension)


def entity_join_payload(entity_id: int, uuid_most: int, uuid_least: int, name: str,
                        *, version: int = 1) -> bytes:
    return u8(version) + svarint(entity_id) + i64(uuid_most) + i64(uuid_least) + str_(name)


def tick_payload(flags: int, elapsed_ticks: int, render_partial_ticks: float, timer_speed: float,
                 *, version: int = 1) -> bytes:
    """Payload of TICK_START and of TICK_END."""
    return (u8(version) + uvarint(flags) + uvarint(elapsed_ticks) + f32(render_partial_ticks)
            + f32(timer_speed))


def frame_payload(render_partial_ticks: float, elapsed_ticks: int, fps: int, *, version: int = 1) -> bytes:
    return u8(version) + f32(render_partial_ticks) + uvarint(elapsed_ticks) + uvarint(fps)


def player_state_block(entity_id: int, pos: Sequence[float], prev_pos: Sequence[float],
                       motion: Sequence[float], yaw: float, pitch: float, yaw_head: float,
                       prev_yaw: float, prev_pitch: float, flags: int, fall_distance: float,
                       health: float, hurt_time: int, max_hurt_time: int, hurt_resistant_time: int,
                       jump_ticks: int, move_forward: float, move_strafing: float) -> bytes:
    return (svarint(entity_id) + _f64s(*pos) + _f64s(*prev_pos) + _f64s(*motion)
            + f32(yaw) + f32(pitch) + f32(yaw_head) + f32(prev_yaw) + f32(prev_pitch)
            + uvarint(flags) + f32(fall_distance) + f32(health) + uvarint(hurt_time)
            + uvarint(max_hurt_time) + uvarint(hurt_resistant_time) + svarint(jump_ticks)
            + f32(move_forward) + f32(move_strafing))


def player_pre_payload(*block_args, version: int = 1, **block_kw) -> bytes:
    """The arguments are those of player_state_block."""
    return u8(version) + player_state_block(*block_args, **block_kw)


def player_post_payload(block: bytes, input_forward: float, input_strafe: float, input_flags: int,
                        sprint_toggle_timer: int, sprinting_ticks_left: int,
                        jump_movement_factor: float, land_movement_factor: float,
                        movement_speed: float, knockback_resistance: float, food_level: int,
                        step_height: float, bb_min_y: float, ground_block: int,
                        ground_slipperiness: float, feet_block: int, head_block: int,
                        hotbar_slot: int, held_item_id: int, held_item_damage: int,
                        enchantments: Sequence[tuple[int, int]],
                        potion_effects: Sequence[tuple[int, int, int]],
                        position_update_ticks: int, last_reported: Sequence[float],
                        last_reported_yaw: float, last_reported_pitch: float, server_flags: int,
                        riding_entity_id: int, *, version: int = 1) -> bytes:
    """`block` is the result of player_state_block; enchantments are (id, level), effects
    (id, amplifier, duration)."""
    out = bytearray(u8(version) + block)
    out += f32(input_forward) + f32(input_strafe) + uvarint(input_flags)
    out += svarint(sprint_toggle_timer) + svarint(sprinting_ticks_left)
    out += f32(jump_movement_factor) + f32(land_movement_factor)
    out += f64(movement_speed) + f64(knockback_resistance) + svarint(food_level)
    out += f32(step_height) + f64(bb_min_y)
    out += uvarint(ground_block) + f32(ground_slipperiness) + uvarint(feet_block) + uvarint(head_block)
    out += u8(hotbar_slot) + svarint(held_item_id) + svarint(held_item_damage)
    out += uvarint(len(enchantments))
    for ench_id, level in enchantments:
        out += svarint(ench_id) + svarint(level)
    out += uvarint(len(potion_effects))
    for effect_id, amplifier, duration in potion_effects:
        out += u8(effect_id) + svarint(amplifier) + uvarint(duration)
    out += svarint(position_update_ticks) + _f64s(*last_reported)
    out += f32(last_reported_yaw) + f32(last_reported_pitch)
    out += uvarint(server_flags) + svarint(riding_entity_id)
    return bytes(out)


def other_player_payload(entity_id: int, pos: Sequence[float], prev_pos: Sequence[float],
                         yaw: float, pitch: float, yaw_head: float, target: Sequence[float],
                         target_yaw: float, target_pitch: float, increments_left: int,
                         server_pos: Sequence[int], motion: Sequence[float], flags: int,
                         hurt_time: int, health: float, held_item_id: int, distance: float,
                         *, version: int = 1) -> bytes:
    return (u8(version) + svarint(entity_id) + _f64s(*pos) + _f64s(*prev_pos)
            + f32(yaw) + f32(pitch) + f32(yaw_head) + _f64s(*target)
            + f32(target_yaw) + f32(target_pitch) + uvarint(increments_left)
            + b"".join(svarint(v) for v in server_pos) + _f64s(*motion) + uvarint(flags)
            + uvarint(hurt_time) + f32(health) + svarint(held_item_id) + f32(distance))


def projectile_payload(entity_id: int, kind: int, pos: Sequence[float], motion: Sequence[float],
                       owner_id: int, *, version: int = 1) -> bytes:
    return (u8(version) + svarint(entity_id) + u8(kind) + _f64s(*pos) + _f64s(*motion)
            + svarint(owner_id))


def key_payload(key_code: int, pressed: bool, repeat: bool, character: int, event_nanos: int,
                binding: int, *, version: int = 1) -> bytes:
    return (u8(version) + svarint(key_code) + bool_(pressed) + bool_(repeat) + u16(character)
            + i64(event_nanos) + u8(binding))


def mouse_button_payload(button: int, pressed: bool, dwheel: int, event_nanos: int, binding: int,
                         *, version: int = 1) -> bytes:
    return (u8(version) + svarint(button) + bool_(pressed) + svarint(dwheel) + i64(event_nanos)
            + u8(binding))


def look_delta_payload(dx: int, dy: int, yaw: float, pitch: float, *, version: int = 1) -> bytes:
    return u8(version) + svarint(dx) + svarint(dy) + f32(yaw) + f32(pitch)


def click_payload(button: int, flags: int, left_click_counter: int, right_click_delay_timer: int,
                  hit_type: int, hit_entity_id: int, block: Sequence[int], block_side: int,
                  hit: Sequence[float], eye: Sequence[float], yaw_head: float, yaw: float,
                  pitch: float, reach: float, *, version: int = 1) -> bytes:
    return (u8(version) + u8(button) + uvarint(flags) + svarint(left_click_counter)
            + svarint(right_click_delay_timer) + u8(hit_type) + svarint(hit_entity_id)
            + b"".join(svarint(v) for v in block) + u8(block_side) + _f64s(*hit) + _f64s(*eye)
            + f32(yaw_head) + f32(yaw) + f32(pitch) + f32(reach))


def attack_payload(target_id: int, target_kind: int, flags: int, motion: Sequence[float],
                   fall_distance: float, yaw: float, pitch: float, held_item_id: int,
                   held_item_damage: int, knockback_level: int, fire_aspect_level: int,
                   attack_damage: float, enchant_damage: float, target: Sequence[float],
                   target_prev: Sequence[float], target_goal: Sequence[float],
                   target_increments_left: int, target_hurt_time: int,
                   target_hurt_resistant_time: int, target_health: float, hit: Sequence[float],
                   distance: float, *, version: int = 1) -> bytes:
    return (u8(version) + svarint(target_id) + u8(target_kind) + uvarint(flags) + _f64s(*motion)
            + f32(fall_distance) + f32(yaw) + f32(pitch) + svarint(held_item_id)
            + svarint(held_item_damage) + svarint(knockback_level) + svarint(fire_aspect_level)
            + f32(attack_damage) + f32(enchant_damage) + _f64s(*target) + _f64s(*target_prev)
            + _f64s(*target_goal) + uvarint(target_increments_left) + uvarint(target_hurt_time)
            + uvarint(target_hurt_resistant_time) + f32(target_health) + _f64s(*hit)
            + f64(distance))


def attack_result_payload(target_id: int, motion: Sequence[float], flags: int,
                          *, version: int = 1) -> bytes:
    return u8(version) + svarint(target_id) + _f64s(*motion) + uvarint(flags)


# AUTO_INPUT (FORMAT.md section 7): version, event, runId, then the event's fields.

AUTO_INPUT = 0x15
AUTO_RUN_START, AUTO_KEY, AUTO_AIM, AUTO_RUN_END = 0, 1, 2, 3


def auto_input_payload(event: int, run_id: int, fields: bytes = b"", *, version: int = 1) -> bytes:
    """Any event, with the event-specific part given as bytes (also for an unknown event)."""
    return u8(version) + u8(event) + uvarint(run_id) + fields


def auto_run_start_payload(run_id: int, count: int, cadence_ticks: int, start_ticks: int,
                           aim_mode: int, aim_offset_deg: float, sprint_mode: int,
                           reset_lead_ticks: int, target_id: int, *, version: int = 1) -> bytes:
    return auto_input_payload(AUTO_RUN_START, run_id, (
        uvarint(count) + uvarint(cadence_ticks) + uvarint(start_ticks) + u8(aim_mode)
        + f32(aim_offset_deg) + u8(sprint_mode) + uvarint(reset_lead_ticks) + svarint(target_id)),
        version=version)


def auto_key_payload(run_id: int, binding: int, action: int, click_index: int,
                     *, version: int = 1) -> bytes:
    return auto_input_payload(AUTO_KEY, run_id, u8(binding) + u8(action) + uvarint(click_index),
                              version=version)


def auto_aim_payload(run_id: int, target_id: int, yaw: float, pitch: float, from_yaw: float,
                     from_pitch: float, *, version: int = 1) -> bytes:
    return auto_input_payload(AUTO_AIM, run_id, svarint(target_id) + f32(yaw) + f32(pitch)
                              + f32(from_yaw) + f32(from_pitch), version=version)


def auto_run_end_payload(run_id: int, clicks_done: int, reason: str, *, version: int = 1) -> bytes:
    return auto_input_payload(AUTO_RUN_END, run_id, uvarint(clicks_done) + str_(reason),
                              version=version)


# Golden content, shared with the Java tests.

STATS, END, MARKER, SCENARIO, CLOCK = 0x01, 0x02, 0x12, 0x13, 0x14

GOLDEN_HEADER = ('{"recordingId":"00000000-0000-4000-8000-000000000001",'
                 '"createdUnixMs":1700000000000,"modVersion":"golden","recordSchema":1,'
                 '"startReason":"rotated",'
                 '"previousRecordingId":"00000000-0000-4000-8000-000000000000"}')

GOLDEN_FRAMES: tuple[F, ...] = (
    F(MARKER, 1, 1000, 0, 0, str_("start")),
    F(CLOCK, 2, 2500, 0, 1, i64(1700000000123)),
    F(SCENARIO, 3, 2400, 1, 1, str_("scenario-1 ünï")),
    F(0x7E, 5, 1_000_000_000, 20, 300, bytes([0x00, 0x01, 0x02, 0xFF])),
    F(STATS, 5, 1_000_000_500, 20, 300, stats_payload(3, 17, 1, 12, 4, 77, 123456)),
    F(AUTO_INPUT, 6, 2_000_000_000, 21, 310, auto_run_start_payload(1, 2, 12, 20, 1, 0.0, 2, 2, 300)),
    F(AUTO_INPUT, 7, 2_000_000_100, 21, 310, auto_key_payload(1, 1, 0, 1)),
    F(AUTO_INPUT, 8, 2_000_000_200, 21, 310, auto_key_payload(1, 7, 1, 1)),
    F(AUTO_INPUT, 9, 2_000_000_300, 22, 311, auto_aim_payload(1, 300, -90.5, 12.25, 720.0, -1.5)),
    F(AUTO_INPUT, 10, 3_000_000_000, 41, 600, auto_key_payload(1, 8, 2, 1)),
    F(AUTO_INPUT, 11, 4_000_000_000, 54, 800, auto_run_end_payload(1, 2, "recording stopped")),
    F(MARKER, 12, 5_000_000_000, 100, 6000, str_("")),
    F(END, 12, 5_000_000_100, 100, 6000, end_payload("stopped", 11, 1)),
)

# What decode_payload must return for each golden frame (None: no decoder for the type).
GOLDEN_DECODED: tuple[Optional[dict], ...] = (
    {"text": "start"},
    {"unixMs": 1700000000123},
    {"name": "scenario-1 ünï"},
    None,
    {"queueDepth": 3, "maxQueueDepth": 17, "droppedRecords": 1, "droppedBytes": 12,
     "recordsWritten": 4, "bytesWritten": 77, "oldestAgeNanos": 123456},
    {"version": 1, "event": "RUN_START", "runId": 1, "count": 2, "cadenceTicks": 12,
     "startTicks": 20, "aimMode": "lock", "aimOffsetDeg": 0.0, "sprintMode": "reset",
     "resetLeadTicks": 2, "targetId": 300},
    {"version": 1, "event": "KEY", "runId": 1, "binding": "forward", "action": "released",
     "clickIndex": 1},
    {"version": 1, "event": "KEY", "runId": 1, "binding": "sprint", "action": "pressed",
     "clickIndex": 1},
    {"version": 1, "event": "AIM", "runId": 1, "targetId": 300, "yaw": -90.5, "pitch": 12.25,
     "fromYaw": 720.0, "fromPitch": -1.5},
    {"version": 1, "event": "KEY", "runId": 1, "binding": "attack", "action": "click",
     "clickIndex": 1},
    {"version": 1, "event": "RUN_END", "runId": 1, "clicksDone": 2,
     "reason": "recording stopped"},
    {"text": ""},
    {"reason": "stopped", "recordsWritten": 11, "droppedRecords": 1},
)


def golden_plain() -> bytes:
    return build_file(GOLDEN_HEADER, GOLDEN_FRAMES)


def golden_deflate() -> bytes:
    return build_file(GOLDEN_HEADER, GOLDEN_FRAMES, compressed=True)
