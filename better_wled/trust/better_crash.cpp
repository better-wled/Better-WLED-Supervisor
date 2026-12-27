// Added to WLED by Better WLED: a controller remembers its last crash, so that the app's console can show it over WiFi.
//
// What happened is only printed on the serial port, and most controllers are out of reach of a computer. So where it
// crashed is also kept in the memory of the clock, which survives a restart but not a power cut. Nothing goes to the
// flash. The next start puts it in the log (better_log.cpp).
#include "wled.h"
#include "better_settings.h"

#if defined(ARDUINO_ARCH_ESP32) && !defined(BETTER_TEST)
#include <esp_debug_helpers.h>
#include <esp_ota_ops.h>
#include <esp_private/panic_internal.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#ifdef __XTENSA__
#include <freertos/xtensa_context.h>
#else
#include <riscv/rvruntime-frames.h>
#endif

namespace {

constexpr uint32_t MARK = 0xbe77e201;
constexpr size_t DEPTH = 16;

// How it is doing, noted all the time: when it crashes, asking for it may no longer work.
struct Now { uint32_t up, wifiAt, memory, lowest; bool wifi; uint8_t build[4]; };
struct Crash {
  uint32_t mark, address, code;
  int core;
  Now now;
  char what[24], task[16], said[96];
  uint32_t path[DEPTH];
  uint8_t depth;
};
RTC_NOINIT_ATTR Crash crash;
Now now;
bool noted = false;

// Without functions that may be in the flash, which cannot be read in every crash.
inline __attribute__((always_inline)) void copy(char* to, const char* from, size_t size) {
  size_t i = 0;
  if (from) for (; i + 1 < size && from[i]; i++) to[i] = from[i] >= ' ' && from[i] <= '~' ? from[i] : ' ';
  to[i] = '\0';
}

}  // namespace

extern "C" {

void __real_panic_abort(const char* details) __attribute__((noreturn));
void IRAM_ATTR __attribute__((noreturn)) __wrap_panic_abort(const char* details) {
  copy(crash.said, details, sizeof(crash.said));
  __real_panic_abort(details);
}

void __real_esp_panic_handler(panic_info_t* info);
void __wrap_esp_panic_handler(panic_info_t* info) {
  crash.mark = 0;
  crash.now = now;
  crash.core = info->core;
  if (!g_panic_abort) crash.said[0] = '\0';
  copy(crash.what, g_panic_abort ? "abort" : info->reason ? info->reason : "crash", sizeof(crash.what));
  const TaskHandle_t task = xTaskGetCurrentTaskHandleForCPU(info->core);
  copy(crash.task, task ? pcTaskGetTaskName(task) : "none", sizeof(crash.task));
  crash.depth = 0;
#ifdef __XTENSA__
  const auto* frame = static_cast<const XtExcFrame*>(info->frame);
  crash.code = frame->pc;
  crash.address = frame->excvaddr;
  esp_backtrace_frame_t at = {(uint32_t)frame->pc, (uint32_t)frame->a1, (uint32_t)frame->a0, frame};
  for (bool more = true; more && crash.depth < DEPTH; more = at.next_pc && esp_backtrace_get_next_frame(&at)) {
    // As ESP-IDF prints it: the call, not where it returns to.
    crash.path[crash.depth++] = ((at.pc & 0x80000000) ? (at.pc & 0x3fffffff) | 0x40000000 : at.pc) - (crash.depth ? 3 : 0);
  }
#else
  const auto* frame = static_cast<const RvExcFrame*>(info->frame);
  crash.code = frame->mepc;
  crash.address = frame->mtval;
  crash.path[crash.depth++] = frame->mepc;
  crash.path[crash.depth++] = frame->ra;
#endif
  crash.mark = MARK;
  __real_esp_panic_handler(info);
}

}

void betterCrashStart() {
  memcpy(now.build, esp_ota_get_app_description()->app_elf_sha256, sizeof(now.build));
  noted = true;
  if (betterLastReset() == '-') crash.mark = 0;  // after a power cut, what is there means nothing
  if (crash.mark != MARK || crash.depth > DEPTH) return;
  for (char* text : {crash.what + sizeof(crash.what), crash.task + sizeof(crash.task), crash.said + sizeof(crash.said)}) text[-1] = '\0';
  const Now& then = crash.now;
  char line[560];
  int n = snprintf_P(line, sizeof(line), PSTR("Last crash: %s at 0x%08x, address 0x%08x, task %s, core %d, %u s after the start, WiFi %s %u ms before, free memory %u, lowest %u, build %02x%02x%02x%02x, path"),
                     crash.what, (unsigned)crash.code, (unsigned)crash.address, crash.task, crash.core, (unsigned)(then.up / 1000),
                     then.wifi ? "connected" : "lost", (unsigned)(then.up - then.wifiAt), (unsigned)then.memory, (unsigned)then.lowest,
                     then.build[0], then.build[1], then.build[2], then.build[3]);
  for (size_t i = 0; i < crash.depth && n > 0 && n < (int)sizeof(line); i++) n += snprintf_P(line + n, sizeof(line) - n, PSTR(" 0x%08x"), (unsigned)crash.path[i]);
  if (crash.said[0] && n > 0 && n < (int)sizeof(line)) snprintf_P(line + n, sizeof(line) - n, PSTR(", %s"), crash.said);
  betterLog(line);
}

bool betterCrashed() { return crash.mark == MARK; }

void betterCrashLoop() {
  static uint32_t asked = 0;
  if (!noted) return;
  now.up = millis();
  const bool wifi = WLED_CONNECTED;
  if (wifi != now.wifi) { now.wifi = wifi; now.wifiAt = now.up; }
  if (asked && now.up - asked < 1000) return;
  asked = now.up ? now.up : 1;
  now.memory = getFreeHeapSize();
  now.lowest = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
}

#else

#if defined(ESP8266) && !defined(BETTER_TEST)
#include <user_interface.h>
void betterCrashStart() {
  const rst_info* last = system_get_rst_info();  // the chip keeps this one itself
  if (last->reason != REASON_EXCEPTION_RST && last->reason != REASON_SOFT_WDT_RST) return;
  char line[96];
  snprintf_P(line, sizeof(line), PSTR("Last crash: exception %u at 0x%08x, address 0x%08x"), (unsigned)last->exccause, (unsigned)last->epc1, (unsigned)last->excvaddr);
  betterLog(line);
}
#else
void betterCrashStart() {}
#endif
void betterCrashLoop() {}
bool betterCrashed() { return false; }

#endif
