import json
import os
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone

import pytest

import Customer_Platform_Health_Check as hc


def make_platform(**options):
    return hc.Platform("postgres", "operator", "pwd", "localhost", 2284,
                       "http://console/", "user", "pwd", "key", 30, "http://dashboard/", **options)


# --- Disk space thresholds -------------------------------------------------------------

Partition = namedtuple("Partition", "mountpoint")
Usage = namedtuple("Usage", "percent free")
GB = 1024 ** 3


def fake_disks(monkeypatch, disks):
    monkeypatch.setattr(hc.psutil, "disk_partitions", lambda all=False: [Partition(d) for d in disks])
    monkeypatch.setattr(hc.psutil, "disk_usage", lambda mountpoint: disks[mountpoint])


def test_disk_default_thresholds(monkeypatch):
    fake_disks(monkeypatch, {"C:\\": Usage(50.0, 100 * GB), "D:\\": Usage(92.0, 8 * GB)})
    report = make_platform().check_diskspace()
    assert report.startswith("WARNING==>")
    assert "C:\\: OK - (50.0% free space remaining, 100.0 GB)" in report
    assert "D:\\: WARNING - (8.0% free space remaining, 8.0 GB)" in report


def test_disk_custom_thresholds_and_minimum_in_gb(monkeypatch):
    fake_disks(monkeypatch, {"C:\\": Usage(80.0, 15 * GB), "E:\\": Usage(97.0, 300 * GB)})
    report = make_platform(disk_warn_percent=15, disk_ko_percent=3, disk_min_free_gb=20).check_diskspace()
    assert "C:\\: WARNING" in report        # 20% free, but under 20 GB
    assert "E:\\: WARNING" in report        # 3% free: not under the CRITICAL threshold (3%), but under 15%


def test_disk_ko(monkeypatch):
    fake_disks(monkeypatch, {"C:\\": Usage(97.0, 2 * GB)})
    assert make_platform().check_diskspace().startswith("CRITICAL==>")


# --- Windows services ------------------------------------------------------------------

class FakeService:
    def __init__(self, name, status):
        self._name, self._status = name, status

    def name(self):
        return self._name

    def status(self):
        return self._status


def fake_services(monkeypatch, services):
    monkeypatch.setattr(hc.psutil, "win_service_iter", lambda: iter([FakeService(*s) for s in services]), raising=False)


def test_windows_services_not_configured():
    assert make_platform().check_windows_services() is None


def test_windows_services_running(monkeypatch):
    fake_services(monkeypatch, [("CAST-Console", "running"), ("CAST-Node", "running"), ("Spooler", "stopped")])
    assert make_platform(windows_services=["cast"]).check_windows_services() == "OK - 2 service(s) running"


def test_windows_services_stopped(monkeypatch):
    fake_services(monkeypatch, [("CAST-Console", "running"), ("CAST-Node", "stopped")])
    assert make_platform(windows_services=["CAST"]).check_windows_services() == "CRITICAL - Not running: CAST-Node (stopped)"


def test_windows_services_missing(monkeypatch):
    fake_services(monkeypatch, [("Spooler", "running")])
    assert make_platform(windows_services=["CAST"]).check_windows_services() == "ERROR - No service found for: CAST"


# --- Console certificate ---------------------------------------------------------------

def test_certificate_not_checked_for_http():
    assert make_platform().check_console_certificate() is None


@pytest.mark.parametrize("days, trusted, expected_start", [
    (200, True, "OK - Certificate expires on"),
    (10, True, "WARNING - Certificate expires on"),
    (10, False, "WARNING - Certificate expires on"),
    (-1, True, "CRITICAL - Certificate has expired on"),
])
def test_certificate_status(monkeypatch, days, trusted, expected_start):
    # Noon of the target day, so that the result does not depend on the time the test runs.
    target_day = datetime.now(timezone.utc).date() + timedelta(days=days)
    expiry = datetime(target_day.year, target_day.month, target_day.day, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(hc, "certificate_expiry", lambda host, port: (expiry, trusted))
    platform = hc.Platform("postgres", "operator", "pwd", "localhost", 2284, "https://console:8443/",
                           "user", "pwd", "key", 30, "http://dashboard/", certificate_warn_days=30)
    status = platform.check_console_certificate()
    assert status.startswith(expected_start)
    assert ("not trusted" in status) is (not trusted)


# --- Last analysis ---------------------------------------------------------------------

class FakeCursor:
    def __init__(self, value):
        self.value = value
        self.queries = []

    def execute(self, query, *args):
        self.queries.append(query)

    def fetchone(self):
        return (self.value,)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, value):
        self.cursor_obj = FakeCursor(value)

    def cursor(self):
        return self.cursor_obj

    def close(self):
        pass


def platform_with_central_schema(**options):
    platform = make_platform(**options)
    platform._schemas["g1"] = {"local": "app_local", "central": "App_Central"}
    return platform


def test_last_analysis_recent(monkeypatch):
    connection = FakeConnection(datetime.now() - timedelta(days=3))
    monkeypatch.setattr(hc.psycopg2, "connect", lambda **k: connection)
    status = platform_with_central_schema(stale_analysis_days=30).check_last_analysis("g1")
    assert status.startswith("OK - Last snapshot on") and "(3 days ago)" in status
    assert connection.cursor_obj.queries == ['select max(functional_date) from "app_central".dss_snapshots']


def test_last_analysis_too_old(monkeypatch):
    monkeypatch.setattr(hc.psycopg2, "connect", lambda **k: FakeConnection(date.today() - timedelta(days=45)))
    status = platform_with_central_schema(stale_analysis_days=30).check_last_analysis("g1")
    assert status.startswith("WARNING - Last snapshot on") and "45 days ago, alert threshold: 30 days" in status


def test_last_analysis_without_snapshot(monkeypatch):
    monkeypatch.setattr(hc.psycopg2, "connect", lambda **k: FakeConnection(None))
    assert platform_with_central_schema(stale_analysis_days=30).check_last_analysis("g1") == "WARNING - No snapshot found"


def test_last_analysis_without_central_schema():
    assert make_platform(stale_analysis_days=30).check_last_analysis("unknown") == "N/A - central schema unknown"


def test_local_schema_keeps_the_central_schema(monkeypatch):
    class Response:
        status_code = 200
        text = json.dumps({"schemas": [{"type": "central", "name": "a_central"}, {"type": "local", "name": "a_local"}]})
    monkeypatch.setattr(hc.requests, "get", lambda *a, **k: Response())
    platform = make_platform()
    assert platform.get_local_schema("g1") == "a_local"
    assert platform._schemas["g1"]["central"] == "a_central"


# --- Several application columns -------------------------------------------------------

def test_problem_items_with_last_analysis_column():
    general = [["CSS Status"], ["OK"]]
    apps = [["Application Name", "License Key in CSS", "Last analysis"],
            ["a", "OK - fine", "WARNING - Last snapshot on 2026-10-01 (74 days ago, alert threshold: 30 days)"],
            ["b", hc.STATUS_NOT_ANALYZED, "N/A"]]
    assert hc.problem_items(general, apps) == [
        "a - Last analysis: WARNING - Last snapshot on 2026-10-01 (74 days ago, alert threshold: 30 days)"]
    assert hc.global_exit_code(hc.all_statuses(general, apps)) == hc.EXIT_WARN


# --- JSON report -----------------------------------------------------------------------

def test_write_json_report(tmp_path):
    path = tmp_path / "r.json"
    general = [["CSS Status", "License Key in Console"], ["OK (x)", "WARNING - soon"]]
    apps = [["Application Name", "License Key in CSS"], ["a", "OK - fine"]]
    hc.write_json_report(str(path), "host", datetime(2026, 12, 14, 8, 30), "1.0.0.8", hc.EXIT_WARN, general, apps)
    report = json.loads(path.read_text())
    assert report == {
        "host": "host", "generated_on": "2026-12-14T08:30:00", "version": "1.0.0.8",
        "status": "WARNING", "exit_code": 1,
        "checks": {"CSS Status": "OK (x)", "License Key in Console": "WARNING - soon"},
        "applications": [{"Application Name": "a", "License Key in CSS": "OK - fine"}],
    }


def test_cleanup_includes_json_but_keeps_latest(tmp_path):
    for name in ("host_20200101_080000.json", "host_latest.json"):
        (tmp_path / name).write_text("{}")
    assert hc.cleanup_old_outputs(str(tmp_path), "host", 30) == ["host_20200101_080000.json"]
    assert os.listdir(tmp_path) == ["host_latest.json"]


# --- Command line ----------------------------------------------------------------------

def test_version_option(capsys):
    with pytest.raises(SystemExit) as exit_info:
        hc.main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"Customer_Platform_Health_Check {hc.read_version()}"


def write_settings(path, **extra):
    settings = {
        "css": {"database": "postgres", "user": "operator", "password": "secret-in-file", "host": "localhost", "port": 2284},
        "console": {"restURL": "http://console/", "standalone_version": {"user": "u", "password": ""},
                    "enterprise_version": {"api_key": ""}},
        "dashboard_url": "http://dashboard/", "warnDays_license": 30, "html_file_path": str(path.parent),
    }
    settings.update(extra)
    path.write_text(json.dumps(settings))
    return str(path)


def test_check_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.setenv("CPHC_CONSOLE_API_KEY", "from-env")
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    monkeypatch.delenv("CPHC_CONSOLE_PASSWORD", raising=False)
    settings = write_settings(tmp_path / "settings.json")
    assert hc.main(["--check-config", "--settings", settings]) == hc.EXIT_OK
    out = capsys.readouterr().out
    assert f"Settings file: {settings}" in out
    assert "css_password: settings file" in out
    assert "console_password: not set" in out
    assert "console_api_key: environment variable CPHC_CONSOLE_API_KEY" in out
    assert "secret-in-file" not in out and "from-env" not in out     # values are never shown
    assert "Notifications: disabled" in out


def test_check_config_detects_problems(tmp_path, capsys):
    settings = write_settings(tmp_path / "settings.json", html_file_path=str(tmp_path / "missing"),
                              notifications={"enabled": True})
    assert hc.main(["--check-config", "--settings", settings]) == hc.EXIT_ERR
    out = capsys.readouterr().out
    assert "NOT WRITABLE OR MISSING" in out
    assert "notifications enabled without any channel" in out


def test_test_notification(tmp_path, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(hc, "send_webhook", lambda url, subject, body: sent.append(subject))
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.delenv("CPHC_WEBHOOK_URL", raising=False)
    settings = write_settings(tmp_path / "settings.json", notifications={"webhook_url": "https://example.com/hook"})
    assert hc.main(["--test-notification", "--settings", settings]) == hc.EXIT_OK
    assert sent and sent[0].startswith("[TEST] Customer Platform Health Check")
    assert "webhook: sent" in capsys.readouterr().out


def test_test_notification_without_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    monkeypatch.delenv("CPHC_WEBHOOK_URL", raising=False)
    settings = write_settings(tmp_path / "settings.json")
    assert hc.main(["--test-notification", "--settings", settings]) == hc.EXIT_ERR
