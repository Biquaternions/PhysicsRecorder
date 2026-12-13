"""One non-trivial payload per record of FORMAT.md sections 9 and 10 and what it must decode to.

Floats are exactly representable as f32 so that they compare equal after the round trip.
"""

from __future__ import annotations

import json
from typing import Any

from . import prc_encoder as enc

INFO = {"username": "Steve", "uuid": "00000000-0000-0000-0000-000000000001",
        "settings": {"fov": 70.0, "keys": {"key.forward": 17, "key.attack": -100}},
        "mods": [{"id": "forge", "version": "11.15"}], "unknown": None}

BLOCK_ARGS = dict(
    entity_id=-3, pos=(1.5, -64.25, 1e300), prev_pos=(1.0, -64.0, 0.0), motion=(-0.0, -0.0784, 0.125),
    yaw=-725.5, pitch=90.0, yaw_head=-720.0, prev_yaw=-724.0, prev_pitch=89.5,
    flags=enc.flag_bits(0, 3, 15) | 1 << 20, fall_distance=2.5, health=19.5, hurt_time=0,
    max_hurt_time=10, hurt_resistant_time=20, jump_ticks=-1, move_forward=0.9375, move_strafing=-0.5)
BLOCK_EXPECTED: dict[str, Any] = dict(
    entityId=-3, posX=1.5, posY=-64.25, posZ=1e300, prevPosX=1.0, prevPosY=-64.0, prevPosZ=0.0,
    motionX=-0.0, motionY=-0.0784, motionZ=0.125, yaw=-725.5, pitch=90.0, yawHead=-720.0,
    prevYaw=-724.0, prevPitch=89.5, flags=["onGround", "sprinting", "dead", "bit20"],
    fallDistance=2.5, health=19.5, hurtTime=0, maxHurtTime=10, hurtResistantTime=20, jumpTicks=-1,
    moveForward=0.9375, moveStrafing=-0.5)


def block(**override: Any) -> bytes:
    return enc.player_state_block(**{**BLOCK_ARGS, **override})


POST_ARGS = dict(
    input_forward=1.0, input_strafe=-1.0, input_flags=enc.flag_bits(0, 2), sprint_toggle_timer=-7,
    sprinting_ticks_left=600, jump_movement_factor=0.0625, land_movement_factor=0.125,
    movement_speed=0.1, knockback_resistance=0.0, food_level=20, step_height=0.5, bb_min_y=-64.25,
    ground_block=1 | 3 << 12, ground_slipperiness=0.5, feet_block=0, head_block=9 | 4 << 12,
    hotbar_slot=8, held_item_id=-1, held_item_damage=-5,
    enchantments=[(16, 5), (-2, -1)], potion_effects=[(1, 1, 1200), (255, -3, 2**40)],
    position_update_ticks=19, last_reported=(1.5, -64.25, 1e300), last_reported_yaw=-725.5,
    last_reported_pitch=90.0, server_flags=enc.flag_bits(0, 1), riding_entity_id=-1)
POST_EXPECTED: dict[str, Any] = dict(
    inputForward=1.0, inputStrafe=-1.0, inputFlags=["jump", "sprintKey"], sprintToggleTimer=-7,
    sprintingTicksLeft=600, jumpMovementFactor=0.0625, landMovementFactor=0.125,
    movementSpeed=0.1, knockbackResistance=0.0, foodLevel=20, stepHeight=0.5, bbMinY=-64.25,
    groundBlock=1 | 3 << 12, groundSlipperiness=0.5, feetBlock=0, headBlock=9 | 4 << 12,
    hotbarSlot=8, heldItemId=-1, heldItemDamage=-5,
    enchantments=[{"id": 16, "level": 5}, {"id": -2, "level": -1}],
    potionEffects=[{"id": 1, "amplifier": 1, "duration": 1200},
                   {"id": 255, "amplifier": -3, "duration": 2**40}],
    positionUpdateTicks=19, lastReportedX=1.5, lastReportedY=-64.25, lastReportedZ=1e300,
    lastReportedYaw=-725.5, lastReportedPitch=90.0, serverFlags=["serverSprintState", "serverSneakState"],
    ridingEntityId=-1)


def post(block_bytes: bytes = b"", **override: Any) -> bytes:
    return enc.player_post_payload(block_bytes or block(), **{**POST_ARGS, **override})


def _other(**kw: Any) -> bytes:
    args: dict[str, Any] = dict(
        entity_id=77, pos=(10.5, 64.0, -3.25), prev_pos=(10.0, 64.0, -3.0), yaw=45.0, pitch=-12.5,
        yaw_head=50.0, target=(10.75, 64.0, -3.5), target_yaw=46.0, target_pitch=-12.0,
        increments_left=3, server_pos=(336, 2048, -104), motion=(0.0, -0.0784, 0.0),
        flags=enc.flag_bits(1, 9) | 1 << 12, hurt_time=4, health=float("inf"), held_item_id=276,
        distance=3.5)
    args.update(kw)
    return enc.other_player_payload(**args)


def _click(**kw: Any) -> bytes:
    args: dict[str, Any] = dict(
        button=1, flags=enc.flag_bits(0, 2) | 1 << 9, left_click_counter=-1, right_click_delay_timer=4,
        hit_type=2, hit_entity_id=-1, block=(-100, 63, 7), block_side=1, hit=(-99.5, 64.0, 7.5),
        eye=(-98.0, 65.625, 6.0), yaw_head=10.0, yaw=11.0, pitch=-30.0, reach=4.5)
    args.update(kw)
    return enc.click_payload(**args)


def _attack(**kw: Any) -> bytes:
    args: dict[str, Any] = dict(
        target_id=1234, target_kind=2, flags=enc.flag_bits(0, 6) | 1 << 9, motion=(0.25, -0.0, -0.25),
        fall_distance=0.5, yaw=90.0, pitch=0.0, held_item_id=267, held_item_damage=0,
        knockback_level=2, fire_aspect_level=0, attack_damage=7.0, enchant_damage=1.25,
        target=(1.0, 2.0, 3.0), target_prev=(1.5, 2.0, 3.5), target_goal=(1.0, 2.0, 3.0),
        target_increments_left=2, target_hurt_time=0, target_hurt_resistant_time=10,
        target_health=20.0, hit=(1.0, 2.5, 3.0), distance=2.875)
    args.update(kw)
    return enc.attack_payload(**args)


# One payload per AUTO_INPUT event and what it decodes to (without "version"). Binary-exact floats.
AUTO_CASES: list[tuple[bytes, dict[str, Any]]] = [
    (enc.auto_run_start_payload(1, 20, 12, 40, 2, 7.5, 2, 1, 812),
     dict(event="RUN_START", runId=1, count=20, cadenceTicks=12, startTicks=40, aimMode="offset",
          aimOffsetDeg=7.5, sprintMode="reset", resetLeadTicks=1, targetId=812)),
    (enc.auto_run_start_payload(300, 1, 1, 0, 0, 0.0, 0, 0, -1),
     dict(event="RUN_START", runId=300, count=1, cadenceTicks=1, startTicks=0, aimMode="keep",
          aimOffsetDeg=0.0, sprintMode="off", resetLeadTicks=0, targetId=-1)),
    (enc.auto_key_payload(1, 7, 1, 3),
     dict(event="KEY", runId=1, binding="sprint", action="pressed", clickIndex=3)),
    (enc.auto_key_payload(2, 8, 2, 1),
     dict(event="KEY", runId=2, binding="attack", action="click", clickIndex=1)),
    (enc.auto_key_payload(2, 1, 0, 21),
     dict(event="KEY", runId=2, binding="forward", action="released", clickIndex=21)),
    (enc.auto_key_payload(2, 7, 3, 4),
     dict(event="KEY", runId=2, binding="sprint", action="returned", clickIndex=4)),
    (enc.auto_aim_payload(1, 812, -90.5, 12.25, 10.0, 0.0),
     dict(event="AIM", runId=1, targetId=812, yaw=-90.5, pitch=12.25, fromYaw=10.0, fromPitch=0.0)),
    (enc.auto_run_end_payload(1, 20, "completed"),
     dict(event="RUN_END", runId=1, clicksDone=20, reason="completed")),
]

# type id -> (payload, expected fields without "version")
CASES: dict[int, tuple[bytes, dict[str, Any]]] = {
    enc.SESSION_INFO: (enc.session_info_payload(json.dumps(INFO)), {"info": INFO}),
    enc.SELF_INFO: (
        enc.self_info_payload(-1, -2**63, 2**63 - 1, "Steéve", 255, -1, 3),
        dict(entityId=-1, uuidMost=-2**63, uuidLeast=2**63 - 1, name="Steéve", gameType="notSet",
             dimension=-1, difficulty=3)),
    enc.WORLD: (enc.world_payload(True, -1), dict(present=True, dimension=-1)),
    enc.ENTITY_JOIN: (enc.entity_join_payload(-300, 5, -6, ""),
                      dict(entityId=-300, uuidMost=5, uuidLeast=-6, name="")),
    enc.TICK_START: (
        enc.tick_payload(enc.flag_bits(1, 2, 3, 4, 5) | 1 << 7, 3, 0.5, 1.0),
        dict(flags=["screenOpen", "hasFocus", "worldPresent", "playerPresent", "windowActive", "bit7"],
             elapsedTicks=3, renderPartialTicks=0.5, timerSpeed=1.0)),
    enc.TICK_END: (
        enc.tick_payload(0, 0, 0.0, 0.25),
        dict(flags=[], elapsedTicks=0, renderPartialTicks=0.0, timerSpeed=0.25)),
    enc.FRAME: (enc.frame_payload(0.75, 2, 144), dict(renderPartialTicks=0.75, elapsedTicks=2, fps=144)),
    enc.PLAYER_PRE: (enc.u8(1) + block(), BLOCK_EXPECTED),
    enc.PLAYER_POST: (post(), {**BLOCK_EXPECTED, **POST_EXPECTED}),
    enc.OTHER_PLAYER: (_other(), dict(
        entityId=77, posX=10.5, posY=64.0, posZ=-3.25, prevPosX=10.0, prevPosY=64.0, prevPosZ=-3.0,
        yaw=45.0, pitch=-12.5, yawHead=50.0, targetX=10.75, targetY=64.0, targetZ=-3.5,
        targetYaw=46.0, targetPitch=-12.0, incrementsLeft=3, serverPosX=336, serverPosY=2048,
        serverPosZ=-104, motionX=0.0, motionY=-0.0784, motionZ=0.0,
        flags=["sprinting", "underCrosshair", "bit12"], hurtTime=4, health=float("inf"),
        heldItemId=276, distance=3.5)),
    enc.PROJECTILE: (
        enc.projectile_payload(-9, 4, (1.0, 2.0, 3.0), (0.5, -0.5, 0.0), -1),
        dict(entityId=-9, kind="enderPearl", posX=1.0, posY=2.0, posZ=3.0, motionX=0.5, motionY=-0.5,
             motionZ=0.0, ownerId=-1)),
    enc.KEY: (
        enc.key_payload(320, True, False, 65, -5, 14),
        dict(keyCode=320, pressed=True, repeat=False, character=65, eventNanos=-5, binding="hotbar2")),
    enc.MOUSE_BUTTON: (
        enc.mouse_button_payload(-1, False, -120, 2**62, 99),
        dict(button=-1, pressed=False, dwheel=-120, eventNanos=2**62, binding=99)),
    enc.LOOK_DELTA: (enc.look_delta_payload(-4, 7, -181.5, 12.25),
                     dict(dx=-4, dy=7, yaw=-181.5, pitch=12.25)),
    enc.CLICK: (_click(), dict(
        button="right", flags=["actedOn", "extendedReach", "bit9"], leftClickCounter=-1,
        rightClickDelayTimer=4, hitType="block", hitEntityId=-1, blockX=-100, blockY=63, blockZ=7,
        blockSide=1, hitX=-99.5, hitY=64.0, hitZ=7.5, eyeX=-98.0, eyeY=65.625, eyeZ=6.0,
        yawHead=10.0, yaw=11.0, pitch=-30.0, reach=4.5)),
    enc.ATTACK: (_attack(), dict(
        targetId=1234, targetKind="livingOther", flags=["sprinting", "criticalConditions", "bit9"],
        motionX=0.25, motionY=-0.0, motionZ=-0.25, fallDistance=0.5, yaw=90.0, pitch=0.0,
        heldItemId=267, heldItemDamage=0, knockbackLevel=2, fireAspectLevel=0, attackDamage=7.0,
        enchantDamage=1.25, targetX=1.0, targetY=2.0, targetZ=3.0, targetPrevX=1.5, targetPrevY=2.0,
        targetPrevZ=3.5, targetGoalX=1.0, targetGoalY=2.0, targetGoalZ=3.0, targetIncrementsLeft=2,
        targetHurtTime=0, targetHurtResistantTime=10, targetHealth=20.0, hitX=1.0, hitY=2.5,
        hitZ=3.0, distance=2.875)),
    enc.AUTO_INPUT: AUTO_CASES[0],
    enc.ATTACK_RESULT: (
        enc.attack_result_payload(-8, (0.0, 0.0, 0.0), 1),
        dict(targetId=-8, motionX=0.0, motionY=0.0, motionZ=0.0, flags=["sprinting"])),
}
