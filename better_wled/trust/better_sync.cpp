// Added to WLED by Better WLED: Home Assistant keeps this controller's configuration.
//
// Runs at the start, before WLED uses any pin. It connects to the network, asks the app for the
// configuration and stores what changed; WLED then starts with it. If the app cannot be reached for a
// minute, WLED starts with the copy stored here. Without a copy, it starts without using any pin.
//
// GET /sync/<device>?mac=&nonce=&have=<revision stored here>&keys=<ids of the keys trusted here>
//     <signature>\n<revision, or "none">\n and for each file: <SHA-256> <size> <name>\n
//     The signature is over "BetterWLED-CFG1", the MAC address, the nonce and everything after it.
// GET /sync/<device>/<SHA-256>    one of those files
//
// How to reach the network stays this controller's own: cfg.json arrives without it, and passwords
// (wsec.json) are never sent. Otherwise a wrong value from there could cut the controller off for good.

#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"  // the device's id and the app's address

#ifdef ESP8266
#include <ESP8266WiFi.h>
#else
#include <WiFi.h>
#endif

#ifndef BETTER_PATIENCE
#define BETTER_PATIENCE 60000  // how long to try to reach Home Assistant, in ms
#endif

namespace {

constexpr unsigned long ANSWER_TIMEOUT = 5000;
constexpr size_t MAX_FILES = 40;
const char CONFIG[] = "/cfg.json";
const char REVISION[] = "/better.rev";
const char TEMPORARY[] = "/better.tmp";

char revision[65] = "";       // of the configuration stored here; empty if it never came from the app
const char* state = "none";   // "home", "stored" or "none": what WLED started with

void readRevision() {
  File file = WLED_FS.open(REVISION, "r");
  if (!file) return;
  const size_t size = file.read(reinterpret_cast<uint8_t*>(revision), 64);
  revision[size == 64 ? 64 : 0] = '\0';
  file.close();
}

bool writeRevision(const char* fresh) {
  File file = WLED_FS.open(REVISION, "w");
  if (!file) return false;
  const bool good = file.write(reinterpret_cast<const uint8_t*>(fresh), 64) == 64;
  file.close();
  if (good) strcpy(revision, fresh);
  return good;
}

bool isHash(const char* text) {
  return strlen(text) == 64 && strspn(text, "0123456789abcdef") == 64;
}

void toHex(const uint8_t* digest, char* out) {
  for (size_t i = 0; i < 32; i++) snprintf_P(out + 2 * i, 3, PSTR("%02x"), digest[i]);
}

// --- Requests ---------------------------------------------------------------------------------------

// One byte, or -1 if the connection ends or nothing comes.
int readByte(WiFiClient& client) {
  const unsigned long started = millis();
  while (!client.available()) {
    if (!client.connected() || millis() - started > ANSWER_TIMEOUT) return -1;
    delay(1);
  }
  return client.read();
}

// A line without its end; false if there is none or it is too long.
bool readLine(WiFiClient& client, char* line, size_t size) {
  size_t length = 0;
  for (int c; (c = readByte(client)) >= 0;) {
    if (c == '\n') {
      if (length && line[length - 1] == '\r') length--;
      line[length] = '\0';
      return true;
    }
    if (length + 1 >= size) return false;
    line[length++] = c;
  }
  return false;
}

bool ask(WiFiClient& client, const char* path) {
  client.setTimeout(3);  // seconds on ESP32; on ESP8266 milliseconds, set again below
#ifdef ESP8266
  client.setTimeout(3000);
#endif
  char id[sizeof(betterBlock.id)], home[sizeof(betterBlock.home)];
  uint8_t port[2];
  BETTER_GET(id, id);
  BETTER_GET(home, home);
  BETTER_GET(port, port);
  if (!home[0] || !client.connect(home, port[0] | port[1] << 8)) return false;
  client.print(F("GET /sync/"));
  client.print(id);
  client.print(path);
  client.print(F(" HTTP/1.0\r\nHost: "));
  client.print(home);
  client.print(F("\r\n\r\n"));
  char line[200];
  if (!readLine(client, line, sizeof(line)) || !strstr(line, " 200")) return false;
  while (readLine(client, line, sizeof(line))) if (!line[0]) return true;
  return false;
}

// --- Files ------------------------------------------------------------------------------------------

bool hasContent(const char* name, const char* expected) {
  File file = WLED_FS.open(name, "r");
  if (!file) return false;
  uint8_t buffer[256], digest[32];
  betterHashBegin();
  for (size_t size; (size = file.read(buffer, sizeof(buffer))) > 0 && size <= sizeof(buffer);) {
    betterHashAdd(buffer, size);
    yield();
  }
  file.close();
  betterHashEnd(digest);
  char actual[65];
  toHex(digest, actual);
  return !strcmp(actual, expected);
}

// Copy the network settings of the present cfg.json, as "nw":{...},"ap":{...}, to the new one.
void copyNetwork(File& out) {
  File in = WLED_FS.open(CONFIG, "r");
  if (!in) return;
  uint8_t buffer[128];
  int depth = 0;
  bool quoted = false, escaped = false, expectKey = false, isKey = false, copying = false;
  char key[8] = "";
  size_t length = 0;
  for (size_t size; (size = in.read(buffer, sizeof(buffer))) > 0 && size <= sizeof(buffer);) {
    for (size_t i = 0; i < size; i++) {
      const char c = buffer[i];
      if (quoted) {
        if (escaped) escaped = false;
        else if (c == '\\') escaped = true;
        else if (c == '"') quoted = false;
        if (isKey) {
          if (quoted) { if (length < sizeof(key) - 1) key[length++] = c; }
          else { key[length] = '\0'; isKey = expectKey = false; }
          continue;
        }
      } else if (c == '"') {
        quoted = true;
        if (depth == 1 && expectKey) { isKey = true; length = 0; continue; }
      } else if (c == '{' || c == '[') {
        if (++depth == 1) { expectKey = true; continue; }
      } else if (c == '}' || c == ']') {
        if (--depth == 0) { if (copying) out.print(","); in.close(); return; }
      } else if (depth == 1 && c == ',') {
        if (copying) out.print(",");
        copying = false;
        expectKey = true;
        continue;
      } else if (depth == 1 && c == ':') {
        copying = !strcmp(key, "nw") || !strcmp(key, "ap") || !strcmp(key, "eth");
        if (copying) { out.print("\""); out.print(key); out.print("\":"); }
        continue;
      }
      if (copying) out.write(static_cast<uint8_t>(c));
    }
  }
  in.close();
}

// Get a file, and put it in place only if it is complete and what was signed for.
bool fetch(const char* expected, size_t size, const char* name) {
  const bool config = !strcmp(name, CONFIG);
  if (!config && hasContent(name, expected)) return true;
  char path[67] = "/";
  strcpy(path + 1, expected);
  WiFiClient client;
  if (!ask(client, path)) return false;
  File file = WLED_FS.open(TEMPORARY, "w");
  if (!file) return false;
  bool good = true;
  uint8_t buffer[256], digest[32];
  betterHashBegin();
  for (size_t done = 0; good && done < size;) {
    const int first = readByte(client);
    if (first < 0) { good = false; break; }
    buffer[0] = first;
    size_t length = 1;
    while (length < sizeof(buffer) && done + length < size && client.available()) buffer[length++] = client.read();
    betterHashAdd(buffer, length);
    size_t from = 0;
    if (config && !done) {
      good = buffer[0] == '{';
      file.print("{");
      copyNetwork(file);
      from = 1;
    }
    good = good && file.write(buffer + from, length - from) == length - from;
    done += length;
    yield();
  }
  file.close();
  client.stop();
  betterHashEnd(digest);
  char actual[65];
  toHex(digest, actual);
  good = good && !strcmp(actual, expected) && WLED_FS.rename(TEMPORARY, name);
  if (!good) WLED_FS.remove(TEMPORARY);
  return good;
}

// --- The configuration ------------------------------------------------------------------------------

struct Entry { char hash[65]; size_t size; char name[40]; };

enum Result { UNREACHABLE, NOTHING, READY };

Result getConfiguration() {
  char nonce[33], path[230];
  betterRandom(nonce);
  snprintf_P(path, sizeof(path), PSTR("?mac=%s&nonce=%s&have=%s&keys=%s"), escapedMac.c_str(), nonce, revision,
             betterKeyIds("").c_str());
  char signature[130], fresh[66], line[130];
  std::vector<Entry> files;
  uint8_t digest[32];
  {
    WiFiClient client;
    if (!ask(client, path) || !readLine(client, signature, sizeof(signature))) return UNREACHABLE;
    betterHashBegin();
    betterHashAdd("BetterWLED-CFG1", 15);
    betterHashAdd(escapedMac.c_str(), 12);
    betterHashAdd(nonce, 32);
    bool good = readLine(client, fresh, sizeof(fresh));
    if (good) { betterHashAdd(fresh, strlen(fresh)); betterHashAdd("\n", 1); }
    while (good && readLine(client, line, sizeof(line))) {
      betterHashAdd(line, strlen(line));
      betterHashAdd("\n", 1);
      // <64 digits> <size> <name>
      Entry entry;
      char* end;
      good = strlen(line) > 67 && line[64] == ' ' && files.size() < MAX_FILES;
      if (!good) break;
      line[64] = '\0';
      strcpy(entry.hash, line);
      entry.size = strtoul(line + 65, &end, 10);
      good = isHash(entry.hash) && *end == ' ' && strlen(end + 1) < sizeof(entry.name) - 1 && !strchr(end + 1, '/');
      if (!good) break;
      entry.name[0] = '/';
      strcpy(entry.name + 1, end + 1);
      files.push_back(entry);
    }
    betterHashEnd(digest);
    if (!good) return UNREACHABLE;
  }
  if (!betterVerify(digest, signature)) return UNREACHABLE;  // not our Home Assistant
  if (!strcmp(fresh, "none")) return NOTHING;
  if (!isHash(fresh)) return UNREACHABLE;
  if (!strcmp(fresh, revision) && WLED_FS.exists(CONFIG)) return READY;
  for (const Entry& entry : files) if (!fetch(entry.hash, entry.size, entry.name)) return UNREACHABLE;
  return writeRevision(fresh) ? READY : UNREACHABLE;
}

#ifndef BETTER_TEST
// --- The network, as WLED would connect to it -------------------------------------------------------

void readNetwork() {
  deserializeConfigSec();  // passwords
  if (!requestJSONBufferLock(JSON_LOCK_CFG_DES)) return;
  StaticJsonDocument<128> filter;
  filter["id"]["mdns"] = true;
  filter["nw"] = true;
  filter["eth"] = true;
  filter["wifi"] = true;
  if (readObjectFromFile(CONFIG, nullptr, pDoc, &filter)) {
    JsonObject root = pDoc->as<JsonObject>();
    if (const char* name = root["id"]["mdns"]) strlcpy(cmDNS, name, sizeof(cmDNS));
    size_t n = 0;
    for (JsonObject wifi : root["nw"]["ins"].as<JsonArray>()) {
      if (n >= WLED_MAX_WIFI_COUNT) break;
      if (n >= multiWiFi.size()) multiWiFi.resize(n + 1);
      const char* ssid = wifi["ssid"] | "";
      if (ssid[0]) strlcpy(multiWiFi[n].clientSSID, ssid, sizeof(multiWiFi[n].clientSSID));
      for (size_t i = 0; i < 4; i++) {
        multiWiFi[n].staticIP[i] = wifi["ip"][i] | 0;
        multiWiFi[n].staticGW[i] = wifi["gw"][i] | 0;
        multiWiFi[n].staticSN[i] = wifi["sn"][i] | (i < 3 ? 255 : 0);
      }
      n++;
    }
    for (size_t i = 0; i < 4; i++) dnsAddress[i] = root["nw"]["dns"][i] | dnsAddress[i];
#ifdef ARDUINO_ARCH_ESP32
    txPower = root["wifi"]["txpwr"] | txPower;
#endif
#ifdef WLED_USE_ETHERNET
    ethernetType = root["eth"]["type"] | ethernetType;
#endif
  }
  releaseJSONBufferLock();
}

void connect(size_t n) {
  const auto& wifi = multiWiFi[n];
  if (!wifi.clientSSID[0]) return;
  WiFi.disconnect();
  if (uint32_t(wifi.staticIP) && uint32_t(wifi.staticGW)) WiFi.config(wifi.staticIP, wifi.staticGW, wifi.staticSN, dnsAddress);
  else WiFi.config(IPAddress((uint32_t)0), IPAddress((uint32_t)0), IPAddress((uint32_t)0));
  WiFi.begin(wifi.clientSSID, wifi.clientPass);
}

void startNetwork() {
  readNetwork();
  char hostname[64] = "";
  getWLEDhostname(hostname, sizeof(hostname), true);
#ifdef ARDUINO_ARCH_ESP32
  WiFi.setHostname(hostname);
  WiFi.mode(WIFI_STA);
  WiFi.setTxPower(wifi_power_t(txPower));
#else
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.hostname(hostname);
#endif
#ifdef WLED_USE_ETHERNET
  initEthernet();
#endif
}

void networkReady() {
#ifdef WLED_USE_ETHERNET
  // WLED turns WiFi off when Ethernet connects, but does not listen for that yet.
  if (Network.isEthernet()) {
    WiFi.disconnect(true);
    lastReconnectAttempt = millis();
    showWelcomePage = false;
  }
#endif
}

bool online() { return WLED_CONNECTED; }
size_t networks() { return multiWiFi.size(); }
#else
#include "fake_network.h"
#endif

}  // namespace

// In laptop mode and after a safe start, what WLED runs with has no pins, so the app must not save that.
const char* betterSyncState() { return *betterSafeReason() && !betterSafeWithPins() ? betterSafeReason() : betterLaptop ? "laptop" : state; }
const char* betterSyncRevision() { return revision; }

bool betterSyncAccept(const char* fresh) {
  if (!isHash(fresh) || !writeRevision(fresh)) return false;
  state = "home";
  return true;
}

static void getOrWait() {
  readRevision();
  const bool stored = WLED_FS.exists(CONFIG);
  const unsigned long started = millis();
  unsigned long tried = 0;
  size_t next = 0;
  bool connecting = false;
  startNetwork();
  while (millis() - started < BETTER_PATIENCE) {
    if (online()) {
      betterWifiStarted();
      const Result result = getConfiguration();
      if (result == READY) { state = "home"; return; }
      // Home Assistant has nothing for this device yet, so there is nothing to wait for.
      if (result == NOTHING) { if (stored) state = "stored"; return; }
      delay(2000);
    } else if (!connecting || millis() - tried > 15000) {
      connect(next);
      next = (next + 1) % networks();
      tried = millis();
      connecting = true;
    }
    delay(20);
  }
  if (WLED_FS.exists(CONFIG)) state = "stored";
}

void betterSync() {
  betterSafeStart();
  getOrWait();
  betterWifiStarted();
  betterLog(!strcmp(state, "home") ? "Configuration: from Home Assistant" : !strcmp(state, "stored") ? "Configuration: its own copy" : "Configuration: none yet, so no pins are used");
  networkReady();
}
