import json
import os
from datetime import date, datetime, timedelta

import pytest

import Customer_Platform_Health_Check as hc


GENERAL_HEADER = ["CSS Status", "DiskSpace in attached disk drives", "License Key in Console",
                  "Engineering/Health Dashboard", "Imaging settings in Console"]
APPS_HEADER = ["Application Name", "License Key in CSS"]


def make_platform(warn_days=30, **options):
    return hc.Platform("postgres", "operator", "pwd", "localhost", 2284,
                       "http://console/", "user", "pwd", "key", warn_days, "http://dashboard/", **options)


class FakeResponse:
    def __init__(self, status_code, body=None, reason="reason"):
        self.status_code = status_code
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.reason = reason


def in_days(days):
    return (date.today() + timedelta(days=days)).isoformat()


# --- License key parsing -------------------------------------------------------------

@pytest.mark.parametrize("key, expected", [
    ("CAST_PS:1;EFP:20261231:WWWYUEQQ", "2026-12-31"),
    ("CAST_PS:12345678;EFP:20271231:AB", "2027-12-31"),          # 12345678 is not a valid date
    ("CAST_PS:1;EFP:20261231:12349999", "2026-12-31"),
    ("CAST_PS:1;EFP:20271231:X;OTH:20270331:Y", "2027-03-31"),   # earliest date wins
    ("CAST_PS:1;EFP:XX:WWW", None),
    ("", None),
])
def test_expiry_date_from_license_key(key, expected):
    assert make_platform().expiry_date_from_license_key(key) == expected


# --- License expiry status -----------------------------------------------------------

def test_license_expired_yesterday_is_ko():
    assert make_platform().license_expiry_status("t", in_days(-1)).startswith("CRITICAL - License key has expired on")


def test_license_valid_until_end_of_expiration_day():
    assert make_platform().license_expiry_status("t", in_days(0)).startswith("WARNING - License key expires today")


def test_license_within_threshold_is_warn():
    status = make_platform(warn_days=30).license_expiry_status("t", in_days(17))
    assert status == f"WARNING - License key expires on {in_days(17)} (17 days left, alert threshold: 30 days)"


def test_license_beyond_threshold_is_ok():
    status = make_platform(warn_days=30).license_expiry_status("t", in_days(30))
    assert status == f"OK - License key expires on {in_days(30)} (30 days left)"


def test_license_timestamp_is_accepted():
    assert make_platform().license_expiry_status("t", in_days(200) + "T00:00:00Z").startswith("OK")


def test_license_without_date_is_warn():
    assert make_platform().license_expiry_status("t", None) == "WARNING - Expiration date of the license key is unknown"


# --- Exit codes ----------------------------------------------------------------------

@pytest.mark.parametrize("statuses, expected", [
    (["OK ('PostgreSQL')", "OK==> \nC:\\: OK", "N/A for AIP Console Version-1.X", hc.STATUS_NOT_ANALYZED], hc.EXIT_OK),
    (["OK", "WARNING==> "], hc.EXIT_WARN),
    (["OK", "WARNING - x", "CRITICAL - License key is not set"], hc.EXIT_KO),
    (["OK", "ERROR", "WARNING - x"], hc.EXIT_ERR),
    (["Global Status: ERROR\n(x)"], hc.EXIT_ERR),
    (["OK", None], hc.EXIT_ERR),
    (["CRITICAL - x", "ERROR"], hc.EXIT_KO),
])
def test_global_exit_code(statuses, expected):
    assert hc.global_exit_code(statuses) == expected


# --- HTML report ---------------------------------------------------------------------

def test_report_banner_lists_only_license_problems_and_escapes_values():
    warn = "WARNING - License key expires on 2026-12-31 (17 days left, alert threshold: 30 days)"
    general = [GENERAL_HEADER, ["OK", "OK==> \nC:\\: OK - (45.2% free space remaining)", warn, "OK", "OK"]]
    apps = [APPS_HEADER, ["R&D <legacy>", warn], ["broken", "ERROR"], ["new", hc.STATUS_NOT_ANALYZED],
            ["missing", "CRITICAL - Not able to get local schema"]]
    page = make_platform().create_html_table(apps, general, "host", "now", "v")

    banner = page[page.index("LICENSE ALERT"):page.index("</div>")]
    assert "LICENSE ALERT (2)" in banner
    assert "Console: " + warn in banner
    assert "R&amp;D &lt;legacy&gt;: " in banner
    assert "broken" not in banner and "missing" not in banner and "new:" not in banner
    # Line breaks of the disk space status are kept in HTML.
    assert "OK==&gt; <br/>C:\\: OK" in page
    # Every span is closed.
    assert page.count("<span") == page.count("</span>")


def test_report_without_license_problem_has_no_banner():
    general = [GENERAL_HEADER, ["OK", "OK==> ", "OK - License key expires on 2027-06-30 (198 days left)", "OK", "OK"]]
    page = make_platform().create_html_table([APPS_HEADER, ["N/A", "N/A"]], general, "host", "now", "v")
    assert "LICENSE ALERT" not in page


# --- Retention of reports and logs ---------------------------------------------------

def test_cleanup_old_outputs(tmp_path):
    now = datetime(2026, 12, 14, 12, 0, 0)
    files = {
        "Customer_Platform_Health_Check_20261101_080000.log": True,   # 43 days old: deleted
        "shplap_20261101_080000.html": True,                          # 43 days old: deleted
        "SHPLAP_20261101_090000.html": True,                          # same host, other case: deleted
        "Customer_Platform_Health_Check_20261210_080000.log": False,  # 4 days old: kept
        "shplap_20261210_080000.html": False,                         # 4 days old: kept
        "otherhost_20261101_080000.html": False,                      # another host: kept
        "notes_20261101_080000.html": False,                          # not written by the tool: kept
        "Customer_Platform_Health_Check_Settings.json": False,
    }
    for name in files:
        (tmp_path / name).write_text("x")

    deleted = hc.cleanup_old_outputs(str(tmp_path), "shplap", 30, now=now)

    assert sorted(deleted) == sorted(name for name, gone in files.items() if gone)
    assert sorted(os.listdir(tmp_path)) == sorted(name for name, gone in files.items() if not gone)


def test_cleanup_disabled_with_zero_days(tmp_path):
    (tmp_path / "shplap_20200101_080000.html").write_text("x")
    assert hc.cleanup_old_outputs(str(tmp_path), "shplap", 0) == []
    assert os.listdir(tmp_path) == ["shplap_20200101_080000.html"]


# --- Console calls -------------------------------------------------------------------

@pytest.mark.parametrize("response, expected", [
    (FakeResponse(200, {"schemas": [{"type": "central", "name": "a_central"}, {"type": "local", "name": "a_local"}]}), "a_local"),
    (FakeResponse(200, {"schemas": [{"type": "central", "name": "a_central"}]}), hc.NOT_ANALYZED),
    (FakeResponse(200, {"schemas": []}), hc.NOT_ANALYZED),
    (FakeResponse(200, {"name": "app"}), hc.NOT_ANALYZED),
    (FakeResponse(500, "error"), None),
])
def test_get_local_schema(monkeypatch, response, expected):
    monkeypatch.setattr(hc.requests, "get", lambda *a, **k: response)
    assert make_platform().get_local_schema("guid") == expected


def test_get_local_schema_on_exception(monkeypatch):
    def fail(*a, **k):
        raise hc.requests.ConnectionError("down")
    monkeypatch.setattr(hc.requests, "get", fail)
    assert make_platform().get_local_schema("guid") is None


@pytest.mark.parametrize("response, expected_start", [
    (FakeResponse(200, {"license": "K", "expirationDate": "2099-12-31"}), "OK - License key expires on 2099-12-31"),
    (FakeResponse(200, {"license": ""}), "CRITICAL - License key is not set"),
    (FakeResponse(200, {"license": None}), "CRITICAL - License key is not set"),
    (FakeResponse(404, ""), "CRITICAL - Imaging Console Initial configuration is not done (HTTP status 404)"),
])
def test_check_the_license_key_in_console(monkeypatch, response, expected_start):
    monkeypatch.setattr(hc.requests, "request", lambda *a, **k: response)
    assert make_platform().check_the_license_key_in_console().startswith(expected_start)


def test_check_the_license_key_in_console_on_exception(monkeypatch):
    def fail(*a, **k):
        raise hc.requests.Timeout("timeout")
    monkeypatch.setattr(hc.requests, "request", fail)
    assert make_platform().check_the_license_key_in_console() == "ERROR"


def test_every_http_call_has_a_timeout(monkeypatch):
    timeouts = []

    def record(*a, **k):
        timeouts.append(k.get("timeout"))
        return FakeResponse(500, "error")
    monkeypatch.setattr(hc.requests, "request", record)
    monkeypatch.setattr(hc.requests, "get", record)
    platform = make_platform()
    platform.get_applications_from_console()
    platform.get_the_license_from_the_console()
    platform.get_local_schema("guid")
    platform.check_the_license_key_in_console()
    platform.is_aip_console_version_2x()
    assert timeouts and all(t == hc.HTTP_TIMEOUT for t in timeouts)


# --- Imaging check -------------------------------------------------------------------

def imaging_calls(monkeypatch, settings, put_status=202):
    calls = []

    def fake_request(method, url, **k):
        calls.append(method.upper())
        return FakeResponse(200, settings) if method.upper() == "GET" else FakeResponse(put_status, "")
    monkeypatch.setattr(hc.requests, "request", fake_request)
    monkeypatch.setattr(hc.Platform, "is_aip_console_version_2x", lambda self: True)
    return calls


def test_imaging_read_mode_does_not_write(monkeypatch):
    calls = imaging_calls(monkeypatch, {"url": "http://imaging", "apiKey": "****"})
    assert make_platform().check_imaging_loaded() == "OK"
    assert calls == ["GET"]


def test_imaging_settings_not_set(monkeypatch):
    imaging_calls(monkeypatch, {"url": "", "apiKey": None})
    assert make_platform().check_imaging_loaded() == "CRITICAL - Imaging settings are not set"


def test_imaging_validate_mode_sends_the_settings_back(monkeypatch):
    calls = imaging_calls(monkeypatch, {"url": "http://imaging", "apiKey": "k"})
    assert make_platform(imaging_check_mode="validate").check_imaging_loaded() == "OK"
    assert calls == ["GET", "PUT"]


def test_unknown_imaging_mode_falls_back_to_read():
    assert make_platform(imaging_check_mode="other").imaging_check_mode == "read"


# --- License key sync ----------------------------------------------------------------

def test_license_sync_is_off_by_default():
    assert make_platform().sync_css_license_keys is False
    assert make_platform(sync_css_license_keys=True).sync_css_license_keys is True


# --- HDED check ----------------------------------------------------------------------

class FakeService:
    def __init__(self, name, status="running"):
        self._name, self._status = name, status

    def name(self):
        return self._name

    def status(self):
        return self._status


def test_hded_on_another_server(monkeypatch):
    # No HDED service on this server, but the dashboard answers: it is installed elsewhere.
    monkeypatch.setattr(hc.Platform, "is_aip_console_version_2x", lambda self: True)
    monkeypatch.setattr(hc.psutil, "win_service_iter", lambda: iter([FakeService("Spooler")]), raising=False)
    monkeypatch.setattr(hc.requests, "get", lambda *a, **k: FakeResponse(200, "ok"))
    assert make_platform().check_HDED() == "OK - Dashboard answers (HDED service not on this server)"


def test_hded_missing_and_dashboard_down(monkeypatch):
    def down(*a, **k):
        raise hc.requests.ConnectionError("refused")
    monkeypatch.setattr(hc.Platform, "is_aip_console_version_2x", lambda self: True)
    monkeypatch.setattr(hc.psutil, "win_service_iter", lambda: iter([FakeService("Spooler")]), raising=False)
    monkeypatch.setattr(hc.requests, "get", down)
    assert make_platform().check_HDED() == "ERROR - while accessing the url - 'http://dashboard/static/default.html'."


def test_hded_service_stopped(monkeypatch):
    services = [FakeService("hded-for-console-ee-service", "stopped")]
    monkeypatch.setattr(hc.Platform, "is_aip_console_version_2x", lambda self: True)
    monkeypatch.setattr(hc.psutil, "win_service_iter", lambda: iter(services), raising=False)
    monkeypatch.setattr(hc.psutil, "win_service_get", lambda name: services[0], raising=False)
    monkeypatch.setattr(hc.requests, "get", lambda *a, **k: FakeResponse(200, "ok"))
    assert make_platform().check_HDED() == "CRITICAL - 'hded-for-console-ee-service' service is not running."


def test_hded_service_running(monkeypatch):
    services = [FakeService("Spooler"), FakeService("CAST-HDED-Service")]
    monkeypatch.setattr(hc.Platform, "is_aip_console_version_2x", lambda self: True)
    monkeypatch.setattr(hc.psutil, "win_service_iter", lambda: iter(services), raising=False)
    monkeypatch.setattr(hc.psutil, "win_service_get", lambda name: next(s for s in services if s.name() == name), raising=False)
    monkeypatch.setattr(hc.requests, "get", lambda *a, **k: FakeResponse(200, "ok"))
    assert make_platform().check_HDED() == "OK"
