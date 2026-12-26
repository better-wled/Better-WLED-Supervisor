#include "wled.h"
#include "better_settings.h"

// Only the app writes here, after compiling. Nothing in this file may use the block's values directly, or
// the compiler would build in the empty ones.
const BetterSettings betterBlock __attribute__((used)) PROGMEM = {"BetterWLED-SETTINGS-2"};

void __attribute__((noinline)) betterRead(void* out, const void* value, size_t size) {
  asm volatile("" : "+r"(value));  // hides from the compiler where this comes from
  memcpy_P(out, value, size);
}

#ifndef BETTER_TEST
static uint8_t readByte(const uint8_t& value) {
  uint8_t byte;
  betterRead(&byte, &value, 1);
  return byte;
}

static IPAddress readAddress(const uint8_t (&value)[4]) {
  uint8_t bytes[4];
  betterRead(bytes, value, 4);
  return IPAddress(bytes[0], bytes[1], bytes[2], bytes[3]);
}

void betterHotspot() {
  char password[sizeof(betterBlock.hotspotPassword)];
  BETTER_GET(password, hotspotPassword);
  if (!password[0]) return;
  BETTER_GET(apSSID, name);
  strlcpy(apPass, password, sizeof(apPass));
}

void betterDefaults() {
  if (!readByte(betterBlock.filled)) return;
  static_assert(sizeof(multiWiFi[0].clientSSID) >= sizeof(betterBlock.ssid), "ssid");
  static_assert(sizeof(multiWiFi[0].clientPass) >= sizeof(betterBlock.password), "password");
  static_assert(sizeof(serverDescription) >= sizeof(betterBlock.name), "name");
  static_assert(sizeof(cmDNS) >= sizeof(betterBlock.hostname), "hostname");
  static_assert(sizeof(apSSID) >= sizeof(betterBlock.name), "hotspot");
  BETTER_GET(multiWiFi[0].clientSSID, ssid);
  BETTER_GET(multiWiFi[0].clientPass, password);
  BETTER_GET(serverDescription, name);
  if (readByte(reinterpret_cast<const uint8_t&>(betterBlock.hostname[0]))) BETTER_GET(cmDNS, hostname);
  betterHotspot();
  if (readByte(betterBlock.ip[0])) {
    multiWiFi[0].staticIP = readAddress(betterBlock.ip);
    multiWiFi[0].staticGW = readAddress(betterBlock.gateway);
    multiWiFi[0].staticSN = readAddress(betterBlock.subnet);
    dnsAddress = readAddress(betterBlock.dns);
  }
#ifdef ARDUINO_ARCH_ESP32
  if (const uint8_t power = readByte(reinterpret_cast<const uint8_t&>(betterBlock.power))) txPower = power;
#endif
}
#endif
