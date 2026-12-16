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
    (31, "WARN - Up for 31d 0h 0m (since 2026-11-15 09:00, alert threshold: 30d1h)"),
    (46, "KO - Up for 46d 0h 0m (since 2026-10-31 09:00, alert threshold: 45d1h)"),
])
def test_uptime_status(monkeypatch, days, expected_start):
    platform = platform_up_for(monkeypatch, days, uptime_warn="30d1h", uptime_ko="45d1h")
    assert platform.check_windows_uptime(now=NOW) == expected_start


def test_uptime_invalid_threshold(monkeypatch):
    platform = platform_up_for(monkeypatch, 3, uptime_warn="30 days")
    assert platform.check_windows_uptime(now=NOW).startswith("ERR - invalid duration")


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


def test_settings_of_version_1_1_are_read():
    data, notes = hc.migrate_settings(settings_1_1())
    assert data["warnDays"] == 15
    assert data["disk_space"] == {"warn_percent": 10, "ko_percent": 5}
    assert data["uptime"] == {"warn": "30d1h", "ko": "45d1h"}
    assert "thresholds" not in data and "warnDays_license" not in data
    assert "warnDays_license: old name of version 1.1.0.0, read as warnDays; rename it" in notes
    assert len(notes) == 5
    # Once read with the current names, the file is valid.
    assert hc.validate_settings(data) == ([], [])


def test_current_name_wins_over_the_old_one():
    old = settings_1_1()
    old["warnDays"] = 30
    data, notes = hc.migrate_settings(old)
    assert data["warnDays"] == 30
    assert "warnDays_license: old name of version 1.1.0.0, ignored because warnDays is also set; remove it" in notes


def test_unknown_threshold_of_version_1_1():
    old = settings_1_1()
    old["thresholds"]["memory"] = {"memory_warning": "90"}
    _, notes = hc.migrate_settings(old)
    assert "thresholds.memory.memory_warning: unknown setting of version 1.1.0.0, it is ignored" in notes


def test_check_config_accepts_a_settings_file_of_version_1_1(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    old = settings_1_1()
    old["html_file_path"] = str(tmp_path)
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(old))
    assert hc.main(["--check-config", "--settings", str(path)]) == hc.EXIT_WARN
    out = capsys.readouterr().out
    assert "WARN - warnDays_license: old name of version 1.1.0.0, read as warnDays; rename it" in out
    assert "ERR -" not in out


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
