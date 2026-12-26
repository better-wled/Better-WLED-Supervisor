#pragma once
class AsyncWebServer;
class AsyncWebServerRequest;

void betterTrustInit(AsyncWebServer& server);

// Called with every part of an upload before it is written. Returns why it is refused, or nullptr.
// The last part is only written once the signature is right, so a refused update never becomes active.
const char* betterTrustCheck(AsyncWebServerRequest* request, size_t index, const uint8_t* data, size_t len, bool isFinal);
