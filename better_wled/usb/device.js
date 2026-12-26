/* A controller on a USB port of the computer this page is open on. */
import { ESPLoader, Transport, WebUSBSerialPort } from "./esptool.js"; // esptool-js 0.8.0, by Espressif
import { findStorage, readFiles } from "./storage.js";

/* The usual board for a chip, by its flash memory in MB and whether it has PSRAM. The person can choose another. */
const BOARDS = {
  ESP8266: ({ flash }) => flash >= 4 ? "nodemcuv2" : flash >= 2 ? "esp8266_2m" : "esp01_1m_full",
  ESP32: ({ flash }) => flash >= 16 ? "esp32dev_16M" : flash >= 8 ? "esp32dev_8M" : "esp32dev",
  "ESP32-C3": () => "esp32c3dev",
  "ESP32-S2": () => "lolin_s2_mini",
  "ESP32-S3": ({ flash, psram }) => flash >= 16 ? "esp32s3dev_16MB_opi"
    : flash >= 8 ? (psram >= 8 ? "esp32s3dev_8MB_opi" : psram ? "esp32s3dev_8MB_qspi" : "esp32s3dev_8MB_none")
    : psram ? "esp32s3_4M_qspi" : "esp32s3_4M_none",
};
const quiet = { clean() {}, write() {}, writeLine() {} };

/* Why USB cannot be used here, or nothing. */
export function unavailable() {
  if (!isSecureContext) return "Your browser only allows USB when Home Assistant is opened with https, for example through Home Assistant Cloud.";
  if (!("serial" in navigator) && !("usb" in navigator)) return "This browser cannot use USB. Open Home Assistant in Chrome or Edge on a computer.";
  return "";
}

export class Device {
  /* Must be called from a click: the browser asks which device. Undefined if none was chosen. */
  static async choose() {
    try {
      return new Device("serial" in navigator ? await navigator.serial.requestPort() : await WebUSBSerialPort.requestPort());
    } catch (error) {
      if (error.name === "NotFoundError") return undefined;
      throw error;
    }
  }

  constructor(port) { this.transport = new Transport(port); }

  async connect() {
    this.loader = new ESPLoader({ transport: this.transport, baudrate: 460800, romBaudrate: 115200, terminal: quiet });
    try { await this.loader.main(); } catch (error) {
      await this.close();
      throw new Error("The device did not answer. Hold its BOOT button while connecting, close other programs that use it, or try another cable; many only charge.", { cause: error });
    }
    this.chip = this.loader.chip.CHIP_NAME;
    this.mac = (await this.loader.chip.readMac(this.loader)).toLowerCase().replaceAll(":", "");
    this.flash = parseInt(await this.loader.detectFlashSize()) || 4;
    if (this.flash > 64) this.flash = 1; // 256KB and 512KB
    const features = (await this.loader.chip.getChipFeatures(this.loader)).join();
    this.psram = Number(/PSRAM (\d+)MB/.exec(features)?.[1] || 0);
    this.board = BOARDS[this.chip]?.(this) || "";
  }

  /* WLED's files on it, or null. */
  async configuration() {
    const read = (address, size) => this.loader.readFlash(address, size);
    const wanted = (name) => !/^(bkp|rst|better)\./.test(name);
    for (const start of await findStorage(read, this.chip)) {
      if (start >= this.flash * 2 ** 20) continue;
      const files = await readFiles(read, start, wanted);
      if (files) return files["cfg.json"] ? files : null;
    }
    return null;
  }

  async install(firmware, progress) {
    await this.loader.writeFlash({
      fileArray: [{ data: firmware, address: 0 }], flashMode: "keep", flashFreq: "keep", flashSize: "keep",
      eraseAll: true, compress: true, reportProgress: (_, written, total) => progress(written / total),
    });
    await this.loader.after("hard_reset");
  }

  async close() { try { await this.transport.disconnect(); } catch { /* it was unplugged */ } }
}
