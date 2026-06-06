from music_search.cli import build_parser


def test_global_db_option_is_preserved_before_subcommand():
    args = build_parser().parse_args(["--db", "data/redtopia.sqlite", "search", "vida"])

    assert args.db == "data/redtopia.sqlite"


def test_db_option_still_works_after_subcommand():
    args = build_parser().parse_args(["search", "--db", "data/redtopia.sqlite", "vida"])

    assert args.db == "data/redtopia.sqlite"


def test_enrich_musicbrainz_parser_supports_mb_options():
    args = build_parser().parse_args(
        [
            "enrich-musicbrainz",
            "--db",
            "data/redtopia.sqlite",
            "--limit",
            "12",
            "--identifier",
            "redtopia-flac-01",
            "--mb-min-interval",
            "1.2",
        ]
    )

    assert args.command == "enrich-musicbrainz"
    assert args.db == "data/redtopia.sqlite"
    assert args.limit == 12
    assert args.identifiers == ["redtopia-flac-01"]
    assert args.mb_min_interval == 1.2


def test_gui_parser_supports_host_port_and_browser_toggle():
    args = build_parser().parse_args(
        [
            "gui",
            "--db",
            "data/redtopia.sqlite",
            "--host",
            "0.0.0.0",
            "--port",
            "9000",
            "--no-browser",
        ]
    )

    assert args.command == "gui"
    assert args.db == "data/redtopia.sqlite"
    assert args.host == "0.0.0.0"
    assert args.port == 9000
    assert args.no_browser is True
