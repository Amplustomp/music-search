import pytest
from pathlib import Path
from unittest.mock import Mock, patch

from music_search.downloader import AlbumDownloader
from music_search.index import ArchiveIndex
from music_search.archive_client import ArchiveClient


def test_safe_filename_removes_unsafe_chars():
    downloader = AlbumDownloader(Mock(), Mock(), Path("/tmp"))
    assert downloader._safe_filename("Artist - Album / 2023") == "Artist - Album _ 2023"
    assert downloader._safe_filename("<unsafe>") == "unsafe"
    assert downloader._safe_filename("file:name?") == "file_name"


def test_safe_filename_handles_empty():
    downloader = AlbumDownloader(Mock(), Mock(), Path("/tmp"))
    assert downloader._safe_filename("") == "album"
    assert downloader._safe_filename("...") == "album"


def test_parse_target_valid():
    downloader = AlbumDownloader(Mock(), Mock(), Path("/tmp"))
    identifier, album_path = downloader._parse_target("redtopia-flac-08:Saurom - Vida")
    assert identifier == "redtopia-flac-08"
    assert album_path == "Saurom - Vida"


def test_parse_target_invalid():
    downloader = AlbumDownloader(Mock(), Mock(), Path("/tmp"))
    with pytest.raises(ValueError):
        downloader._parse_target("invalid-no-colon")


def test_download_file_resume(tmp_path):
    """Test that partial files are resumed correctly."""
    # Create a mock downloader
    downloader = AlbumDownloader(Mock(), Mock(), tmp_path)
    
    # Mock the HTTP session
    mock_response = Mock()
    mock_response.iter_content.return_value = [b"content part 2"]
    mock_response.raise_for_status = Mock()
    
    with patch.object(downloader.session, 'get', return_value=mock_response) as mock_get:
        # Create a partial file
        test_file = tmp_path / "test.flac"
        temp_file = test_file.with_suffix(test_file.suffix + ".part")
        temp_file.write_bytes(b"content part 1")
        
        # Download should resume from byte 14
        downloader._download_file("http://example.com/file.flac", test_file)
        
        # Check that Range header was set
        mock_get.assert_called_once()
        headers = mock_get.call_args[1].get('headers', {})
        assert headers.get('Range') == 'bytes=14-'


def test_download_album_creates_directory(tmp_path):
    """Test that album download creates proper directory structure."""
    mock_index = Mock()
    mock_client = Mock()
    
    downloader = AlbumDownloader(mock_index, mock_client, tmp_path)
    
    # Mock the manifest creation
    manifest_json = '[{"url": "http://example.com/file.flac", "name": "folder/file.flac", "size": 1000}]'
    
    with patch('music_search.downloader.create_manifest', return_value=manifest_json):
        with patch.object(downloader, '_download_file', return_value=1000):
            result = downloader.download_album("test-id:Test Album")
    
    assert result["status"] == "ok"
    assert result["files"] == 1
    assert result["bytes"] == 1000
    assert "Test Album" in result["album_dir"]
