// Added to WLED by Better WLED: new firmware that arrives by ESP-NOW Ring (better_ring.cpp) instead of over the WiFi.
//
// It comes in pieces, each in a command of the ring, so with this controller's own key. The signature is the same as for an
// update over the WiFi (better_trust.cpp) and is checked before the last piece is written. Until then, the firmware
// that is running stays the active one.
//
// U?                              what this controller is, and a challenge for the signature
// UB <size, 4> <signature, 128>   begin
// UD <offset, 4> <data>           a piece. The answer says which offset is next, so a lost answer does no harm
#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"

namespace {

AsyncWebServerRequest* const BY_RING = reinterpret_cast<AsyncWebServerRequest*>(1);  // for better_trust.cpp: no upload over the WiFi
constexpr unsigned long PATIENCE = 180000;  // ms without a piece
constexpr unsigned long RESTART = 4000;     // so that the last answer is sent, also a second time

bool active = false, done = false;
size_t total = 0, at = 0;
unsigned long touched = 0;

#ifdef BETTER_TEST
#include "fake_flash.h"
#else
#include "wled_metadata.h"
#ifdef ESP8266
constexpr size_t ABOUT_AT = 0x1000;
#else
#include "ota_update.h"
constexpr size_t ABOUT_AT = 256;
#endif
constexpr size_t ABOUT_SIZE = 512;  // where WLED says for which boards its firmware is, as in ota_update.cpp
uint8_t* about = nullptr;

String flashError() {
#ifdef ESP8266
  return Update.getErrorString();
#else
  return Update.errorString();
#endif
}

String flashBegin(size_t size) {
#ifdef ESP8266
  Update.runAsync(false);
#endif
  if (Update.isRunning()) return F("Another update is running.");
  about = static_cast<uint8_t*>(malloc(ABOUT_SIZE));
  if (!about) return F("It is short of memory.");
#if WLED_WATCHDOG_TIMEOUT > 0
  WLED::instance().disableWatchdog();
#endif
  UsermodManager::onUpdateBegin(true);
  strip.suspend();
  backupConfig();
#ifdef ESP8266
  strip.resetSegments();  // it needs the memory
#endif
  return Update.begin(size) ? String() : flashError();
}

// Whether this firmware is for this board, as soon as that has arrived.
String flashCheck(const uint8_t* data, size_t size) {
  if (!about) return String();
  const size_t from = max(at, ABOUT_AT), to = min(at + size, ABOUT_AT + ABOUT_SIZE);
  if (from < to) memcpy(about + from - ABOUT_AT, data + from - at, to - from);
  if (at + size < ABOUT_AT + ABOUT_SIZE) return String();
  wled_metadata_t description;
  char why[128] = "";
  const bool good = findWledMetadata(about, ABOUT_SIZE, &description) && shouldAllowOTA(description, why, sizeof(why));
  free(about);
  about = nullptr;
  if (good) return String();
  return why[0] ? String(why) : String(F("This is no firmware of WLED."));
}

String flashWrite(uint8_t* data, size_t size) {
  return Update.write(data, size) == size ? String() : flashError();
}

String flashEnd() {
  if (about) return F("This is no firmware of WLED.");
  if (!Update.end(true)) return flashError();
#ifndef ESP8266
  bootloopCheckOTA();
#endif
  return String();
}

void flashStop() {
  Update.end(false);
  free(about);
  about = nullptr;
  strip.resume();
  UsermodManager::onUpdateBegin(false);
#if WLED_WATCHDOG_TIMEOUT > 0
  WLED::instance().enableWatchdog();
#endif
}

void restart() { doReboot = true; }

bool describe(String& answer) {
  if (!requestJSONBufferLock(JSON_LOCK_NOTIFY)) return false;
  JsonObject info = pDoc->to<JsonObject>();
  serializeInfo(info);
  answer = "{";
  for (const char* name : {"ver", "better", "arch", "release", "mac", "name"}) {
    String value;
    serializeJson(info[name], value);
    answer += '"';
    answer += name;
    answer += F("\":");
    answer += value;
    answer += ',';
  }
  releaseJSONBufferLock();
  return true;
}
#endif

uint32_t number(const uint8_t* data) { return (uint32_t)data[0] << 24 | (uint32_t)data[1] << 16 | data[2] << 8 | data[3]; }

void refuse(const String& why, String& answer) {
  if (active) flashStop();
  active = false;
  answer = F("{\"error\":\"");
  for (const char c : why) if (c >= ' ' && c != '"' && c != '\\') answer += c;
  answer += F("\"}");
}

void sayWhere(String& answer) {
  char text[48];
  snprintf_P(text, sizeof(text), PSTR("{\"at\":%lu%s}"), (unsigned long)at, done ? ",\"done\":true" : "");
  answer = text;
}

void begin(const uint8_t* data, size_t size, String& answer) {
  if (size != 4 + 128 || done) return refuse(F("Unexpected."), answer);
  if (active) { flashStop(); active = false; }
  char signature[129];
  memcpy(signature, data + 4, 128);
  signature[128] = '\0';
  if (const char* why = betterTrustBegin(BY_RING, String(signature), escapedMac.c_str())) return refuse(why, answer);
  total = number(data);
  at = 0;
  touched = millis();
  active = true;
  const String why = flashBegin(total);
  if (why.length()) return refuse(why, answer);
  betterLog("New firmware comes by ESP-NOW");
  sayWhere(answer);
}

void piece(uint8_t* data, size_t size, String& answer) {
  if (done || size <= 4) return sayWhere(answer);
  if (!active) return refuse(F("It was interrupted."), answer);
  if (number(data) != at) return sayWhere(answer);
  data += 4;
  size -= 4;
  if (size > total - at) return refuse(F("Too much."), answer);
  const bool last = at + size == total;
  if (const char* why = betterTrustData(BY_RING, at, data, size, last)) return refuse(why, answer);
  String why = flashCheck(data, size);
  if (!why.length()) why = flashWrite(data, size);
  if (!why.length() && last) why = flashEnd();
  if (why.length()) return refuse(why, answer);
  at += size;
  touched = millis();
  if (last) { active = false; done = true; }
  sayWhere(answer);
}

}  // namespace

// False if WLED is busy, so that it is tried again.
bool betterUpdateCommand(uint8_t* data, size_t size, String& answer) {
  if (size < 2) { refuse(F("Unexpected."), answer); return true; }
  if (data[1] == 'B') begin(data + 2, size - 2, answer);
  else if (data[1] == 'D') piece(data + 2, size - 2, answer);
  else if (data[1] == '?') {
    if (!describe(answer)) return false;
    answer += F("\"keys\":[");
    answer += betterKeyIds("\"");
    answer += F("],\"challenge\":\"");
    answer += betterChallenge();
    answer += F("\"}");
  } else refuse(F("Unexpected."), answer);
  return true;
}

bool betterUpdating() { return active; }

void betterUpdateLoop() {
  if (done && millis() - touched > RESTART) { touched = millis(); restart(); }
  if (active && millis() - touched > PATIENCE) {
    flashStop();
    active = false;
    betterLog("The new firmware did not arrive completely, so the present one stays");
  }
}
