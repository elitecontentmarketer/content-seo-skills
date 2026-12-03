import os
import re
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import SKILL, SCRIPTS, FIX  # noqa: E402

# urllib.parse is pure string handling and allowed; everything else that talks to the network is not.
NET = re.compile(r"^\s*(?:import|from)\s+(urllib(?!\.parse\b)|http|socket|requests|httpx|ssl|ftplib|smtplib|aiohttp)\b", re.M)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
KEY = re.compile(r"(AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9]{20,}|DATAFORSEO_PASSWORD\s*=\s*\S+|api_key=[A-Za-z0-9]{16,})")


class TestPrivacy(unittest.TestCase):
    def test_no_network_imports_outside_seokit(self):
        for name in os.listdir(SCRIPTS):
            if name.endswith(".py"):
                with open(os.path.join(SCRIPTS, name)) as fh:
                    src = fh.read()
                self.assertIsNone(NET.search(src), f"{name} imports a networking module")

    def test_fixtures_have_no_emails_or_keys(self):
        for root, _, files in os.walk(FIX):
            for f in files:
                with open(os.path.join(root, f), errors="ignore") as fh:
                    t = fh.read()
                self.assertIsNone(EMAIL.search(t), f)
                self.assertIsNone(KEY.search(t), f)

    def test_skill_copy_avoids_free(self):
        with open(os.path.join(SKILL, "SKILL.md")) as fh:
            self.assertIsNone(re.search(r"\bfree\b", fh.read(), re.I))


if __name__ == "__main__":
    unittest.main()
