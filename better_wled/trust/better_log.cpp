// Added to WLED by Better WLED: what the controller says on its serial port, for the app's console over WiFi.
//
// The last lines are kept in memory only. Everything WLED prints passes uartWrite or uartWriteBuf (uart_write on
// the ESP8266); the build has the linker put the functions below around those. Anything that is not text, such as LED
// data, is left out. Lines about the start, the WiFi and WLED's errors are added, because WLED does not print them.
#include "wled.h"
#include "better_trust.h"
#include "better_settings.h"

namespace {

#ifdef ESP8266
constexpr uint32_t KEEP = 1024;
#define LOCK
#define UNLOCK
#elif defined(BETTER_TEST)
constexpr uint32_t KEEP = 512;
#define LOCK
#define UNLOCK
#else
constexpr uint32_t KEEP = 4096;
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
#define LOCK portENTER_CRITICAL(&mux)
#define UNLOCK portEXIT_CRITICAL(&mux)
#endif
constexpr size_t LONGEST = 160, CHUNK = 128, MAX_ERRORS = 8;

char kept[KEEP];
uint32_t total = 0;  // characters since the start; the last KEEP of them are there
char line[LONGEST];  // from the serial port, until it ends
size_t used = 0;
bool text = true;
uint32_t boot = 0;   // another one after each start
uint8_t errors[MAX_ERRORS];
size_t errorCount = 0;
bool connected = false;

void put(char c) { kept[total++ % KEEP] = c; }

// "<ms since the start> <line>"
void keep(const char* what, size_t size) {
  char digits[10];
  size_t n = 0;
  uint32_t now = millis();
  do digits[n++] = '0' + now % 10; while ((now /= 10) && n < sizeof(digits));
  while (n) put(digits[--n]);
  put(' ');
  for (size_t i = 0; i < size; i++) put(what[i]);
  put('\n');
}

void saw(char c) {
  if (c == '\n') {
    if (used && text) keep(line, used);
    used = 0;
    text = true;
  } else if (c == '\t' || (c >= ' ' && c <= '~')) {
    if (used < LONGEST) line[used++] = c;
  } else if (c != '\r') {
    text = false;
  }
}

}  // namespace

void betterLogSaw(const uint8_t* data, size_t size) {
  while (size) {
    const size_t part = size < CHUNK ? size : CHUNK;
    LOCK;
    for (size_t i = 0; i < part; i++) saw((char)data[i]);
    UNLOCK;
    data += part;
    size -= part;
  }
}

void betterLog(const char* what) {
  const size_t size = strlen(what);
  LOCK;
  keep(what, size);
  UNLOCK;
}

void betterLogError(uint8_t code) {
  for (size_t i = 0; i < errorCount; i++) if (errors[i] == code) return;
  if (!code || errorCount == MAX_ERRORS) return;
  errors[errorCount++] = code;
  char what[24];
  snprintf(what, sizeof(what), "WLED error %u", code);
  betterLog(what);
}

void betterLogStart() {
  boot = HW_RND_REGISTER;
  switch (betterLastReset()) {
    case 'v': betterLog("Started again: the voltage dropped too low (brownout)"); break;
    case 'c': betterLog("Started again: WLED crashed"); break;
    case 'r': betterLog("Started again: it was restarted"); break;
    default: betterLog("Started: power on or reset button");
  }
  betterCrashStart();
}

void betterLogLoop() {
  betterCrashLoop();
  if (errorFlag) betterLogError(errorFlag);  // WLED forgets it once a page was told
  const bool now = WLED_CONNECTED;
  if (now == connected) return;
  connected = now;
  betterLog(now ? "WiFi connected" : "WiFi connection lost");
}

void betterLogAnswer(AsyncWebServerRequest* request) {
  const AsyncWebParameter* after = request->getParam(F("after"));
  uint32_t from = after ? strtoul(after->value().c_str(), nullptr, 10) : 0;
  char* copy = (char*)malloc(KEEP + 1);
  if (!copy) { request->send(503); return; }
  size_t size = 0;
  LOCK;
  const uint32_t end = total, first = end > KEEP ? end - KEEP : 0;
  const bool all = from < first || from > end, cut = all && first;
  if (all) from = first;
  while (from < end) copy[size++] = kept[from++ % KEEP];
  UNLOCK;
  copy[size] = '\0';
  const char* whole = cut ? strchr(copy, '\n') : nullptr;  // its first line is not complete

  String answer = F("{\"boot\":");
  char number[12];
  const auto add = [&](uint32_t value) { snprintf(number, sizeof(number), "%lu", (unsigned long)value); answer += number; };
  add(boot);
  answer += F(",\"next\":");
  add(end);
  answer += F(",\"up\":");
  add(millis());
  answer += F(",\"reset\":\"");
  const char reset[2] = {betterLastReset(), '\0'};
  answer += reset;
  answer += F("\",\"config\":\"");
  answer += betterSyncState();
  answer += F("\",\"errors\":[");
  for (size_t i = 0; i < errorCount; i++) { if (i) answer += F(","); add(errors[i]); }
  answer += F("]}\n");
  answer += whole ? whole + 1 : copy;
  free(copy);
  AsyncWebServerResponse* response = request->beginResponse(200, F("text/plain"), answer);
  response->addHeader(F("Cache-Control"), F("no-store"));
  request->send(response);
}

#ifndef BETTER_TEST
extern "C" {
#ifdef ESP8266
size_t __real_uart_write(uart_t* uart, const char* data, size_t size);
size_t __real_uart_write_char(uart_t* uart, char c);
size_t __wrap_uart_write(uart_t* uart, const char* data, size_t size) { betterLogSaw((const uint8_t*)data, size); return __real_uart_write(uart, data, size); }
size_t __wrap_uart_write_char(uart_t* uart, char c) { betterLogSaw((const uint8_t*)&c, 1); return __real_uart_write_char(uart, c); }
#else
void __real_uartWrite(uart_t* uart, uint8_t c);
void __real_uartWriteBuf(uart_t* uart, const uint8_t* data, size_t size);
void __wrap_uartWrite(uart_t* uart, uint8_t c) { betterLogSaw(&c, 1); __real_uartWrite(uart, c); }
void __wrap_uartWriteBuf(uart_t* uart, const uint8_t* data, size_t size) { betterLogSaw(data, size); __real_uartWriteBuf(uart, data, size); }
#endif
}
#endif
