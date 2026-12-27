"""Finished firmware: puts a device's own values into it.

The firmware for a board is the same for everyone and contains nothing private. This writes the Wi-Fi
details, name, address and keys of one device into the place kept free for them (trust/better_settings.h)
and corrects the checksums that the chip checks when it starts.
"""

import hashlib
import ipaddress
import struct
import zlib

MARK = b"BetterWLED-SETTINGS-3".ljust(32, b"\0")
# mark, filled, ssid, password, name, hostname, hotspot password, 4 addresses, power, id, home, port, keys, key ids, ring, laptop
LAYOUT = struct.Struct("<32sB33s65s33s33s65s4s4s4s4sb33s65sHB182s34s4s16sB")
ESP8266_CRC = 4096 + 16  # where the ESP8266's bootloader finds the size and checksum of the firmware


class BadImage(Exception):
    pass


def block(
    *, wifi: dict, device: dict, device_id: str, home: tuple[str, int | None], keys: list[tuple[bytes, str]],
    ring: tuple[bytes, bytes] = (b"", b""),
) -> bytes:
    """keys: each public key as DER, and its id. ring: the group and key for ESP-NOW Ring, if it is on."""
    values = [wifi["ssid"], wifi["password"], device["name"], device["hostname"], device["ap_password"]]
    host, port = home
    encoded = [value.encode() for value in (*values, device_id, host)]
    for value, size in zip(encoded, (33, 65, 33, 33, 65, 33, 65), strict=True):
        if len(value) >= size or b"\0" in value:
            raise BadImage("A setting is too long for the firmware.")
    if not 1 <= len(keys) <= 2 or any(len(der) != 91 or len(name) != 16 for der, name in keys):
        raise BadImage("Unexpected keys.")
    addresses = [ipaddress.IPv4Address(device.get(key) or "0.0.0.0").packed
                 for key in ("ip", "gateway", "subnet", "dns")]
    return LAYOUT.pack(
        MARK, 1, *encoded[:5], *addresses, device.get("power") or 0, *encoded[5:], port or 0, len(keys),
        b"".join(der for der, _ in keys), b"".join(name.encode() + b"\0" for _, name in keys),
        *ring,
        2 if device.get("keep_gpio") else 0,
    )


def fill(firmware: bytes, settings: bytes) -> bytes:
    """The firmware with these settings, for an update over the network."""
    if len(settings) != LAYOUT.size:
        raise BadImage("Unexpected settings.")
    if firmware.count(MARK) != 1:
        raise BadImage("This firmware has no place for the settings.")
    start = firmware.index(MARK)
    if len(firmware) < start + LAYOUT.size:
        raise BadImage("This firmware is incomplete.")
    return seal(firmware[:start] + settings + firmware[start + LAYOUT.size:])


def install_mode(firmware: bytes) -> bytes:
    """Filled firmware for the first start on a computer, which may give too little power (trust/better_laptop.cpp)."""
    flag = firmware.index(MARK) + LAYOUT.size - 1
    return seal(firmware[:flag] + bytes([firmware[flag] | 1]) + firmware[flag + 1:])


def seal(firmware: bytes) -> bytes:
    """Correct the checksums."""
    data = bytearray(firmware)
    try:
        if data[0] != 0xE9:
            raise BadImage("This is not firmware.")
        if len(data) > ESP8266_CRC + 8 and data[4096] == 0xE9 and data[4090:4096] == b"\xaa" * 6:
            seal_esp8266(data)
        else:
            seal_esp32(data)
    except (IndexError, struct.error):
        raise BadImage("This firmware is incomplete.") from None
    return bytes(data)


def checksum(data: bytes, start: int, header: int) -> tuple[int, int]:
    """Where the checksum of an image that starts here belongs, and its value."""
    value, position = 0xEF, start + header
    for _ in range(data[start + 1]):
        size = struct.unpack_from("<I", data, position + 4)[0]
        position += 8 + size
        if position > len(data):
            raise BadImage("This firmware is incomplete.")
        value ^= xor(data[position - size:position])
    return start + ((position - start) | 15), value


def xor(data: bytes) -> int:
    """All bytes combined, 4096 at a time."""
    whole = 0
    for start in range(0, len(data), 4096):
        whole ^= int.from_bytes(data[start:start + 4096], "little")
    value = 0
    for byte in whole.to_bytes(4096, "little"):
        value ^= byte
    return value


def seal_esp32(data: bytearray) -> None:
    place, value = checksum(data, 0, 24)
    data[place] = value
    if data[23] == 1:
        if len(data) < place + 33:
            raise BadImage("This firmware is incomplete.")
        data[place + 1:place + 33] = hashlib.sha256(data[:place + 1]).digest()


def seal_esp8266(data: bytearray) -> None:
    # As Arduino's elf2bin.py: both checksums are made with the size and checksum fields empty.
    data[ESP8266_CRC:ESP8266_CRC + 8] = bytes(8)
    place, value = checksum(data, 4096, 8)
    data[place] = value
    struct.pack_into("<II", data, ESP8266_CRC, len(data), crc(data))


REVERSED = bytes(int(f"{value:08b}"[::-1], 2) for value in range(256))


def crc(data: bytes) -> int:
    """CRC-32 with the highest bit first and without inversion at the end, in terms of the usual one."""
    usual = zlib.crc32(bytes(data).translate(REVERSED)) ^ 0xFFFFFFFF
    return int(f"{usual:032b}"[::-1], 2)
