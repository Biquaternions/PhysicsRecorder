#!/usr/bin/env python3
"""Minimal protocol-47 (1.8) bot for the local offline-mode test server.

Joins as NAME, answers keep-alives and teleports, faces the target player, and runs a scripted
attack sequence. Usage: bot.py HOST PORT NAME TARGET_NAME
The attack script starts when the file named by $BOT_GO_FILE exists (never, if it is never created).
With $BOT_KEEP_DISTANCE (blocks) set, the bot backs away from the target whenever it comes closer
than that horizontally (at most 0.5 blocks per tick, along the line between them), so an attacker
that drifts forward keeps a constant distance; it never moves toward the target.
Prints one line per action; exits after the script or on disconnect.
"""
import math
import os
import socket
import struct
import sys
import threading
import time
import zlib


def varint(v):
    v &= 0xFFFFFFFF
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def string(s):
    b = s.encode("utf-8")
    return varint(len(b)) + b


def read_varint(buf, pos):
    value = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if b < 0x80:
            break
        shift += 7
    if value & 0x80000000:
        value -= 1 << 32
    return value, pos


class Bot:
    def __init__(self, host, port, name, target):
        self.sock = socket.create_connection((host, port))
        self.name, self.target = name, target
        self.threshold = -1
        self.lock = threading.Lock()
        self.rbuf = b""
        self.eid = None
        self.pos = None          # own position (x, y, z)
        self.yaw = 0.0
        self.players = {}        # uuid hex -> name, from S38
        self.entities = {}       # eid -> (uuid hex, x, y, z)
        self.target_eid = None
        self.alive = True

    # Framing --------------------------------------------------------------------------------
    def send(self, packet_id, body=b""):
        data = varint(packet_id) + body
        if self.threshold >= 0:
            if len(data) >= self.threshold:
                data = varint(len(data)) + zlib.compress(data)
            else:
                data = varint(0) + data
        with self.lock:
            self.sock.sendall(varint(len(data)) + data)

    def recv_packet(self):
        while True:
            try:
                length, pos = read_varint(self.rbuf, 0)
                if len(self.rbuf) >= pos + length:
                    frame = self.rbuf[pos:pos + length]
                    self.rbuf = self.rbuf[pos + length:]
                    break
            except IndexError:
                pass
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("disconnected")
            self.rbuf += chunk
        if self.threshold >= 0:
            data_len, p = read_varint(frame, 0)
            frame = zlib.decompress(frame[p:]) if data_len else frame[p:]
        pid, p = read_varint(frame, 0)
        return pid, frame[p:]

    # Login ----------------------------------------------------------------------------------
    def login(self, host, port):
        self.send(0x00, varint(47) + string(host) + struct.pack(">H", port) + varint(2))
        self.send(0x00, string(self.name))
        while True:
            pid, body = self.recv_packet()
            if pid == 0x03:
                self.threshold, _ = read_varint(body, 0)
            elif pid == 0x02:
                print("bot: logged in", flush=True)
                return
            elif pid == 0x00:
                raise RuntimeError("login refused: %r" % body)

    # Play -----------------------------------------------------------------------------------
    def reader(self):
        try:
            while self.alive:
                pid, body = self.recv_packet()
                self.handle(pid, body)
        except Exception as e:  # noqa: BLE001
            print("bot: reader ended: %s" % e, flush=True)
            self.alive = False

    def handle(self, pid, body):
        if pid == 0x00:      # KeepAlive
            kid, _ = read_varint(body, 0)
            self.send(0x00, varint(kid))
        elif pid == 0x01:    # JoinGame
            self.eid = struct.unpack_from(">i", body, 0)[0]
            print("bot: entity id %d" % self.eid, flush=True)
        elif pid == 0x08:    # PlayerPosLook: absolute in practice
            x, y, z, yaw, pitch = struct.unpack_from(">dddff", body, 0)
            self.pos = (x, y, z)
            self.yaw = yaw
            self.send(0x06, struct.pack(">dddff?", x, y, z, yaw, pitch, True))
        elif pid == 0x38:    # PlayerListItem
            action, p = read_varint(body, 0)
            count, p = read_varint(body, p)
            if action == 0:
                for _ in range(count):
                    uuid = body[p:p + 16].hex()
                    p += 16
                    n, p = read_varint(body, p)
                    name = body[p:p + n].decode()
                    p += n
                    self.players[uuid] = name
                    props, p = read_varint(body, p)
                    for _ in range(props):
                        for _ in range(2):
                            n, p = read_varint(body, p)
                            p += n
                        signed = body[p]
                        p += 1
                        if signed:
                            n, p = read_varint(body, p)
                            p += n
                    gm, p = read_varint(body, p)
                    ping, p = read_varint(body, p)
                    has_display = body[p]
                    p += 1
                    if has_display:
                        n, p = read_varint(body, p)
                        p += n
        elif pid == 0x0C:    # SpawnPlayer
            eid, p = read_varint(body, 0)
            uuid = body[p:p + 16].hex()
            x, y, z = struct.unpack_from(">iii", body, p + 16)
            self.entities[eid] = [uuid, x / 32.0, y / 32.0, z / 32.0]
            if self.players.get(uuid) == self.target:
                self.target_eid = eid
                print("bot: target %s is entity %d" % (self.target, eid), flush=True)
        elif pid == 0x18:    # EntityTeleport
            eid, p = read_varint(body, 0)
            if eid in self.entities:
                x, y, z = struct.unpack_from(">iii", body, p)
                self.entities[eid][1:4] = [x / 32.0, y / 32.0, z / 32.0]
        elif pid in (0x15, 0x17):  # RelMove, LookMove
            eid, p = read_varint(body, 0)
            if eid in self.entities:
                dx, dy, dz = struct.unpack_from(">bbb", body, p)
                e = self.entities[eid]
                e[1] += dx / 32.0
                e[2] += dy / 32.0
                e[3] += dz / 32.0
        elif pid == 0x06:    # UpdateHealth: respawn when dead
            health = struct.unpack_from(">f", body, 0)[0]
            if health <= 0:
                self.send(0x16, varint(0))
                print("bot: died, respawning", flush=True)
        elif pid == 0x40:
            print("bot: kicked: %r" % body, flush=True)
            self.alive = False

    def ticker(self):
        """Sends a position packet every tick, as a real client does."""
        keep = float(os.environ.get("BOT_KEEP_DISTANCE") or 0)
        while self.alive:
            if self.pos is not None:
                if keep > 0:
                    self.keep_away(keep)
                x, y, z = self.pos
                self.send(0x06, struct.pack(">dddff?", x, y, z, self.yaw, 0.0, True))
            time.sleep(0.05)

    def keep_away(self, keep):
        e = self.entities.get(self.target_eid)
        if e is None:
            return
        x, y, z = self.pos
        dx, dz = x - e[1], z - e[3]
        d = math.hypot(dx, dz)
        if 1e-6 < d < keep:
            step = min(keep - d, 0.5)
            self.pos = (x + dx / d * step, y, z + dz / d * step)

    def face_target(self):
        e = self.entities.get(self.target_eid)
        if e is None or self.pos is None:
            return False
        dx, dz = e[1] - self.pos[0], e[3] - self.pos[2]
        self.yaw = math.degrees(math.atan2(-dx, dz))
        return True

    def attack(self, sprint):
        if self.target_eid is None or not self.face_target():
            print("bot: no target to attack", flush=True)
            return
        time.sleep(0.1)  # let a position packet with the new yaw go out first
        self.send(0x0A)                                       # swing
        self.send(0x02, varint(self.target_eid) + varint(1))  # attack
        print("bot: attacked %d sprint=%s yaw=%.2f" % (self.target_eid, sprint, self.yaw),
              flush=True)


def main():
    host, port, name, target = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    bot = Bot(host, port, name, target)
    bot.login(host, port)
    threading.Thread(target=bot.reader, daemon=True).start()
    threading.Thread(target=bot.ticker, daemon=True).start()
    deadline = time.time() + 30
    while bot.alive and (bot.target_eid is None or bot.pos is None):
        if time.time() > deadline:
            print("bot: target not seen", flush=True)
            return
        time.sleep(0.1)
    print("bot: ready", flush=True)
    # Wait for the go signal: a file the test script creates after placing the players.
    while bot.alive and not _go():
        time.sleep(0.1)
    script = [(False, 1.0), (False, 1.0), (True, 1.0), (True, 1.0), (True, 1.0)]
    for sprint, pause in script:
        if not bot.alive:
            break
        if sprint:
            bot.send(0x0B, varint(bot.eid) + varint(3) + varint(0))  # START_SPRINTING
            time.sleep(0.1)
        bot.attack(sprint)
        time.sleep(pause)
    print("bot: script done", flush=True)
    while bot.alive:
        time.sleep(0.2)


def _go():
    return os.path.exists(os.environ.get("BOT_GO_FILE", "bot-go"))


if __name__ == "__main__":
    main()
