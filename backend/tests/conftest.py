import pytest

from nexus.databases import SQLite
from nexus.sample import build


@pytest.fixture(scope="session")
def shop(tmp_path_factory):
    return SQLite(str(build(tmp_path_factory.mktemp("db") / "shop.sqlite")))


@pytest.fixture(scope="session")
def schema(shop):
    return shop.read_schema()
