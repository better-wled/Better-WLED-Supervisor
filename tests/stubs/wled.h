// Just enough of Arduino and WLED to run trust/better_trust.cpp on a computer.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <string>
#define F(text) text
#define PSTR(text) text
#define snprintf_P snprintf
struct String : std::string { using std::string::string; };
inline String escapedMac("aabbccddeeff");
#define HW_RND_REGISTER rand()
struct AsyncWebParameter { String text; const String& value() const { return text; } };
struct AsyncWebServerResponse { void addHeader(const char*, const char*) {} };
struct AsyncWebServerRequest {
  AsyncWebParameter signature;
  String answer;
  const AsyncWebParameter* getParam(const char*) const { return signature.text.empty() ? nullptr : &signature; }
  AsyncWebServerResponse* beginResponse(int, const char*, const String& text) { answer = text; static AsyncWebServerResponse r; return &r; }
  void send(AsyncWebServerResponse*) {}
};
enum { HTTP_GET };
struct AsyncWebServer {
  std::function<void(AsyncWebServerRequest*)> handler;
  void on(const char*, int, std::function<void(AsyncWebServerRequest*)> h) { handler = h; }
};
