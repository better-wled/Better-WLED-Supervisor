// Added to WLED by Better WLED: firmware is only accepted over the network when it is signed with a
// key this controller trusts, like SSH's authorized_keys.
//
// GET  /better/trust          {"keys": [ids of the trusted keys], "challenge": 32 hex digits}
// POST /update?signature=...  as in WLED, with an ECDSA P-256 signature (r and s, 128 hex digits) of the
//                             SHA-256 of "BetterWLED-OTA1", the MAC address, the challenge and the file
//
// POST /better/revision?revision=...&signature=...  the same over "BetterWLED-REV1", the MAC address, the
//                             challenge and the revision: Home Assistant now has the settings in use here
//
// A challenge works once, so a recorded update cannot be sent again later.

#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"  // the trusted keys, and which device of the app this is

#include "src/dependencies/micro-ecc/uECC.h"

#ifdef ESP8266
#include <bearssl/bearssl_hash.h>
#else
#include <mbedtls/sha256.h>
#endif

namespace {

constexpr size_t SIGNATURE_SIZE = 64;

char challenge[33] = "";                // empty: none is open

// The upload being checked.
AsyncWebServerRequest* current = nullptr;
size_t received = 0;
uint8_t signature[SIGNATURE_SIZE];

#ifdef ESP8266
br_sha256_context hash;
void hashBegin() { br_sha256_init(&hash); }
void hashAdd(const void* data, size_t len) { br_sha256_update(&hash, data, len); }
void hashEnd(uint8_t* digest) { br_sha256_out(&hash, digest); }
#else
mbedtls_sha256_context hash;
bool hashing = false;
void hashBegin() {
  if (hashing) mbedtls_sha256_free(&hash);
  mbedtls_sha256_init(&hash);
  mbedtls_sha256_starts(&hash, 0);
  hashing = true;
}
void hashAdd(const void* data, size_t len) { mbedtls_sha256_update(&hash, static_cast<const uint8_t*>(data), len); }
void hashEnd(uint8_t* digest) {
  mbedtls_sha256_finish(&hash, digest);
  mbedtls_sha256_free(&hash);
  hashing = false;
}
#endif

bool trusted(const uint8_t* digest) {
  uint8_t count, der[BETTER_KEY_SIZE];
  BETTER_GET(&count, keyCount);
  for (size_t i = 0; i < count && i < BETTER_MAX_KEYS; i++) {
    BETTER_GET(der, keys[i]);
    if (uECC_verify(der + 27, digest, 32, signature, uECC_secp256r1())) return true;
  }
  return false;
}

bool verify() {
  uint8_t digest[32];
  hashEnd(digest);
  return trusted(digest);
}

bool readSignature(const char* hex) {
  if (strlen(hex) != 2 * SIGNATURE_SIZE) return false;
  for (size_t i = 0; i < 2 * SIGNATURE_SIZE; i++) {
    const char c = hex[i];
    const int digit = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
    if (digit < 0) return false;
    signature[i / 2] = i % 2 ? signature[i / 2] | digit : digit << 4;
  }
  return true;
}

}  // namespace

void betterHashBegin() { current = nullptr; hashBegin(); }
void betterHashAdd(const void* data, size_t len) { hashAdd(data, len); }
void betterHashEnd(uint8_t* digest) { hashEnd(digest); }

bool betterVerify(const uint8_t* digest, const char* signatureHex) {
  return readSignature(signatureHex) && trusted(digest);
}

void betterRandom(char* out) {
  for (size_t i = 0; i < 4; i++) {
    const uint32_t random = HW_RND_REGISTER;  // WLED's name for the chip's random numbers
    snprintf_P(out + 8 * i, 9, PSTR("%08x"), (unsigned)random);
  }
}

const char* betterChallenge() { betterRandom(challenge); return challenge; }

const char* betterTrustBegin(AsyncWebServerRequest* request, const String& hex, const char* mac) {
  current = nullptr;
  if (!challenge[0] || !readSignature(hex.c_str())) return "This controller only accepts updates signed by its Home Assistant.";
  hashBegin();
  hashAdd("BetterWLED-OTA1", 15);
  hashAdd(mac, 12);
  hashAdd(challenge, 32);
  challenge[0] = '\0';
  received = 0;
  current = request;
  return nullptr;
}

const char* betterTrustData(AsyncWebServerRequest* request, size_t index, const uint8_t* data, size_t len, bool isFinal) {
  if (request != current || index != received) {
    current = nullptr;
    return "This update was interrupted by another one.";
  }
  hashAdd(data, len);
  received += len;
  if (!isFinal) return nullptr;
  current = nullptr;
  return verify() ? nullptr : "The signature of this update is not from a key this controller trusts.";
}

const char* betterTrustCheck(AsyncWebServerRequest* request, size_t index, const uint8_t* data, size_t len, bool isFinal) {
  if (index == 0) {
    const AsyncWebParameter* hex = request->getParam(F("signature"));
    if (const char* refusal = betterTrustBegin(request, hex ? hex->value() : String(), escapedMac.c_str())) return refusal;
  }
  return betterTrustData(request, index, data, len, isFinal);
}

String betterKeyIds(const char* quote) {
  uint8_t count;
  BETTER_GET(&count, keyCount);
  String list;
  for (size_t i = 0; i < count && i < BETTER_MAX_KEYS; i++) {
    char id[sizeof(betterBlock.keyIds[0])];
    BETTER_GET(id, keyIds[i]);
    if (i) list += ",";
    list += quote;
    list += id;
    list += quote;
  }
  return list;
}

void betterTrustInit(AsyncWebServer& server) {
#ifndef BETTER_TEST
  betterRingInit(server);
#endif
  server.on("/better/trust", HTTP_GET, [](AsyncWebServerRequest* request) {
    betterChallenge();
    char id[sizeof(betterBlock.id)], home[sizeof(betterBlock.home)];
    BETTER_GET(id, id);
    BETTER_GET(home, home);
    String answer = F("{\"keys\":[");
    answer += betterKeyIds("\"");
    answer += F("],\"device\":\"");
    answer += id;
    answer += F("\",\"home\":\"");
    answer += home;
    answer += F("\",\"config\":\"");
    answer += betterSyncState();
    if (betterSafeWithPins()) answer += F("\",\"testing\":\"voltage");
    answer += F("\",\"revision\":\"");
    answer += betterSyncRevision();
    answer += F("\",\"challenge\":\"");
    answer += challenge;
    answer += F("\"}");
    AsyncWebServerResponse* response = request->beginResponse(200, F("application/json"), answer);
    response->addHeader(F("Cache-Control"), F("no-store"));
    request->send(response);
  });
  server.on("/better/log", HTTP_GET, [](AsyncWebServerRequest* request) { betterLogAnswer(request); });
  server.on("/better/voltage", HTTP_POST, [](AsyncWebServerRequest* request) { request->send(betterVoltageStart() ? 204 : 501); });
  server.on("/better/voltage", HTTP_GET, [](AsyncWebServerRequest* request) {
    String answer = F("{\"below\":");
    answer += String(betterVoltage());
    answer += F("}");
    AsyncWebServerResponse* response = request->beginResponse(200, F("application/json"), answer);
    response->addHeader(F("Cache-Control"), F("no-store"));
    request->send(response);
  });
  server.on("/better/revision", HTTP_POST, [](AsyncWebServerRequest* request) {
    const AsyncWebParameter* hex = request->getParam(F("signature"));
    const AsyncWebParameter* revision = request->getParam(F("revision"));
    // An update being received uses the same hash, and must not be disturbed.
    if (current || !hex || !revision || !challenge[0]) { request->send(409); return; }
    uint8_t digest[32];
    hashBegin();
    hashAdd("BetterWLED-REV1", 15);
    hashAdd(escapedMac.c_str(), 12);
    hashAdd(challenge, 32);
    hashAdd(revision->value().c_str(), revision->value().length());
    hashEnd(digest);
    challenge[0] = '\0';
    const bool good = betterVerify(digest, hex->value().c_str()) && betterSyncAccept(revision->value().c_str());
    request->send(good ? 204 : 403);
  });
}
