"""The copied house modules under ``modelledger/_vendor/`` stay identical to their source."""

import hashlib
import unittest
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[1] / "_vendor"

# Git object ids of the two files in the source commit of the HouseRepo (see ``_vendor/README.md``).
PROZESSSPERRE_ID = "6845e855118dbbf863d195e577ccacceaf5f7407"
SICHERES_LOESCHEN_ID = "d9152b061bb85d37c2989e9ee9cff57f2e4486a6"


def git_object_id(path: Path) -> str:
    """SHA-1 over the header ``blob <length>``, a NUL byte and the content, after converting CRLF to LF."""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


class VendorCopyTests(unittest.TestCase):
    def test_prozesssperre_is_unchanged(self):
        self.assertEqual(git_object_id(VENDOR / "prozesssperre.py"), PROZESSSPERRE_ID)

    def test_sicheres_loeschen_is_unchanged(self):
        self.assertEqual(git_object_id(VENDOR / "sicheres_loeschen.py"), SICHERES_LOESCHEN_ID)
