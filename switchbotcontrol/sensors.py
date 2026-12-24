"""Cheap readings about the device itself and the network."""
import asyncio
import os
import socket
import struct
import time
from pathlib import Path

THERMAL = Path("/sys/class/thermal")


def uptime():
    """Seconds since the device (not this program) booted."""
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return time.monotonic()


def boot_id():
    """Changes on every boot. Falls back to the boot time, rounded."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return str(round(time.time() - uptime(), -1))


def cpu_temperature():
    """Degrees Celsius of the hottest CPU zone, or None if there is no sensor."""
    best = None
    try:
        zones = list(THERMAL.glob("thermal_zone*/temp"))
    except OSError:
        return None
    for zone in zones:
        try:
            value = int(zone.read_text().strip()) / 1000
        except (OSError, ValueError):
            continue
        if -40 < value < 150 and (best is None or value > best):
            best = value
    return None if best is None else round(best, 1)


def _checksum(data):
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def _echo_request(ident, seq):
    header = struct.pack("!BBHHH", 8, 0, 0, ident, seq)
    payload = b"switchbotcontrol"
    return struct.pack("!BBHHH", 8, 0, _checksum(header + payload), ident, seq) + payload


async def _ping(ip, timeout):
    """One ICMP echo. Uses an unprivileged ICMP socket where the kernel allows
    it, else a raw socket (needs root or CAP_NET_RAW)."""
    loop = asyncio.get_running_loop()
    ident = os.getpid() & 0xFFFF
    seq = int(time.monotonic() * 1000) & 0xFFFF
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
        raw = False
    except (PermissionError, OSError):
        sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        raw = True
    with sock:
        sock.setblocking(False)
        sock.sendto(_echo_request(ident, seq), (ip, 0))  # one small packet: never blocks
        deadline = loop.time() + timeout
        while True:
            left = deadline - loop.time()
            if left <= 0:
                return False
            try:
                data = await asyncio.wait_for(loop.sock_recv(sock, 1024), left)
            except asyncio.TimeoutError:
                return False
            if raw:  # raw sockets also see the IP header and every other ping
                if len(data) < 28 or socket.inet_ntoa(data[12:16]) != ip:
                    continue
                data = data[(data[0] & 0x0F) * 4:]
                if len(data) < 8:
                    continue
                kind, _, _, rid, rseq = struct.unpack("!BBHHH", data[:8])
                if kind == 0 and rid == ident and rseq == seq:
                    return True
            elif len(data) >= 8 and data[0] == 0:  # the kernel already matched the id
                return True


async def reachable(host, port=0, timeout=1.5):
    """True if host answers a ping (port 0) or accepts a TCP connection on port."""
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(host, port or None, family=socket.AF_INET, type=socket.SOCK_STREAM), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    ip = infos[0][4][0]
    if not port:
        try:
            return await _ping(ip, timeout)
        except PermissionError:
            raise  # the caller tells the user to give a port instead
        except OSError:
            return False
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
    except ConnectionRefusedError:
        return True  # something at that address answered, so it is on
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True
