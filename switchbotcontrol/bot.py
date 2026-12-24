#!/usr/bin/env python3
"""Control a SwitchBot Bot over Bluetooth LE. No hub, cloud or account needed.

    python -m switchbotcontrol.bot scan
    python -m switchbotcontrol.bot press AA:BB:CC:DD:EE:FF
    python -m switchbotcontrol.bot on|off|down|up|info AA:BB:CC:DD:EE:FF
    python -m switchbotcontrol.bot hold AA:BB:CC:DD:EE:FF 3   # each press now holds 3 s

"hold" only changes the setting; use "press" afterwards to move the arm.

If a password is set on the Bot in the SwitchBot app, put it in the
SWITCHBOT_PASSWORD environment variable.

bleak is imported on first use, so this module (and the packet code) loads
even on machines without Bluetooth.
"""
import argparse
import asyncio
import functools
import os
import sys
import zlib

WRITE_UUID = "cba20002-224d-11e6-9fb8-0002a5d5c51b"
NOTIFY_UUID = "cba20003-224d-11e6-9fb8-0002a5d5c51b"

# Service data UUIDs: new firmware, then old firmware (before v6.4)
SERVICE_DATA_UUIDS = (
    "0000fd3d-0000-1000-8000-00805f9b34fb",
    "00000d00-0000-1000-8000-00805f9b34fb",
    "0000000d-0000-1000-8000-00805f9b34fb",
)

# name: (command number, payload)
COMMANDS = {
    "press": (1, b"\x00"),
    "on": (1, b"\x01"),
    "off": (1, b"\x02"),
    "down": (1, b"\x03"),
    "up": (1, b"\x04"),
    "info": (2, b""),
    "hold": (15, b"\x08"),  # followed by the number of seconds
}
MOVES = ("press", "on", "off", "down", "up")

ERRORS = {
    2: "error while executing",
    3: "Bot is busy, try again in a moment",
    4: "protocol version not supported",
    5: "command not supported in the Bot's current mode",
    6: "battery too low",
    7: "Bot has a password: set it in the Bot settings",
    8: "Bot has no password: remove it from the Bot settings",
    9: "wrong password",
}


class BotError(Exception):
    pass


class _NotConnected(Exception):
    """Failed before anything was written, so trying again is safe."""


# BLEDevice objects from earlier scans. Reusing them skips a 1-15 s scan
# before every command, which is what makes the button feel instant.
_known = {}


def _bleak():
    try:
        import bleak
        from bleak.exc import BleakError
    except ImportError:  # pragma: no cover - depends on the machine
        raise BotError("bleak is not installed (pip install bleak)") from None
    return bleak, BleakError


def _explained(func):
    """Turn the bare OS errors from D-Bus into something a person can act on."""
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except (FileNotFoundError, ConnectionRefusedError):
            raise BotError("can't reach the Bluetooth service: is bluetoothd running? "
                           "(Docker: mount /run/dbus)") from None
        except PermissionError:
            raise BotError("not allowed to use Bluetooth: add the user to the bluetooth group") from None
    return wrapper


def build_packet(name, password=None, seconds=None):
    number, payload = COMMANDS[name]
    if name == "hold":
        if type(seconds) is not int or not 0 <= seconds <= 60:
            raise BotError("hold needs a whole number of seconds from 0 to 60")
        payload += bytes([seconds])
    if password:
        crc = zlib.crc32(password.encode()).to_bytes(4, "big")
        return bytes([0x57, 0x10 | number]) + crc + payload
    return bytes([0x57, number]) + payload


def parse_reply(name, reply):
    if not reply or reply[0] != 1:
        code = reply[0] if reply else None
        raise BotError(ERRORS.get(code, f"unexpected reply: {reply.hex() or 'empty'}"))
    if name == "info":
        if len(reply) < 11:
            raise BotError(f"unexpected reply: {reply.hex()}")
        return {
            "battery": reply[1],
            "firmware": reply[2] / 10,
            "mode": "switch" if reply[9] & 0x10 else "press",
            "hold_seconds": reply[10],
        }
    return None


def is_bot(adv):
    for uuid in SERVICE_DATA_UUIDS:
        data = adv.service_data.get(uuid)
        if data and data[0] & 0x7F == ord("H"):
            return True
    return False


@_explained
async def scan(seconds=8):
    """Return [(address, signal strength)] for nearby Bots, strongest first."""
    bleak, _ = _bleak()
    found = await bleak.BleakScanner.discover(timeout=seconds, return_adv=True)
    bots = []
    for dev, adv in found.values():
        if is_bot(adv):
            _known[dev.address.upper()] = dev
            bots.append((dev.address.upper(), adv.rssi))
    return sorted(bots, key=lambda bot: -bot[1])


async def _session(device, steps, password):
    """One connection, several commands. Each command is written once only:
    an automatic resend could press the button twice."""
    bleak, BleakError = _bleak()
    client = bleak.BleakClient(device, timeout=20)
    try:
        await client.connect()
        replies = asyncio.Queue()
        await client.start_notify(NOTIFY_UUID, lambda _, data: replies.put_nowait(bytes(data)))
    except (BleakError, asyncio.TimeoutError, OSError) as err:
        await _quiet_disconnect(client)
        raise _NotConnected(str(err) or type(err).__name__) from None
    try:
        results = []
        for name, seconds, wait in steps:
            await client.write_gatt_char(WRITE_UUID, build_packet(name, password, seconds), response=False)
            try:
                reply = await asyncio.wait_for(replies.get(), wait)
            except asyncio.TimeoutError:
                raise BotError("no reply: the arm may or may not have moved") from None
            results.append(parse_reply(name, reply))
        return results
    finally:
        await _quiet_disconnect(client)


async def _quiet_disconnect(client):
    try:
        await client.disconnect()
    except Exception:  # noqa: BLE001 - already failing or done, nothing to add
        pass


@_explained
async def run(address, steps, password=None):
    """Run [(command, seconds or None, reply wait)] in one connection.

    Returns one result per step (a dict for "info", otherwise None)."""
    bleak, _ = _bleak()
    address = address.upper()
    for name, seconds, _wait in steps:
        build_packet(name, password, seconds)  # validate before connecting
    device = _known.get(address)
    if device is not None:
        try:
            return await _session(device, steps, password)
        except _NotConnected:
            _known.pop(address, None)  # stale: scan again below
    device = await bleak.BleakScanner.find_device_by_address(address, timeout=15)
    if device is None:
        raise BotError(f"{address} not found: move closer, or close the SwitchBot app")
    _known[address] = device
    try:
        return await _session(device, steps, password)
    except _NotConnected as err:
        _known.pop(address, None)
        raise BotError(f"could not connect: {err}") from None


async def send(address, name, password=None, seconds=None, wait=8):
    """Run one command. Returns a dict for "info", otherwise None."""
    return (await run(address, [(name, seconds, wait)], password))[0]


async def _main():
    parser = argparse.ArgumentParser(description="Control a SwitchBot Bot over Bluetooth")
    parser.add_argument("command", choices=["scan", *COMMANDS])
    parser.add_argument("address", nargs="?", help="Bot address, from scan")
    parser.add_argument("seconds", nargs="?", type=int, help="hold time, for the hold command")
    args = parser.parse_args()

    if args.command == "scan":
        bots = await scan(10)
        for address, rssi in bots:
            print(f"{address}  {rssi} dBm")
        if not bots:
            raise BotError("no Bots found")
        return
    if not args.address:
        parser.error("this command needs the Bot's address (run scan first)")
    result = await send(args.address, args.command, os.environ.get("SWITCHBOT_PASSWORD"),
                        args.seconds, wait=68 if args.command == "press" else 8)
    print("\n".join(f"{k}: {v}" for k, v in result.items()) if result else "OK")


def main():
    try:
        asyncio.run(_main())
    except Exception as err:  # noqa: BLE001 - CLI: show any Bluetooth error plainly
        sys.exit(f"Error: {err or type(err).__name__}")


if __name__ == "__main__":
    main()
