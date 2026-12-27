// A controller of the ring, for tests. Lines on stdin: "wifi <channel>" or "wifi 0", "ask <to> <id> <hex>",
// "answer <id>", "list", "about", "restart" (the WiFi, while a frame is on its way). Each prints one line.
#include <fcntl.h>
#include <iostream>
#include <poll.h>
#include <sstream>
#include "wled.h"
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>
void betterLog(const char*) {}
void betterLogAnswer(AsyncWebServerRequest*) {}
const char* betterSyncState() { return ""; }
const char* betterSyncRevision() { return ""; }
bool betterSyncAccept(const char*) { return false; }
bool betterSafeWithPins() { return false; }
bool betterVoltageStart() { return false; }
int betterVoltage() { return 0; }
#define WLED_DISABLE_ESPNOW
#include "better_ring.cpp"

int main(int, char** arguments) {
  srand(atoi(getenv("SEED")));
  escapedMac.assign(getenv("MAC"));
  if (getenv("WIFI")) { wifiWorks = true; tuned = atoi(getenv("WIFI")); }
  betterRingStart();
  std::string text;
  for (;;) {
    hear();
    betterRingLoop();
    if (betterRestartNow) {
      close(air);
      setenv("SEED", std::to_string(rand()).c_str(), 1);
      if (!wifiWorks) unsetenv("WIFI"); else setenv("WIFI", std::to_string(tuned).c_str(), 1);
      execv(arguments[0], arguments);
    }
    if (!wifiWorks && millis() - since > 18000) { since = millis(); betterRingStop(); betterRingStart(); }  // as WLED does
    pollfd input{0, POLLIN, 0};
    if (poll(&input, 1, 0) <= 0) { delay(4); continue; }
    char part[4096];
    const ssize_t got = read(0, part, sizeof(part));
    if (got <= 0) return 0;
    text.append(part, got);
    for (size_t end; (end = text.find('\n')) != std::string::npos; text.erase(0, end + 1)) {
      std::istringstream words(text.substr(0, end));
      std::string what, a, b, c;
      words >> what >> a >> b >> c;
      if (what == "wifi") {
        wifiWorks = a != "0";
        if (wifiWorks) tuned = atoi(a.c_str()); else since = millis();
        std::cout << "ok" << std::endl;
      } else if (what == "ask") {
        std::string data;
        for (size_t i = 0; i < c.size(); i += 2) data += (char)std::stoi(c.substr(i, 2), nullptr, 16);
        std::cout << betterRingAsk(a.c_str(), b.c_str(), (const uint8_t*)data.data(), data.size()) << std::endl;
      } else if (what == "answer") {
        uint8_t* data;
        size_t size;
        std::cout << betterRingAnswer(a.c_str(), data, size) << " ";
        for (size_t i = 0; i < size; i++) { char hex[3]; snprintf(hex, 3, "%02x", data[i]); std::cout << hex; }
        std::cout << std::endl;
        free(data);
      } else if (what == "restart") {
        sayHello(HOPS, 0);
        const bool busy = sendNext() && radioBusy();
        betterRingStop();
        betterRingStart();
        std::cout << (busy ? "ok" : "nothing was sent") << std::endl;
      } else if (what == "list") std::cout << betterRingList() << std::endl;
      else std::cout << obeyed << " " << (int)tuned << " " << (int)mode << " " << lights << std::endl;
    }
  }
}
