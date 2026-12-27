"""Boards with a known layout: which pins their LED outputs, buttons and relay are on.

They run the ready-made firmware for their chip. The layout is only a first configuration, which is kept in
Home Assistant like all others and can be changed in WLED. The pins are those of QuinLED's own firmware:
https://github.com/intermittech/QuinLED-Firmware/blob/main/platformio_override.ini
"""

DIGITAL, ANALOG = 22, 45  # WLED's numbers for WS281x, and for RGB + warm + cold white on five pins
PUSH = 2


def quinled(name: str, board: str, digital=(), analog=(), buttons=(), relay=-1, infrared=-1, limit=1250, leds=30,
            chip="ESP32", flash=4, release="") -> dict:
    return {"name": f"QuinLED {name}", "release": (release or name.replace(" ", "-")).lower(), "board": board, "chip": chip, "flash": flash,
            "outputs": [(ANALOG, list(pins), 1) for pins in analog] + [(DIGITAL, [pin], leds) for pin in digital],
            "buttons": list(buttons), "relay": relay, "infrared": infrared, "limit": limit}


# On the V3 boards, Q1 to Q4 are not set: their own firmware leaves those to the multi_relay usermod. Not here is the
# Dig-Next-2, whose outputs only get power through a usermod that WLED does not have.
LAYOUTS = {
    "dig_uno_v3": quinled("Dig-Uno V3", "esp32dev", (16, 3), buttons=[0]),
    "dig_uno_v3_ae": quinled("Dig-Uno V3 with ESP32-AE+", "esp32dev", (16, 3, 21, 17, 22), buttons=[33], infrared=26,
                             release="Dig-Uno-V3-AEplus"),
    "dig_uno_v4": quinled("Dig-Uno v4", "esp32dev_8M", (2, 4), buttons=[37], relay=32, limit=5000, flash=8),
    "dig_quad_v3": quinled("Dig-Quad V3", "esp32dev", (16, 3, 1, 4), buttons=[0]),
    "dig_quad_v3_ae": quinled("Dig-Quad V3 with ESP32-AE+", "esp32dev", (16, 3, 1, 4, 21, 17, 22), buttons=[33], infrared=26,
                              release="Dig-Quad-V3-AEplus"),
    "dig_quad_v4": quinled("Dig-Quad v4", "esp32dev_8M", (2, 4, 12, 14), buttons=[37], relay=32, limit=5000, flash=8),
    "dig_octa": quinled("Dig-Octa 32-8L", "esp32dev", (0, 1, 2, 3, 4, 5, 12, 13), buttons=[34], release="Dig-Octa-ESP32-8L"),
    "dig_octa_v4": quinled("Dig-Octa v4", "esp32dev_16M", (1, 2, 3, 4, 5, 12, 13, 14), buttons=[34, 35], relay=33, limit=5000, flash=16),
    "dig2go": quinled("Dig2Go", "esp32dev", (16,), buttons=[0], relay=12, infrared=5, leds=300, release="Dig2Go-Audioreactive"),
    "an_penta_mini": quinled("An-Penta-Mini", "esp32c3dev", analog=[(3, 0, 1, 4, 5)], buttons=[2, 8, 9], chip="ESP32-C3"),
    "an_penta_plus": quinled("An-Penta-Plus", "esp32dev", (5,), [(2, 4, 12, 32, 33)], [36, 39, 34]),
    "an_penta_deca": quinled("An-Penta-Deca", "esp32dev", analog=[(2, 4, 5, 12, 13), (14, 17, 18, 19, 21), (22, 23, 25, 26, 27)],
                             buttons=[36, 39, 34, 33]),
}


def settings(layout: str) -> dict:
    """The parts of WLED's cfg.json that a layout decides."""
    about = LAYOUTS[layout]
    outputs, start = [], 0
    for kind, pins, count in about["outputs"]:
        outputs.append({"start": start, "len": count, "pin": pins, "order": 0, "rev": False, "skip": 0, "type": kind})
        start += count
    return {
        "hw": {
            "led": {"total": start, "maxpwr": about["limit"], "ins": outputs},
            "btn": {"ins": [{"type": PUSH, "pin": [pin], "macros": [0, 0, 0]} for pin in about["buttons"]]},
            "relay": {"pin": about["relay"], "rev": False},
            "ir": {"pin": about["infrared"]},
        },
        # As in QuinLED's firmware: WiFi may rest between packets, which takes less power.
        "wifi": {"sleep": True},
    }


def public() -> list[dict]:
    """For the Firmware page."""
    return [{"id": key, **{part: about[part] for part in ("name", "release", "board", "chip", "flash", "buttons", "relay")},
             "pins": [pin for _, pins, _ in about["outputs"] for pin in pins]} for key, about in LAYOUTS.items()]
