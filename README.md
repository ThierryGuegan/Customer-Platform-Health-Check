# Customer Platform Health Check
This Customer_Platform_Health_Check.exe provides a health check utility for managing and monitoring a customer platform. It performs various checks, such as database connectivity, license validation, disk space monitoring, and service statuses, while generating an HTML report summarizing the results.

### Features
- **Database Connection Check**: Validates connectivity to a PostgreSQL database (CSS).
- **License Key Validation**: Verifies license keys in both CSS and the AIP console, shows their expiration date and raises an alert in the report when the expiration date is close.
- **Disk Space Monitoring**: Ensures sufficient disk space for all the attached drives.
- **Service Checks**: Monitors AIP Console version, services like HDED, and imaging status.
- **HTML Report Generation**: Creates an HTML report summarizing health checks, with the overall status at the top.
- **Notifications**: Optionally sends an e-mail and/or a Teams/Slack message when the overall status becomes `WARN`, `KO` or `ERR`, and when it is back to `OK`.

### Prerequisites
To run Customer_Platform_Health_Check.exe we need below details. These details should be there inside Customer_Platform_Health_Check_Settings.json file, placed in the same folder as the EXE.


Example JSON Structure

```json
{
  "css": {
    "database": "css_database",
    "user": "css_user",
    "password": "css_password",
    "host": "css_host",
    "port": 2284
  },
  "console": {
    "restURL": "http://console.rest.url/",
    "standalone_version": { "user": "console_username", "password": "console_password" },
    "enterprise_version": {
      "api_key": "console_api_key"
    }
  },
  "dashboard_url": "HDED Dashboard URL",
  "tls_verify": true,
  "warnDays": 30,
  "html_file_path": "HTML FILE PATH",
  "retention_days": 30,
  "sync_css_license_keys": false,
  "imaging_check_mode": "read",
  "disk_space": { "warn_percent": 10, "ko_percent": 5, "min_free_gb": 0 },
  "stale_analysis_days": 0,
  "certificate_warn_days": 30,
  "windows_services": [],
  "uptime": { "warn": "30d1h", "ko": "45d1h" },
  "notifications": {
    "enabled": false,
    "levels": ["WARN", "KO", "ERR"],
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
Update the Customer_Platform_Health_Check_Settings.json file with the appropriate database, console, and user configurations.

`warnDays` is the license alert threshold: a license that expires in fewer than `warnDays` days is reported as `WARN`. The default is 30 days, suited to licenses renewed every year. The settings file is not overwritten when the EXE is updated, so change this value on each monitored machine.

The settings after `html_file_path` are optional: a settings file without them uses the default values below.

| Setting | Default | Meaning |
|---|---|---|
| `retention_days` | `30` | HTML reports and log files older than this number of days are deleted from `html_file_path` at the end of each run. Only files written by the health check are deleted (`<hostname>_<date>_<time>.html` and `Customer_Platform_Health_Check_<date>_<time>.log`). `0` keeps every file. |
| `sync_css_license_keys` | `false` | `true`: before checking an application, its license key in the CSS is replaced by the license key of the console (previous behavior). `false`: the health check only reads the CSS, so the "License Key in CSS" column shows the key really stored for each application. |
| `imaging_check_mode` | `"read"` | `"read"`: the imaging settings of the console are only read and must not be empty. `"validate"`: they are also sent back to the console (`PUT`), which validates them (previous behavior). |
| `disk_space` | `10` / `5` / `0` | A drive is `KO` under `ko_percent` % of free space, `WARN` under `warn_percent` % or, when `min_free_gb` is not `0`, under `min_free_gb` GB free. |
| `stale_analysis_days` | `0` (off) | When not `0`, adds a **Last analysis** column to the application table: `WARN` when the last snapshot of an application is older than this number of days. The date is read in the central schema of the application (table `dss_snapshots`). |
| `certificate_warn_days` | `30` | When the console URL starts with `https://`, adds a **Console certificate** column: `WARN` when the HTTPS certificate of the console expires within this number of days, `KO` when it has expired. A self-signed certificate is checked too (marked "not trusted by this server"). |
| `tls_verify` | `true` | `true`: the HTTPS certificates of the console and the dashboard are checked against the Windows certificate store, so a certificate of an internal authority trusted by the server is accepted. `false`: they are not checked at all, for a self-signed certificate. |
| `uptime` | empty (off) | `warn` / `ko`: durations such as `30d1h` (days `d`, hours `h`, minutes `m`, seconds `s`). When one is set, adds a **Windows uptime** column: `WARN` / `KO` when Windows has been running for longer, that is, has not been restarted. |
| `windows_services` | `[]` (off) | Parts of names of Windows services that must be running, for example `["CAST"]`. When not empty, adds a **Windows services** column: `KO` when one of them is not running, `ERR` when no service matches. |
| `notifications` | disabled | E-mail and webhook notifications, see [Notifications](#notifications). |

### Passwords and API keys
The CSS password, the console password and API key, the SMTP password and the webhook URL can be kept out of the settings file. For each of them, the health check uses the first value it finds:

1. The environment variable `CPHC_<NAME>`, for example `CPHC_CSS_PASSWORD`.
2. The Windows Credential Manager: a generic credential whose address is `<name>@Customer_Platform_Health_Check` and whose user name is `<name>`.
3. The value in the settings file.

A value written in the `CRYPTED2:` format of the CAST tools is decrypted, wherever it comes from. `Customer_Platform_Health_Check.exe --encrypt` asks for a password and prints it in this format, to paste in the settings file. This format only hides the password from a casual look: its key is public. The Credential Manager is the safer place.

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

### Notifications
When `notifications.enabled` is `true`, the health check sends a message at the end of a run:

- when the overall status becomes one of `levels` (by default `WARN`, `KO` or `ERR`), or changes from one of them to another;
- again every `repeat_hours` hours (24 by default) while the same status lasts;
- once when the status is back to `OK`.

A status that is not in `levels` is handled like `OK`: with `"levels": ["KO"]`, a `WARN` sends nothing. The message gives the host, the overall status, every check that is not `OK` and the path of the report. The last notified status is kept in `Customer_Platform_Health_Check_notification_state.json`, in `html_file_path`. If a message cannot be sent, the error is written in the log, the exit code is not changed, and the message is tried again at the next run.

Two channels can be used, alone or together:

- **E-mail** (when `smtp_host` and `to` are set): `security` is `"starttls"` (port 587 by default), `"ssl"` (port 465 by default) or `"none"`. Leave `user` empty if the SMTP server needs no login.
- **Webhook** (when `webhook_url` is set): a Teams or Slack incoming webhook. The health check sends `{"text": "<subject and message>"}`, the format of Slack and of the Teams "Incoming Webhook" connector. A Teams *Workflows* webhook may expect another format; check it with a test message.

### How It Works
The Customer_Platform_Health_Check.exe follows these steps to perform its operations:


**1. Initialization:**
The Customer_Platform_Health_Check.exe looks for the Customer_Platform_Health_Check_Settings.json file in the folder of the EXE, then in the current working directory (where versions up to 1.0.0.7 looked for it). The path of the file used is written at the start of the log.

This file contains critical configuration values, including:

- Warn Days
- CSS Database Name, Username, Password, Host, and Port
- AIP Console URL and Credentials
- HDED Dashboard URL
- HTML FILE PATH
- Optional settings: retention, license key sync, imaging check mode, disk thresholds, extra checks and notifications

The version of the EXE comes from the `VERSION` file, which is bundled in the EXE when it is built.

**2. Log File Creation:**
The script creates a log file named Customer_Platform_Health_Check_date_time.log (timestamped file) in the configured output directory to record all actions and errors.

The CSS host and port are read as they are from the settings file, so keep them up to date there.

**3. Fetching Data from AIP Console:**
Retrieves the License Key from the console.
Fetches the list of applications along with their details from the console.

**4. Updating License Keys (optional, off by default):**
Only when `sync_css_license_keys` is `true`: updates the License Key for each analyzed application in the CSS database table (sys_licenses), when it differs from the console key. This is skipped when no key could be read from the console (console not reachable, error or no key set), so the keys already stored in the CSS are kept.

**5. Health Checks:**
Performs various health checks, including:

- **CSS Status:** Validates database connectivity.
- **License Key Status:** Verifies license key validity in CSS and Console.
- **Disk Space:** Checks if sufficient disk space is available on all the attached drives.
- **HDED Service Status:** Ensures the HDED service is running and its URL is functional.
- **Imaging Status:** Confirms whether Imaging viewer settings are set (URL & API key) in Imaging Console. With `imaging_check_mode` set to `"validate"`, the settings are also sent back to the console so that it validates them.
- **Optional checks:** date of the last analysis of each application, expiration of the console HTTPS certificate, Windows uptime and Windows services, when they are enabled in the settings.

**6. Generating an HTML Report:**
- Collects data such as:
	1. 	Current Date and Time
	2. 	Host Name
	3. 	Application Details
- Adds a **LICENSE ALERT** banner at the top of the report when at least one license (console or application) is about to expire, has expired, is not set or has no readable expiration date. See [License Expiry Alert](#license-expiry-alert).
- Shows the **overall status** (`OK`, `WARN`, `KO` or `ERR`, with the exit code) at the top of the report.
- Creates an HTML file summarizing the results in a table format.
- Saves the timestamped file in the configured output directory.
- Writes the same results in JSON: `<hostname>_<date>_<time>.json`, and `<hostname>_latest.json`, which is replaced at each run so that a monitoring tool can always read the same file.

**7. Notifications (optional):**
Sends an e-mail and/or a webhook message when needed, see [Notifications](#notifications).

**8. Cleanup:**
Deletes the reports (HTML and JSON) and log files older than `retention_days` from the configured output directory. `<hostname>_latest.json` is kept.


### License Expiry Alert
The license of the AIP Console and the license of each application (read in its local schema, table `sys_licenses`) are checked against their expiration date. Each status starts with `OK`, `WARN` or `KO`, followed by the expiration date, so a monitoring tool only needs to check the start of the status.

| Status | Condition | Example |
|---|---|---|
| `OK` | `warnDays` days or more before expiry | `OK - License key expires on 2027-06-30 (198 days left)` |
| `WARN` | Fewer than `warnDays` days before expiry | `WARN - License key expires on 2026-12-31 (17 days left, alert threshold: 30 days)` |
| `WARN` | Expiration day itself | `WARN - License key expires today (2026-12-31, valid until the end of the day)` |
| `WARN` | Expiration date missing or unreadable | `WARN - Expiration date not found in the license key` |
| `KO` | Expiration date passed | `KO - License key has expired on 2026-12-31` |
| `KO` | No license key | `KO - License key is not set` |

Rules:
- A license stays valid until the end of its expiration day; it is reported as `KO` from the next day.
- The console expiration date is read from the console API (`expirationDate`); a timestamp such as `2026-12-31T00:00:00Z` is accepted.
- In CSS, the expiration date is read from the license key. The key is made of fields separated by `;`, each made of values separated by `:`, e.g. `CAST_PS:1;EFP:20261231:WWWYUEQQ`. Values of exactly 8 digits that form a valid `YYYYMMDD` date are taken as expiration dates; if there are several, the earliest one is used.
- The same status is written in the log file, so the report and the log give the same information.
- The **LICENSE ALERT** banner lists only license problems. Other errors (database not reachable, local schema not found...) are shown in the tables only.

### Main Functionalities(Methods):

- **get_applications_from_console()**:- Fetches application details from the console.

- **get_the_license_from_the_console()**:- Retrieves the license key details from the console.

- **update_application_license_key(app_local_schema, console_license_key)**:- Updates the application license key in the CSS database when it differs. Called only when `sync_css_license_keys` is `true`.

- **check_the_license_key_in_console()**:- Returns the status of the console license key from its expiration date.

- **check_the_license_key_in_css(app_local_schema)**:- Returns the status of the license key stored in the local schema of an application.

- **expiry_date_from_license_key(license_key)**:- Extracts the expiration date (`YYYY-MM-DD`) from a CSS license key.

- **license_expiry_status(caller, date_string)**:- Builds the `OK` / `WARN` / `KO` status from an expiration date and the `warnDays` threshold, and logs it.

- **check_postgres_status()**:- Verifies the status of the PostgreSQL database.

- **check_diskspace()**:- Checks the available disk space on the system.

- **is_aip_console_version_2x()**:- Checks if the AIP Console version is 2.x.

- **check_HDED()**:- Validates the status of the HDED service and its associated URL.

- **check_imaging_loaded()**:- Confirms whether the imaging settings are set (and, in `"validate"` mode, accepted by the console).

- **check_last_analysis(guid)**:- Returns the status of the last snapshot of an application (optional check).

- **check_console_certificate()**:- Returns the status of the HTTPS certificate of the console (optional check).

- **check_windows_services()**:- Returns the status of the Windows services listed in `windows_services` (optional check).

- **write_json_report(...)**:- Writes the JSON copy of the report.

- **cleanup_old_outputs(folder, host_name, retention_days)**:- Deletes the reports and logs written by the health check that are older than `retention_days`.

- **create_html_table(data, data_general_status, host_name, current_date_time, exe_version, exit_code)**:- Generates the HTML report: the overall status, the license alert banner, then the general status table and the application table. Values are HTML-escaped.

- **run_checks(platform_obj)**:- Runs every check and returns the two tables of the report.

- **notify(...)**:- Sends the e-mail and/or webhook notification when the overall status calls for it.

- **get_secret(name, settings_value)**:- Reads a password or key from the environment, the Credential Manager or the settings file.

- **main(argv)**:- Runs the whole health check (or a command line option) and returns its exit code.

### Command line options
Run the EXE without options to perform the health check (this is what the scheduled task does). The options below help to set it up and to check it:

| Option | What it does |
|---|---|
| `--version` | Prints the version. |
| `--check-config` | Checks every setting (see below), then shows the settings file used, the CSS, console and dashboard addresses, whether the reports folder is writable, where each password or key comes from (environment variable, Credential Manager, settings file or not set; values are never shown) and the notification channels. Exit code `0` when everything is right, `1` when there are only warnings, `3` when a setting cannot work. |
| `--test-notification` | Sends a test e-mail and/or webhook message on the configured channels and prints the result of each one. |
| `--encrypt` | Asks for a password (twice) and prints it in the `CRYPTED2:` format of the CAST tools, to paste in the settings file. |
| `--settings <path>` | Uses this settings file instead of the one next to the EXE. |

For example: `Customer_Platform_Health_Check.exe --check-config`.

The settings check reports:
- **ERR**, a setting that cannot work: a required setting that is missing, a wrong type (for example `"false"` in quotes instead of `false`, which would be read as *true*), a value that is not allowed (`"imaging_check_mode": "Read"`), a number out of range.
- **WARN**, a setting that is probably wrong: an unknown name, which is ignored (with the closest valid name, for example `retention_day` → `retention_days`), a number written as text, a console or dashboard URL without a final `/`, an e-mail address without `@`, `disk_space.ko_percent` higher than `warn_percent`.

A normal run writes the same messages at the start of its log.

### Validate on a new platform
Some behaviors depend on the CAST version and can only be confirmed on a real platform. After installing a new version, check once:

1. `Customer_Platform_Health_Check.exe --check-config` with the account of the scheduled task: the expected settings file and the expected source of each password (Credential Manager if you stored them there).
2. `Customer_Platform_Health_Check.exe --test-notification`, if notifications are used: the e-mail and/or the Teams/Slack message arrives.
3. A normal run, then the report:
   - an application that is declared but has never been analyzed shows `OK - Application declared but no analysis run`;
   - **Imaging settings in Console** is `OK` on a platform where imaging is set up;
   - with `stale_analysis_days` set, **Last analysis** shows the date of the last snapshot of each analyzed application;
   - the exit code shown in Task Scheduler (**Last Run Result**) matches the overall status of the report.

### Logs
The script logs details of its execution inside a `Customer_Platform_Health_Check_<date>_<time>.log` file in the configured output directory. Logs older than `retention_days` are deleted.

### Error Handling
- Errors during execution are logged for debugging purposes.
- The script provides meaningful messages for configuration or runtime issues.

## Build the executable 
The EXE is built automatically on Windows by the GitHub Actions workflow [`.github/workflows/build-exe.yml`](.github/workflows/build-exe.yml), with Python 3.13 and PyInstaller (`Customer_Platform_Health_Check.spec`).

- **Every pull request**, and every push to `main` that changes the script, the tests, the `VERSION` file, the `.spec` file, the version template or the requirements, runs the tests (`tests/`, with pytest) and builds the EXE. Download it from the **Actions** tab: open the run, then **Artifacts > Customer_Platform_Health_Check** (kept 90 days by default).
- The workflow can also be started by hand: **Actions > Build EXE > Run workflow**.

The version is written only in the `VERSION` file (four numbers, for example `1.0.0.8`). The `.spec` file writes it into the Windows version resource of the EXE (from the template `Customer_Platform_Health_Check_version_info.txt`) and bundles the `VERSION` file, from which the script reads it. After building, the workflow checks that the file version of the EXE is the one of `VERSION`, and that the EXE, started in an empty folder, ends with exit code `3` (settings file missing).

### Protected main branch
`main` only accepts changes through pull requests whose **build** check (the job of this workflow) has passed. To set it up, or to check it: **Settings > Branches > Branch protection rules** for `main`, with **Require status checks to pass before merging** and the check `build`. Repository administrators can still bypass it in an emergency.

### Release a new version
1. In a pull request, change the `VERSION` file and add a `## <version>` section at the top of [`CHANGELOG.md`](CHANGELOG.md): what to check before upgrading, then the changes. The tests fail when the version has no section. Merge it into `main`.
2. Run **Actions > Release > Run workflow** on `main`.

The **Release** workflow ([`.github/workflows/release.yml`](.github/workflows/release.yml)) checks that this version has no release or tag yet and has its section in `CHANGELOG.md`, builds the EXE from the latest commit of `main`, then creates the tag `v<VERSION>` on that exact commit and the GitHub release with the EXE attached. The section of `CHANGELOG.md` is the text of the release. No tag has to be created by hand.

Pushing a tag by hand still works: the **Release on tag** workflow ([`.github/workflows/release-on-tag.yml`](.github/workflows/release-on-tag.yml)) builds the EXE for a tag `v<VERSION>` and creates the release; the build fails, and nothing is published, if the tag does not match the `VERSION` file of its commit.

### Code signing (optional)
When the repository has the secrets `SIGNING_CERT_BASE64` (the `.pfx` code signing certificate, encoded in base64) and `SIGNING_CERT_PASSWORD`, the workflow signs the EXE with `signtool` and checks the signature. A signed EXE is less often blocked by antivirus software and Windows SmartScreen. The timestamp server is `http://timestamp.digicert.com`, or the repository variable `SIGNING_TIMESTAMP_URL` when it is set. Without these secrets, the EXE is built unsigned.

To encode the certificate: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx")) | Set-Clipboard` in PowerShell, then paste it in **Settings > Secrets and variables > Actions > New repository secret**.

### Dependencies and tests
Dependencies are pinned in `requirements.txt` (`requirements-dev.txt` adds pytest). Dependabot (`.github/dependabot.yml`) opens a pull request every month to update them and the GitHub Actions; the workflow runs on it.

Before the tests, the workflow runs the linter `ruff` (rules in `ruff.toml`: errors and likely bugs, not formatting). To run both locally: `pip install -r requirements-dev.txt`, then `python -m ruff check .` and `python -m pytest tests`.

To build it by hand on a Windows machine with Python 3.13:
```
pip install -r requirements.txt
pyinstaller Customer_Platform_Health_Check.spec --noconfirm --clean
```
The EXE is written to `dist\Customer_Platform_Health_Check.exe`.

### Deployment
The EXE is not stored in the repository. Download it from the [Releases](../../releases) page (or from the artifacts of a **Build EXE** run in the **Actions** tab). Before upgrading an existing installation, read the **Before upgrading** points of every version since the installed one in [`CHANGELOG.md`](CHANGELOG.md).

Deploy Customer_Platform_Health_Check.exe inside Windows Task Scheduler with one of the two task files. Both create the same task (`\CAST\Customer_Platform_Health_Check`), with a different schedule: import only one.

| File | Schedule |
|---|---|
| `Customer_Platform_Health_Check.xml` | Every hour, every day |
| `Customer_Platform_Health_Check_Weekdays.xml` | Monday to Friday at 9:00 |

The schedule can be changed after the import (**Triggers > Edit**), for example to add other times. Version 1.1.0.0 came with a Windows service, **CAST Customer Platform Health Check Service** (`CAST_Customer_Health_Check_Service`), that started the EXE at fixed times: it is replaced by these scheduled tasks. Remove it before installing the task, from a command prompt run as administrator: `sc stop CAST_Customer_Health_Check_Service` then `sc delete CAST_Customer_Health_Check_Service`. It treats every exit code other than `0` (a `WARN` included) as a failure, so it does not work with the current versions.

Task Scheduler expects these files in UTF-16. Git stores it in UTF-8 (so that its changes are readable on GitHub) and writes it back in UTF-16 when the repository is cloned or downloaded with **Code > Download ZIP**. Do not use the **Raw** button of GitHub to download it: that gives the UTF-8 version, which Task Scheduler may refuse.

#### Install the scheduled task
1. Create the folder `C:\CAST\Customer_Platform_Health_Check` and copy into it `Customer_Platform_Health_Check.exe` and `Customer_Platform_Health_Check_Settings.json` (filled in as described in [Prerequisites](#prerequisites)). Create the `html_file_path` folder if needed.
2. Run the EXE once by hand and check the report and the log in `html_file_path`.
3. Open **Task Scheduler** (`taskschd.msc`), select **Task Scheduler Library**, then **Action > Import Task...** and choose `Customer_Platform_Health_Check.xml` (every hour) or `Customer_Platform_Health_Check_Weekdays.xml` (Monday to Friday at 9:00).
4. In the window that opens, adjust:
   - **General > Change User or Group...**: the Windows account that runs the check. It needs read access to the EXE folder, write access to `html_file_path` and, if passwords are kept in the Credential Manager, it must be the account that stored them. Keep **Run whether user is logged on or not**.
   - **Actions > Edit**: the path of the EXE if it is not `C:\CAST\Customer_Platform_Health_Check\Customer_Platform_Health_Check.exe`. **Start in** can stay empty: the settings file is read from the folder of the EXE.
   - **Triggers > Edit**: the schedule, to change if needed.
   - **Settings**: a run is stopped after 1 hour, a run missed while the server was off is started as soon as possible, and a new run is not started while the previous one is still running.
5. Click **OK** and enter the password of the account.

The file names no Windows account: the account is the one chosen when the task is imported. To install it from a command prompt run as administrator instead (the task is then created with the account given here):
```
schtasks /Create /TN "\CAST\Customer_Platform_Health_Check" /XML Customer_Platform_Health_Check_Weekdays.xml /RU <DOMAIN\account> /RP
```

After a run, the **Last Run Result** column shows the [exit code](#exit-codes) (`0x0` = OK, `0x1` = WARN, `0x2` = KO, `0x3` = ERR).

### Example HTML report
Example of a report generated on 2026-12-14, with `warnDays` set to 30 and licenses that expire on 2026-12-31: the console license and two applications are in `WARN`, so the overall status is `WARN` and they are also listed in the **LICENSE ALERT** banner; `test` has been declared but not analyzed yet.

![Example HTML report](images/example_report.png)

The exit code of this run is `1` (at least one `WARN`, no `KO` and no `ERR`).

### Report statuses and actions
Every status starts with `OK`, `WARN`, `KO`, `ERR` or `N/A`. The last column gives the exit code it leads to (see [Exit codes](#exit-codes)).

| Check | Status | Explanation | Action to be taken | Who (RACI) | Exit code |
|---|---|---|---|---|---|
| CSS Status | `OK (...)` (followed by the PostgreSQL version) | | None | | 0 |
| CSS Status | `KO - the database is not accepting connection` | | Possibly restart the CSS service | | 2 |
| License Key in CSS | `OK - License key expires on <date> (<n> days left)` | | None | | 0 |
| License Key in CSS | `WARN - License key expires on <date> (<n> days left, alert threshold: <warnDays> days)` | Fewer than `warnDays` days left | Inform the PM that the key has to be updated | | 1 |
| License Key in CSS | `WARN - License key expires today (<date>, valid until the end of the day)` | Last valid day | Inform the PM that the key has to be updated | | 1 |
| License Key in CSS | `WARN - Expiration date not found in the license key` | The key has no readable `YYYYMMDD` date | Check the key | | 1 |
| License Key in CSS | `KO - License key has expired on <date>` | | Update the license key in the console | | 2 |
| License Key in CSS | `KO - License key is not set` | Most probable case: the application has been declared but no deep analysis has been done | Check the point | | 2 |
| License Key in CSS | `OK - Application declared but no analysis run` | The console answers but the application has no local schema yet: it has been declared but never analyzed | None | | 0 |
| License Key in CSS | `KO - Not able to get local schema` | The console could not be read for this application (HTTP error, timeout...) | Check the console and the application | | 2 |
| License Key in CSS | `ERR` | Default case, if an error appears and fits no other case | Connect to the console to check; see the log file | | 3 |
| License Key in Console | `OK - License key expires on <date> (<n> days left)` | | None | | 0 |
| License Key in Console | `WARN - License key expires on <date> (<n> days left, alert threshold: <warnDays> days)` | Fewer than `warnDays` days left | Inform the PM that the key has to be updated | | 1 |
| License Key in Console | `WARN - License key expires today (<date>, valid until the end of the day)` | Last valid day | Inform the PM that the key has to be updated | | 1 |
| License Key in Console | `WARN - Expiration date of the license key is unknown` | The console returned no expiration date | Check the license in the console | | 1 |
| License Key in Console | `KO - License key is not set` | | Update the license key in the console | | 2 |
| License Key in Console | `KO - License key has expired on <date>` | | Update the license key in the console | | 2 |
| License Key in Console | `KO - Imaging Console Initial configuration is not done (HTTP status <code>)` | No license key registered in the console: every application will then show `KO - License key is not set` in CSS | | | 2 |
| License Key in Console | `ERR` | Most probable case: the console service is not running or does not answer | Check the console services on the VM | | 3 |
| Application Name | `N/A` | No application declared | | | 0 |
| Imaging settings in Console | `OK` | The imaging settings are set (and, in `"validate"` mode, accepted by the console) | None | | 0 |
| Imaging settings in Console | `KO - Imaging settings are not set` | The imaging settings of the console are empty | Set the imaging URL and API key in the console | | 2 |
| Imaging settings in Console | `KO - status code <code> <reason>` | The console could not be read, or (in `"validate"` mode) refused the settings | Check the imaging settings in the console | | 2 |
| Imaging settings in Console | `N/A for AIP Console Version-1.X` | Check not applicable | None | | 0 |
| Last analysis (optional) | `OK - Last snapshot on <date> (<n> days ago)` | | None | | 0 |
| Last analysis (optional) | `WARN - Last snapshot on <date> (<n> days ago, alert threshold: <stale_analysis_days> days)` | No analysis for longer than `stale_analysis_days` | Check that the application is still analyzed | | 1 |
| Last analysis (optional) | `WARN - No snapshot found` | The central schema has no snapshot | Check the analyses of the application | | 1 |
| Console certificate (optional) | `OK` / `WARN` / `KO - Certificate ... on <date>` | Expiration of the HTTPS certificate of the console | Renew the certificate before it expires | | 0 / 1 / 2 |
| Windows services (optional) | `KO - Not running: <services>` | A listed Windows service is stopped | Start the service | | 2 |
| Windows services (optional) | `ERR - No service found for: <names>` | No Windows service matches a name of `windows_services` | Check `windows_services` in the settings | | 3 |
| Windows uptime (optional) | `OK - Up for <d>d <h>h <m>m (since <date>)` | | None | | 0 |
| Windows uptime (optional) | `WARN` / `KO - Up for ... alert threshold: <duration>)` | Windows has not been restarted for longer than `uptime.warn` / `uptime.ko` | Plan a restart of the server | | 1 / 2 |

### Exit codes
The EXE ends with an exit code that sums up the report, so that Windows Task Scheduler ("Last Run Result") or a monitoring tool can detect a problem without opening the HTML file:

| Exit code | Meaning |
|---|---|
| `0` | Every check is `OK` (or `N/A`) |
| `1` | At least one `WARN` (for example a license that expires soon), no `KO` and no `ERR` |
| `2` | At least one `KO` (for example an expired license or the CSS not reachable) |
| `3` | At least one check could not be run (`ERR`), or the report could not be generated (for example the settings file is missing) |

When several levels are present, the most severe wins in this order: `KO`, then `ERR`, then `WARN`. The exit code is also written at the end of the log file.

Every HTTP call to the AIP Console and the dashboard stops after 5 seconds without connection or 30 seconds without answer, and the check is then reported as `ERR`.

### Contributing

Contributions are welcome! Please open an issue or submit a pull request with your changes.



### Support

If you encounter any issues or have questions, please contact t.guegan@castsoftware.com
