#pragma once
class AsyncWebServer;
class AsyncWebServerRequest;

void betterTrustInit(AsyncWebServer& server);
void betterRingInit(AsyncWebServer& server);  // better_ring.cpp

// SHA-256, one at a time, and whether a signature of the result is from a trusted key.
void betterHashBegin();
void betterHashAdd(const void* data, size_t len);
void betterHashEnd(uint8_t* digest);
bool betterVerify(const uint8_t* digest, const char* signatureHex);
void betterRandom(char* out);  // 32 hex digits
String betterKeyIds(const char* quote);  // of the trusted keys, with commas between

// better_sync.cpp: get the configuration from Home Assistant, before WLED uses any pin.
void betterSync();
const char* betterSyncState();
void betterLogAnswer(AsyncWebServerRequest* request);  // better_log.cpp
const char* betterSyncRevision();
bool betterSyncAccept(const char* revision);

// The same for firmware that comes by ESP-NOW Ring (better_update.cpp), with anything as the request.
const char* betterTrustBegin(AsyncWebServerRequest* request, const String& hex, const char* mac);
const char* betterTrustData(AsyncWebServerRequest* request, size_t index, const uint8_t* data, size_t len, bool isFinal);
const char* betterChallenge();  // a new one
bool betterUpdateCommand(uint8_t* data, size_t size, String& answer);
bool betterUpdating();
void betterUpdateLoop();

// Called with every part of an upload before it is written. Returns why it is refused, or nullptr.
// The last part is only written once the signature is right, so a refused update never becomes active.
const char* betterTrustCheck(AsyncWebServerRequest* request, size_t index, const uint8_t* data, size_t len, bool isFinal);
