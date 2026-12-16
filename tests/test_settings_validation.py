import copy
import json
import os

import pytest

import Customer_Platform_Health_Check as hc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def template():
    with open(os.path.join(ROOT, hc.SETTINGS_FILE_NAME), encoding="utf-8") as f:
        return json.load(f)


def test_settings_template_is_valid():
    # The settings file delivered with the tool must pass its own check.
    assert hc.validate_settings(template()) == ([], [])


def test_every_setting_of_the_template_is_described():
    def paths(value, prefix=""):
        for key, sub in value.items():
            path = f"{prefix}.{key}" if prefix else key
            yield path
            if isinstance(sub, dict):
                yield from paths(sub, path)

    def schema_paths(schema, prefix=""):
        for key, spec in schema.items():
            path = f"{prefix}.{key}" if prefix else key
            yield path
            yield from schema_paths(spec.get("fields", {}), path)

    assert set(paths(template())) == set(schema_paths(hc.SETTINGS_SCHEMA))


def modified(change):
    data = copy.deepcopy(template())
    change(data)
    return hc.validate_settings(data)


@pytest.mark.parametrize("change, message", [
    (lambda d: d.pop("warnDays_license"), "warnDays_license: required setting is missing"),
    (lambda d: d["css"].pop("host"), "css.host: required setting is missing"),
    (lambda d: d.update(sync_css_license_keys="false"), 'sync_css_license_keys: must be true or false (without quotes), found "false"'),
    (lambda d: d.update(imaging_check_mode="Read"), 'imaging_check_mode: must be one of "read", "validate", found "Read"'),
    (lambda d: d.update(retention_days=-1), "retention_days: must be 0 or more, found -1"),
    (lambda d: d["css"].update(port=70000), "css.port: must be 65535 or less, found 70000"),
    (lambda d: d.update(windows_services="CAST"), 'windows_services: must be a list [ ... ], found "CAST"'),
    (lambda d: d["notifications"].update(levels=["WARNING", "FATAL"]), 'notifications.levels[1]: must be one of WARNING, CRITICAL, ERROR, found "FATAL"'),
    (lambda d: d["notifications"]["email"].update(security="tls"), 'notifications.email.security: must be one of "starttls", "ssl", "none", found "tls"'),
    (lambda d: d.update(css="localhost"), 'css: must be an object { ... }, found "localhost"'),
    (lambda d: d["thresholds"]["windows"].update(uptime_warning="30 days"), 'thresholds.windows.uptime_warning: invalid duration "30 days" (expected for example 30d1h)'),
    (lambda d: d["thresholds"]["disk_space"].update(disk_space_warning="ten"), 'thresholds.disk_space.disk_space_warning: must be a number, found "ten"'),
    (lambda d: d.update(tls_verify="no"), 'tls_verify: must be true or false (without quotes), found "no"'),
])
def test_errors(change, message):
    errors, _ = modified(change)
    assert message in errors


@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(retention_day=10), 'retention_day: unknown setting, it is ignored (did you mean "retention_days"?)'),
    (lambda d: d["notifications"].update(enable=True), 'notifications.enable: unknown setting, it is ignored (did you mean "enabled"?)'),
    (lambda d: d["css"].update(port="2284"), 'css.port: written as a text ("2284"); write it as a number, without quotes'),
    (lambda d: d["thresholds"]["windows"].update(uptime_warning="45d", uptime_critical="30d"), "thresholds.windows: uptime_warning (45d) is longer than uptime_critical (30d), so the uptime goes straight to CRITICAL"),
    (lambda d: d["notifications"]["email"].update(to=["ops"]), 'notifications.email.to[0]: "ops" does not look like an e-mail address'),
    (lambda d: d["thresholds"]["disk_space"].update(disk_space_critical=20), "thresholds.disk_space: disk_space_critical (20) is higher than disk_space_warning (10), so a drive goes straight to CRITICAL"),
])
def test_warnings(change, message):
    errors, warnings = modified(change)
    assert errors == []
    assert message in warnings


def test_settings_without_optional_settings_are_valid():
    data = template()
    for name in ("tls_verify", "retention_days", "sync_css_license_keys", "imaging_check_mode", "thresholds",
                 "stale_analysis_days", "certificate_warn_days", "windows_services", "notifications"):
        data.pop(name)
    assert hc.validate_settings(data) == ([], [])


def write(path, data):
    path.write_text(json.dumps(data))
    return str(path)


def test_check_config_returns_warn_for_warnings_only(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    data = template()
    data["html_file_path"] = str(tmp_path)
    data["retention_day"] = 10
    assert hc.main(["--check-config", "--settings", write(tmp_path / "s.json", data)]) == hc.EXIT_WARN
    out = capsys.readouterr().out
    assert 'WARNING - retention_day: unknown setting, it is ignored (did you mean "retention_days"?)' in out


def test_check_config_returns_err_for_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    data = template()
    data["html_file_path"] = str(tmp_path)
    data["sync_css_license_keys"] = "false"
    assert hc.main(["--check-config", "--settings", write(tmp_path / "s.json", data)]) == hc.EXIT_ERR
    assert "ERROR - sync_css_license_keys" in capsys.readouterr().out


def test_check_config_ok(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    data = template()
    data["html_file_path"] = str(tmp_path)
    assert hc.main(["--check-config", "--settings", write(tmp_path / "s.json", data)]) == hc.EXIT_OK
    assert "OK - every setting is valid" in capsys.readouterr().out


def test_check_config_with_a_missing_section(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hc, "keyring", None)
    data = template()
    data["html_file_path"] = str(tmp_path)
    data.pop("console")
    assert hc.main(["--check-config", "--settings", write(tmp_path / "s.json", data)]) == hc.EXIT_ERR
    assert "ERROR - console: required setting is missing" in capsys.readouterr().out
