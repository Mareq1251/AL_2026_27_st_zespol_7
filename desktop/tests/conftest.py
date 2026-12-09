import sys
from pathlib import Path

import pytest

KATALOG_DESKTOPU = Path(__file__).resolve().parents[1]
if str(KATALOG_DESKTOPU) not in sys.path:
    sys.path.insert(0, str(KATALOG_DESKTOPU))

from mock_api.serwer import uruchom_w_tle  # noqa: E402
from unibook_desktop.api import KlientApi  # noqa: E402

HASLO = "demo"


@pytest.fixture()
def serwer():
    s = uruchom_w_tle()
    yield s
    s.shutdown()
    s.server_close()


@pytest.fixture()
def klient(serwer):
    return KlientApi(serwer.adres_api, limity=(2.0, 2.0))


@pytest.fixture()
def obsluga(klient):
    klient.zaloguj("obsluga_demo", HASLO)
    return klient
