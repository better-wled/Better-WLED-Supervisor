"""WLED's optional usermods, by the name of their folder, for the list on the Firmware page.

Ready-made firmware comes without any, and for most boards also with AudioReactive. With another one, the app builds
the firmware itself.
"""

READY = "audioreactive"

USERMODS = {
    READY: ("AudioReactive", "Effects that react to sound, from a microphone or over the network"),
    "ADS1115_v2": ("ADS1115", "Analog inputs"),
    "AHT10_v2": ("AHT10, AHT15, AHT20", "Temperature and humidity sensor"),
    "Analog_Clock": ("Analog Clock", "Clock hands on a ring of LEDs"),
    "Animated_Staircase": ("Animated Staircase", "Lights stairs step by step"),
    "Battery": ("Battery", "Battery level"),
    "BH1750_v2": ("BH1750", "Light sensor"),
    "BME280_v2": ("BME280, BMP280", "Temperature, humidity and pressure sensor"),
    "BME68X_v2": ("BME68X", "Air quality sensor"),
    "boblight": ("Boblight", "Ambient light behind a TV"),
    "usermod_v2_brightness_follow_sun": ("Brightness Follow Sun", "Brightness by the time of day"),
    "buzzer": ("Buzzer", "Piezo buzzer"),
    "Cronixie": ("Cronixie", "Cronixie clock"),
    "deep_sleep": ("Deep Sleep", "Saves power while the LEDs are off"),
    "DHT": ("DHT11, DHT22", "Temperature and humidity sensor"),
    "usermod_v2_four_line_display_ALT": ("Four Line Display", "OLED display"),
    "INA226_v2": ("INA226", "Measures current and voltage"),
    "Internal_Temperature_v2": ("Internal Temperature", "Temperature of the ESP32 itself"),
    "LD2410_v2": ("LD2410", "Presence radar"),
    "LDR_Dusk_Dawn_v2": ("LDR Dusk Dawn", "Switches with daylight"),
    "MAX17048_v2": ("MAX17048", "Battery gauge"),
    "mpu6050_imu": ("MPU6050", "Motion sensor"),
    "multi_relay": ("Multi Relay", "Several relays"),
    "SN_Photoresistor": ("Photoresistor", "Light sensor"),
    "PIR_sensor_switch": ("PIR Sensor Switch", "Switches on with motion"),
    "usermod_v2_ping_pong_clock": ("Ping Pong Clock", "Clock made of ping pong balls"),
    "PWM_fan": ("PWM Fan", "Fan with speed control"),
    "pwm_outputs": ("PWM Outputs", "Extra PWM pins"),
    "usermod_v2_RF433": ("RF433", "433 MHz remote control"),
    "usermod_v2_rotary_encoder_ui_ALT": ("Rotary Encoder", "Control with a knob"),
    "RTC": ("RTC", "DS1307 or DS3231 clock chip"),
    "sd_card": ("SD Card", "SD card reader"),
    "seven_segment_display": ("Seven Segment Display", "Text and clock on seven segments"),
    "sht": ("SHT", "Temperature and humidity sensor"),
    "stairway_wipe_basic": ("Stairway Wipe", "Wipes over a stairway"),
    "Temperature": ("Temperature", "DS18B20 temperature sensor"),
    "TetrisAI_v2": ("Tetris AI", "Tetris that plays itself, on a matrix"),
    "VL53L0X_gestures": ("VL53L0X Gestures", "Control with hand gestures"),
    "wireguard": ("WireGuard", "VPN"),
    "usermod_v2_word_clock": ("Word Clock", "Clock that shows the time in words"),
}


def clean(names: str) -> str:
    """Each one once, always in the same order."""
    return " ".join(sorted(set(names.replace(",", " ").split())))


def public() -> list[dict]:
    """For the Firmware page."""
    return [{"id": key, "name": name, "about": about} for key, (name, about) in USERMODS.items()]
