// Added to WLED by Better WLED: ESP-NOW Ring. Controllers pass on commands for one that has no WiFi.
//
// The app gives a command to a controller it reaches (POST /better/ring?to=<MAC address>&id=<number>). That one sends
// it by ESP-NOW, the others repeat it, and the one it is for carries it out and answers with its state in the same way.
// The app then collects the answer (GET /better/ring?id=<number>). GET /better/ring says who hears whom.
//
// A command is only carried out with a code made with this controller's own key, which the app put into its firmware, and
// once: its number must be higher than the last one, and it names the present start of the controller. What is sent can be
// heard by others nearby, so no settings or passwords go this way: only the state of the lights, and new firmware
// (better_update.cpp). Firmware has the WiFi password in it, so that is encrypted, also with the controller's own key.
//
// ESP-NOW only works between controllers on the same WiFi channel. One without WiFi would search all channels for its
// network the whole time and hear nothing. So it looks for the others and stays on their channel between two attempts.
#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"

// WLED's own ESP-NOW cannot be used at the same time.
#ifndef WLED_DISABLE_ESPNOW
void betterRingStart() {}
void betterRingStop() {}
void betterRingLoop() {}
#ifndef BETTER_TEST
void betterRingInit(AsyncWebServer& server) {}
#endif
#else

#ifdef ESP8266
#include <bearssl/bearssl_hash.h>
#include <espnow.h>
#include <user_interface.h>
#else
#include <mbedtls/sha256.h>
#ifndef BETTER_TEST
#include <esp_now.h>
#include <esp_wifi.h>
#endif
#endif

namespace {

#ifdef ESP8266
constexpr size_t RECEIVED = 5, SENDING = 6, NEIGHBOURS = 12, MAX_ANSWER = 12, MAX_COMMAND = 12;
#else
constexpr size_t RECEIVED = 16, SENDING = 16, NEIGHBOURS = 32, MAX_ANSWER = 24, MAX_COMMAND = 24;
#endif
constexpr size_t SMALL = 8;                     // parts. All of a larger command are only sent once, then those that are missing
constexpr uint8_t HOPS = 3;                     // how often a frame is repeated by others
constexpr size_t CODE = 16;                     // of the 32 bytes of the HMAC
constexpr size_t SEEN = 64;
constexpr unsigned long HELLO = 10000;          // ms
constexpr unsigned long GONE = 35000;           // a neighbour that is not heard this long
constexpr unsigned long GIVE_UP = 11000;        // on an answer
constexpr unsigned long CONNECTING = 6000;      // what an attempt to connect to the WiFi gets
constexpr unsigned long AGAIN = 400;            // until a command is repeated
constexpr unsigned long BUSY = 60000;           // at most this long without trying the WiFi, while it is being controlled
constexpr unsigned long ON_CHANNEL = 250;       // while looking for the others
constexpr uint8_t CHANNELS = 13;
constexpr unsigned long LEAVING = 100;          // at most this long until the last frames are out, before the radio stops

struct __attribute__((packed)) Frame {
  char mark[2];       // "BR"
  uint8_t group[4];   // of the Home Assistant this belongs to
  uint8_t type;       // 'H': I am here, '?': who is here, 'C': part of a command, 'R': part of the answer,
                      // 'N': which parts of a command have arrived
  uint8_t hops;       // left
  uint8_t mac[6];     // C: who it is for; otherwise who it is from
  uint8_t id[4];
  uint8_t attempt, part, parts;
  uint8_t data[229];  // H: whether it has WiFi, and the channel
};
constexpr size_t HEAD = sizeof(Frame) - sizeof(Frame::data), PART = sizeof(Frame::data);
static_assert(sizeof(Frame) == 250, "ESP-NOW sends at most 250 bytes");

struct Slot { unsigned long at; uint8_t size; int8_t rssi; Frame frame; };
struct Neighbour { uint8_t mac[6]; uint8_t hops; int8_t rssi; bool wifi; unsigned long at; };

struct Ring {
  uint8_t mac[6], group[4], key[16];
  Slot received[RECEIVED], sending[SENDING];
  volatile uint8_t receivedFrom, receivedCount;
  Neighbour neighbours[NEIGHBOURS];
  uint32_t seen[SEEN];
  size_t seenNext;
  uint8_t boot[4];
  unsigned long hello, sent;
  uint32_t counter;
  // A command that is passed on, and its answer.
  uint8_t* command;
  size_t commandSize, commandNext;
  uint8_t to[6], id[4], attempt;
  uint32_t missing;                 // its parts that are still to be sent, one bit for each
  bool asking;
  unsigned long asked, tried;
  uint8_t* answer;
  uint8_t answerParts, answerLast;  // the size of the last part
  uint32_t answerHas;               // one bit for each part
  // A command for this controller, and what it answers.
  uint8_t* mine;
  uint8_t mineParts, mineLast, mineId[4];
  bool complete;
  uint8_t mineAttempt;
  uint32_t mineHas, last;           // last: the number of the last one that was carried out
  uint8_t *reply, replyId[4], replyAttempt;
  size_t replySize, replyNext;
  unsigned long replied;
};
Ring* ring = nullptr;
bool on = false;            // the radio
uint8_t channel = 0;        // where the others are
unsigned long heard = 0;    // the last time
// Without WiFi: trying to connect, staying where the others are, or looking for them.
enum { TRYING, HOLDING, LOOKING } mode = TRYING;
unsigned long moved = 0, holding = 0;
uint8_t lookingAt = 0;

#ifdef ESP8266
#define LOCK noInterrupts()
#define UNLOCK interrupts()
#elif defined(BETTER_TEST)
#define LOCK
#define UNLOCK
#else
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
#define LOCK portENTER_CRITICAL(&mux)
#define UNLOCK portEXIT_CRITICAL(&mux)
#endif

// --- The code of a message ----------------------------------------------------------------------------

// Not the hash of better_trust.cpp: an update may be using that.
struct Hash {
#ifdef ESP8266
  br_sha256_context context;
  Hash() { br_sha256_init(&context); }
  void add(const void* data, size_t size) { br_sha256_update(&context, data, size); }
  void end(uint8_t* digest) { br_sha256_out(&context, digest); }
#else
  mbedtls_sha256_context context;
  Hash() { mbedtls_sha256_init(&context); mbedtls_sha256_starts(&context, 0); }
  ~Hash() { mbedtls_sha256_free(&context); }
  void add(const void* data, size_t size) { mbedtls_sha256_update(&context, static_cast<const uint8_t*>(data), size); }
  void end(uint8_t* digest) { mbedtls_sha256_finish(&context, digest); }
#endif
};

// HMAC-SHA256 with this controller's key, over what kind of message it is, this controller, the number and the content.
void makeCode(char kind, const uint8_t* id, const uint8_t* data, size_t size, uint8_t* out) {
  uint8_t pad[64], digest[32];
  for (size_t i = 0; i < 64; i++) pad[i] = (i < sizeof(ring->key) ? ring->key[i] : 0) ^ 0x36;
  {
    Hash inner;
    inner.add(pad, 64);
    inner.add(&kind, 1);
    inner.add(ring->mac, 6);
    inner.add(id, 4);
    inner.add(data, size);
    inner.end(digest);
  }
  for (uint8_t& byte : pad) byte ^= 0x36 ^ 0x5c;
  Hash outer;
  outer.add(pad, 64);
  outer.add(digest, 32);
  outer.end(digest);
  memcpy(out, digest, CODE);
}

void putNumber(uint8_t* out, uint32_t value) { for (int i = 3; i >= 0; i--, value >>= 8) out[i] = value; }

// Encrypts or decrypts a piece of firmware. Never twice in the same way: no number is used again in one start.
void cipher(const uint8_t* id, uint8_t* data, size_t size) {
  uint8_t block[32], counter[4];
  for (size_t i = 0; i < size; i++) {
    if (i % 32 == 0) {
      putNumber(counter, i / 32);
      Hash stream;
      stream.add("BetterRing-ENC1", 15);
      stream.add(ring->key, sizeof(ring->key));
      stream.add(ring->boot, 4);
      stream.add(id, 4);
      stream.add(counter, 4);
      stream.end(block);
    }
    data[i] ^= block[i % 32];
  }
}

uint32_t number(const uint8_t* id) { return (uint32_t)id[0] << 24 | (uint32_t)id[1] << 16 | id[2] << 8 | id[3]; }

bool readHex(const char* hex, uint8_t* out, size_t size) {
  if (strlen(hex) != 2 * size) return false;
  for (size_t i = 0; i < 2 * size; i++) {
    const char c = hex[i];
    const int digit = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
    if (digit < 0) return false;
    out[i / 2] = i % 2 ? out[i / 2] | digit : digit << 4;
  }
  return true;
}

// --- The radio and WLED -------------------------------------------------------------------------------

void arrived(const uint8_t* data, size_t size, int rssi) {
  if (!ring || size < HEAD || size > sizeof(Frame) || data[0] != 'B' || data[1] != 'R' || memcmp(data + 2, ring->group, 4)) return;
  LOCK;
  if (ring->receivedCount < RECEIVED) {
    Slot& slot = ring->received[(ring->receivedFrom + ring->receivedCount) % RECEIVED];
    slot.size = size;
    slot.rssi = rssi;
    memcpy(&slot.frame, data, size);
    ring->receivedCount = ring->receivedCount + 1;
  }
  UNLOCK;
}

#ifdef BETTER_TEST
#include "fake_radio.h"
#else

const uint8_t EVERYONE[6] = {255, 255, 255, 255, 255, 255};

bool hasWifi() { return WLED_CONNECTED; }

// Frames the driver still has. It tells when each has been sent.
volatile uint8_t leaving = 0;
bool radioBusy() { return leaving; }
void left() { LOCK; if (leaving) leaving = leaving - 1; UNLOCK; }
void leaves() { LOCK; if (leaving < 255) leaving = leaving + 1; UNLOCK; }

#ifdef ESP8266
void received(uint8_t* mac, uint8_t* data, uint8_t size) {
  // As in QuickEspNow: the signal strength, plus 100, is in the header that the SDK received this frame with.
  arrived(data, size, static_cast<int8_t>(*(data - 51)) - 100);
}
bool radioStart() {
  wifi_set_sleep_type(NONE_SLEEP_T);
  if (esp_now_init()) return false;
  leaving = 0;
  esp_now_set_self_role(ESP_NOW_ROLE_COMBO);
  esp_now_register_send_cb([](uint8_t*, uint8_t) { left(); });
  esp_now_register_recv_cb(received);
  return !esp_now_add_peer(const_cast<uint8_t*>(EVERYONE), ESP_NOW_ROLE_COMBO, 0, nullptr, 0);
}
void radioStop() { esp_now_unregister_recv_cb(); esp_now_unregister_send_cb(); esp_now_deinit(); }
bool radioSend(const Frame& frame, size_t size) {
  leaves();
  if (!esp_now_send(const_cast<uint8_t*>(EVERYONE), reinterpret_cast<uint8_t*>(const_cast<Frame*>(&frame)), size)) return true;
  left();
  return false;
}
uint8_t radioChannel() { return wifi_get_channel(); }
void setRadioChannel(uint8_t to) { wifi_set_channel(to); }
bool associated() { return wifi_station_get_connect_status() == STATION_GOT_IP; }
void pauseWifi() { wifi_station_set_reconnect_policy(false); wifi_station_disconnect(); }
void resumeWifi() { wifi_station_set_reconnect_policy(true); wifi_station_connect(); }
void letReconnect() { wifi_station_set_reconnect_policy(true); }
void leaveReconnecting() {}
#else
#if ESP_IDF_VERSION_MAJOR >= 5
void received(const esp_now_recv_info_t* from, const uint8_t* data, int size) { arrived(data, size, from->rx_ctrl->rssi); }
#else
void received(const uint8_t* mac, const uint8_t* data, int size) {
  // As in QuickEspNow: the frame is still in the buffer it was received in, after its headers.
  constexpr size_t BEFORE = 39;
  const auto* packet = reinterpret_cast<const wifi_promiscuous_pkt_t*>(data - sizeof(wifi_pkt_rx_ctrl_t) - BEFORE);
  arrived(data, size, packet->rx_ctrl.rssi);
}
#endif
bool radioStart() {
  WiFi.setSleep(false);  // asleep, it would miss most frames
  if (esp_now_init() != ESP_OK) return false;
  leaving = 0;
  esp_now_register_recv_cb(received);
  esp_now_register_send_cb([](const uint8_t*, esp_now_send_status_t) { left(); });
  esp_now_peer_info_t everyone = {};
  memcpy(everyone.peer_addr, EVERYONE, 6);
  everyone.channel = 0;  // whichever the radio is on
  everyone.ifidx = WIFI_IF_STA;
  return esp_now_add_peer(&everyone) == ESP_OK;
}
void radioStop() { esp_now_unregister_recv_cb(); esp_now_unregister_send_cb(); esp_now_deinit(); }
bool radioSend(const Frame& frame, size_t size) {
  leaves();
  if (esp_now_send(EVERYONE, reinterpret_cast<const uint8_t*>(&frame), size) == ESP_OK) return true;
  left();
  return false;
}
uint8_t radioChannel() {
  uint8_t primary = 0;
  wifi_second_chan_t second;
  esp_wifi_get_channel(&primary, &second);
  return primary;
}
void setRadioChannel(uint8_t to) { esp_wifi_set_channel(to, WIFI_SECOND_CHAN_NONE); }
bool associated() { wifi_ap_record_t about; return esp_wifi_sta_get_ap_info(&about) == ESP_OK; }
void pauseWifi() { WiFi.setAutoReconnect(false); esp_wifi_disconnect(); }
void resumeWifi() { WiFi.setAutoReconnect(true); esp_wifi_connect(); }
void letReconnect() { WiFi.setAutoReconnect(true); }
// When the WiFi is lost, Arduino connects again in a task of its own, while WLED takes the whole driver down and starts
// it anew. Both at once can crash, so once there is a connection that is left to WLED.
void leaveReconnecting() { if (WiFi.getAutoReconnect()) WiFi.setAutoReconnect(false); }
#endif

bool hotspotInUse() {
  if (!apActive) return false;
#ifdef ESP8266
  return wifi_softap_get_station_num() > 0;
#else
  wifi_sta_list_t stations;
  return esp_wifi_ap_get_sta_list(&stations) == ESP_OK && stations.num > 0;
#endif
}
bool hotspot() { return apActive; }
bool wantsWifi() { return WLED_WIFI_CONFIGURED && !Network.isEthernet(); }
unsigned long connectingSince() { return lastReconnectAttempt; }
void postponeWifi(unsigned long since) { lastReconnectAttempt = since ? since : 1; }

// As a command to /json/state. False if WLED is busy, so that it is tried again.
bool carryOut(const uint8_t* json, size_t size, String& state) {
  if (!requestJSONBufferLock(JSON_LOCK_NOTIFY)) return false;
  bool good = !size || (!deserializeJson(*pDoc, reinterpret_cast<const char*>(json), size) && pDoc->is<JsonObject>());
  if (good && size) deserializeState(pDoc->as<JsonObject>());
  pDoc->clear();
  if (good) {
    serializeState(pDoc->to<JsonObject>());
    // Too much to send: without the segments, the app knows at least the rest.
    if (measureJson(*pDoc) > MAX_ANSWER * PART - CODE - 8) pDoc->remove("seg");
    serializeJson(*pDoc, state);
  }
  releaseJSONBufferLock();
  return true;
}
#endif

// --- Sending ------------------------------------------------------------------------------------------

void prepare(Frame& frame, char type, const uint8_t* mac, const uint8_t* id, uint8_t hops) {
  memcpy(frame.mark, "BR", 2);
  memcpy(frame.group, ring->group, 4);
  frame.type = type;
  frame.hops = hops;
  memcpy(frame.mac, mac, 6);
  memcpy(frame.id, id, 4);
  frame.attempt = frame.part = 0;
  frame.parts = 1;
}

void queue(const Frame& frame, size_t size, unsigned long wait) {
  for (Slot& slot : ring->sending) {
    if (slot.size) continue;
    slot.at = millis() + wait;
    slot.size = size;
    memcpy(&slot.frame, &frame, size);
    return;
  }
}

void sayHello(uint8_t hops, unsigned long wait, char type = 'H') {
  Frame frame;
  uint8_t id[4];
  putNumber(id, number(ring->boot) + ++ring->counter);
  prepare(frame, type, ring->mac, id, hops);
  frame.data[0] = hasWifi();
  frame.data[1] = channel;
  queue(frame, HEAD + 2, wait);
}

// The next part of a message, if there is one.
bool sendPart(char type, const uint8_t* mac, const uint8_t* id, uint8_t attempt, const uint8_t* data, size_t size, size_t& next) {
  const size_t parts = (size + PART - 1) / PART;
  if (!data || next >= parts) return false;
  Frame frame;
  prepare(frame, type, mac, id, HOPS);
  frame.attempt = attempt;
  frame.part = next;
  frame.parts = parts;
  const size_t length = next + 1 < parts ? PART : size - next * PART;
  memcpy(frame.data, data + next * PART, length);
  if (radioSend(frame, HEAD + length)) next++;
  return true;
}

// Whether something was sent.
bool sendNext() {
  const unsigned long now = millis();
  for (Slot& slot : ring->sending) {
    if (!slot.size || (long)(now - slot.at) < 0) continue;
    if (!radioSend(slot.frame, slot.size) && now - slot.at < 100) return false;
    slot.size = 0;
    return true;
  }
  if (sendPart('R', ring->mac, ring->replyId, ring->replyAttempt, ring->reply, ring->replySize, ring->replyNext)) return true;
  // The web server's task may replace the command.
  Frame frame;
  size_t length = 0;
  LOCK;
  const size_t parts = (ring->commandSize + PART - 1) / PART;
  if (ring->asking && ring->command) {
    while (ring->commandNext < parts && !(ring->missing >> ring->commandNext & 1)) ring->commandNext++;
    if (ring->commandNext < parts) {
      prepare(frame, 'C', ring->to, ring->id, HOPS);
      frame.attempt = ring->attempt;
      frame.part = ring->commandNext;
      frame.parts = parts;
      length = ring->commandNext + 1 < parts ? PART : ring->commandSize - ring->commandNext * PART;
      memcpy(frame.data, ring->command + ring->commandNext * PART, length);
    }
  }
  UNLOCK;
  if (!length) return false;
  // Many frames in a row are only repeated by others if they are needed.
  if (parts > SMALL && ring->attempt < 10) for (const Neighbour& one : ring->neighbours)
    if (one.at && !one.hops && now - one.at < GONE && !memcmp(one.mac, frame.mac, 6)) frame.hops = 0;
  if (!radioSend(frame, HEAD + length)) return false;
  LOCK;
  if (!memcmp(frame.id, ring->id, 4) && frame.attempt == ring->attempt && ring->commandNext == frame.part) ring->commandNext++;
  UNLOCK;
  ring->tried = now;
  return true;
}

// --- Receiving ----------------------------------------------------------------------------------------

bool isNew(const Frame& frame) {
  uint32_t mark = 2166136261u;
  const auto add = [&mark](const uint8_t* data, size_t size) { for (size_t i = 0; i < size; i++) mark = (mark ^ data[i]) * 16777619u; };
  add(&frame.type, 1);
  add(frame.mac, sizeof(frame.mac) + sizeof(frame.id) + 2);  // and the attempt and part
  for (const uint32_t seen : ring->seen) if (seen == mark) return false;
  ring->seen[ring->seenNext++ % SEEN] = mark;
  return true;
}

void meet(const Frame& frame, int rssi) {
  const unsigned long now = millis();
  const uint8_t hops = HOPS - min(frame.hops, HOPS);
  Neighbour* place = nullptr;
  for (Neighbour& one : ring->neighbours) {
    if (one.at && !memcmp(one.mac, frame.mac, 6)) { place = &one; break; }
    if (!place || !one.at || (place->at && one.at < place->at)) place = &one;  // a free one, or the oldest
  }
  const bool same = place->at && !memcmp(place->mac, frame.mac, 6);
  if (same && place->hops < hops && now - place->at < GONE) return;  // it is heard more directly
  memcpy(place->mac, frame.mac, 6);
  place->hops = hops;
  place->rssi = rssi;
  place->wifi = frame.data[0];
  place->at = now ? now : 1;
}

// Put a part of a message in its place. True once all are there.
bool collect(uint8_t*& all, uint8_t& parts, uint8_t& last, uint32_t& has, const Frame& frame, size_t size, size_t most) {
  if (!frame.parts || frame.parts > most || frame.part >= frame.parts || (frame.part + 1 < frame.parts && size != PART)) return false;
  if (!all || parts != frame.parts) {
    free(all);
    has = 0;
    all = static_cast<uint8_t*>(malloc(frame.parts * PART));
    if (!all) return false;
    parts = frame.parts;
  }
  memcpy(all + frame.part * PART, frame.data, size);
  if (frame.part + 1 == frame.parts) last = size;
  has |= 1u << frame.part;
  return has == (1u << parts) - 1;
}

// All parts of a command are here: code, the start it is meant for, then the JSON.
void obey(uint8_t attempt) {
  const size_t size = (ring->mineParts - 1) * PART + ring->mineLast;
  uint8_t code[CODE];
  if (size < CODE + 4) return;
  makeCode('C', ring->mineId, ring->mine + CODE, size - CODE, code);
  uint8_t difference = 0;
  for (size_t i = 0; i < CODE; i++) difference |= code[i] ^ ring->mine[i];
  if (difference) return;
  if (mode == HOLDING && !hasWifi() && (millis() - holding < BUSY || betterUpdating())) postponeWifi(millis() - CONNECTING);
  String state;
  if (!memcmp(ring->mine + CODE, ring->boot, 4) && number(ring->mineId) > ring->last) {
    uint8_t* content = ring->mine + CODE + 4;
    const size_t length = size - CODE - 4;
    if (length > 6 && content[0] == 'U' && content[1] == 'D') cipher(ring->mineId, content + 6, length - 6);  // after the offset
    if (!(length && content[0] == 'U' ? betterUpdateCommand(content, length, state) : carryOut(content, length, state))) return;  // the next attempt
    ring->last = number(ring->mineId);
  }
  // Without a state, this tells the app which start and number are right.
  free(ring->reply);
  ring->replySize = CODE + 8 + state.length();
  ring->reply = static_cast<uint8_t*>(malloc(ring->replySize));
  if (!ring->reply) return;
  memcpy(ring->reply + CODE, ring->boot, 4);
  putNumber(ring->reply + CODE + 4, ring->last);
  memcpy(ring->reply + CODE + 8, state.c_str(), state.length());
  makeCode('R', ring->mineId, ring->reply + CODE, ring->replySize - CODE, ring->reply);
  memcpy(ring->replyId, ring->mineId, 4);
  ring->replyAttempt = attempt;
  ring->replyNext = 0;
  ring->replied = millis();
}

// Not part of handle(), which would then need this memory while a command is carried out.
void __attribute__((noinline)) passOn(const Frame& frame, size_t size) {
  Frame again = frame;
  again.hops--;
  queue(again, size, random(2, 25));  // not all at once
}

void __attribute__((noinline)) sayWhatArrived(uint8_t attempt) {
  Frame frame;
  prepare(frame, 'N', ring->mac, ring->mineId, HOPS);
  frame.attempt = attempt;
  putNumber(frame.data, ring->mineHas);
  queue(frame, HEAD + 4, 0);
}

void handle(const Slot& slot) {
  const Frame& frame = slot.frame;
  const size_t size = slot.size - HEAD;
  const bool forMe = !memcmp(frame.mac, ring->mac, 6);
  if (frame.type != 'C' && forMe) return;  // it comes back from someone who passed it on
  if (!isNew(frame)) return;
  if (frame.type == '?') { sayHello(0, random(5, 80)); return; }
  if (frame.type == 'H') {
    if (size < 2) return;
    meet(frame, slot.rssi);
    // Not the one it was heard on: those next to it are heard too.
    if (!hasWifi() && frame.data[1] >= 1 && frame.data[1] <= CHANNELS) {
      if (mode == HOLDING && channel != frame.data[1]) setRadioChannel(frame.data[1]);
      channel = frame.data[1];
    }
    if (channel) heard = millis();
  } else if (frame.type == 'C' && forMe) {
    if (ring->reply && !memcmp(frame.id, ring->replyId, 4)) {  // the answer got lost
      if (frame.attempt != ring->replyAttempt) { ring->replyAttempt = frame.attempt; ring->replyNext = 0; }
      return;
    }
    if (memcmp(frame.id, ring->mineId, 4)) { memcpy(ring->mineId, frame.id, 4); ring->mineHas = 0; }
    if (collect(ring->mine, ring->mineParts, ring->mineLast, ring->mineHas, frame, size, MAX_COMMAND)) {
      ring->mineAttempt = frame.attempt;
      ring->complete = true;
    } else if (frame.parts > SMALL && frame.part + 1 == frame.parts) sayWhatArrived(frame.attempt);
    return;
  } else if (frame.type == 'N') {
    bool wanted = false;
    LOCK;
    if (ring->asking && size == 4 && !memcmp(frame.id, ring->id, 4) && !memcmp(frame.mac, ring->to, 6)) {
      wanted = true;
      const size_t parts = (ring->commandSize + PART - 1) / PART;
      if (frame.attempt == ring->attempt && parts > SMALL) {
        ring->missing = ~number(frame.data) | 1u << (parts - 1);  // the last one is answered
        ring->attempt++;
        ring->commandNext = 0;
      }
    }
    UNLOCK;
    if (wanted) return;
  } else if (frame.type == 'R') {
    uint8_t* old = nullptr;
    bool wanted = false;
    LOCK;
    wanted = ring->asking && !memcmp(frame.id, ring->id, 4) && !memcmp(frame.mac, ring->to, 6);
    if (wanted) { old = ring->answer; ring->answer = nullptr; }  // the web server's task leaves it alone meanwhile
    UNLOCK;
    if (wanted) {
      uint8_t parts = ring->answerParts, last = ring->answerLast;
      uint32_t has = old ? ring->answerHas : 0;
      const bool complete = collect(old, parts, last, has, frame, size, MAX_ANSWER);
      LOCK;
      const bool still = !memcmp(frame.id, ring->id, 4);
      if (still) {
        ring->answer = old;
        ring->answerParts = parts;
        ring->answerLast = last;
        ring->answerHas = has;
        if (complete) ring->asking = false;
      }
      UNLOCK;
      if (!still) free(old);
      return;
    }
  } else if (frame.type != 'C') return;
  if (!frame.hops) return;
  passOn(frame, slot.size);
}

// --- Without WiFi: stay where the others are ----------------------------------------------------------


void stayInTouch() {
  if (hasWifi()) {
    channel = radioChannel();
    mode = TRYING;
    leaveReconnecting();
    return;
  }
  if (!wantsWifi() || hotspotInUse() || (mode == TRYING && (associated() || millis() - connectingSince() < CONNECTING))) return;
  const unsigned long now = millis();
  const bool known = channel && heard && now - heard < 60000;
  if (mode == TRYING) {
    if (known) {
      pauseWifi();
      setRadioChannel(channel);
      mode = HOLDING;
      holding = now;
      ring->hello = now - HELLO;
    } else if (!hotspot() && lookingAt == 0) {
      pauseWifi();
      mode = LOOKING;
      moved = now - ON_CHANNEL;
    }
    return;
  }
  if (mode == LOOKING) {
    if (known) { setRadioChannel(channel); mode = HOLDING; holding = now; ring->hello = now - HELLO; return; }
    if (now - moved < ON_CHANNEL) return;
    if (lookingAt >= CHANNELS) {  // nobody is there: back to the WiFi for the rest of this attempt
      mode = TRYING;
      resumeWifi();
      return;
    }
    setRadioChannel(++lookingAt);
    moved = now;
    sayHello(0, 20, '?');
  }
}

}  // namespace

void betterRingStop() {
  if (!on) return;
  on = false;
  leaveReconnecting();
  // WLED takes the WiFi driver down next. A frame that is still on its way then would crash it.
  for (const unsigned long since = millis(); radioBusy() && millis() - since < LEAVING;) delay(1);
  radioStop();
}

// After each time WLED sets up the WiFi.
void betterRingStart() {
  if (!ring) {
    uint8_t key[16], some = 0;
    BETTER_GET(key, ringKey);
    for (const uint8_t byte : key) some |= byte;
    if (!some || !(ring = static_cast<Ring*>(calloc(1, sizeof(Ring))))) return;
    memcpy(ring->key, key, sizeof(key));
    BETTER_GET(ring->group, ringGroup);
    readHex(escapedMac.c_str(), ring->mac, 6);
    char start[33];
    betterRandom(start);
    start[8] = '\0';
    readHex(start, ring->boot, 4);
    ring->boot[0] |= 1;  // 0 is what the app says before it knows
  }
  mode = TRYING;
  lookingAt = 0;
  letReconnect();
  on = radioStart();
  if (!on) betterLog("ESP-NOW Ring could not start");
}

void betterRingLoop() {
  if (!on) return;
  stayInTouch();
  betterUpdateLoop();
  for (size_t i = 0; i < RECEIVED && ring->receivedCount && !ring->complete; i++) {
    static Slot slot;
    LOCK;
    memcpy(&slot, &ring->received[ring->receivedFrom], sizeof(slot));
    ring->receivedFrom = (ring->receivedFrom + 1) % RECEIVED;
    ring->receivedCount = ring->receivedCount - 1;
    UNLOCK;
    handle(slot);
  }
  if (ring->complete) {
    obey(ring->mineAttempt);
    ring->mineHas = 0;
    ring->complete = false;
  }
  const unsigned long now = millis();
  if (mode != LOOKING && now - ring->hello >= (hasWifi() ? HELLO : HELLO / 3)) {
    ring->hello = now - random(0, 500);
    sayHello(HOPS, 0);
  }
  if (ring->reply && now - ring->replied > 2 * GIVE_UP) { free(ring->reply); ring->reply = nullptr; }
  if (ring->asking) {
    if (now - ring->asked > GIVE_UP) ring->asking = false;
    else if (now - ring->tried > AGAIN && ring->commandNext * PART >= ring->commandSize) {  // since the last part was sent
      LOCK;
      const size_t parts = (ring->commandSize + PART - 1) / PART;
      ring->missing = parts > SMALL ? 1u << (parts - 1) : ~0u;  // of a large one, first ask what has arrived
      ring->tried = now;
      ring->attempt++;
      ring->commandNext = 0;
      UNLOCK;
    }
  }
  // Each takes about 3 ms, and WLED's loop may take longer.
  if (now - ring->sent > 4 * 3) ring->sent = now - 4 * 3;
  while (now - ring->sent >= 3 && sendNext()) ring->sent += 3;
}

// A command of the app for another controller. Returns the status for the answer to the app.
int betterRingAsk(const char* to, const char* id, const uint8_t* data, size_t size) {
  uint8_t mac[6], digits[4];
  if (!on) return 409;
  if (!readHex(to, mac, 6) || !readHex(id, digits, 4) || !memcmp(mac, ring->mac, 6) || size < CODE + 4) return 400;
  if (size > MAX_COMMAND * PART) return 413;
  uint8_t* copy = static_cast<uint8_t*>(malloc(size));
  if (!copy) return 503;
  memcpy(copy, data, size);
  LOCK;
  uint8_t *command = ring->command, *answer = ring->answer;
  ring->command = copy;
  ring->commandSize = size;
  ring->commandNext = 0;
  ring->attempt = 1;
  ring->missing = ~0u;
  memcpy(ring->to, mac, 6);
  memcpy(ring->id, digits, 4);
  ring->answer = nullptr;
  ring->answerHas = 0;
  ring->asked = ring->tried = millis();
  ring->asking = true;
  UNLOCK;
  free(command);
  free(answer);
  return 204;
}

// The answer: 200 and its size, 202 while it is not complete, 504 if none came.
int betterRingAnswer(const char* id, uint8_t*& data, size_t& size) {
  uint8_t digits[4];
  data = nullptr;
  size = 0;
  if (!on || !readHex(id, digits, 4)) return 400;
  uint8_t* copy = static_cast<uint8_t*>(malloc(MAX_ANSWER * PART));
  if (!copy) return 503;
  int status = 504;
  LOCK;
  if (!memcmp(ring->id, digits, 4)) {
    if (ring->asking) status = 202;
    else if (ring->answer && ring->answerParts && ring->answerHas == (1u << ring->answerParts) - 1) {
      size = (ring->answerParts - 1) * PART + ring->answerLast;
      memcpy(copy, ring->answer, size);
      status = 200;
    }
  }
  UNLOCK;
  if (status == 200) data = copy; else free(copy);
  return status;
}

String betterRingList() {
  String list = F("{\"channel\":");
  list += String(on ? (int)channel : 0);  // not from the driver, which WLED may be taking down
  list += F(",\"parts\":");
  list += String((int)MAX_COMMAND);
  list += F(",\"near\":[");
  const unsigned long now = millis();
  bool first = true;
  if (on) for (const Neighbour& one : ring->neighbours) {
    const unsigned long age = now - one.at;
    if (!one.at || age > GONE) continue;
    char text[96];
    snprintf_P(text, sizeof(text), PSTR("%s{\"mac\":\"%02x%02x%02x%02x%02x%02x\",\"hops\":%d,\"rssi\":%d,\"wifi\":%s,\"age\":%lu}"), first ? "" : ",",
               one.mac[0], one.mac[1], one.mac[2], one.mac[3], one.mac[4], one.mac[5], one.hops, one.rssi, one.wifi ? "true" : "false", age / 1000);
    list += text;
    first = false;
  }
  list += F("]}");
  return list;
}

#ifndef BETTER_TEST
void betterRingInit(AsyncWebServer& server) {
  server.on("/better/ring", HTTP_GET, [](AsyncWebServerRequest* request) {
    if (const AsyncWebParameter* id = request->getParam(F("id"))) {
      uint8_t* data;
      size_t size;
      const int status = betterRingAnswer(id->value().c_str(), data, size);
      if (status != 200) { request->send(status); return; }
      AsyncResponseStream* response = request->beginResponseStream(F("application/octet-stream"));
      response->write(data, size);
      free(data);
      request->send(response);
      return;
    }
    if (!on) { request->send(404); return; }
    request->send(200, F("application/json"), betterRingList());
  });
  server.on("/better/ring", HTTP_POST, [](AsyncWebServerRequest* request) {
    const AsyncWebParameter *to = request->getParam(F("to")), *id = request->getParam(F("id"));
    // WLED's web server frees _tempObject.
    if (!to || !id || !request->_tempObject) { request->send(400); return; }
    request->send(betterRingAsk(to->value().c_str(), id->value().c_str(), static_cast<uint8_t*>(request->_tempObject), request->contentLength()));
  }, nullptr, [](AsyncWebServerRequest* request, uint8_t* data, size_t length, size_t index, size_t total) {
    if (!index && total <= MAX_COMMAND * PART) request->_tempObject = malloc(total);
    if (request->_tempObject && index + length <= total) memcpy(static_cast<uint8_t*>(request->_tempObject) + index, data, length);
  });
}
#endif
#endif
