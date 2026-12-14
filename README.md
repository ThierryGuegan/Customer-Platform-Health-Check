# Customer Platform Health Check
This Customer_Platform_Health_Check.exe provides a health check utility for managing and monitoring a customer platform. It performs various checks, such as database connectivity, license validation, disk space monitoring, and service statuses, while generating an HTML report summarizing the results.

### Features
- **Database Connection Check**: Validates connectivity to a PostgreSQL database (CSS).
- **License Key Validation**: Verifies license keys in both CSS and the AIP console, shows their expiration date and raises an alert in the report when the expiration date is close.
- **Disk Space Monitoring**: Ensures sufficient disk space for all the attached drives.
- **Service Checks**: Monitors AIP Console version, services like HDED, and imaging status.
- **HTML Report Generation**: Creates an HTML report summarizing health checks.

### Prerequisites
To run Customer_Platform_Health_Check.exe we need below details. These details should be there inside Customer_Platform_Health_Check_Settings.json file.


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
  "warnDays": 30,
  "html_file_path": "HTML FILE PATH",
  "retention_days": 30,
  "sync_css_license_keys": false,
  "imaging_check_mode": "read"
}
```
Update the Customer_Platform_Health_Check_Settings.json file with the appropriate database, console, and user configurations.

`warnDays` is the license alert threshold: a license that expires in fewer than `warnDays` days is reported as `WARN`. The default is 30 days, suited to licenses renewed every year. The settings file is not overwritten when the EXE is updated, so change this value on each monitored machine.

The last three settings are optional: a settings file without them uses the default values below.

| Setting | Default | Meaning |
|---|---|---|
| `retention_days` | `30` | HTML reports and log files older than this number of days are deleted from `html_file_path` at the end of each run. Only files written by the health check are deleted (`<hostname>_<date>_<time>.html` and `Customer_Platform_Health_Check_<date>_<time>.log`). `0` keeps every file. |
| `sync_css_license_keys` | `false` | `true`: before checking an application, its license key in the CSS is replaced by the license key of the console (previous behavior). `false`: the health check only reads the CSS, so the "License Key in CSS" column shows the key really stored for each application. |
| `imaging_check_mode` | `"read"` | `"read"`: the imaging settings of the console are only read and must not be empty. `"validate"`: they are also sent back to the console (`PUT`), which validates them (previous behavior). |

### How It Works
The Customer_Platform_Health_Check.exe follows these steps to perform its operations:


**1. Initialization:**
The Customer_Platform_Health_Check.exe locates the Customer_Platform_Health_Check_Settings.json file in the current working directory:

This file contains critical configuration values, including:

- Warn Days
- CSS Database Name, Username, Password, Host, and Port
- AIP Console URL and Credentials
- HDED Dashborad URL
- HTML FILE PATH
- Retention of the reports and logs, license key sync and imaging check mode (optional)

Additionally, the EXE version (Version-1.0.0.7) is hardcoded.

**2. Log File Creation:**
The script creates a log file named Customer_Platform_Health_Check_date_time.log (timestamped file) in the configured output directory to record all actions and errors.

**3. CSS Configuration Update (disabled):**
This step is currently disabled: the call to `update_css_details()` is commented out in the script. The CSS host and port are read as they are from the JSON configuration file, so keep them up to date there.
When enabled, it fetches the CSS port number and hostname from the AIP Console and updates them in the JSON configuration file.

**4. Fetching Data from AIP Console:**
Retrieves the License Key from the console.
Fetches the list of applications along with their details from the console.

**5. Updating License Keys (optional, off by default):**
Only when `sync_css_license_keys` is `true`: updates the License Key for each analyzed application in the CSS database table (sys_licenses), when it differs from the console key. This is skipped when no key could be read from the console (console not reachable, error or no key set), so the keys already stored in the CSS are kept.

**6. Health Checks:**
Performs various health checks, including:

- **CSS Status:** Validates database connectivity.
- **License Key Status:** Verifies license key validity in CSS and Console.
- **Disk Space:** Checks if sufficient disk space is available on all the attached drives.
- **HDED Service Status:** Ensures the HDED service is running and its URL is functional.
- **Imaging Status:** Confirms whether Imaging viewer settings are set (URL & API key) in Imaging Console. With `imaging_check_mode` set to `"validate"`, the settings are also sent back to the console so that it validates them.

**7. Generating an HTML Report:**
- Collects data such as:
	1. 	Current Date and Time
	2. 	Host Name
	3. 	Application Details
- Adds a **LICENSE ALERT** banner at the top of the report when at least one license (console or application) is about to expire, has expired, is not set or has no readable expiration date. See [License Expiry Alert](#license-expiry-alert).
- Creates an HTML file summarizing the results in a table format.
- Saves the timestamped file in the configured output directory.

**8. Cleanup:**
Deletes the reports and log files older than `retention_days` from the configured output directory. 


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

- **update_css_details(json_file, host_name)**:- Updates CSS database configuration in the JSON file with the latest port and host details. Not called at the moment (see step 3).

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

- **cleanup_old_outputs(folder, host_name, retention_days)**:- Deletes the reports and logs written by the health check that are older than `retention_days`.

- **create_html_table(data, data_general_status, host_name, current_date_time, exe_version)**:- Generates the HTML report: the license alert banner, then the general status table and the application table. Values are HTML-escaped.

### Logs
The script logs details of its execution inside a `Customer_Platform_Health_Check_<date>_<time>.log` file in the configured output directory. Logs older than `retention_days` are deleted.

### Error Handling
- Errors during execution are logged for debugging purposes.
- The script provides meaningful messages for configuration or runtime issues.

## Build the executable 
The EXE is built automatically on Windows by the GitHub Actions workflow [`.github/workflows/build-exe.yml`](.github/workflows/build-exe.yml), with Python 3.12 and PyInstaller (`Customer_Platform_Health_Check.spec`).

- **Every push** that changes the script, the tests, the `.spec` file, the version file or the requirements runs the tests (`tests/`, with pytest) and builds the EXE. Download it from the **Actions** tab: open the run, then **Artifacts > Customer_Platform_Health_Check** (kept 90 days by default).
- **A tag** such as `v1.0.0.8` also creates a GitHub **release** with the EXE attached.
- The workflow can also be started by hand: **Actions > Build EXE > Run workflow**.

Before building, the workflow checks that `exe_version` in the script and `FileVersion` in `Customer_Platform_Health_Check_version_info.txt` are the same. On a tag, it also checks that the tag is `v` followed by that version (for example `v1.0.0.7` for `Version-1.0.0.7`): a tag put on a commit with another version fails the build and no release is created. After building, it starts the EXE in an empty folder and checks that it ends with exit code `3` (settings file missing).

Dependencies are pinned in `requirements.txt` (`requirements-dev.txt` adds pytest). Dependabot (`.github/dependabot.yml`) opens a pull request every month to update them and the GitHub Actions; the workflow runs on it.

To run the tests locally: `pip install -r requirements-dev.txt` then `python -m pytest tests`.

To release a new version:
1. Update `exe_version` in `Customer_Platform_Health_Check.py` and the four version fields in `Customer_Platform_Health_Check_version_info.txt`.
2. Merge into `main`, then create the tag on the merge commit of that version and push it: `git fetch origin && git tag v1.0.0.8 origin/main && git push origin v1.0.0.8`.

To build it by hand on a Windows machine with Python 3.12:
```
pip install -r requirements.txt
pyinstaller Customer_Platform_Health_Check.spec --noconfirm --clean
```
The EXE is written to `dist\Customer_Platform_Health_Check.exe`.

### Deployment
The EXE is not stored in the repository. Download it from the [Releases](../../releases) page (or from the artifacts of a **Build EXE** run in the **Actions** tab).

Deploy Customer_Platform_Health_Check.exe inside Windows Task Scheduler using Customer_Platform_Health_Check.xml file.

Task Scheduler expects this file in UTF-16. Git stores it in UTF-8 (so that its changes are readable on GitHub) and writes it back in UTF-16 when the repository is cloned or downloaded with **Code > Download ZIP**. Do not use the **Raw** button of GitHub to download it: that gives the UTF-8 version, which Task Scheduler may refuse.
How to fill Customer_Platform_Health_Check.xml file ? 

### Example HTML report
Example of a report generated with version 1.0.0.5 on 2026-12-14, with `warnDays` set to 30 and licenses that expire on 2026-12-31: the console license and two applications are in `WARN`, so they are also listed in the **LICENSE ALERT** banner, and `test` has been declared but not analyzed yet.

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

If you encounter any issues or have questions, please contact s.p@castsoftware.com or t.guegan@castsoftware.com
