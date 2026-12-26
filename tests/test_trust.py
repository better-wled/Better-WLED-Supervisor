"""Runs the signature check that goes into the firmware against signatures made by the app."""
import json
import os
import pathlib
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
                    f"-I{tmp}", code / "better_trust.cpp", code / "better_sync.cpp", code / "better_settings.cpp", stubs / "main.cpp", tmp / "ecc.o",
                    "-o", tmp / "device"], check=True)
    return tmp / "device"


def with_settings(program: pathlib.Path, keys, port=1) -> pathlib.Path:
    """Put values into the finished program, as the app does with firmware."""
    settings = image.block(
        wifi={"ssid": "Home", "password": "x" * 64}, device={"name": "Desk", "hostname": "", "ap_password": ""},
        device_id="one", home=("127.0.0.1", port),
        keys=[(trust.der(key.public_key()), trust.key_id(key.public_key())) for key in keys])
    content = program.read_bytes()
    assert content.count(image.MARK) == 1 and len(settings) == image.LAYOUT.size
    target = program.with_name(f"device-{port}")
    target.write_bytes(content.replace(content[(at := content.index(image.MARK)):at + len(settings)], settings))
    target.chmod(0o755)
    return target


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
