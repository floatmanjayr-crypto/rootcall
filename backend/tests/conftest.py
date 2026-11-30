import os

os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

import pytest

from app.services import rate_limit


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    rate_limit.limiter.reset()
    yield
    rate_limit.limiter.reset()
