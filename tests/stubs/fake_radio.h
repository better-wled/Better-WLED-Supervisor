// The radio, for tests: frames go to a hub over UDP, which passes them to the nodes that hear each other on that channel.
// The first byte is the channel. The hub also tells whether there is WiFi.
#include <arpa/inet.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

int air = -1;
uint8_t tuned = 1;
bool paused = false;
unsigned long since = 0;
const char* setting(const char* name) { const char* value = getenv(name); return value ? value : ""; }

long random(long from, long to) { return from + rand() % (to - from); }
uint8_t min(uint8_t a, uint8_t b) { return a < b ? a : b; }

bool hasWifi() { return wifiWorks; }
bool radioStart() {
  if (air >= 0) return true;
  air = socket(AF_INET, SOCK_DGRAM, 0);
  fcntl(air, F_SETFL, O_NONBLOCK);
  sockaddr_in to{};
  to.sin_family = AF_INET;
  to.sin_port = htons(atoi(setting("HUB")));
  inet_pton(AF_INET, "127.0.0.1", &to.sin_addr);
  if (connect(air, (sockaddr*)&to, sizeof(to))) return false;
  uint8_t hello[7] = {0};  // so that the hub knows which one this is
  memcpy(hello + 1, ring->mac, 6);
  return send(air, hello, 7, 0) > 0;
}
unsigned long lastSent = 0;
bool radioBusy() { return lastSent && millis() - lastSent < 15; }
void radioStop() { if (radioBusy()) { fprintf(stderr, "radio stopped while sending\n"); abort(); } }
bool radioSend(const Frame& frame, size_t size) {
  lastSent = millis();
  uint8_t packet[251] = {tuned};
  memcpy(packet + 1, &frame, size);
  return send(air, packet, size + 1, 0) > 0;
}
uint8_t radioChannel() { return tuned; }
void setRadioChannel(uint8_t to) { tuned = to; }
bool associated() { return false; }
void pauseWifi() { paused = true; }
void resumeWifi() { paused = false; }
void letReconnect() { paused = false; }
void leaveReconnecting() { paused = false; }
bool hotspotInUse() { return false; }
bool hotspot() { return false; }
bool wantsWifi() { return true; }
unsigned long connectingSince() { return since; }
void postponeWifi(unsigned long to) { since = to; }

std::string lights = "{\"on\":false}";
int obeyed = 0;
bool carryOut(const uint8_t* json, size_t size, String& state) {
  if (size) { lights.assign((const char*)json, size); obeyed++; }
  state.assign(lights.c_str());
  return true;
}

void hear() {
  uint8_t packet[300];
  for (ssize_t size; (size = recv(air, packet, sizeof(packet), 0)) > 0;) {
    // Searching for its network, it hears nothing.
    if (packet[0] == tuned && (wifiWorks || paused)) arrived(packet + 1, size - 1, -50);
  }
}
