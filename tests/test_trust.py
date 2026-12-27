"""Runs the signature check that goes into the firmware against signatures made by the app."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "better_wled"))
import image  # noqa: E402
import trust  # noqa: E402

MAC = "aabbccddeeff"


def compile_device(tmp: pathlib.Path) -> pathlib.Path:
    """The code that goes into the firmware, as a program for this computer."""
    code, stubs = ROOT / "better_wled/trust", ROOT / "tests/stubs"
    ecc = tmp / "src/dependencies/micro-ecc"
    shutil.copytree(code / "micro-ecc", ecc, dirs_exist_ok=True)
    for header in ("better_trust.h", "better_settings.h"):
        shutil.copy(code / header, tmp)
    subprocess.run(["gcc", "-O1", "-c", ecc / "uECC.c", "-o", tmp / "ecc.o"], check=True)
    subprocess.run(["g++", "-std=c++17", "-O1", "-fsanitize=address,undefined", "-Wall", "-DBETTER_TEST", f"-I{stubs}",
                    f"-I{tmp}", code / "better_trust.cpp", code / "better_sync.cpp", code / "better_settings.cpp", code / "better_laptop.cpp", code / "better_safe.cpp", code / "better_voltage.cpp", code / "better_crash.cpp", code / "better_gentle.cpp", code / "better_log.cpp", code / "better_ring.cpp", code / "better_update.cpp", stubs / "main.cpp", tmp / "ecc.o",
                    "-o", tmp / "device"], check=True)
    return tmp / "device"


def with_settings(program: pathlib.Path, keys, port=1, **device) -> pathlib.Path:
    """Put values into the finished program, as the app does with firmware."""
    settings = image.block(
        wifi={"ssid": "Home", "password": "x" * 64}, device={"name": "Desk", "hostname": "", "ap_password": "", **device},
        device_id="one", home=("127.0.0.1", port),
        keys=[(trust.der(key.public_key()), trust.key_id(key.public_key())) for key in keys])
    content = program.read_bytes()
    assert content.count(image.MARK) == 1 and len(settings) == image.LAYOUT.size
    target = program.with_name(f"device-{port}")
    target.write_bytes(content.replace(content[(at := content.index(image.MARK)):at + len(settings)], settings))
    target.chmod(0o755)
    return target


LAPTOP = """
#include "better_settings.h"
extern const BetterSettings betterBlock = {"x"};
static uint8_t allowed_;
void betterRead(void* out, const void*, size_t) { *(uint8_t*)out = allowed_; }
int main(int, char** argv) {
  allowed_ = atoi(argv[1]);
  Serial.input = argv[2];
  beforeStart();
  const uint32_t early = detector;
  betterLaptopStart();
  const uint32_t started = detector;
  betterIgnoreLowVoltage();  // as a safe start does, in any firmware
  if (detector) return 1;
  printf("%x %x %d", early, started, betterLaptop);
}
"""


@unittest.skipUnless(shutil.which("g++"), "needs a C++ compiler")
class LaptopTest(unittest.TestCase):
    def test_low_voltage_is_only_ignored_with_a_laptop(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = pathlib.Path(folder)
            (tmp / "soc").mkdir()
            (tmp / "soc/soc.h").write_text("")
            (tmp / "soc/rtc_cntl_reg.h").write_text(
                "static uint32_t detector = 0x4007ffff;\n#define RTC_CNTL_BROWN_OUT_REG detector\n"
                "#define READ_PERI_REG(r) (r)\n#define WRITE_PERI_REG(r, v) ((r) = (v))\n"
                "struct { std::string input; int available() { return input.size(); }\n"
                "  int read() { int c = (uint8_t)input[0]; input.erase(0, 1); return c; }\n"
                "  void println(const char*) {} } Serial;\n")
            code = (ROOT / "better_wled/trust/better_laptop.cpp").read_text()
            # Called by hand here, after the values are set.
            (tmp / "main.cpp").write_text(code.replace("__attribute__((constructor)) ", "") + LAPTOP)
            subprocess.run(["g++", "-std=c++17", "-Wall", "-DARDUINO_ARCH_ESP32", f"-I{tmp}", f"-I{ROOT / 'tests/stubs'}",
                            f"-I{ROOT / 'better_wled/trust'}", tmp / "main.cpp", "-o", tmp / "laptop"], check=True)
            for allowed, said, expected in (
                ("0", "IMPROV", "4007ffff 4007ffff 0"),  # not chosen: nothing changes
                ("255", "IMPROV", "4007ffff 4007ffff 0"),
                ("1", "", "0 4007ffff 0"),  # no laptop: the protection is back as it was
                ("1", "IMPRO", "0 4007ffff 0"),
                ("1", "xIMIMPROV", "0 0 1"),
            ):
                with self.subTest(allowed=allowed, said=said):
                    self.assertEqual(subprocess.run([tmp / "laptop", allowed, said], check=True, capture_output=True,
                                                    text=True).stdout, expected)


VOLTAGE = """
#include "better_settings.h"
#include <cstdio>
static uint32_t now = 0;
unsigned long millis() { return now; }
void delay(unsigned long) {}
static uint32_t chip, enabled, raw;
static double supply;
static uint32_t read_(int r) {
  // It remembers that the voltage was too low for the level in use, until that is cleared.
  static const double at[] = {2.43, 2.48, 2.58, 2.62, 2.67, 2.70, 2.77, 2.80};
  const bool low = chip >> 30 & 1 && supply < at[chip >> 27 & 7];
  if (low) raw |= 128;
  return r == 0 ? chip | (uint32_t)low << 31 : r == 1 ? enabled : raw;
}
static void write_(int r, uint32_t v) { if (r == 0) chip = v & 0x7fffffff; else if (r == 1) enabled = v; else raw &= ~v; }
#define DR 0
#define RTC_CNTL_BROWN_OUT_REG 0
#define RTC_CNTL_INT_ENA_REG 1
#define RTC_CNTL_INT_RAW_REG 2
#define RTC_CNTL_INT_CLR_REG 3
#define READ_PERI_REG(r) read_(r)
#define WRITE_PERI_REG(r, v) write_(r, v)
#define CLEAR_PERI_REG_MASK(r, m) write_(r, read_(r) & ~(m))
#define SET_PERI_REG_MASK(r, m) write_(r, read_(r) | (m))
#define RTC_CNTL_BROWN_OUT_ENA_M (1u << 30)
#define RTC_CNTL_DBROWN_OUT_THRES_S 27
#define RTC_CNTL_BROWN_OUT_RST_ENA_M (1u << 26)
#define RTC_CNTL_BROWN_OUT_RST_WAIT_M (0x3ffu << 16)
#define RTC_CNTL_BROWN_OUT_DET_M (1u << 31)
#define RTC_CNTL_BROWN_OUT_INT_ENA_M 128u
#define RTC_CNTL_BROWN_OUT_INT_CLR_M 128u
#define RTC_CNTL_BROWN_OUT_INT_RAW_M 128u
CODE
int main(int, char** argv) {
  const double lowest = atof(argv[1]);
  supply = 3.3; chip = strtoul(argv[2], nullptr, 16); enabled = 0x180;
  const uint32_t before = chip;
  betterVoltageStart();
  bool dangerous = false;
  uint32_t took = 0;
  for (; !took || now < took + 4000; now += 5) {
    if (now > 20000) break;
    supply = now % 300 == 0 ? lowest : 3.3;  // a short dip now and then
    betterVoltageLoop();
    supply = 3.3;
    if (betterVoltage() >= 0 && !took) took = now;
    if (now && now < (took ? took + 1000 : now + 1)) dangerous |= enabled & 128 || chip >> 26 & 1;  // could restart
  }
  printf("%d %d %d %d", betterVoltage(), chip == before && enabled == 0x180 && !(raw & 128), dangerous, took && took < 10000);
}
"""


@unittest.skipUnless(shutil.which("g++"), "needs a C++ compiler")
class VoltageTest(unittest.TestCase):
    def test_measures_with_the_detector(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = pathlib.Path(folder)
            (tmp / "wled.h").write_text("#include <cstdint>\n#include <cstdlib>\n")
            code = (ROOT / "better_wled/trust/better_voltage.cpp").read_text()
            (tmp / "main.cpp").write_text(VOLTAGE.replace("CODE", re.sub(r'#include ("soc.*|"wled.h")', "", code)))
            subprocess.run(["g++", "-std=c++17", "-Wall", "-DARDUINO_ARCH_ESP32", "-DCONFIG_IDF_TARGET_ESP32", f"-I{tmp}",
                            f"-I{ROOT / 'better_wled/trust'}", "-include", "cstdlib", tmp / "main.cpp", "-o", tmp / "voltage"], check=True)
            for lowest, below in (("3.2", 0), ("2.79", 280), ("2.6", 262), ("2.0", 243)):
                for detector in ("4c00c000", "0"):  # on as usual, and ignored
                    with self.subTest(lowest=lowest, detector=detector):
                        self.assertEqual(subprocess.run([tmp / "voltage", lowest, detector], check=True, capture_output=True, text=True).stdout,
                                         f"{below} 1 0 1")


@unittest.skipUnless(shutil.which("g++"), "needs a C++ compiler")
class DeviceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.own, cls.extra, cls.stranger = (trust.load_private(trust.create()) for _ in range(3))
        cls.program = with_settings(compile_device(cls.tmp), [cls.own, cls.extra])

    def setUp(self):
        # Leaks are only from the stand-in for the hash.
        self.device = subprocess.Popen([self.program], stdin=subprocess.PIPE, text=True,
                                       stdout=subprocess.PIPE, env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0", "FILES": str(self.tmp)})

    def log(self, after="-"):
        self.device.stdin.write(f"log {after}\n")
        self.device.stdin.flush()
        about, lines = json.loads(self.device.stdout.readline()), []
        while (line := self.device.stdout.readline().rstrip("\n")) != ".":
            self.assertRegex(line, r"^\d+ ")
            lines.append(line.split(" ", 1)[1])
        return about, lines

    def tell(self, line):
        self.device.stdin.write(line + "\n")
        self.device.stdin.flush()
        self.assertEqual(self.device.stdout.readline(), "ok\n")

    def test_console_over_wifi(self):
        self.tell("serial " + b"one \"q\"\r\ntw".hex())
        self.tell("serial " + b"o\n\xc9\xda\x00led data\nIMPROV\x01\n\n".hex())
        about, lines = self.log()
        self.assertEqual(lines, ['one "q"', "two"])
        self.assertEqual(self.log(about["next"])[1], [])
        for code in ("8", "8", "91"):
            self.tell(f"error {code}")
        about, lines = self.log(about["next"])
        self.assertEqual((lines, about["errors"]), (["WLED error 8", "WiFi connected", "WLED error 91"], [8, 91]))
        for n in range(100):  # more than is kept: only whole lines, the newest
            self.tell("serial " + f"line {n}\n".encode().hex())
        for after in ("0", "99999999"):  # the last is from before a restart
            _, lines = self.log(after)
            self.assertEqual(lines[-1], "line 99")
            self.assertEqual(lines[1:], [f"line {n}" for n in range(101 - len(lines), 100)])
        self.tell("serial " + (b"x" * 1000 + b"\n").hex())
        self.assertEqual(self.log()[1][-1], "x" * 160)

    def tearDown(self):
        self.device.stdin.close()
        self.assertEqual(self.device.wait(), 0)
        self.device.stdout.close()

    def ask(self, line):
        print(line, file=self.device.stdin, flush=True)
        return self.device.stdout.readline().strip()

    def challenge(self):
        return json.loads(self.ask("challenge"))

    def update(self, signature, firmware, how=""):
        return self.ask(f"update {signature} {firmware.hex()} {how}")

    def test_trusted_keys(self):
        for size in (1, 1460, 5000):
            for key in (self.own, self.extra):
                firmware = os.urandom(size)
                answer = self.challenge()
                self.assertIn(trust.key_id(key.public_key()), answer["keys"])
                signature = trust.sign(key, MAC, answer["challenge"], firmware)
                self.assertEqual(self.update(signature, firmware), "accepted")
                # The same update again, as someone could who recorded it.
                self.assertIn("only accepts", self.update(signature, firmware))
                self.challenge()
                self.assertIn("not from a key", self.update(signature, firmware))

    def test_revision(self):
        fresh = "ab" * 32
        def confirm(key, revision=fresh, purpose=trust.REVISION, sent=fresh):
            signature = trust.sign(key, MAC, self.challenge()["challenge"], revision.encode(), purpose)
            return self.ask(f"revision {signature} {sent}"), signature
        self.assertEqual(confirm(self.stranger)[0], "403")
        self.assertEqual(confirm(self.own, purpose=trust.UPDATE)[0], "403")
        self.assertEqual(confirm(self.own, sent="cd" * 32)[0], "403")
        self.assertEqual(confirm(self.own, "../x", sent="../x")[0], "403")
        self.assertEqual(self.challenge()["revision"], "")
        status, signature = confirm(self.own)
        self.assertEqual(status, "204")
        self.assertEqual(self.ask(f"revision {signature} {fresh}"), "409")
        answer = self.challenge()
        self.assertEqual((answer["revision"], answer["config"], answer["device"]), (fresh, "home", "one"))

    def test_refused(self):
        firmware = os.urandom(5000)
        changed = firmware[:-1] + bytes([firmware[-1] ^ 1])
        for name, key, mac, sent, how, expected in (
            ("stranger", self.stranger, MAC, firmware, "", "not from a key"),
            ("other controller", self.own, "aabbccddee00", firmware, "", "not from a key"),
            ("changed", self.own, MAC, changed, "", "not from a key"),
            ("longer", self.own, MAC, firmware + b"x", "", "not from a key"),
            ("missing bytes", self.own, MAC, firmware, "wrong-order", "interrupted"),
            ("second upload", self.own, MAC, firmware, "other", "interrupted"),
        ):
            with self.subTest(name):
                signature = trust.sign(key, mac, self.challenge()["challenge"], firmware)
                self.assertIn(expected, self.update(signature, sent, how))
        for signature in ("-", "0" * 128, "f" * 128, "0" * 127, "z" * 128, "A" * 128):
            with self.subTest(signature[:2]):
                self.challenge()
                self.assertNotEqual(self.update(signature, firmware), "accepted")


class KeyFileTest(unittest.TestCase):
    def test_works_with_ssh_keygen(self):
        if not shutil.which("ssh-keygen"):
            self.skipTest("needs ssh-keygen")
        with tempfile.TemporaryDirectory() as tmp:
            for phrase in ("", "correct horse"):
                path = pathlib.Path(tmp) / f"key{len(phrase)}"
                subprocess.run(["ssh-keygen", "-q", "-t", "ecdsa", "-b", "256", "-N", phrase, "-f", path], check=True)
                key = trust.load_private(path.read_text(), phrase)
                public = trust.load_public(path.with_suffix(".pub").read_text())
                self.assertEqual(key.public_key(), public)
                shown = subprocess.run(["ssh-keygen", "-l", "-f", path], check=True, capture_output=True, text=True).stdout
                self.assertIn(trust.fingerprint(public) + " ", shown)
                # And the other way round.
                ours = pathlib.Path(tmp) / f"ours{len(phrase)}"
                ours.touch(0o600)
                ours.write_text(trust.private_text(key, phrase))
                read = subprocess.run(["ssh-keygen", "-y", "-P", phrase, "-f", ours], check=True, capture_output=True, text=True).stdout
                self.assertEqual(trust.load_public(read), public)
            other = pathlib.Path(tmp) / "ed"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", other], check=True)
            with self.assertRaisesRegex(trust.BadKey, "ssh-keygen -t ecdsa"):
                trust.load_private(other.read_text())

    def test_mistakes(self):
        key = trust.load_private(trust.create())
        locked, public = trust.private_text(key, "secret"), trust.public_text(key.public_key())
        for text, phrase, expected in (
            (locked, "", "Enter the passphrase"), (locked, "wrong", "Check the passphrase"),
            (trust.private_text(key), "extra", "no passphrase"), (public, "", "public key"),
            ("", "", "not a private key"), ("junk", "", "not a private key"),
        ):
            with self.subTest(expected), self.assertRaisesRegex(trust.BadKey, expected):
                trust.load_private(text, phrase)
        with self.assertRaisesRegex(trust.BadKey, "private key"):
            trust.load_public(locked)
        with self.assertRaisesRegex(trust.BadKey, "not a public key"):
            trust.load_public("ssh-junk")


if __name__ == "__main__":
    unittest.main()
