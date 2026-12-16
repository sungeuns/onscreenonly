"""Smoke-test the static site in the same Chrome job as the renderer."""
import os
from pathlib import Path
import subprocess

import pytest

from onscreenonly.render import node_env


@pytest.mark.skipif(not os.environ.get("ONSCREENONLY_CHROMIUM"), reason="needs Chrome")
def test_site():
    subprocess.run([os.environ.get("ONSCREENONLY_NODE", "node"), str(Path(__file__).with_name("site.cjs"))],
                   env=node_env(), check=True, timeout=60)
