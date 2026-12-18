# Customer Platform Health Check

`Customer_Platform_Health_Check.exe` checks the health of a CAST platform (CSS database, AIP Console, licenses, dashboard, imaging, disks, Windows server) and writes an HTML report, a JSON copy of it and a log. It ends with an exit code that sums up the result, so that Windows Task Scheduler or a monitoring tool can detect a problem, and it can send an e-mail or a Teams/Slack message.

**Contents**
- [Features](#features)
- [Installation](#installation): [download](#download), [upgrade](#upgrade), [scheduled task](#install-the-scheduled-task), [validation](#validate-on-a-new-platform)
- [Configuration](#configuration): [settings file](#settings-file), [passwords and API keys](#passwords-and-api-keys), [notifications](#notifications)
- [Command line options](#command-line-options)
- [How it works](#how-it-works)
- [Report](#report): [example](#example), [license expiry](#license-expiry-alert), [statuses and actions](#statuses-and-actions), [exit codes](#exit-codes), [files written](#files-written)
- [Development](#development): [build](#build), [tests and linter](#tests-and-linter), [release](#release-a-new-version), [code signing](#code-signing-optional), [protected main branch](#protected-main-branch)
- [Support](#support)

## Features
- **CSS database**: checks that PostgreSQL accepts connections.
- **Licenses**: checks the license of the AIP Console and the license of each application in the CSS, shows their expiration date, and lists the licenses that expire soon in a **LICENSE ALERT** banner.
- **AIP Console and dashboard**: Engineering/Health Dashboard (HDED) service and URL, imaging settings of the console.
- **Server**: free space on every drive, and optionally the time since the last restart of Windows (uptime) and Windows services that must be running.
- **Optional checks**: date of the last analysis of each application, expiration of the HTTPS certificate of the console.
- **Report**: HTML report with the overall status at the top, JSON copy for monitoring tools, log file; old files are deleted after a number of days.
- **Exit code**: `0` OK, `1` WARNING, `2` CRITICAL, `3` ERROR.
- **Notifications** (optional): e-mail and/or Teams/Slack message when the overall status becomes `WARNING`, `CRITICAL` or `ERROR`, and when it is back to `OK`.
- **Setup help**: `--check-config` checks every setting and shows where each password comes from; `--test-notification` sends a test message; `--encrypt` encrypts a password.

## Installation

### Download
The EXE is not stored in the repository. Download it from the [Releases](../../releases) page, or from the artifacts of a **Build EXE** run in the **Actions** tab. Take also from the repository:
- `Customer_Platform_Health_Check_Settings.json`: example settings file, see [Configuration](#configuration);
- `Customer_Platform_Health_Check.xml` or `Customer_Platform_Health_Check_Weekdays.xml`: scheduled task, see below.

Task Scheduler expects the `.xml` files in UTF-16. Git stores them in UTF-8 (so that their changes are readable on GitHub) and writes them back in UTF-16 when the repository is cloned or downloaded with **Code > Download ZIP**. Do not use the **Raw** button of GitHub to download them: that gives the UTF-8 version, which Task Scheduler may refuse.

### Upgrade
Before upgrading an existing installation, read the **Before upgrading** points of every version since the installed one in [`CHANGELOG.md`](CHANGELOG.md).

From version **1.1.0.0** (used on some servers, never published on GitHub):
- its settings file works without change: its setting names are the official ones, see [Settings names](#settings-names);
- its Windows service, **CAST Customer Platform Health Check Service** (`CAST_Customer_Health_Check_Service`), is replaced by a scheduled task. Remove it first, from a command prompt run as administrator: `sc stop CAST_Customer_Health_Check_Service`, then `sc delete CAST_Customer_Health_Check_Service`. It treats every exit code other than `0` (a `WARNING` included) as a failure, so it does not work with the current versions.

### Install the scheduled task
Two task files are provided. Both create the same task (`\CAST\Customer_Platform_Health_Check`) with a different schedule: import only one. The schedule can be changed after the import.

| File | Schedule |
|---|---|
| `Customer_Platform_Health_Check.xml` | Every hour, every day |
| `Customer_Platform_Health_Check_Weekdays.xml` | Monday to Friday at 9:00 |

1. Create the folder `C:\CAST\Customer_Platform_Health_Check` and copy into it `Customer_Platform_Health_Check.exe` and `Customer_Platform_Health_Check_Settings.json`, filled in as described in [Configuration](#configuration). Create the `html_file_path` folder if needed.
2. Run `Customer_Platform_Health_Check.exe --check-config`, then the EXE without option, and check the report and the log in `html_file_path`.
3. Open **Task Scheduler** (`taskschd.msc`), select **Task Scheduler Library**, then **Action > Import Task...** and choose one of the two files.
4. In the window that opens, adjust:
   - **General > Change User or Group...**: the Windows account that runs the check. It needs read access to the EXE folder, write access to `html_file_path` and, if passwords are kept in the Credential Manager, it must be the account that stored them. Keep **Run whether user is logged on or not**: the EXE is a console program, and no window is shown.
   - **Actions > Edit**: the path of the EXE if it is not `C:\CAST\Customer_Platform_Health_Check\Customer_Platform_Health_Check.exe`. **Start in** can stay empty: the settings file is read from the folder of the EXE.
   - **Triggers > Edit**: the schedule, to change if needed (for example to add other times).
   - **Settings**: a run is stopped after 1 hour, a run missed while the server was off is started as soon as possible, and a new run is not started while the previous one is still running.
5. Click **OK** and enter the password of the account.

The task files name no Windows account: the account is the one chosen when the task is imported. To install the task from a command prompt run as administrator instead (the task is then created with the account given here):
```
schtasks /Create /TN "\CAST\Customer_Platform_Health_Check" /XML Customer_Platform_Health_Check_Weekdays.xml /RU <DOMAIN\account> /RP
```

After a run, the **Last Run Result** column of Task Scheduler shows the [exit code](#exit-codes): `0x0` OK, `0x1` WARNING, `0x2` CRITICAL, `0x3` ERROR.

### Validate on a new platform
Some behaviors depend on the CAST version and can only be confirmed on a real platform. After installing a new version, check once:

1. `Customer_Platform_Health_Check.exe --check-config` with the account of the scheduled task: no `ERROR`, the expected settings file, and the expected source of each password (Credential Manager if you stored them there).
2. `Customer_Platform_Health_Check.exe --test-notification`, if notifications are used: the e-mail and/or the Teams/Slack message arrives.
3. A normal run, then the report:
   - the console and the dashboard answer: no `ERROR` caused by their HTTPS certificate (otherwise see `tls_verify`);
   - an application that is declared but has never been analyzed shows `OK - Application declared but no analysis run`;
   - **Imaging settings in Console** is `OK` on a platform where imaging is set up;
   - with `stale_analysis_days` set, **Last analysis** shows the date of the last snapshot of each analyzed application;
   - the exit code shown in Task Scheduler (**Last Run Result**) matches the overall status of the report.

## Configuration

### Settings file
The settings are read from `Customer_Platform_Health_Check_Settings.json`, in the folder of the EXE first, then in the current folder (where versions up to 1.1.0.0 looked for it). `--settings <path>` uses another file. The path of the file used is written at the start of the log.

```json
{
  "css": {
    "database": "postgres",
    "user": "operator",
    "password": "",
    "host": "localhost",
    "port": 2284
  },
  "console": {
    "restURL": "https://console.example.com:8443/",
    "standalone_version": { "user": "console_user", "password": "" },
    "enterprise_version": { "api_key": "" }
  },
  "dashboard_url": "https://console.example.com:8087/",
  "tls_verify": true,
  "warnDays_license": 30,
  "html_file_path": "D:\\CAST\\health-check",
  "retention_days": 30,
  "sync_css_license_keys": false,
  "imaging_check_mode": "read",
  "thresholds": {
    "windows": { "uptime_warning": "30d1h", "uptime_critical": "45d1h" },
    "disk_space": { "disk_space_warning": 10, "disk_space_critical": 5, "disk_space_min_free_gb": 0 }
  },
  "stale_analysis_days": 0,
  "certificate_warn_days": 30,
  "windows_services": [],
  "notifications": {
    "enabled": false,
    "levels": ["WARNING", "CRITICAL", "ERROR"],
    "repeat_hours": 24,
    "email": {
      "smtp_host": "smtp.example.com",
      "smtp_port": 587,
      "security": "starttls",
      "user": "",
      "password": "",
      "from": "health-check@example.com",
      "to": ["ops@example.com"]
    },
    "webhook_url": ""
  }
}
```

Required settings:

| Setting | Meaning |
|---|---|
| `css` | CSS database: name, user, password, host and port. |
| `console` | AIP Console: REST URL, and user and password (standalone version) or API key (enterprise version). |
| `dashboard_url` | URL of the Engineering/Health Dashboard. |
| `warnDays_license` | License alert threshold: a license that expires in fewer than `warnDays_license` days is `WARNING`. 30 suits licenses renewed every year. |
| `html_file_path` | Folder of the reports and logs. |

A final `/` is added to `console.restURL` and `dashboard_url` when it is missing. On a server where a part of the platform is not installed (for example an analysis server without console), leave its setting empty: `console.restURL`, `dashboard_url`, or `css.host` / `css.database`. Its checks are then `N/A`, which counts as `OK`, as in version 1.1.0.0. The passwords and the API key can also be kept out of this file, see [Passwords and API keys](#passwords-and-api-keys).

Optional settings (a settings file without them uses the defaults):

| Setting | Default | Meaning |
|---|---|---|
| `tls_verify` | `true` | `true`: the HTTPS certificates of the console and the dashboard are checked against the Windows certificate store, so a certificate of an internal authority trusted by the server is accepted. `false`: they are not checked at all, for a self-signed certificate. |
| `retention_days` | `30` | Reports and logs older than this number of days are deleted from `html_file_path` at the end of each run (only the files written by the health check). `0` keeps every file. |
| `sync_css_license_keys` | `false` | `true`: before checking an application, its license key in the CSS is replaced by the license key of the console, when they differ. `false`: the CSS is only read, so the **License Key in CSS** column shows the key really stored for each application. |
| `imaging_check_mode` | `"read"` | `"read"`: the imaging settings of the console are only read and must not be empty. `"validate"`: they are also sent back to the console (`PUT`), which validates them. |
| `thresholds.disk_space` | `10` / `5` / `0` | A drive is `CRITICAL` under `disk_space_critical` % of free space, `WARNING` under `disk_space_warning` % or, when `disk_space_min_free_gb` is not `0`, under `disk_space_min_free_gb` GB free. The numbers may be written as text (`"10"`), as in version 1.1.0.0. |
| `thresholds.windows` | empty (off) | `uptime_warning` / `uptime_critical`: durations such as `30d1h` (days `d`, hours `h`, minutes `m`, seconds `s`). When one is set, adds a **Windows uptime** column: `WARNING` / `CRITICAL` when Windows has not been restarted for longer. |
| `windows_services` | `[]` (off) | Parts of names of Windows services that must be running, for example `["CAST"]`. When not empty, adds a **Windows services** column: `CRITICAL` when one of them is not running, `ERROR` when no service matches. |
| `stale_analysis_days` | `0` (off) | When not `0`, adds a **Last analysis** column to the application table: `WARNING` when the last snapshot of an application is older than this number of days (read in the central schema of the application, table `dss_snapshots`). |
| `certificate_warn_days` | `30` | When the console URL starts with `https://`, adds a **Console certificate** column: `WARNING` when the certificate expires within this number of days, `CRITICAL` when it has expired. A self-signed certificate is checked too. |
| `notifications` | disabled | E-mail and webhook notifications, see [Notifications](#notifications). |

The settings file is not replaced when the EXE is upgraded: change it on each monitored server. `--check-config` checks every setting, see [Command line options](#command-line-options).

#### Settings names
The setting names are those of version 1.1.0.0 (`warnDays_license`, `thresholds`...), so that its settings files work without any change. The names used by versions 1.0.0.x to 1.2.0.0 are still read; `--check-config` shows a `WARNING` for each of them: rename them when convenient.

| Name in 1.0.0.x to 1.2.0.0 | Official name |
|---|---|
| `warnDays` | `warnDays_license` |
| `disk_space.warn_percent` / `ko_percent` / `min_free_gb` | `thresholds.disk_space.disk_space_warning` / `disk_space_critical` / `disk_space_min_free_gb` |
| `uptime.warn` / `uptime.ko` | `thresholds.windows.uptime_warning` / `uptime_critical` |
| `notifications.levels`: `WARN`, `KO`, `ERR` | `WARNING`, `CRITICAL`, `ERROR` |

When the old and the official name are both set, the official one is used.

### Passwords and API keys
The CSS password, the console password and API key, the SMTP password and the webhook URL can be kept out of the settings file. For each of them, the health check uses the first value it finds:

1. The environment variable `CPHC_<NAME>`, for example `CPHC_CSS_PASSWORD`.
2. The Windows Credential Manager: a generic credential whose address is `<name>@Customer_Platform_Health_Check` and whose user name is `<name>`.
3. The value in the settings file.

| Name | Environment variable | Settings file entry |
|---|---|---|
| `css_password` | `CPHC_CSS_PASSWORD` | `css.password` |
| `console_password` | `CPHC_CONSOLE_PASSWORD` | `console.standalone_version.password` |
| `console_api_key` | `CPHC_CONSOLE_API_KEY` | `console.enterprise_version.api_key` |
| `smtp_password` | `CPHC_SMTP_PASSWORD` | `notifications.email.password` |
| `webhook_url` | `CPHC_WEBHOOK_URL` | `notifications.webhook_url` |

To store a password in the Credential Manager, open a command prompt **as the Windows account that runs the scheduled task** (the Credential Manager is per account) and run, for example:
```
cmdkey /generic:css_password@Customer_Platform_Health_Check /user:css_password /pass
```
`cmdkey` asks for the password. Do the same for each secret (one credential per name), then leave the values empty in the settings file. `cmdkey /list` shows the credentials that are stored.

A value written in the `CRYPTED2:` format of the CAST tools is decrypted, wherever it comes from. `Customer_Platform_Health_Check.exe --encrypt` asks for a password and prints it in this format, to paste in the settings file. This format only hides the password from a casual look: its key is public. The Credential Manager is the safer place.

### Notifications
When `notifications.enabled` is `true`, the health check sends a message at the end of a run:

- when the overall status becomes one of `levels` (by default `WARNING`, `CRITICAL` or `ERROR`), or changes from one of them to another;
- again every `repeat_hours` hours (24 by default) while the same status lasts;
- once when the status is back to `OK`.

A status that is not in `levels` is handled like `OK`: with `"levels": ["CRITICAL"]`, a `WARNING` sends nothing. The message gives the host, the overall status, every check that is not `OK` and the path of the report. The last notified status is kept in `Customer_Platform_Health_Check_notification_state.json`, in `html_file_path`. If a message cannot be sent, the error is written in the log, the exit code is not changed, and the message is tried again at the next run.

Two channels can be used, alone or together:

- **E-mail** (when `smtp_host` and `to` are set): `security` is `"starttls"` (port 587 by default), `"ssl"` (port 465 by default) or `"none"`. Leave `user` empty if the SMTP server needs no login.
- **Webhook** (when `webhook_url` is set): a Teams or Slack incoming webhook. The health check sends `{"text": "<subject and message>"}`, the format of Slack and of the Teams "Incoming Webhook" connector. A Teams *Workflows* webhook may expect another format; check it with `--test-notification`.

## Command line options
Run the EXE without options to perform the health check (this is what the scheduled task does). The options below help to set it up and to check it:

| Option | What it does |
|---|---|
| `--version` | Prints the version. |
| `--check-config` | Checks every setting, then shows the settings file used, the CSS, console and dashboard addresses, whether the reports folder is writable, where each password or key comes from (environment variable, Credential Manager, settings file, `CRYPTED2`, or not set; values are never shown), whether the HTTPS certificates are checked, and the notification channels. Exit code `0` when everything is right, `1` when there are only warnings, `3` when a setting cannot work. |
| `--test-notification` | Sends a test e-mail and/or webhook message on the configured channels and prints the result of each one. |
| `--encrypt` | Asks for a password (twice) and prints it in the `CRYPTED2:` format of the CAST tools, to paste in the settings file. |
| `--settings <path>` | Uses this settings file instead of the one next to the EXE. |

For example: `Customer_Platform_Health_Check.exe --check-config`.

The settings check reports:
- **ERROR**, a setting that cannot work: a required setting that is missing, a wrong type (for example `"false"` in quotes instead of `false`, which would be read as *true*), a value that is not allowed (`"imaging_check_mode": "Read"`), a number out of range, an invalid duration in `thresholds.windows`, a password that cannot be decrypted.
- **WARNING**, a setting that is probably wrong: an unknown name, which is ignored (with the closest valid name, for example `retention_day` → `retention_days`), a name of versions 1.0.0.x to 1.2.0.0, a number written as text, an e-mail address without `@`, `WARNING` and `CRITICAL` thresholds in the wrong order (`thresholds`).

A normal run writes the same messages at the start of its log.

## How it works
At each run, the EXE:

1. Reads the settings file and starts the log in `html_file_path`. The version of the EXE comes from the `VERSION` file bundled in it.
2. Checks the CSS database, the disk space, the console license, the HDED dashboard, the imaging settings and the enabled optional checks (console certificate, Windows uptime, Windows services).
3. Reads the applications from the console. For each analyzed application: optionally copies the console license key into its local schema (`sync_css_license_keys`), checks the license key stored in the CSS and, optionally, the date of the last analysis. An application without local schema has been declared but never analyzed.
4. Writes the HTML report and its JSON copy, with the overall status.
5. Sends a notification when needed (optional).
6. Deletes the reports and logs older than `retention_days`.
7. Ends with the exit code of the overall status.

Every HTTP call to the console and the dashboard stops after 5 seconds without connection or 30 seconds without answer; the check is then `ERROR`.

## Report

### Example
Report generated on 2026-12-14, with `warnDays_license` set to 30 and licenses that expire on 2026-12-31: the console license and two applications are in `WARNING`, so the overall status is `WARNING` and they are also listed in the **LICENSE ALERT** banner; `test` has been declared but not analyzed yet. The exit code of this run is `1`.

![Example HTML report](images/example_report.png)

### License expiry alert
The license of the AIP Console and the license of each application (read in its local schema, table `sys_licenses`) are checked against their expiration date. Each status starts with `OK`, `WARNING` or `CRITICAL`, followed by the expiration date, so a monitoring tool only needs to check the start of the status.

| Status | Condition | Example |
|---|---|---|
| `OK` | `warnDays_license` days or more before expiry | `OK - License key expires on 2027-06-30 (198 days left)` |
| `WARNING` | Fewer than `warnDays_license` days before expiry | `WARNING - License key expires on 2026-12-31 (17 days left, alert threshold: 30 days)` |
| `WARNING` | Expiration day itself | `WARNING - License key expires today (2026-12-31, valid until the end of the day)` |
| `WARNING` | Expiration date missing or unreadable | `WARNING - Expiration date not found in the license key` |
| `CRITICAL` | Expiration date passed | `CRITICAL - License key has expired on 2026-12-31` |
| `CRITICAL` | No license key | `CRITICAL - License key is not set` |

Rules:
- A license stays valid until the end of its expiration day; it is `CRITICAL` from the next day.
- The console expiration date is read from the console API (`expirationDate`); a timestamp such as `2026-12-31T00:00:00Z` is accepted.
- In the CSS, the expiration date is read from the license key. The key is made of fields separated by `;`, each made of values separated by `:`, for example `CAST_PS:1;EFP:20261231:WWWYUEQQ`. Values of exactly 8 digits that form a valid `YYYYMMDD` date are taken as expiration dates; if there are several, the earliest one is used.
- The **LICENSE ALERT** banner lists only license problems. Other problems (database not reachable, local schema not found...) are shown in the tables only.

### Statuses and actions
Every status starts with `OK`, `WARNING`, `CRITICAL`, `ERROR` or `N/A`. The last column gives the exit code it leads to.

| Check | Status | Explanation | Action to be taken | Who (RACI) | Exit code |
|---|---|---|---|---|---|
| CSS Status | `OK - <PostgreSQL version>` | | None | | 0 |
| CSS Status | `N/A - CSS not configured` | `css.host` or `css.database` is empty; **License Key in CSS** is `N/A` too | None | | 0 |
| CSS Status | `CRITICAL - the database is not accepting connection` | | Possibly restart the CSS service | | 2 |
| DiskSpace | `OK==>` / `WARNING==>` / `CRITICAL==>` followed by one line per drive | Lowest status of the drives, see `thresholds.disk_space` | Free space on the drive | | 0 / 1 / 2 |
| DiskSpace | `Global Status: ERROR (...)` | The drives could not be read | See the log file | | 3 |
| License Key in Console | `OK - License key expires on <date> (<n> days left)` | | None | | 0 |
| License Key in Console | `WARNING - License key expires on <date> (<n> days left, alert threshold: <warnDays_license> days)` | Fewer than `warnDays_license` days left | Inform the PM that the key has to be updated | | 1 |
| License Key in Console | `WARNING - License key expires today (<date>, valid until the end of the day)` | Last valid day | Inform the PM that the key has to be updated | | 1 |
| License Key in Console | `WARNING - Expiration date of the license key is unknown` | The console returned no expiration date | Check the license in the console | | 1 |
| License Key in Console | `CRITICAL - License key is not set` | | Update the license key in the console | | 2 |
| License Key in Console | `CRITICAL - License key has expired on <date>` | | Update the license key in the console | | 2 |
| License Key in Console | `CRITICAL - Imaging Console Initial configuration is not done (HTTP status <code>)` | No license key registered in the console: every application will then show `CRITICAL - License key is not set` in CSS | | | 2 |
| License Key in Console | `N/A - Console URL not configured` | `console.restURL` is empty: no console on this server. **Imaging settings in Console** and the application table are `N/A` too | None | | 0 |
| License Key in Console | `ERROR` | Most probable case: the console service is not running, does not answer, or its HTTPS certificate is refused | Check the console services on the VM; see `tls_verify` | | 3 |
| Engineering/Health Dashboard | `OK` | The HDED service runs and its URL answers | None | | 0 |
| Engineering/Health Dashboard | `OK - Dashboard answers (HDED service not on this server)` | The dashboard is installed on another server and its URL answers | None | | 0 |
| Engineering/Health Dashboard | `N/A - Dashboard URL not configured` | `dashboard_url` is empty | None | | 0 |
| Engineering/Health Dashboard | `CRITICAL - '<service>' service is not running.` / `CRITICAL - '<url>' is not working.` | | Start the service, check the dashboard | | 2 |
| Engineering/Health Dashboard | `ERROR - while accessing the url - '<url>'.` / `ERROR - '<service>' service could not be read.` | The dashboard URL could not be reached, or the local HDED service could not be read | Check the dashboard and `dashboard_url` | | 3 |
| Engineering/Health Dashboard | `N/A for AIP Console Version-1.X` | Check not applicable | None | | 0 |
| Imaging settings in Console | `OK` | The imaging settings are set (and, in `"validate"` mode, accepted by the console) | None | | 0 |
| Imaging settings in Console | `CRITICAL - Imaging settings are not set` | The imaging settings of the console are empty | Set the imaging URL and API key in the console | | 2 |
| Imaging settings in Console | `CRITICAL - status code <code> <reason>` | The console could not be read, or (in `"validate"` mode) refused the settings | Check the imaging settings in the console | | 2 |
| Imaging settings in Console | `N/A for AIP Console Version-1.X` | Check not applicable | None | | 0 |
| Console certificate (optional) | `OK` / `WARNING` / `CRITICAL - Certificate ... on <date>` | Expiration of the HTTPS certificate of the console | Renew the certificate before it expires | | 0 / 1 / 2 |
| Windows uptime (optional) | `OK - Up for <d>d <h>h <m>m (since <date>)` | | None | | 0 |
| Windows uptime (optional) | `WARNING` / `CRITICAL - Up for ... alert threshold: <duration>)` | Windows has not been restarted for longer than `uptime_warning` / `uptime_critical` | Plan a restart of the server | | 1 / 2 |
| Windows services (optional) | `OK - <n> service(s) running` | | None | | 0 |
| Windows services (optional) | `CRITICAL - Not running: <services>` | A listed Windows service is stopped | Start the service | | 2 |
| Windows services (optional) | `ERROR - No service found for: <names>` | No Windows service matches a name of `windows_services` | Check `windows_services` in the settings | | 3 |
| Application Name | `N/A` | No application declared | | | 0 |
| License Key in CSS | `OK - License key expires on <date> (<n> days left)` | | None | | 0 |
| License Key in CSS | `WARNING - License key expires on <date> (<n> days left, alert threshold: <warnDays_license> days)` | Fewer than `warnDays_license` days left | Inform the PM that the key has to be updated | | 1 |
| License Key in CSS | `WARNING - License key expires today (<date>, valid until the end of the day)` | Last valid day | Inform the PM that the key has to be updated | | 1 |
| License Key in CSS | `WARNING - Expiration date not found in the license key` | The key has no readable `YYYYMMDD` date | Check the key | | 1 |
| License Key in CSS | `CRITICAL - License key has expired on <date>` | | Update the license key in the console | | 2 |
| License Key in CSS | `CRITICAL - License key is not set` | No key in the local schema of the application | Check the point; with `sync_css_license_keys`, the console key is copied | | 2 |
| License Key in CSS | `OK - Application declared but no analysis run` | The console answers but the application has no local schema yet: it has been declared but never analyzed | None | | 0 |
| License Key in CSS | `CRITICAL - Not able to get local schema` | The console could not be read for this application (HTTP error, timeout...) | Check the console and the application | | 2 |
| License Key in CSS | `ERROR` | Default case, if an error appears and fits no other case | Connect to the console to check; see the log file | | 3 |
| Last analysis (optional) | `OK - Last snapshot on <date> (<n> days ago)` | | None | | 0 |
| Last analysis (optional) | `WARNING - Last snapshot on <date> (<n> days ago, alert threshold: <stale_analysis_days> days)` | No analysis for longer than `stale_analysis_days` | Check that the application is still analyzed | | 1 |
| Last analysis (optional) | `WARNING - No snapshot found` | The central schema has no snapshot | Check the analyses of the application | | 1 |

### Exit codes
The EXE ends with an exit code that sums up the report, so that Windows Task Scheduler (**Last Run Result**) or a monitoring tool can detect a problem without opening the report:

| Exit code | Meaning |
|---|---|
| `0` | Every check is `OK` (or `N/A`) |
| `1` | At least one `WARNING` (for example a license that expires soon), no `CRITICAL` and no `ERROR` |
| `2` | At least one `CRITICAL` (for example an expired license or the CSS not reachable) |
| `3` | At least one check could not be run (`ERROR`), or the report could not be generated (for example the settings file is missing) |

When several levels are present, the most severe wins in this order: `CRITICAL`, then `ERROR`, then `WARNING`. The exit code is also written at the end of the log.

### Files written
In `html_file_path`:

| File | Content |
|---|---|
| `<hostname>_<date>_<time>.html` | HTML report of the run (UTF-8 page) |
| `<hostname>_<date>_<time>.json` | Same results in JSON: host, date, version, overall status, exit code, every check and every application |
| `<hostname>_latest.json` | Copy of the last JSON report, always at the same path, for monitoring tools |
| `Customer_Platform_Health_Check_<date>_<time>.log` | Log of the run: settings file used, settings check, every check, exit code |
| `Customer_Platform_Health_Check_notification_state.json` | Last notified status (when notifications are enabled) |

The timestamped reports and logs older than `retention_days` are deleted at the end of each run; `<hostname>_latest.json` and the notification state are kept.

## Development

### Build
The EXE is built on Windows by the GitHub Actions workflow [`.github/workflows/build-exe.yml`](.github/workflows/build-exe.yml), with Python 3.13 and PyInstaller (`Customer_Platform_Health_Check.spec`):

- on **every pull request**, and on every push to `main` that changes the script, the tests, the `VERSION` file, the `.spec` file, the version template, `ruff.toml` or the requirements;
- by hand: **Actions > Build EXE > Run workflow**.

The workflow runs the linter and the tests, builds the EXE, signs it when configured, and runs a smoke test: the file version of the EXE and `--version` must give the version of `VERSION`, and the EXE, started in an empty folder, must end with exit code `3` (settings file missing). Download the EXE from the run: **Artifacts > Customer_Platform_Health_Check** (kept 90 days by default).

The version is written only in the `VERSION` file (four numbers, for example `1.2.0.0`). The `.spec` file writes it into the Windows version resource of the EXE, from the template `Customer_Platform_Health_Check_version_info.txt`, and bundles the `VERSION` file, from which the script reads it.

To build the EXE by hand on a Windows machine with Python 3.13:
```
pip install -r requirements.txt
pyinstaller Customer_Platform_Health_Check.spec --noconfirm --clean
```
The EXE is written to `dist\Customer_Platform_Health_Check.exe`.

### Tests and linter
Dependencies are pinned in `requirements.txt`; `requirements-dev.txt` adds pytest and ruff. Dependabot (`.github/dependabot.yml`) opens a pull request every month to update them and the GitHub Actions; the build runs on it.

The tests are in `tests/`. The linter `ruff` checks errors and likely bugs, not formatting (rules in `ruff.toml`). To run both locally:
```
pip install -r requirements-dev.txt
python -m ruff check .
python -m pytest tests
```

The code is in `Customer_Platform_Health_Check.py`: the `Platform` class holds the checks (`check_...` methods), `run_checks()` runs them and builds the tables of the report, `main()` reads the settings, runs the checks, writes the reports and returns the exit code. The settings are described in `SETTINGS_SCHEMA`, used by `validate_settings()` for `--check-config`.

### Release a new version
1. In a pull request, change the `VERSION` file and add a `## <version>` section at the top of [`CHANGELOG.md`](CHANGELOG.md): what to check before upgrading, then the changes. The tests fail when the version has no section. Merge it into `main`.
2. Run **Actions > Release > Run workflow** on `main`.

The **Release** workflow ([`.github/workflows/release.yml`](.github/workflows/release.yml)) checks that this version has no release or tag yet and has its section in `CHANGELOG.md`, builds the EXE from the latest commit of `main`, then creates the tag `v<VERSION>` on that exact commit and the GitHub release with the EXE attached. The section of `CHANGELOG.md` is the text of the release. No tag has to be created by hand.

Pushing a tag by hand still works: the **Release on tag** workflow ([`.github/workflows/release-on-tag.yml`](.github/workflows/release-on-tag.yml)) builds the EXE for a tag `v<VERSION>` and creates the release; the build fails, and nothing is published, if the tag does not match the `VERSION` file of its commit.

### Code signing (optional)
When the repository has the secrets `SIGNING_CERT_BASE64` (the `.pfx` code signing certificate, encoded in base64) and `SIGNING_CERT_PASSWORD`, the build signs the EXE with `signtool` and checks the signature. A signed EXE is less often blocked by antivirus software and Windows SmartScreen. The timestamp server is `http://timestamp.digicert.com`, or the repository variable `SIGNING_TIMESTAMP_URL` when it is set. Without these secrets, the EXE is built unsigned.

To encode the certificate: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx")) | Set-Clipboard` in PowerShell, then paste it in **Settings > Secrets and variables > Actions > New repository secret**.

### Protected main branch
`main` only accepts changes through pull requests whose **build** check has passed (**Settings > Branches**, rule for `main`). Repository administrators can still bypass it in an emergency. A branch is deleted automatically once its pull request is merged.

## Support
Contributions are welcome: open an issue or submit a pull request.

If you encounter any issues or have questions, please contact t.guegan@castsoftware.com
