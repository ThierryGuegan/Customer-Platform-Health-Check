import json
from datetime import datetime, timedelta

import pytest

import Customer_Platform_Health_Check as hc


def make_platform(**options):
    return hc.Platform("postgres", "operator", "pwd", "localhost", 2284,
                       "http://console/", "user", "pwd", "key", 30, "http://dashboard/", **options)


# --- CRYPTED2 passwords (format of the CAST tools) --------------------------------------

def test_crypted2_matches_the_cast_tools():
    # Reference value of the CAST StringCrypter.
    assert hc.encrypt_crypted2("CastAIP") == "CRYPTED2:90B1A6EC1618661401B724DB5AC34595"
    assert hc.decrypt_crypted2("CRYPTED2:90B1A6EC1618661401B724DB5AC34595") == "CastAIP"


@pytest.mark.parametrize("password", ["x", "exactly16chars!!", "longer password with é and 32+ characters"])
def test_crypted2_round_trip(password):
    assert hc.decrypt_crypted2(hc.encrypt_crypted2(password)) == password


def test_crypted2_secret_is_decrypted(monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    value, source = hc.resolve_secret("css_password", "CRYPTED2:90B1A6EC1618661401B724DB5AC34595")
    assert value == "CastAIP" and source == "settings file (CRYPTED2)"


def test_invalid_crypted2_secret(monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    value, source = hc.resolve_secret("css_password", "CRYPTED2:NOTHEX")
    assert value is None and "COULD NOT BE DECRYPTED" in source


def test_plain_secret_is_unchanged(monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    assert hc.resolve_secret("css_password", "plain") == ("plain", "settings file")


def test_encrypt_option(monkeypatch, capsys):
    monkeypatch.setattr(hc.getpass, "getpass", lambda prompt="": "CastAIP")
    assert hc.main(["--encrypt"]) == hc.EXIT_OK
    assert "CRYPTED2:90B1A6EC1618661401B724DB5AC34595" in capsys.readouterr().out


def test_encrypt_option_with_different_passwords(monkeypatch):
    answers = iter(["one", "two"])
    monkeypatch.setattr(hc.getpass, "getpass", lambda prompt="": next(answers))
    assert hc.main(["--encrypt"]) == hc.EXIT_ERR


# --- Windows uptime ---------------------------------------------------------------------

NOW = datetime(2026, 12, 16, 9, 0, 0)


def platform_up_for(monkeypatch, days, **options):
    monkeypatch.setattr(hc.psutil, "boot_time", lambda: (NOW - timedelta(days=days)).timestamp())
    return make_platform(**options)


def test_uptime_disabled_by_default():
    assert make_platform().check_windows_uptime() is None
    assert make_platform(uptime_warn="", uptime_ko="").check_windows_uptime() is None


@pytest.mark.parametrize("days, expected_start", [
    (3, "OK - Up for 3d 0h 0m (since 2026-12-13 09:00)"),
    (31, "WARNING - Up for 31d 0h 0m (since 2026-11-15 09:00, alert threshold: 30d1h)"),
    (46, "CRITICAL - Up for 46d 0h 0m (since 2026-10-31 09:00, alert threshold: 45d1h)"),
])
def test_uptime_status(monkeypatch, days, expected_start):
    platform = platform_up_for(monkeypatch, days, uptime_warn="30d1h", uptime_ko="45d1h")
    assert platform.check_windows_uptime(now=NOW) == expected_start


def test_uptime_invalid_threshold(monkeypatch):
    platform = platform_up_for(monkeypatch, 3, uptime_warn="30 days")
    assert platform.check_windows_uptime(now=NOW).startswith("ERROR - invalid duration")


@pytest.mark.parametrize("text, seconds", [("30d1h", 30 * 86400 + 3600), ("2d", 172800), ("12h30m", 45000), ("90s", 90)])
def test_parse_duration(text, seconds):
    assert hc.parse_duration(text) == seconds


# --- Settings of version 1.1.0.0 --------------------------------------------------------

def settings_1_1():
    # Layout of the settings file of version 1.1.0.0, as used in production.
    return {
        "css": {"database": "postgres", "user": "operator", "password": "x", "host": "h", "port": 2284},
        "console": {"restURL": "https://h:8443/", "standalone_version": {"user": "", "password": ""},
                    "enterprise_version": {"api_key": "x"}},
        "dashboard_url": "https://h:8087/",
        "warnDays_license": 15,
        "html_file_path": "D:\\CAST\\health-check",
        "thresholds": {
            "windows": {"uptime_warning": "30d1h", "uptime_critical": "45d1h"},
            "disk_space": {"disk_space_warning": "10", "disk_space_critical": "5"},
        },
    }


def test_settings_of_version_1_1_are_official():
    # The names of version 1.1.0.0 are the official ones: no warning, values read as they are.
    data, notes = hc.migrate_settings(settings_1_1())
    assert notes == []
    assert hc.validate_settings(data) == ([], [])
    platform = hc.make_platform(data)
    assert platform.warnDays == 15
    assert (platform.disk_warn_percent, platform.disk_ko_percent) == (10, 5)
    assert (platform.uptime_warn, platform.uptime_ko) == ("30d1h", "45d1h")


def settings_1_2():
    # Names used by versions 1.0.0.x to 1.2.0.0.
    data = settings_1_1()
    data.pop("warnDays_license")
    data.pop("thresholds")
    data.update(warnDays=30, disk_space={"warn_percent": 15, "ko_percent": 3, "min_free_gb": 20},
                uptime={"warn": "2d", "ko": "3d"}, notifications={"levels": ["WARN", "KO"]})
    return data


def test_settings_of_versions_1_0_to_1_2_are_still_read():
    data, notes = hc.migrate_settings(settings_1_2())
    assert data["warnDays_license"] == 30
    assert data["thresholds"] == {
        "disk_space": {"disk_space_warning": 15, "disk_space_critical": 3, "disk_space_min_free_gb": 20},
        "windows": {"uptime_warning": "2d", "uptime_critical": "3d"},
    }
    assert data["notifications"]["levels"] == ["WARNING", "CRITICAL"]
    assert "warnDays" not in data and "disk_space" not in data and "uptime" not in data
    assert "warnDays: name of versions 1.0.0.x to 1.2.0.0, read as warnDays_license; rename it" in notes
    assert "disk_space.ko_percent: name of versions 1.0.0.x to 1.2.0.0, read as thresholds.disk_space.disk_space_critical; rename it" in notes
    assert len(notes) == 7
    assert hc.validate_settings(data) == ([], [])


def test_official_name_wins_over_the_old_one():
    data = settings_1_1()
    data["warnDays"] = 30
    data, notes = hc.migrate_settings(data)
    assert data["warnDays_license"] == 15
    assert "warnDays: name of versions 1.0.0.x to 1.2.0.0, ignored because warnDays_license is also set; remove it" in notes


def test_unknown_threshold():
    data = settings_1_1()
    data["thresholds"]["memory"] = {"memory_warning": "90"}
    _, warnings = hc.validate_settings(hc.migrate_settings(data)[0])
    assert "thresholds.memory: unknown setting, it is ignored" in warnings


def test_check_config_accepts_the_settings_file_of_version_1_1(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    data = settings_1_1()
    data["html_file_path"] = str(tmp_path)
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(data))
    assert hc.main(["--check-config", "--settings", str(path)]) == hc.EXIT_OK
    out = capsys.readouterr().out
    assert "OK - every setting is valid" in out
    assert "WARNING -" not in out and "ERROR -" not in out


# --- URLs and certificates --------------------------------------------------------------

def test_urls_get_a_final_slash():
    data, _ = hc.migrate_settings(settings_1_1())
    data["console"]["restURL"] = "https://h:8443"
    data["dashboard_url"] = "https://h:8087"
    platform = hc.make_platform(data)
    assert platform.console_restURL == "https://h:8443/" and platform.dashboard_url == "https://h:8087/"


def test_tls_verify_is_used_by_the_console_calls(monkeypatch):
    seen = []

    class Response:
        status_code = 500
        text = ""

    def record(*a, **k):
        seen.append(k.get("verify"))
        return Response()
    monkeypatch.setattr(hc.requests, "request", record)
    monkeypatch.setattr(hc.requests, "get", record)
    monkeypatch.setattr(hc, "TLS_VERIFY", False)
    platform = make_platform()
    platform.get_applications_from_console()
    platform.get_local_schema("guid")
    platform.check_the_license_key_in_console()
    assert seen and all(v is False for v in seen)


def test_configure_tls(monkeypatch):
    monkeypatch.setattr(hc, "TLS_VERIFY", True)
    hc.configure_tls(False)
    assert hc.TLS_VERIFY is False
    hc.configure_tls(True)
    assert hc.TLS_VERIFY is True
