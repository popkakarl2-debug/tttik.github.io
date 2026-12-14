import sys
from pathlib import Path

import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.harness import World  # noqa: E402


@pytest_asyncio.fixture
async def world(tmp_path):
    w = await World(tmp_path).start(owners=(900,))
    yield w
    await w.stop()
