import json
import os

import Customer_Platform_Health_Check as hc


def platform(console="https://console:8443/", dashboard="https://console:8087/", css_host="db", css_database="postgres"):
    return hc.Platform(css_database, "operator", "pwd", css_host, 2284, console, "user", "pwd", "key", 30, dashboard)


def no_network(monkeypatch):
    # Any HTTP call or database connection would be a bug: nothing must be called.
    def fail(*a, **k):
        raise AssertionError("no call expected")
    monkeypatch.setattr(hc.requests, "request", fail)
    monkeypatch.setattr(hc.requests, "get", fail)
    monkeypatch.setattr(hc.psycopg2, "connect", fail)


def test_no_console(monkeypatch):
    no_network(monkeypatch)
    p = platform(console="", dashboard="")
    assert p.check_the_license_key_in_console() == hc.STATUS_NO_CONSOLE
    assert p.check_imaging_loaded() == hc.STATUS_NO_CONSOLE
    assert p.get_applications_from_console() is None
    assert p.get_the_license_from_the_console() is None
    assert p.is_aip_console_version_2x() is False
    assert p.check_console_certificate() is None


def test_no_dashboard(monkeypatch):
    no_network(monkeypatch)
    assert platform(dashboard="").check_HDED() == hc.STATUS_NO_DASHBOARD


def test_no_css(monkeypatch):
    no_network(monkeypatch)
    p = platform(css_host="")
    assert p.check_postgres_status() == hc.STATUS_NO_CSS
    assert p.check_the_license_key_in_css("app_local") == hc.STATUS_NO_CSS
    assert p.check_last_analysis("guid") == hc.STATUS_NO_CSS


def test_not_applicable_counts_as_ok():
    assert hc.status_exit_code(hc.STATUS_NO_CONSOLE) == hc.EXIT_OK
    assert hc.status_exit_code(hc.STATUS_NO_DASHBOARD) == hc.EXIT_OK
    assert hc.status_exit_code(hc.STATUS_NO_CSS) == hc.EXIT_OK


def test_server_without_console_ends_ok(tmp_path, monkeypatch):
    # Settings of an analysis server without console (empty restURL), as on ppfwascstc1103.
    out = tmp_path / "out"
    out.mkdir()
    settings = {
        "css": {"database": "postgres", "user": "operator", "password": "x", "host": "db", "port": 2284},
        "console": {"restURL": "", "standalone_version": {"user": "admin", "password": "x"},
                    "enterprise_version": {"api_key": ""}},
        "dashboard_url": "", "warnDays_license": 30, "html_file_path": str(out),
    }
    (tmp_path / hc.SETTINGS_FILE_NAME).write_text(json.dumps(settings))
    monkeypatch.setattr(hc, "app_directory", lambda: str(tmp_path))
    monkeypatch.setattr(hc.socket, "gethostname", lambda: "analysis-node")
    monkeypatch.setattr(hc.Platform, "check_postgres_status", lambda self: "OK - PostgreSQL 13.0")
    monkeypatch.setattr(hc.Platform, "check_diskspace", lambda self: "OK==>\nC:\\: OK")
    no_network(monkeypatch)

    assert hc.main([]) == hc.EXIT_OK
    report = json.loads((out / "analysis-node_latest.json").read_text())
    assert report["status"] == "OK"
    assert report["checks"]["License Key in Console"] == hc.STATUS_NO_CONSOLE
    assert report["checks"]["Engineering/Health Dashboard"] == hc.STATUS_NO_DASHBOARD
    assert report["checks"]["Imaging settings in Console"] == hc.STATUS_NO_CONSOLE
    assert report["applications"] == [{"Application Name": "N/A", "License Key in CSS": "N/A"}]
    logs = [(out / name).read_text() for name in os.listdir(out) if name.endswith(".log")]
    assert logs and not any("ERROR - " in log for log in logs)
