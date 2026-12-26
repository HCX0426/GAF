"""Writable resource root selection and default-pack seeding."""

from pathlib import Path

from resources import import_utils


def test_packaged_data_root_seeds_missing_defaults_without_overwriting(
    tmp_path: Path, settings, monkeypatch
):
    settings.BASE_DIR = tmp_path / "backend"
    settings.DATA_DIR = tmp_path / "user-data"
    bundled = tmp_path / "bundled"
    source_pack = bundled / "GAF Default"
    source_pack.mkdir(parents=True)
    (source_pack / "manifest.json").write_text('{"name":"GAF Default"}', encoding="utf-8")
    (source_pack / "default.txt").write_text("shipped", encoding="utf-8")
    monkeypatch.setattr(import_utils, "get_bundled_resources_root", lambda: bundled)

    target = import_utils.ensure_resources_root()

    assert target == (tmp_path / "user-data" / "resources").resolve()
    assert (target / "GAF Default" / "manifest.json").is_file()
    assert (target / "GAF Default" / "default.txt").read_text(encoding="utf-8") == "shipped"

    (target / "GAF Default" / "default.txt").write_text("user edit", encoding="utf-8")
    import_utils.ensure_resources_root()
    assert (target / "GAF Default" / "default.txt").read_text(encoding="utf-8") == "user edit"


def test_development_root_stays_in_repo(tmp_path: Path, settings):
    settings.BASE_DIR = tmp_path / "repo" / "backend"
    settings.DATA_DIR = settings.BASE_DIR

    assert import_utils.get_resources_root() == tmp_path / "repo" / "resources"
