#include "wled.h"
#include "better_settings.h"
#ifdef ARDUINO_ARCH_ESP32
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"
#endif

bool betterLaptop = false;

#ifdef ARDUINO_ARCH_ESP32
#if ARDUINO_USB_CDC_ON_BOOT
constexpr unsigned long LISTEN = 5000;  // ms; the computer first has to find it again
#else
constexpr unsigned long LISTEN = 1500;
#endif
static bool allowed() {
  uint8_t laptop;
  BETTER_GET(&laptop, laptop);
  return laptop == 1 || laptop == 3;
}

static uint32_t lowVoltage = 0;  // the detector's normal settings

void betterIgnoreLowVoltage() {
  if (const uint32_t now = READ_PERI_REG(RTC_CNTL_BROWN_OUT_REG)) lowVoltage = now;
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);
}

// Before everything else, because the voltage can already be low now.
__attribute__((constructor)) static void beforeStart() {
  if (allowed()) betterIgnoreLowVoltage();
}

void betterLaptopStart() {
  if (!allowed()) return;
  betterIgnoreLowVoltage();
  // The app's page sends requests of improv-wifi.com/serial, which start with this.
  const char expected[] = "IMPROV";
  size_t matched = 0;
  for (const unsigned long started = millis(); millis() - started < LISTEN; delay(5)) {
    while (Serial.available()) {
      const char c = Serial.read();
      matched = c == expected[matched] ? matched + 1 : c == expected[0];
      if (matched < sizeof(expected) - 1) continue;
      betterLaptop = true;
      Serial.println(F("Laptop mode: low voltage is ignored, all GPIOs are off, only WiFi is used"));
      return;
    }
  }
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, lowVoltage);
}
#else
// The ESP8266 does not check its voltage.
void betterIgnoreLowVoltage() {}
void betterLaptopStart() {}
#endif
