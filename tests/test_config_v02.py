from pathlib import Path

from financial_data_collector import config as C


def test_v02_config_defaults(tmp_path: Path):
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)
    assert cfg.investing_dir == (tmp_path / ".." / "investing").resolve()
    assert cfg.export_cockpit is False
    assert cfg.export_dir == (tmp_path / ".." / "investing" / "data").resolve()


def test_v02_config_overrides(tmp_path: Path):
    (tmp_path / "config.toml").write_text(
        '[sources.investing]\ncontent_dir = "content"\n[export.cockpit]\nenabled = true\ndir = "out"\n'
    )
    cfg = C.load_config(tmp_path)
    assert cfg.investing_dir == (tmp_path / "content").resolve()
    assert cfg.export_cockpit is True and cfg.export_dir == (tmp_path / "out").resolve()


def test_v02_config_sections_absent(tmp_path: Path):
    (tmp_path / "config.toml").write_text("[paths]\n")
    cfg = C.load_config(tmp_path)
    assert cfg.investing_dir is not None and cfg.export_cockpit is False


def test_the_investing_folder_is_named_only_when_the_file_says_so(tmp_path: Path):
    """`investing_named`: config.toml itself gives `[sources.investing] content_dir`. With no such line the folder is
    only the default place to look, and nobody is told when it is not there."""
    (tmp_path / "config.toml").write_text("[paths]\n")
    cfg = C.load_config(tmp_path)
    assert cfg.investing_dir is not None and cfg.investing_named is False
    (tmp_path / "config.toml").write_text('[sources.investing]\ncontent_dir = "content"\n')
    assert C.load_config(tmp_path).investing_named is True
    (tmp_path / "config.toml").write_text('[sources.investing]\ncontent_dir = ""\n')         # said to be none
    cfg = C.load_config(tmp_path)
    assert cfg.investing_dir is None and cfg.investing_named is False
    assert C.Config(root=tmp_path, db_path=tmp_path / "w.db", inbox=tmp_path, processed_dir=tmp_path,
                    watchlist=tmp_path / "w.txt", backup_dir=tmp_path, cache_dir=tmp_path).investing_named is False
