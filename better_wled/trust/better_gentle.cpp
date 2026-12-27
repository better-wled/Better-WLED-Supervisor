// Added to WLED by Better WLED: after a crash or a low voltage, an ESP32 starts its WiFi gently.
//
// The radio needs the most current when it starts. With a weak supply the voltage then drops for a moment, and the chip
// may read a wrong instruction before the detector for low voltage notices. WLED starts the radio twice at each start,
// and again each time the WiFi is lost. So once that went wrong, until the power is cut:
// - the processor runs at 160 MHz, and at 80 MHz while the radio starts, which leaves more current for it. Not at 240 MHz
//   in between: that needs another setting of the clock that the radio uses too
// - the radio stays on when the WiFi is lost, and only connects again
#include "wled.h"
#include "better_settings.h"

#if defined(ARDUINO_ARCH_ESP32) && !defined(BETTER_TEST)

namespace {
constexpr uint32_t FAST = 160, SLOW = 80;  // MHz
constexpr uint8_t ATTEMPTS = 20;           // to connect, about 6 minutes, before the radio is started again after all
bool gentle = false;
uint8_t attempts = 0;
}

void betterGentleStart() {
  gentle = true;
  setCpuFrequencyMhz(SLOW);  // the radio is still off
  delay(200);                // for the power supply
  betterLog("Gentle start: it failed before, so the processor is slower and the radio is not restarted when the WiFi is lost");
}

// In WLED's initConnection(), before the WiFi is taken down. True if the radio can stay on.
bool betterKeepRadio() {
  if (!gentle) return false;
  setCpuFrequencyMhz(SLOW);
  if (WLED_CONNECTED) attempts = 0;
  // After a change of the settings, WLED needs a new start of the radio to apply all of them.
  if (forceReconnect || !(WiFi.getMode() & WIFI_MODE_STA) || ++attempts > ATTEMPTS) { attempts = 0; return false; }
  WiFi.disconnect(false);
  // Otherwise WiFi.begin() believes that it is still connected.
  for (const unsigned long since = millis(); WiFi.status() == WL_CONNECTED && millis() - since < 200;) delay(5);
  return true;
}

void betterWifiStarted() { if (gentle) setCpuFrequencyMhz(FAST); }
void betterGentleLoop() { if (attempts && WLED_CONNECTED) attempts = 0; }

#else
void betterGentleStart() {}
bool betterKeepRadio() { return false; }
void betterWifiStarted() {}
void betterGentleLoop() {}
#endif
