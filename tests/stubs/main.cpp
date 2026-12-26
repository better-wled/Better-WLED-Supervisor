// Lines on stdin: "challenge" prints the answer of /better/trust.
// "update <signature or -> <firmware as hex> [wrong-order|other]" prints "accepted" or the refusal.
#include <iostream>
#include <sstream>
#include "wled.h"
#include "better_trust.h"

int main() {
  AsyncWebServer server;
  betterTrustInit(server);
  for (std::string line; std::getline(std::cin, line);) {
    std::istringstream words(line);
    std::string what, signature, hex, how;
    words >> what >> signature >> hex >> how;
    AsyncWebServerRequest request, other;
    if (what == "challenge") { server.handler(&request); std::cout << request.answer << std::endl; continue; }
    if (signature != "-") request.signature.text.assign(signature.c_str());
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
