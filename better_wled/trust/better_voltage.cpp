// Added to WLED by Better WLED: how far the voltage of the chip drops while it runs.
//
// The ESP32 cannot measure its own supply. But its low-voltage detector remembers when the voltage was below
// a level, however short, and has eight levels. So each one is used for a second, with the detector's reset
// off. Only the first ESP32 has the levels in this register.
#include "wled.h"
#include "better_settings.h"
#if defined(ARDUINO_ARCH_ESP32) && defined(CONFIG_IDF_TARGET_ESP32)
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"

static const uint16_t LEVELS[] = {243, 248, 258, 262, 267, 270, 277, 280};  // about, in hundredths of a volt
constexpr uint8_t COUNT = sizeof(LEVELS) / sizeof(LEVELS[0]);
constexpr unsigned long SETTLE = 20, EACH = 1000, REPORT = 3000, PATIENCE = 10000;  // ms

static volatile bool wanted = false;
static volatile uint8_t level = COUNT;  // being used now
static volatile uint16_t below = 0;     // the lowest one the voltage was under
static volatile bool measured = false;
static bool listening = false;
static uint32_t detector, interrupt;    // as they were
static unsigned long since;

static void use(uint8_t next) {
  level = next;
  listening = false;
  since = millis();
  // On, but without a reset and without turning off the radio or the flash.
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, RTC_CNTL_BROWN_OUT_ENA_M | ((uint32_t)next << RTC_CNTL_DBROWN_OUT_THRES_S) | RTC_CNTL_BROWN_OUT_RST_WAIT_M);
}

static bool lowNow() { return READ_PERI_REG(RTC_CNTL_BROWN_OUT_REG) & RTC_CNTL_BROWN_OUT_DET_M; }
static void forget() { WRITE_PERI_REG(RTC_CNTL_INT_CLR_REG, RTC_CNTL_BROWN_OUT_INT_CLR_M); }

bool betterVoltageStart() {
  if (level == COUNT) { measured = false; wanted = true; }
  return true;
}

void betterVoltageLoop() {
  if (wanted) {
    wanted = false;
    below = 0;
    interrupt = READ_PERI_REG(RTC_CNTL_INT_ENA_REG) & RTC_CNTL_BROWN_OUT_INT_ENA_M;
    detector = READ_PERI_REG(RTC_CNTL_BROWN_OUT_REG);
    CLEAR_PERI_REG_MASK(RTC_CNTL_INT_ENA_REG, RTC_CNTL_BROWN_OUT_INT_ENA_M);  // it would restart the chip
    use(0);
    return;
  }
  if (level == COUNT) return;
  if (measured) {
    // With the reset on again, a low voltage may restart the chip. So the app first gets the time to ask for the result.
    if (millis() - since < REPORT || (lowNow() && millis() - since < PATIENCE)) return;
    WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, detector);
    delay(1);
    forget();
    if (interrupt) SET_PERI_REG_MASK(RTC_CNTL_INT_ENA_REG, interrupt);
    level = COUNT;
    return;
  }
  if (!listening) {
    if (millis() - since < SETTLE) return;
    forget();
    listening = true;
    since = millis();
    return;
  }
  // Remembered, or low right now.
  const bool low = (READ_PERI_REG(RTC_CNTL_INT_RAW_REG) & RTC_CNTL_BROWN_OUT_INT_RAW_M) || lowNow();
  if (!low && millis() - since < EACH) return;
  if (low) below = LEVELS[level];
  if (!low && level + 1 < COUNT) { use(level + 1); return; }
  since = millis();
  measured = true;
}

int betterVoltage() { return measured ? below : -1; }
#else
bool betterVoltageStart() { return false; }
void betterVoltageLoop() {}
int betterVoltage() { return -1; }
#endif
