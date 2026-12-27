// Added to WLED by Better WLED: what makes the firmware of one controller different from another's.
//
// The same firmware is used for all controllers with the same board. Before it is installed, the app writes
// the values below over the empty ones in the finished file (better_wled/image.py has the same layout).
// They are the defaults: whatever was saved on the controller itself still wins, except keys and address.
#pragma once
#include <stddef.h>
#include <stdint.h>

#define BETTER_KEY_SIZE 91  // a public key as DER: a fixed header of 27 bytes, then the point (x and y)
#define BETTER_MAX_KEYS 2

struct __attribute__((packed)) BetterSettings {
  char mark[32];          // how the app finds this
  uint8_t filled;         // 1 once the app did
  char ssid[33];
  char password[65];
  char name[33];
  char hostname[33];      // empty: WLED's default
  char hotspotPassword[65];
  uint8_t ip[4], gateway[4], subnet[4], dns[4];  // all 0: DHCP
  int8_t power;           // WiFi power as in WLED's settings, in quarters of a dBm; 0: WLED's default
  char id[33];            // which device of the app this is
  char home[65];          // where it finds the app
  uint8_t port[2];
  uint8_t keyCount;
  uint8_t keys[BETTER_MAX_KEYS][BETTER_KEY_SIZE];
  char keyIds[BETTER_MAX_KEYS][17];
  uint8_t ringGroup[4];   // ESP-NOW Ring: which controllers belong together
  uint8_t ringKey[16];    // and the key of this one; all 0: off
  uint8_t laptop;         // 1: allow laptop mode, see betterLaptopStart. 2: a safe start for low voltage keeps the pins. 3: both
};

extern const BetterSettings betterBlock;  // in flash

// Read one of the values above.
void betterRead(void* out, const void* value, size_t size);
#define BETTER_GET(out, value) betterRead(out, &betterBlock.value, sizeof(betterBlock.value))

// Use them as WLED's defaults, before it reads its saved settings.
void betterDefaults();
// The name and password of the hotspot, when WLED resets those.
void betterHotspot();

// Laptop mode, for a board that gets too little power from a computer to start normally. If the app allows
// it and asks over the serial connection while the controller starts, the controller ignores low voltage, but
// uses no pin and saves no settings: there is only WiFi, until it starts without a computer.
void betterLaptopStart();
extern bool betterLaptop;
void betterIgnoreLowVoltage();  // until the next start

// better_safe.cpp: start without pins after a few failed starts in a row, and why it did ("" if not).
void betterSafeStart();
void betterSafeLoop();
const char* betterSafeReason();
bool betterSafeWithPins();  // it ignores low voltage but uses its pins, for testing

// better_log.cpp: what the controller said, for the app's console.
char betterLastReset();  // 'v': the voltage was too low, 'c': WLED crashed, 'r': it was restarted, '-': anything else
void betterLogStart();
void betterLogLoop();
void betterCrashStart();
void betterCrashLoop();
bool betterCrashed();     // since the power was turned on, as far as it knows
void betterGentleStart();
bool betterKeepRadio();
void betterWifiStarted();
void betterGentleLoop();
void betterLog(const char* line);
void betterLogSaw(const uint8_t* data, size_t size);  // on the serial port
void betterLogError(uint8_t code);  // one of WLED's

// better_ring.cpp: control over ESP-NOW without WiFi. WLED stops and starts it with its WiFi.
void betterRingStop();
void betterRingStart();
void betterRingLoop();

// better_voltage.cpp: false if this chip cannot do it.
bool betterVoltageStart();
void betterVoltageLoop();
int betterVoltage();  // in hundredths of a volt, the lowest level it dropped below; 0: none, -1: not measured
