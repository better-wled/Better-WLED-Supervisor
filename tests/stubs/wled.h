// Just enough of Arduino and WLED to run the code in trust/ on a computer. Time passes 20 times as fast.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <thread>
#include <vector>
#define F(text) text
#define PSTR(text) text
#define snprintf_P snprintf
#define PROGMEM
#define memcpy_P memcpy
struct String : std::string { using std::string::string; explicit String(int n) : std::string(std::to_string(n)) {} };
inline String escapedMac("aabbccddeeff");
#define HW_RND_REGISTER rand()
inline unsigned long millis() {
  static const auto start = std::chrono::steady_clock::now();
  return 20 * std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - start).count();
}
inline void delay(int ms) { std::this_thread::sleep_for(std::chrono::microseconds(50 * ms)); }
inline void yield() {}
inline unsigned char errorFlag = 0;
inline bool wifiWorks = false;
inline bool betterRestartNow = false;
#define WLED_CONNECTED wifiWorks

// The controller's storage is the folder $FILES.
struct File {
  std::shared_ptr<FILE> file;
  explicit operator bool() const { return (bool)file; }
  size_t read(uint8_t* to, size_t size) { return fread(to, 1, size, file.get()); }
  size_t write(const uint8_t* from, size_t size) { return fwrite(from, 1, size, file.get()); }
  size_t write(uint8_t c) { return write(&c, 1); }
  void print(const char* text) { write((const uint8_t*)text, strlen(text)); }
  void close() { file.reset(); }
};
struct {
  std::string at(const char* name) { return std::string(getenv("FILES")) + name; }
  File open(const char* name, const char* mode) {
    FILE* f = fopen(at(name).c_str(), mode);
    return f ? File{std::shared_ptr<FILE>(f, fclose)} : File{};
  }
  bool exists(const char* name) { return std::filesystem::exists(at(name)); }
  bool remove(const char* name) { return std::filesystem::remove(at(name)); }
  bool rename(const char* from, const char* to) { return ::rename(at(from).c_str(), at(to).c_str()) == 0; }
} inline WLED_FS;

struct AsyncWebParameter { String text; const String& value() const { return text; } };
struct AsyncWebServerResponse { void addHeader(const char*, const char*) {} };
struct AsyncWebServerRequest {
  std::map<std::string, AsyncWebParameter> parameters;
  String answer;
  const AsyncWebParameter* getParam(const char* name) const {
    auto found = parameters.find(name);
    return found == parameters.end() ? nullptr : &found->second;
  }
  AsyncWebServerResponse* beginResponse(int, const char*, const String& text) { answer = text; static AsyncWebServerResponse r; return &r; }
  void send(AsyncWebServerResponse*) {}
  void send(int status) { answer.assign(std::to_string(status)); }
};
enum { HTTP_GET, HTTP_POST };
struct AsyncWebServer {
  std::map<std::string, std::function<void(AsyncWebServerRequest*)>> handlers;
  void on(const char* path, int, std::function<void(AsyncWebServerRequest*)> h) { handlers[path] = h; }
};
