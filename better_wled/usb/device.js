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
/* "Where are you on the network?" as in improv-wifi.com/serial, which WLED understands. */
const HEAD = [..."IMPROV"].map((c) => c.charCodeAt(0)).concat(1);
const packet = (type, data) => { const bytes = [...HEAD, type, data.length, ...data]; return Uint8Array.from([...bytes, bytes.reduce((a, b) => a + b) & 255]); };
const ASK = packet(3, [2, 0]);
const ESPRESSIF = 0x303a;

/* The complete packets in what was received, between anything else the device prints; and what is left. */
export function answers(received) {
  const found = [], other = [];
  let at = 0;
  while (at + 10 <= received.length) {
    if (!HEAD.every((byte, i) => received[at + i] === byte)) { other.push(received[at++]); continue; }
    const end = at + 9 + received[at + 8];
    if (end >= received.length) break;
    if ((received.slice(at, end).reduce((a, b) => a + b, 0) & 255) !== received[end]) { at++; continue; }
    const type = received[at + 7], data = received.slice(at + 9, end);
    if (type === 1) found.push({ state: data[0] });
    if (type === 4 && data[0] <= 2) {
      const ip = /^http:\/\/(\d+(?:\.\d+){3})$/.exec(String.fromCharCode(...data.slice(3, 3 + data[2])))?.[1];
      if (ip && ip !== "0.0.0.0") found.push({ ip });
    }
    at = end + 1;
  }
  return { found, other, rest: received.slice(at) };
}

/* Why USB cannot be used here, or nothing. */
export function unavailable() {
  if (!isSecureContext) return "Your browser only allows USB when Home Assistant is opened with https, for example through Home Assistant Cloud.";
  if (!("serial" in navigator) && !("usb" in navigator)) return "This browser cannot use USB. Open Home Assistant in Chrome or Edge on a computer.";
  return "";
}

/* Without colour codes, and with a dot for what is not text. */
const clean = (text) => text.replace(/\x1b\[[\d;]*m/g, "").replace(/\r/g, "").replace(/[\0-\x08\x0b-\x1f\x7f\ufffd]/g, "·");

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

  constructor(port) { this.port = port; this.transport = new Transport(port); this.lines = []; }

  /* For the console. What was said before it opened is kept. */
  say(text) { if (this.onsay) this.onsay(text); else this.lines.push(text); }
  listen(onsay) { this.onsay = onsay; this.lines.splice(0).forEach(onsay); }

  async connect() {
    this.transport = new Transport(this.port); // also when it was used before
    this.loader = new ESPLoader({ transport: this.transport, baudrate: 460800, romBaudrate: 115200, terminal: { clean() {}, write() {}, writeLine: (text) => { if (text.trim()) this.say(text.trim()); } } });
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

  /* After installing: wait until WLED says over the cable that it is on the network. Its address, or "" if
     waiting() ended it. With onaddress, it tells the address and keeps listening. Chips with USB of their own disappear for a moment when they restart. */
  async address(waiting, { installMode = false, onaddress } = {}) {
    const { usbVendorId } = this.port.getInfo?.() || {};
    while (waiting()) {
      const again = usbVendorId === ESPRESSIF && navigator.serial?.getPorts
        ? (await navigator.serial.getPorts()).filter((port) => port !== this.port && port.getInfo().usbVendorId === ESPRESSIF) : [];
      for (const port of [this.port, ...again]) {
        try { await port.open({ baudRate: 115200 }); } catch { continue; }
        try {
          const ip = await this.ask(port, waiting, installMode, onaddress);
          this.port = port;
          if (ip) return ip;
        } catch { /* it was unplugged or restarted */ } finally { await port.close().catch(() => {}); }
      }
      await new Promise((done) => setTimeout(done, 1000));
    }
    return "";
  }

  async ask(port, waiting, installMode, onaddress) {
    const signals = (requestToSend) => port.setSignals({ dataTerminalReady: false, requestToSend }).catch(() => {});
    if (installMode && !this.restarted) { // Install Mode is chosen when it starts, so start it once while asking
      this.restarted = true;
      await signals(true);
      await new Promise((done) => setTimeout(done, 100));
    }
    await signals(false); // let it run
    const reader = port.readable.getReader(), writer = port.writable.getWriter();
    let ip = "", ended = false, received = [], line = [], state, told;
    const print = (bytes) => {
      for (const byte of bytes) {
        if (byte !== 10 && line.length < 300) { line.push(byte); continue; }
        const text = line.filter((b) => b >= 32 && b < 127);
        if (text.length > 1 && text.length >= line.length * 0.8) this.say(`Device: ${String.fromCharCode(...text).replace("Laptop mode", "Install Mode")}`); // not noise
        line = [];
      }
    };
    const listening = (async () => {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) return;
        const { found, other, rest } = answers([...received, ...value]);
        received = rest.slice(-300);
        print(other);
        const now = found.findLast((answer) => answer.state)?.state;
        if (now && now !== state) this.say({ 2: "Device: no WiFi is set", 3: "Device: connecting to the WiFi", 4: "Device: connected to the WiFi" }[now] || `Device: state ${now}`);
        state = now || state;
        const address = found.find((answer) => answer.ip)?.ip;
        if (address && onaddress) { if (address !== told) onaddress(told = address); } else ip = address || ip;
        if (ip) return;
      }
    })().finally(() => { ended = true; });
    listening.catch(() => {});
    try {
      while (!ip && !ended && waiting()) {
        await writer.write(ASK);
        // In Install Mode more often: whenever it starts, it only listens for a moment.
        for (let i = 0; i < (installMode ? 2 : 10) && !ip && !ended && waiting(); i++) await new Promise((done) => setTimeout(done, 200));
      }
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
      writer.releaseLock();
    }
    return ip;
  }

  /* Show everything the device says, and send nothing: Install Mode starts when something is asked. It goes on
     after the cable was unplugged, until going() ends it. online(open) says whether the port is open. */
  async watch(going, show, online) {
    const about = this.port.getInfo?.() || {};
    const same = (port) => { const { usbVendorId, usbProductId } = port.getInfo(); return usbVendorId === about.usbVendorId && usbProductId === about.usbProductId; };
    let failed = 0;
    while (going()) {
      const others = (await navigator.serial?.getPorts?.() || []).filter((port) => port !== this.port && same(port));
      for (const port of [this.port, ...others]) {
        try { await port.open({ baudRate: 115200 }); } catch { continue; }
        this.port = this.watching = port;
        failed = NaN; // it works, so from now on it was only unplugged
        await port.setSignals({ dataTerminalReady: false, requestToSend: false }).catch(() => {}); // let it run
        online(true);
        this.reader = port.readable.getReader();
        try { if (going()) await this.print(this.reader, show); } catch { /* it was unplugged */ }
        this.reader.releaseLock();
        this.reader = this.watching = undefined;
        await port.close().catch(() => {});
        online(false);
        break;
      }
      if (going() && !this.watching && ++failed === 5) show("The port does not open. Close other programs that use it, or plug the device in again.");
      if (going()) await new Promise((done) => setTimeout(done, 300));
    }
  }

  async print(reader, show) {
    const decoder = new TextDecoder();
    let line = "", late;
    const flush = () => { clearTimeout(late); if (line) show(clean(line)); line = ""; };
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) return;
        const parts = (line + decoder.decode(value, { stream: true })).split("\n");
        line = parts.pop();
        for (const part of parts) show(clean(part));
        clearTimeout(late);
        late = setTimeout(flush, 500); // it may never end the line
        if (line.length > 500) flush();
      }
    } finally { flush(); }
  }

  /* As its reset button does. */
  async restart() {
    const port = this.watching;
    await port?.setSignals({ dataTerminalReady: false, requestToSend: true });
    await new Promise((done) => setTimeout(done, 100));
    await port?.setSignals({ dataTerminalReady: false, requestToSend: false });
  }

  async stop() { await this.reader?.cancel().catch(() => {}); }

  async close() { try { await this.transport.disconnect(); } catch { /* it was unplugged */ } }
}
