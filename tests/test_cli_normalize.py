from pathlib import Path
from music_search.cli import main


def test_normalize_command_nonexistent_directory(tmp_path: Path):
    nonexistent = tmp_path / "nonexistent"
    result = main(["normalize", str(nonexistent)])
    assert result == 1


def test_normalize_command_empty_directory(tmp_path: Path):
    result = main(["normalize", str(tmp_path)])
    assert result == 0


def test_normalize_command_recursive(tmp_path: Path, monkeypatch):
    sub1 = tmp_path / "album1"
    sub1.mkdir()
    (sub1 / "track1.flac").touch()
    
    sub2 = tmp_path / "album2"
    sub2.mkdir()
    (sub2 / "track2.flac").touch()

    # Mock normalize_album to avoid calling metaflac on empty dummy files
    monkeypatch.setattr("music_search.post_download.normalize_album", lambda d: {"tracktotal": 1})

    result = main(["normalize", str(tmp_path), "--recursive"])
    assert result == 0
