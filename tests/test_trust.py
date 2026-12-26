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
import trust  # noqa: E402

MAC = "aabbccddeeff"


@unittest.skipUnless(shutil.which("g++"), "needs a C++ compiler")
class DeviceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.own, cls.extra, cls.stranger = (trust.load_private(trust.create()) for _ in range(3))
        (cls.tmp / "better_keys.h").write_text(
            trust.header([cls.own.public_key(), cls.extra.public_key()])
        )
        ecc = cls.tmp / "src/dependencies/micro-ecc"
        shutil.copytree(ROOT / "better_wled/trust/micro-ecc", ecc)
        shutil.copy(ROOT / "better_wled/trust/better_trust.h", cls.tmp)
        code, stubs = ROOT / "better_wled/trust/better_trust.cpp", ROOT / "tests/stubs"
        subprocess.run(["gcc", "-O1", "-c", ecc / "uECC.c", "-o", cls.tmp / "ecc.o"], check=True)
        subprocess.run(["g++", "-std=c++17", "-O1", "-fsanitize=address,undefined", "-Wall", f"-I{stubs}",
                        f"-I{cls.tmp}", code, stubs / "main.cpp", cls.tmp / "ecc.o", "-o",
                        cls.tmp / "device"], check=True)

    def setUp(self):
        # Leaks are only from the stand-in for the hash.
        self.device = subprocess.Popen([self.tmp / "device"], stdin=subprocess.PIPE, text=True,
                                       stdout=subprocess.PIPE, env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"})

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
