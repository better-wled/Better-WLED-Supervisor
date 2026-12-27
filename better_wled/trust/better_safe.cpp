// Added to WLED by Better WLED: a controller that keeps restarting stays on the network.
//
// Its configuration comes from Home Assistant, so one that makes it crash would come back at every start.
// And LEDs that draw too much at once restart it as soon as they turn on. After a few of those starts in a
// row it starts as in laptop mode: it uses no pin and ignores low voltage, because WiFi alone can already be too
// much for a weak supply. Then the app can say why, and it can be fixed.
// The next start is a normal one again. For testing, a device can keep its pins when the voltage was too low, but
// not when WLED crashed, because then only a start without them reaches the network.

#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"

#ifndef BETTER_TEST
#ifdef ESP8266
#include <user_interface.h>
#else
#include <esp_system.h>
#endif
#endif

namespace {

constexpr uint8_t FAILED_STARTS = 3;           // in a row
constexpr unsigned long LASTED = 30000;        // ms; a start that takes this long after the pins are on is a good one
const char FAILURES[] = "/better.bad";         // how many, and why the last one; only written when it happens

const char* safe = "";     // why it started without pins: "voltage" or "crash"
bool withPins = false;
bool counting = false;     // there is a file to remove
bool running = false;
unsigned long started = 0;

#ifdef BETTER_TEST
char lastReset() { return getenv("RESET") ? *getenv("RESET") : '-'; }
#else
// 'v': the voltage was too low, 'c': WLED crashed, 'r': it was restarted, '-': anything else, such as power on
char lastReset() {
#ifdef ESP8266
  switch (system_get_rst_info()->reason) {
    case REASON_WDT_RST: case REASON_EXCEPTION_RST: case REASON_SOFT_WDT_RST: return 'c';
    case REASON_SOFT_RESTART: return 'r';
    default: return '-';
  }
#else
  switch (esp_reset_reason()) {
    case ESP_RST_BROWNOUT: return 'v';
    case ESP_RST_PANIC: case ESP_RST_INT_WDT: case ESP_RST_TASK_WDT: case ESP_RST_WDT: return 'c';
    case ESP_RST_SW: return 'r';
    default: return '-';
  }
#endif
}
#endif

}  // namespace

char betterLastReset() { return lastReset(); }
const char* betterSafeReason() { return safe; }
bool betterSafeWithPins() { return withPins; }

void betterSafeStart() {
  betterLogStart();
  if (betterLaptop) { betterGentleStart(); return; }
  uint8_t failures[2] = {0, 0};
  if (File file = WLED_FS.open(FAILURES, "r")) {
    if (file.read(failures, 2) != 2) failures[0] = 0;
    file.close();
  }
  const char reset = lastReset();
  if (reset == '-') {  // someone turned it off and on
    if (failures[0]) WLED_FS.remove(FAILURES);
    failures[0] = 0;
  }
  if (reset == 'v' || reset == 'c') {
    failures[1] = reset;
    if (failures[0] < FAILED_STARTS) {
      failures[0]++;
      if (File file = WLED_FS.open(FAILURES, "w")) {
        file.write(failures, 2);
        file.close();
      }
    }
  }
  if (failures[0] || betterCrashed()) betterGentleStart();
  counting = WLED_FS.exists(FAILURES);
  if (failures[0] < FAILED_STARTS) return;
  safe = failures[1] == 'v' ? "voltage" : "crash";
  betterIgnoreLowVoltage();
  uint8_t option;
  BETTER_GET(&option, laptop);
  withPins = failures[1] == 'v' && (option == 2 || option == 3);
  betterLaptop = !withPins;
#ifndef BETTER_TEST
  if (withPins) Serial.println(F("Safe start: it kept restarting, so low voltage is ignored. The GPIOs stay on, as chosen in Home Assistant"));
  else
  Serial.println(F("Safe start: it kept restarting, so all GPIOs are off, low voltage is ignored and only WiFi is used"));
#endif
}

void betterSafeLoop() {
  betterVoltageLoop();
  betterLogLoop();
  betterRingLoop();
  betterGentleLoop();
  if (!counting) return;
  if (!running) { running = true; started = millis(); }
  if (millis() - started < LASTED) return;
  WLED_FS.remove(FAILURES);
  counting = false;
}
