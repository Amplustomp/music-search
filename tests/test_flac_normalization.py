from pathlib import Path

from music_search.flac_normalization import normalize_album


def test_empty_dir(tmp_path: Path):
    assert normalize_album(tmp_path) == {}
