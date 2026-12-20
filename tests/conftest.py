import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


@pytest.fixture(autouse=True)
def no_real_key_store(monkeypatch):
    """No test ever touches this computer's key store or reads a real FDC_* variable: the key store KeyHome
    opens becomes an in-memory one, and the connection variables are cleared."""
    from financial_data_collector.connections import keys as K

    fake = K.MemoryKeyStore()
    monkeypatch.setattr(K, "os_key_store", lambda: fake)
    for name in list(os.environ):
        if name.startswith("FDC_"):
            monkeypatch.delenv(name, raising=False)
    return fake


class _NoOutside:
    """What the suite's outside source knows: nothing."""

    def quote(self, symbol, on):
        return None

    def figures(self, symbol):
        return None

    def annual(self, symbol):
        return []


@pytest.fixture(autouse=True)
def no_real_outside_source(monkeypatch):
    """No test reaches Yahoo: the checker's default outside source answers None for everything. A test that
    exercises the outside checks passes its own fake through `outside=`."""
    from financial_data_collector.check import outside

    monkeypatch.setattr(outside, "default_source", lambda: _NoOutside())


@pytest.fixture(autouse=True)
def no_real_workbook_folder(monkeypatch, tmp_path_factory):
    """No test writes a workbook into this computer's own data folder: the folder `load_config` gives when
    config.toml names none is one under pytest's temporary directory. (A sync's last step writes one workbook per
    name there.) A test that reads a workbook sets `[workbook] dir` itself; one that passes its own `env` gets the
    real rule."""
    from financial_data_collector import config

    real = config.default_workbook_dir
    monkeypatch.setattr(config, "default_workbook_dir",
                        lambda env=None: real(env) if env is not None
                        else tmp_path_factory.getbasetemp() / "default-workbooks")


@pytest.fixture(autouse=True)
def no_real_filings_folder(monkeypatch, tmp_path_factory):
    """No test saves a filing into this computer's own data folder: the folder `load_config` gives when config.toml
    names none is one under pytest's temporary directory. (The filings step downloads documents there.) A test that
    reads the documents sets `[filings] dir` itself; one that passes its own `env` gets the real rule."""
    from financial_data_collector import config

    real = config.default_filings_dir
    monkeypatch.setattr(config, "default_filings_dir",
                        lambda env=None: real(env) if env is not None
                        else tmp_path_factory.getbasetemp() / "default-filings")


class _NoYahoo:
    """What the suite's Yahoo client knows: nothing."""

    def fund_info(self, symbol):
        return None

    def earnings_dates(self, symbol, limit):
        return []

    def estimates(self, symbol):
        return []


@pytest.fixture(autouse=True)
def no_real_yahoo(monkeypatch):
    """No test reaches Yahoo through a sync: `collectors.yahoo.default_client` answers None for everything. A test
    that exercises a collector passes its own fake through `yahoo=`."""
    from financial_data_collector.collectors import yahoo

    monkeypatch.setattr(yahoo, "default_client", lambda: _NoYahoo())


@pytest.fixture(autouse=True)
def no_real_index(monkeypatch):
    """No test reaches Yahoo for the S&P 500's closes: asked without a stand-in, as a sync's market step asks when
    it is given none, `market_history.index_closes` fails like a dead network. A test of the step passes its own
    through `index_yf=`; a test of the collector passes `yf=`."""
    from financial_data_collector.collectors import market_history

    real = market_history.index_closes

    def offline(start, yf=None):
        if yf is None:
            raise OSError("no network in tests")
        return real(start, yf)

    monkeypatch.setattr(market_history, "index_closes", offline)
