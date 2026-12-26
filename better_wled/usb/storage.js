/* Reads a controller's configuration over USB: finds WLED's storage in its flash memory and reads the files.
 *
 * The storage is a LittleFS (https://github.com/littlefs-project/littlefs/blob/master/SPEC.md). Only the parts
 * that are needed are read, because all of it takes minutes over USB. Nothing is written.
 *
 * readFlash(address, size) returns a Uint8Array. */

const u32 = (bytes, at) => (bytes[at] | bytes[at + 1] << 8 | bytes[at + 2] << 16 | bytes[at + 3] << 24) >>> 0;
const text = (bytes) => new TextDecoder().decode(bytes);

/* ESP8266: Arduino's layouts for 4, 2 and 1 MB. */
const ESP8266 = [0x300000, 0x200000, 0x180000, 0x100000, 0xDB000];

/* Where the storage may be. The ESP32 has a table that says so. */
export async function findStorage(readFlash, chip) {
  if (chip === "ESP8266") return ESP8266;
  const table = await readFlash(0x8000, 0xC00), found = [];
  for (let at = 0; at + 32 <= table.length && table[at] === 0xAA && table[at + 1] === 0x50; at += 32) {
    if (table[at + 2] === 1 && [0x81, 0x82, 0x83].includes(table[at + 3])) found.push(u32(table, at + 4));
  }
  return found;
}

/* All files in the main folder, as {name: Uint8Array}; null if there is no storage here. */
export async function readFiles(readFlash, start, wanted = () => true) {
  const head = await readFlash(start, 64);
  const at = text(head.map((c) => c < 128 ? c : 0)).indexOf("littlefs");
  if (at < 0) return null;
  const size = u32(head, at + 16); // after the name: a tag and the version
  if (size < 512 || size > 65536 || size & (size - 1)) return null;
  const blocks = new Map();
  const block = async (number) => {
    if (!blocks.has(number)) blocks.set(number, await readFlash(start + number * size, size));
    return blocks.get(number);
  };

  const files = {};
  let pair = [0, 1];
  for (let steps = 0; pair && steps < 200; steps++) {
    const folder = latest([await block(pair[0]), await block(pair[1])].map(readLog));
    if (!folder) throw new Error("its storage is damaged");
    for (const { name, kind, struct } of folder.entries) {
      if (kind !== 1 || !struct || !wanted(name)) continue;
      files[name] = struct.inline ?? await readChain(block, size, struct.head, struct.size);
    }
    pair = folder.next;
  }
  return files;
}

/* Of the two copies of a folder, the newer one that is complete. */
function latest([a, b]) {
  if (!a || !b) return a || b;
  return (a.revision - b.revision | 0) > 0 ? a : b;
}

/* A folder is a log of changes. Each part ends with a checksum; what follows the last good one never happened. */
function readLog(data) {
  let entries = [], next = null, done = null;
  let tag = 0xFFFFFFFF, crc = crc32(0xFFFFFFFF, data.subarray(0, 4));
  for (let at = 4; at + 4 <= data.length;) {
    const stored = data.subarray(at, at + 4);
    tag = (tag ^ (stored[0] << 24 | stored[1] << 16 | stored[2] << 8 | stored[3])) >>> 0;
    if (tag >>> 31) break;
    const type = tag >>> 20 & 0x7FF, id = tag >>> 10 & 0x3FF, length = (tag & 0x3FF) === 0x3FF ? 0 : tag & 0x3FF;
    const body = data.subarray(at + 4, at + 4 + length);
    if (body.length < length) break;
    crc = crc32(crc, stored);
    at += 4 + length;
    if (type >>> 8 === 5) {
      if (type === 0x5FF) { crc = crc32(crc, body); continue; } // a note about what comes next
      if (u32(body, 0) !== crc) break;
      done = { revision: u32(data, 0), entries: entries.map((entry) => ({ ...entry })), next };
      if (type & 1) tag = (tag ^ 0x80000000) >>> 0;
      crc = 0xFFFFFFFF;
      continue;
    }
    crc = crc32(crc, body);
    if (type === 0x401) entries.splice(id, 0, {});
    else if (type === 0x4FF) entries.splice(id, 1);
    else if (type >>> 8 === 0) entries[id] = { ...entries[id], name: text(body), kind: type };
    else if (type === 0x201) entries[id] = { ...entries[id], struct: { inline: body.slice() } };
    else if (type === 0x202) entries[id] = { ...entries[id], struct: { head: u32(body, 0), size: u32(body, 4) } };
    else if (type === 0x200) entries[id] = { ...entries[id], struct: null };
    else if (type >>> 8 === 6) next = type & 1 ? [u32(body, 0), u32(body, 4)] : null;
  }
  return done;
}

/* A larger file: blocks that each point back to earlier ones. */
async function readChain(block, size, head, length) {
  const pointers = (index) => index ? 4 * (32 - Math.clz32(index & -index)) : 0;
  const parts = [];
  let index = 0, before = 0;
  while (length > before + size - pointers(index)) before += size - pointers(index++);
  for (let number = head, end = length - before; ; index--) {
    const data = await block(number), from = pointers(index);
    parts.unshift(data.slice(from, from + end));
    if (!index) break;
    number = u32(data, 0);
    end = size;
  }
  const whole = new Uint8Array(length);
  let at = 0;
  for (const part of parts) { whole.set(part, at); at += part.length; }
  if (at !== length) throw new Error("its storage is damaged");
  return whole;
}

function crc32(crc, data) {
  for (const byte of data) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = crc & 1 ? crc >>> 1 ^ 0xEDB88320 : crc >>> 1;
  }
  return crc >>> 0;
}
