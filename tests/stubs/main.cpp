// Lines on stdin: "challenge" prints the answer of /better/trust.
// "update <signature or -> <firmware as hex> [wrong-order|other]" prints "accepted" or the refusal.
// "revision <signature> <revision>" prints the status. "boot" starts the controller, and prints what it
// started with, its revision and how long that took.
#include <iostream>
#include <sstream>
#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"

int main() {
  AsyncWebServer server;
  betterTrustInit(server);
  for (std::string line; std::getline(std::cin, line);) {
    std::istringstream words(line);
    std::string what, signature, hex, how;
    words >> what >> signature >> hex >> how;
    AsyncWebServerRequest request, other;
    if (what == "challenge") { server.handlers["/better/trust"](&request); std::cout << request.answer << std::endl; continue; }
    if (what == "run") {  // for this many seconds
      for (const unsigned long started = millis(); millis() - started < 1000ul * std::stoi(signature); delay(100)) betterSafeLoop();
      std::cout << "ran" << std::endl;
      continue;
    }
    if (what == "boot") {
      const unsigned long started = millis();
      betterSync();
      std::cout << betterSyncState() << " " << (*betterSyncRevision() ? betterSyncRevision() : "-") << " " << millis() - started << std::endl;
      continue;
    }
    if (what == "serial") {  // as hex
      std::string said;
      for (size_t i = 0; i < signature.size(); i += 2) said += (char)std::stoi(signature.substr(i, 2), nullptr, 16);
      betterLogSaw((const uint8_t*)said.data(), said.size());
      std::cout << "ok" << std::endl;
      continue;
    }
    if (what == "error") { errorFlag = std::stoi(signature); wifiWorks = true; betterSafeLoop(); errorFlag = 0; std::cout << "ok" << std::endl; continue; }
    if (what == "log") {
      if (signature != "-") request.parameters["after"].text.assign(signature.c_str());
      server.handlers["/better/log"](&request);
      std::cout << request.answer << "." << std::endl;
      continue;
    }
    if (signature != "-") request.parameters["signature"].text.assign(signature.c_str());
    if (what == "revision") {
      request.parameters["revision"].text.assign(hex.c_str());
      server.handlers["/better/revision"](&request);
      std::cout << request.answer << std::endl;
      continue;
    }
    std::string firmware;
    for (size_t i = 0; i < hex.size(); i += 2) firmware += (char)std::stoi(hex.substr(i, 2), nullptr, 16);
    const char* refusal = nullptr;
    for (size_t i = 0; i < firmware.size() && !refusal; i += 1460) {
      const size_t size = std::min<size_t>(1460, firmware.size() - i);
      const bool last = i + size == firmware.size();
      AsyncWebServerRequest* from = how == "other" && i ? &other : &request;
      refusal = betterTrustCheck(from, i + (how == "wrong-order" && i ? 1 : 0), (const uint8_t*)firmware.data() + i, size, last);
    }
    std::cout << (refusal ? refusal : "accepted") << std::endl;
  }
}
