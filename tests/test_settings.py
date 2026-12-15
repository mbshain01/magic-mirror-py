import json

import pytest

from mirror.settings import (
    Location,
    Settings,
    SettingsError,
    SettingsStore,
    clean_feed_urls,
    clean_symbols,
    default_clock_format,
    default_temperature_unit,
)
from tests.conftest import BERLIN, PORTLAND


def test_units_default_from_country():
    assert default_temperature_unit("US") == "fahrenheit"
    assert default_temperature_unit("us") == "fahrenheit"
    assert default_temperature_unit("DE") == "celsius"
    assert default_temperature_unit(None) == "celsius"
    assert default_clock_format("US") == "12h"
    assert default_clock_format("DE") == "24h"


def test_feed_urls_accept_text_and_reject_bad_schemes():
    assert clean_feed_urls("https://a.example/rss\nhttps://b.example/feed, https://a.example/rss") == [
        "https://a.example/rss",
        "https://b.example/feed",
    ]
    assert clean_feed_urls([" http://c.example/x ", ""]) == ["http://c.example/x"]
    with pytest.raises(SettingsError):
        clean_feed_urls("javascript:alert(1)")
    with pytest.raises(SettingsError):
        clean_feed_urls("ftp://x.example/feed")
    with pytest.raises(SettingsError):
        clean_feed_urls("not a url")
    with pytest.raises(SettingsError):
        clean_feed_urls([f"https://x.example/{i}" for i in range(11)])


def test_symbols_are_uppercased_deduplicated_and_validated():
    assert clean_symbols("aapl, msft  brk-b AAPL") == ["AAPL", "MSFT", "BRK-B"]
    assert clean_symbols(["^gspc", "eurusd=x"]) == ["^GSPC", "EURUSD=X"]
    with pytest.raises(SettingsError):
        clean_symbols("AAPL; DROP")
    with pytest.raises(SettingsError):
        clean_symbols("<script>")
    with pytest.raises(SettingsError):
        clean_symbols(" ".join(f"S{i}" for i in range(21)))


def test_location_validation():
    loc = Location.from_dict(PORTLAND)
    assert loc.label == "Portland, Oregon, United States"
    with pytest.raises(SettingsError):
        Location.from_dict({"name": "X", "latitude": 100, "longitude": 0})
    with pytest.raises(SettingsError):
        Location.from_dict({"name": "", "latitude": 1, "longitude": 1})
    with pytest.raises(SettingsError):
        Location.from_dict({"name": "X"})


def test_first_run_is_not_configured_and_update_sets_defaults():
    s = Settings()
    assert not s.configured
    s2 = s.apply_update({"location": PORTLAND})
    assert s2.configured
    assert s2.temperature_unit == "fahrenheit"
    assert s2.clock_format == "12h"
    s3 = s.apply_update({"location": BERLIN})
    assert s3.temperature_unit == "celsius"
    assert s3.clock_format == "24h"


def test_owner_can_override_units_and_clock_when_choosing_a_place():
    s = Settings().apply_update({"location": PORTLAND, "temperature_unit": "celsius", "clock_format": "24h"})
    assert s.temperature_unit == "celsius"
    assert s.clock_format == "24h"
    # Switching units later keeps the location.
    s2 = s.apply_update({"temperature_unit": "fahrenheit"})
    assert s2.temperature_unit == "fahrenheit"
    assert s2.location.name == "Portland"


def test_changing_place_without_units_resets_to_new_place_defaults():
    s = Settings().apply_update({"location": PORTLAND})
    s2 = s.apply_update({"location": BERLIN})
    assert s2.temperature_unit == "celsius"
    assert s2.clock_format == "24h"


def test_partial_update_keeps_other_fields_and_validates():
    s = Settings().apply_update(
        {"location": PORTLAND, "feeds": "https://a.example/rss", "symbols": "AAPL MSFT", "orientation": "portrait", "rotation": 90}
    )
    s2 = s.apply_update({"orientation": "landscape"})
    assert s2.orientation == "landscape"
    assert s2.rotation == 90
    assert s2.feeds == ["https://a.example/rss"]
    assert s2.symbols == ["AAPL", "MSFT"]
    with pytest.raises(SettingsError):
        s.apply_update({"orientation": "diagonal"})
    with pytest.raises(SettingsError):
        s.apply_update({"rotation": 45})
    with pytest.raises(SettingsError):
        s.apply_update({"temperature_unit": "kelvin"})
    with pytest.raises(SettingsError):
        s.apply_update({"clock_format": "36h"})


def test_store_round_trip_survives_reload_and_reset(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    assert not store.load().configured  # missing file means first run
    s = Settings().apply_update({"location": PORTLAND, "feeds": ["https://a.example/rss"], "symbols": "VTI"})
    store.save(s)
    again = SettingsStore(tmp_path / "settings.json").load()  # a fresh process reads the same file
    assert again.configured
    assert again.temperature_unit == "fahrenheit"
    assert again.feeds == ["https://a.example/rss"]
    assert again.symbols == ["VTI"]
    store.reset()
    assert not store.load().configured
    store.reset()  # resetting twice is harmless


def test_corrupt_settings_file_falls_back_to_first_run(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert not SettingsStore(path).load().configured
    path.write_text(json.dumps({"location": {"name": "X"}, "orientation": "sideways"}), encoding="utf-8")
    assert not SettingsStore(path).load().configured


def test_save_is_atomic_and_leaves_no_temp_files(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings().apply_update({"location": BERLIN}))
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["settings.json"]
    data = json.loads((tmp_path / "settings.json").read_text())
    assert data["location"]["timezone"] == "Europe/Berlin"
    assert data["configured"] is True


def test_media_widget_settings_default_off_and_round_trip():
    s = Settings()
    assert s.spotify_enabled is False and s.youtube_enabled is False and s.netflix_enabled is False
    assert s.any_media_enabled is False
    s2 = s.apply_update(
        {
            "location": PORTLAND,
            "spotify_enabled": True,
            "spotify_client_id": "0123456789abcdef0123456789abcdef",
            "spotify_hide_until_face": True,
            "youtube_enabled": True,
            "youtube_channels": "UCtestchannel00000000001\n@Handle",
            "netflix_enabled": True,
            "netflix_region": "gb",
        }
    )
    assert s2.spotify_enabled and s2.spotify_hide_until_face
    assert s2.spotify_client_id == "0123456789abcdef0123456789abcdef"
    assert s2.youtube_channels == ["UCtestchannel00000000001", "@Handle"]
    assert s2.netflix_region == "GB"
    assert s2.any_media_enabled is True
    # Choosing a new place without naming a region updates the Netflix region default.
    s3 = s2.apply_update({"location": BERLIN})
    assert s3.netflix_region == "DE"
