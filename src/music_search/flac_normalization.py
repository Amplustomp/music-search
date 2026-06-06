import subprocess
from pathlib import Path


def _get_tag(file: Path, tag: str) -> list[str]:
    result = subprocess.run(
        ["metaflac", f"--show-tag={tag}", str(file)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return []
    values = []
    for line in result.stdout.splitlines():
        if "=" in line:
            values.append(line.split("=", 1)[1].strip())
    return values


def _set_tag(file: Path, tag: str, value: str):
    subprocess.run(["metaflac", f"--remove-tag={tag}", str(file)], check=False)
    subprocess.run(["metaflac", f"--set-tag={tag}={value}", str(file)], check=True)


def normalize_album(directory: Path) -> dict:
    files = sorted(directory.glob("*.flac"))
    if not files:
        return {}

    changes = {"albumartist": 0, "tracktotal": 0}

    album_artist = None
    for f in files:
        artists = _get_tag(f, "ARTIST")
        if artists and artists[0].lower() not in ("", "undefined", "none"):
            album_artist = artists[0]
            break

    total_tracks = len(files)

    for f in files:
        aa = _get_tag(f, "ALBUMARTIST")
        if not aa or aa[0].lower() in ("", "undefined", "none"):
            if album_artist:
                _set_tag(f, "ALBUMARTIST", album_artist)
                changes["albumartist"] += 1

        tt = _get_tag(f, "TRACKTOTAL")
        if not tt or tt[0] != str(total_tracks):
            _set_tag(f, "TRACKTOTAL", str(total_tracks))
            changes["tracktotal"] += 1

    (directory / ".normalized").touch(exist_ok=True)

    return changes
