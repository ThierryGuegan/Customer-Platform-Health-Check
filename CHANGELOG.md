# Changelog

Each version lists first what to check **before upgrading**, then the changes. When you skip versions (for example from 1.0.0.5 to 1.0.0.8), read every section in between: their "Before upgrading" points add up.

The section of a version is used as the text of its GitHub release.

## 1.3.2.0

Servers where a part of the platform is not installed (for example an analysis server without console) get `N/A` instead of `ERROR`, as in version 1.1.0.0.

### Before upgrading
- Nothing to change. On a server without console (empty `console.restURL`), the console checks are now `N/A` instead of `ERROR`, and the exit code is no longer `3` because of it.

### Changed
- **Parts not configured are N/A**, as in version 1.1.0.0: with an empty `console.restURL`, the console license, the imaging settings and the applications are `N/A - Console URL not configured` and the console is not called; with an empty `dashboard_url`, the dashboard is `N/A - Dashboard URL not configured`; with an empty `css.host` or `css.database`, the CSS checks are `N/A - CSS not configured`. `N/A` counts as `OK` in the exit code. `--check-config` shows these parts as "not configured".
- **Dashboard on another server**: when the HDED service is not installed on this server, only the dashboard URL is checked: `OK - Dashboard answers (HDED service not on this server)` instead of `ERROR - 'hded' service was not found.`. The dashboard is checked even without console on this server.

## 1.3.1.0

Small fixes of the HTML report, seen on a production server.

### Before upgrading
- Nothing to change. A tool that reads the **CSS Status** text: it is now `OK - PostgreSQL 13.0, ...` instead of `OK ('PostgreSQL 13.0, ...',)`; it still starts with `OK`.

### Changed
- **CSS Status** shows the PostgreSQL version as text: `OK - PostgreSQL 13.0, compiled by ...`.
- The date of the report has no microseconds: `2026-12-18 00:19:18`.
- The report is a complete HTML page declared and written in UTF-8, with a title: names with accents are shown correctly by every browser.
- No more stray closing tags in the report; no trailing space after `OK==>` in the disk space status.

## 1.3.0.0

Back to the setting names and the status words of version 1.1.0.0.

### Before upgrading from 1.1.0.0
- **Setting names and statuses** are those of 1.1.0.0: the settings file works without change and `--check-config` shows no warning for it. Read the section of 1.2.0.0 below for the other changes since 1.1.0.0 (Windows service replaced by a scheduled task, exit codes, HTTPS certificates, imaging check...); its points about names and statuses no longer apply.

### Before upgrading from 1.0.0.x or 1.2.0.0
- **Statuses.** The statuses use again the words of version 1.1.0.0: `WARN` becomes `WARNING`, `KO` becomes `CRITICAL` and `ERR` becomes `ERROR`, in the report, the JSON report, the log and the notifications. The exit codes do not change. A monitoring tool that tests the start of the status for `OK` needs no change; one that reads `WARN`, `KO` or `ERR` must be updated.
- **Setting names.** The official names are again those of version 1.1.0.0: `warnDays_license`, `thresholds.disk_space.disk_space_warning` / `disk_space_critical` / `disk_space_min_free_gb`, `thresholds.windows.uptime_warning` / `uptime_critical`. A settings file of 1.1.0.0 works without any warning. The names of versions 1.0.0.x to 1.2.0.0 (`warnDays`, `disk_space.*`, `uptime.*`, and `WARN` / `KO` / `ERR` in `notifications.levels`) are still read, with a `WARNING` in `--check-config`: rename them when convenient.

### Changed
- Status words `WARNING`, `CRITICAL`, `ERROR` instead of `WARN`, `KO`, `ERR`; the old words are still understood when a status is classified.
- Setting names of version 1.1.0.0 are the official ones; the numbers of `thresholds.disk_space` may be written as text (`"10"`), as in 1.1.0.0.
- `--check-config` writes `ERROR` / `WARNING` before its messages.

### Build and release
- The build runs the linter `ruff` before the tests (rules in `ruff.toml`).

## 1.2.0.0

This version follows 1.0.0.9 and also replaces version 1.1.0.0, which was used on some servers but was never published on GitHub. It is numbered 1.2.0.0 so that it is above both.

### Before upgrading from 1.1.0.0
- **Settings file.** It keeps working: `warnDays_license`, `thresholds.disk_space.*` and `thresholds.windows.uptime_*` are read as `warnDays`, `disk_space.*` and `uptime.*`. `--check-config` shows a `WARN` for each old name; rename them when convenient. Copy the settings file next to the EXE (1.1.0.0 read it from the current folder).
- **Windows service.** The service `CAST_Customer_Health_Check_Service` of 1.1.0.0 is replaced by a scheduled task: `Customer_Platform_Health_Check_Weekdays.xml` (Monday to Friday at 9:00) or `Customer_Platform_Health_Check.xml` (every hour). Stop and delete the service first (`sc stop` / `sc delete CAST_Customer_Health_Check_Service`): it treats every exit code other than `0` as a failure.
- **Statuses.** `WARNING` is now `WARN`, `ERROR` is `ERR` and `CRITICAL` is `KO`. Licenses show their expiration date. A monitoring tool that tests the start of the status for `OK` needs no change.
- **Exit codes.** The EXE ends with `0` (OK), `1` (WARN), `2` (KO) or `3` (ERR); 1.1.0.0 always ended with `0`.
- **HTTPS.** 1.1.0.0 never checked the certificates of the console and the dashboard. 1.2.0.0 checks them against the Windows certificate store: a certificate of an internal authority trusted by the server is accepted. For a self-signed certificate, set `"tls_verify": false`.
- **Imaging check.** 1.1.0.0 sent the imaging settings back to the console (`PUT`); this is now done only with `"imaging_check_mode": "validate"`.
- Read also the "Before upgrading" points of 1.0.0.6 to 1.0.0.9 below: every change since then is new for a server on 1.1.0.0.

### Before upgrading from 1.0.0.9
- **HTTPS.** The certificates of the console and the dashboard are now checked against the Windows certificate store instead of the list of authorities of Python: certificates of an internal authority trusted by the server are now accepted. For a self-signed certificate, set `"tls_verify": false`.

### Added
- **Windows uptime** check (`uptime.warn` / `uptime.ko`, durations such as `30d1h`), from version 1.1.0.0: a **Windows uptime** column, `WARN` / `KO` when the server has not been restarted for longer.
- **`CRYPTED2:` passwords** (format of the CAST tools), from version 1.1.0.0: such a value is decrypted wherever it comes from. `--encrypt` prints a password in this format.
- **`tls_verify`** setting, and certificates checked against the Windows certificate store.
- **Settings names of version 1.1.0.0** are still read, with a warning.
- **Scheduled task Monday to Friday at 9:00**: `Customer_Platform_Health_Check_Weekdays.xml`.

### Changed
- A final `/` is added to the console and dashboard URLs when it is missing (`--check-config` no longer warns about it).

## 1.0.0.9

### Before upgrading
- Nothing to change. Run `Customer_Platform_Health_Check.exe --check-config` once after the upgrade: it now reports settings that are missing, misspelled or wrongly written. Upgrading from a version older than 1.0.0.8: also read the sections below.

### Added
- `--check-config` checks every setting: missing required settings, wrong types (such as `"false"` in quotes, read as *true*), values that are not allowed and numbers out of range are reported as `ERR`; unknown names (with the closest valid name), numbers written as text and URLs without a final `/` are reported as `WARN`. Its exit code is `0`, `1` (warnings only) or `3`. A normal run writes the same messages at the start of its log.

## 1.0.0.8

### Before upgrading
- **Settings file location.** The settings file is now read from the folder of the EXE first, then from the current folder as before. The scheduled task delivered until now has no **Start in** folder, so Windows started the EXE in `C:\Windows\System32`, and that is where earlier versions read the settings from. Copy `Customer_Platform_Health_Check_Settings.json` next to the EXE. `Customer_Platform_Health_Check.exe --check-config` shows which file is used.
- **Console program.** The EXE is now a console program, so that its new command line options can print their result. A scheduled task set to **Run whether user is logged on or not** shows no window. A task set to **Run only when user is logged on** shows a console window during each run.
- **Scheduled task file.** `Customer_Platform_Health_Check.xml` changed: a run is stopped after 1 hour (it was 72 hours, which could block every hourly run for three days), a run missed while the server was off is started as soon as possible, and the file no longer contains the account of the machine it was exported from. Existing tasks keep working; re-import the file, or change **Settings > Stop the task if it runs longer than** to 1 hour, to get the new limits.
- **Console certificate.** When the console URL starts with `https://`, the report gets a **Console certificate** column, on by default: `WARN` when the certificate expires within 30 days (`certificate_warn_days`), `KO` when it has expired. With an `http://` URL nothing changes.
- **Nothing else changes by default.** Notifications, the other new checks (last analysis, Windows services) and secrets outside the settings file are all off until they are configured.

### Added
- **Notifications** by e-mail (SMTP) and/or Teams/Slack webhook when the overall status becomes `WARN`, `KO` or `ERR`, every `repeat_hours` while it lasts, and once when it is back to `OK` (`notifications` setting).
- **Overall status** and exit code at the top of the HTML report.
- **JSON report**: `<hostname>_<date>_<time>.json` for each run, and `<hostname>_latest.json` at a fixed path for monitoring tools.
- **Command line options**: `--version`, `--check-config`, `--test-notification`, `--settings <path>`.
- **Passwords and keys** can be read from `CPHC_*` environment variables or from the Windows Credential Manager instead of the settings file.
- **Optional checks**: date of the last snapshot of each application (`stale_analysis_days`), expiration of the console HTTPS certificate (`certificate_warn_days`), Windows services that must be running (`windows_services`).
- **Disk thresholds** are settings (`disk_space`), with an optional minimum free space in GB; the report shows the free space in GB.

### Changed
- Schema names are quoted in SQL queries. Simple names are lowercased first, as PostgreSQL did before, so the same schemas are found.
- The license and the version of the console are read once per run instead of twice.
- Built with Python 3.13 and updated dependencies (adds `keyring`).
- Clearer log messages; the logging starts before anything else, so no message is lost.

### Removed
- `update_css_details()`, which was never called.

### Build and release
- The version is kept only in the `VERSION` file.
- New **Release** workflow: **Actions > Release > Run workflow** builds the EXE from `main`, creates the tag and publishes the release with the EXE. A tag pushed by hand must match `VERSION`.
- Optional code signing of the EXE when the repository has a signing certificate.
- The build runs on every pull request; its `build` check can be required to merge into `main`.

## 1.0.0.7

### Before upgrading
- **License keys are no longer copied into the CSS.** Until 1.0.0.6, each run replaced the license key of every analyzed application by the key of the console. This now happens only with `"sync_css_license_keys": true`. Without it, the **License Key in CSS** column shows the key really stored for each application, and an application whose key was never copied shows `KO - License key is not set`.
- **The imaging check only reads the settings.** Until 1.0.0.6, it sent the imaging settings back to the console (`PUT`). Set `"imaging_check_mode": "validate"` to keep that behavior.
- **Old reports and logs are deleted.** Reports and logs older than 30 days are deleted from `html_file_path` at each run. Set `retention_days` to change it, or `0` to keep every file.

### Changed
- HDED check: `ERR` instead of a crash when no HDED service exists.
- Console license check: the HTTP status code is tested and shown in the `KO` status.
- Fixes: the real PostgreSQL error is logged, one line per drive in the disk space cell, closed HTML tags.
- 42 automated tests, run before each build; dependencies updated, with Dependabot.
- The EXE and `__pycache__` are no longer stored in the repository: download the EXE from the Releases page.

## 1.0.0.6

### Before upgrading
- **Exit codes.** The EXE now ends with exit code `0` (OK), `1` (WARN), `2` (KO) or `3` (ERR). Task Scheduler shows a run as failed as soon as a status is not `OK`, a `WARN` included.
- **Alert threshold.** `warnDays` is now 30 in the example settings file. Existing settings files keep their value: set it to 30 for licenses renewed every year.

### Added
- **License expiry alert**: the expiration date and the days left are shown for every license, and a **LICENSE ALERT** banner lists the licenses that expire soon, have expired, are not set or have no readable date.
- Applications declared but never analyzed are reported as `OK - Application declared but no analysis run`.

### Changed
- The license key copied into the CSS is never replaced by an empty value when the console does not answer.
- Every HTTP call stops after 5 seconds without connection or 30 seconds without answer.
- A license stays valid until the end of its expiration day.
- The expiration date is read from the structure of the license key (`CAST_PS:1;EFP:20261231:...`).
- The EXE is built by GitHub Actions and attached to the GitHub release.
