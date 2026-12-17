import json
import os
from datetime import datetime, timedelta

import pytest

import Customer_Platform_Health_Check as hc


# --- Version, settings and secrets -----------------------------------------------------

def test_version_file_is_valid():
    version = hc.read_version()
    parts = version.split(".")
    assert len(parts) == 4 and all(part.isdigit() for part in parts)


def test_settings_next_to_the_exe_come_first(tmp_path, monkeypatch):
    exe_dir, cwd = tmp_path / "exe", tmp_path / "cwd"
    exe_dir.mkdir(), cwd.mkdir()
    (exe_dir / hc.SETTINGS_FILE_NAME).write_text("{}")
    (cwd / hc.SETTINGS_FILE_NAME).write_text("{}")
    monkeypatch.setattr(hc, "app_directory", lambda: str(exe_dir))
    monkeypatch.chdir(cwd)
    assert hc.find_settings_file() == str(exe_dir / hc.SETTINGS_FILE_NAME)


def test_settings_in_the_current_folder_still_work(tmp_path, monkeypatch):
    exe_dir, cwd = tmp_path / "exe", tmp_path / "cwd"
    exe_dir.mkdir(), cwd.mkdir()
    (cwd / hc.SETTINGS_FILE_NAME).write_text("{}")
    monkeypatch.setattr(hc, "app_directory", lambda: str(exe_dir))
    monkeypatch.chdir(cwd)
    assert hc.find_settings_file() == str(cwd / hc.SETTINGS_FILE_NAME)


def test_missing_settings_file(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "app_directory", lambda: str(tmp_path))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        hc.find_settings_file()


class FakeKeyring:
    def __init__(self, values):
        self.values = values

    def get_password(self, service, name):
        assert service == hc.APP_NAME
        return self.values.get(name)


def test_secret_from_environment_first(monkeypatch):
    monkeypatch.setenv("CPHC_CSS_PASSWORD", "from-env")
    monkeypatch.setattr(hc, "keyring", FakeKeyring({"css_password": "from-keyring"}))
    assert hc.get_secret("css_password", "from-json") == "from-env"


def test_secret_from_credential_manager(monkeypatch):
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    monkeypatch.setattr(hc, "keyring", FakeKeyring({"css_password": "from-keyring"}))
    assert hc.get_secret("css_password", "from-json") == "from-keyring"


def test_secret_from_settings_file(monkeypatch):
    monkeypatch.delenv("CPHC_CSS_PASSWORD", raising=False)
    monkeypatch.setattr(hc, "keyring", None)
    assert hc.get_secret("css_password", "from-json") == "from-json"


# --- SQL -------------------------------------------------------------------------------

@pytest.mark.parametrize("name, quoted", [
    ("webgoat_local", '"webgoat_local"'),
    ("WebGoat_Local", '"webgoat_local"'),       # folded like an unquoted name, as before
    ("my-app_local", '"my-app_local"'),         # failed before without quotes
    ('x"; drop table t; --', '"x""; drop table t; --"'),
])
def test_quote_schema(name, quoted):
    assert hc.quote_schema(name) == quoted


# --- Cached console calls --------------------------------------------------------------

class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.text = json.dumps(body)
        self.reason = "reason"


def make_platform(**options):
    return hc.Platform("postgres", "operator", "pwd", "localhost", 2284,
                       "http://console/", "user", "pwd", "key", 30, "http://dashboard/", **options)


def test_console_license_is_fetched_once(monkeypatch):
    calls = []

    def fake_request(method, url, **k):
        calls.append(url)
        return FakeResponse(200, {"license": "CAST_PS:1;EFP:20991231:X", "expirationDate": "2099-12-31"})
    monkeypatch.setattr(hc.requests, "request", fake_request)
    platform = make_platform()
    assert platform.check_the_license_key_in_console().startswith("OK")
    assert platform.get_the_license_from_the_console() == "CAST_PS:1;EFP:20991231:X"
    assert calls == ["http://console/api/settings/license"]


def test_console_version_is_fetched_once(monkeypatch):
    calls = []

    def fake_request(method, url, **k):
        calls.append(url)
        return FakeResponse(200, {"apiVersion": "2.12.0"})
    monkeypatch.setattr(hc.requests, "request", fake_request)
    platform = make_platform()
    assert platform.is_aip_console_version_2x() and platform.is_aip_console_version_2x()
    assert calls == ["http://console/api/"]


# --- Notifications ---------------------------------------------------------------------

NOW = datetime(2026, 12, 14, 12, 0, 0)


@pytest.mark.parametrize("previous, code, now, expected", [
    ({}, hc.EXIT_OK, NOW, False),                                                      # first run, all OK
    ({}, hc.EXIT_WARN, NOW, True),                                                     # first problem
    ({"exit_code": hc.EXIT_WARN, "last_sent": NOW.isoformat()}, hc.EXIT_WARN, NOW + timedelta(hours=1), False),
    ({"exit_code": hc.EXIT_WARN, "last_sent": NOW.isoformat()}, hc.EXIT_WARN, NOW + timedelta(hours=24), True),
    ({"exit_code": hc.EXIT_WARN, "last_sent": NOW.isoformat()}, hc.EXIT_KO, NOW + timedelta(hours=1), True),
    ({"exit_code": hc.EXIT_KO, "last_sent": NOW.isoformat()}, hc.EXIT_OK, NOW + timedelta(hours=1), True),   # back to OK
    ({"exit_code": hc.EXIT_OK, "last_sent": None}, hc.EXIT_OK, NOW, False),
    ({"exit_code": hc.EXIT_WARN, "last_sent": None}, hc.EXIT_WARN, NOW, True),         # previous sending failed
])
def test_should_notify(previous, code, now, expected):
    assert hc.should_notify(previous, code, now, 24) is expected


@pytest.fixture
def sent_messages(monkeypatch):
    sent = []
    monkeypatch.setattr(hc, "send_email", lambda settings, subject, body: sent.append(("email", subject, body)))
    monkeypatch.setattr(hc, "send_webhook", lambda url, subject, body: sent.append(("webhook", subject, body)))
    monkeypatch.delenv("CPHC_WEBHOOK_URL", raising=False)
    monkeypatch.setattr(hc, "keyring", None)
    return sent


NOTIFICATIONS = {
    "enabled": True,
    "levels": ["WARNING", "CRITICAL", "ERROR"],
    "repeat_hours": 24,
    "email": {"smtp_host": "smtp.example.com", "from": "hc@example.com", "to": ["ops@example.com"]},
    "webhook_url": "https://example.com/hook",
}


def test_notify_sends_once_then_waits(tmp_path, sent_messages):
    state = str(tmp_path / "state.json")
    problems = ["License Key in Console: WARNING - License key expires on 2026-12-31 (17 days left, alert threshold: 30 days)"]
    assert hc.notify(NOTIFICATIONS, state, "host", hc.EXIT_WARN, problems, "report.html", "1.0.0.8", now=NOW) == ["email", "webhook"]
    subject, body = sent_messages[0][1], sent_messages[0][2]
    assert subject == "[WARNING] Customer Platform Health Check - host"
    assert problems[0] in body
    # One hour later, same status: nothing is sent again.
    assert hc.notify(NOTIFICATIONS, state, "host", hc.EXIT_WARN, problems, "report.html", "1.0.0.8", now=NOW + timedelta(hours=1)) == []
    # Back to OK: a recovery message is sent.
    assert hc.notify(NOTIFICATIONS, state, "host", hc.EXIT_OK, [], "report.html", "1.0.0.8", now=NOW + timedelta(hours=2)) == ["email", "webhook"]
    assert "Every check is OK again." in sent_messages[-1][2]


def test_notify_disabled(tmp_path, sent_messages):
    assert hc.notify({"enabled": False}, str(tmp_path / "state.json"), "host", hc.EXIT_KO, [], "r", "v") == []
    assert hc.notify({}, str(tmp_path / "state.json"), "host", hc.EXIT_KO, [], "r", "v") == []
    assert sent_messages == []


def test_notify_only_selected_levels(tmp_path, sent_messages):
    settings = dict(NOTIFICATIONS, levels=["CRITICAL"])
    state = str(tmp_path / "state.json")
    assert hc.notify(settings, state, "host", hc.EXIT_WARN, ["x"], "r", "v", now=NOW) == []
    assert hc.notify(settings, state, "host", hc.EXIT_KO, ["x"], "r", "v", now=NOW) == ["email", "webhook"]


def test_notify_keeps_trying_when_sending_fails(tmp_path, monkeypatch):
    def fail(*a, **k):
        raise OSError("smtp down")
    monkeypatch.setattr(hc, "send_email", fail)
    monkeypatch.setattr(hc, "keyring", None)
    settings = dict(NOTIFICATIONS, webhook_url="")
    state = str(tmp_path / "state.json")
    assert hc.notify(settings, state, "host", hc.EXIT_KO, ["x"], "r", "v", now=NOW) == []
    monkeypatch.setattr(hc, "send_email", lambda *a, **k: None)
    assert hc.notify(settings, state, "host", hc.EXIT_KO, ["x"], "r", "v", now=NOW + timedelta(minutes=60)) == ["email"]


def test_problem_items():
    general = [["CSS Status", "License Key in Console"], ["OK (x)", "WARNING - License key expires today"]]
    apps = [["Application Name", "License Key in CSS"], ["a", "OK - fine"], ["b", "ERROR"], ["c", hc.STATUS_NOT_ANALYZED]]
    assert hc.problem_items(general, apps) == ["License Key in Console: WARNING - License key expires today", "b: ERROR"]


# --- Full run of main() ----------------------------------------------------------------

@pytest.fixture
def full_run(tmp_path, monkeypatch, sent_messages):
    # Runs main() with a settings file in tmp_path and every check replaced by a fake answer.
    out = tmp_path / "out"
    out.mkdir()
    settings = {
        "css": {"database": "postgres", "user": "operator", "password": "", "host": "localhost", "port": 2284},
        "console": {"restURL": "http://console/", "standalone_version": {"user": "", "password": ""},
                    "enterprise_version": {"api_key": ""}},
        "dashboard_url": "http://dashboard/", "warnDays_license": 30, "html_file_path": str(out),
        "retention_days": 30,
    }
    monkeypatch.setattr(hc, "app_directory", lambda: str(tmp_path))
    monkeypatch.setattr(hc.socket, "gethostname", lambda: "TestHost")
    updates = []
    answers = {
        "check_diskspace": "OK==> \nC:\\: OK - (50.0% free space remaining)",
        "check_postgres_status": "OK ('PostgreSQL 14',)",
        "check_the_license_key_in_console": "OK - License key expires on 2099-12-31 (26680 days left)",
        "check_HDED": "OK",
        "check_imaging_loaded": "OK",
        "get_applications_from_console": {"Webgoat": "g1", "test": "g2"},
        "get_the_license_from_the_console": "CAST_PS:1;EFP:20991231:X",
    }
    for name, value in answers.items():
        monkeypatch.setattr(hc.Platform, name, lambda self, _v=value: _v)
    monkeypatch.setattr(hc.Platform, "get_local_schema",
                        lambda self, guid: "webgoat_local" if guid == "g1" else hc.NOT_ANALYZED)
    monkeypatch.setattr(hc.Platform, "check_the_license_key_in_css",
                        lambda self, schema: "OK - License key expires on 2099-12-31 (26680 days left)")
    monkeypatch.setattr(hc.Platform, "update_application_license_key",
                        lambda self, schema, key: updates.append((schema, key)))

    def run(**extra_settings):
        (tmp_path / hc.SETTINGS_FILE_NAME).write_text(json.dumps(dict(settings, **extra_settings)))
        return hc.main([])
    run.out = out
    run.updates = updates
    run.answers = answers
    return run


def test_main_all_ok(full_run):
    assert full_run() == hc.EXIT_OK
    reports = [f for f in os.listdir(full_run.out) if f.endswith(".html")]
    assert len(reports) == 1 and reports[0].startswith("testhost_")
    page = (full_run.out / reports[0]).read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in page
    assert "Overall status:</b> <span style='color:#1B7F3B; font-weight:bold;'>OK</span> (exit code 0)" in page
    assert f"Version-{hc.read_version()}" in page
    assert full_run.updates == []          # the CSS is not written by default
    # JSON copy of the report: timestamped, and at a fixed path for monitoring tools.
    latest = json.loads((full_run.out / "testhost_latest.json").read_text())
    assert latest["status"] == "OK" and latest["exit_code"] == 0
    assert [app["Application Name"] for app in latest["applications"]] == ["test", "Webgoat"]
    assert os.path.isfile(full_run.out / reports[0].replace(".html", ".json"))


def test_main_syncs_license_keys_only_when_enabled(full_run):
    full_run(sync_css_license_keys=True)
    assert full_run.updates == [("webgoat_local", "CAST_PS:1;EFP:20991231:X")]


def test_main_returns_warn_and_notifies(full_run, monkeypatch, sent_messages):
    monkeypatch.setattr(hc.Platform, "check_the_license_key_in_console",
                        lambda self: "WARNING - License key expires on 2026-12-31 (17 days left, alert threshold: 30 days)")
    notifications = {"enabled": True, "webhook_url": "https://example.com/hook"}
    assert full_run(notifications=notifications) == hc.EXIT_WARN
    assert [channel for channel, _, _ in sent_messages] == ["webhook"]
    assert os.path.isfile(full_run.out / hc.NOTIFICATION_STATE_FILE_NAME)


def test_main_deletes_old_outputs(full_run):
    old = full_run.out / "testhost_20200101_080000.html"
    old.write_text("old")
    full_run()
    assert not old.exists()


def test_main_without_settings_file(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "app_directory", lambda: str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert hc.main([]) == hc.EXIT_ERR
