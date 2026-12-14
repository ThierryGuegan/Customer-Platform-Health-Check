import os
import html
import psutil
import psycopg2
import requests
import json
import re
import logging
import smtplib
import socket
import sys

from datetime import datetime, timedelta
from email.message import EmailMessage
from requests.auth import HTTPBasicAuth

try:
    # Windows Credential Manager (optional): secrets can be stored there instead of the settings file.
    import keyring
except ImportError:
    keyring = None

APP_NAME = "Customer_Platform_Health_Check"
SETTINGS_FILE_NAME = "Customer_Platform_Health_Check_Settings.json"
NOTIFICATION_STATE_FILE_NAME = "Customer_Platform_Health_Check_notification_state.json"

# Timeout of every HTTP call, in seconds: (connection, read).
# Without it, a console or dashboard that does not answer blocks the health check forever.
HTTP_TIMEOUT = (5, 30)

# Exit codes of the health check, read by Windows Task Scheduler or a monitoring tool.
EXIT_OK = 0     # every check is OK
EXIT_WARN = 1   # at least one WARN, no KO and no ERR
EXIT_KO = 2     # at least one KO
EXIT_ERR = 3    # at least one check could not be run (ERR), or the report could not be generated

# Returned by get_local_schema() when the console answers but the application has no
# local schema: the application has been declared but never analyzed. This is not a problem.
NOT_ANALYZED = "NOT_ANALYZED"
STATUS_NOT_ANALYZED = "OK - Application declared but no analysis run"

EXIT_LABELS = {EXIT_OK: "OK", EXIT_WARN: "WARN", EXIT_KO: "KO", EXIT_ERR: "ERR"}

def app_directory():
    # Folder of the EXE (or of this script when it is run with Python).
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

def resource_directory():
    # Folder of the files bundled in the EXE by PyInstaller (VERSION).
    return getattr(sys, "_MEIPASS", app_directory())

def read_version():
    # The version is kept in the VERSION file only; the build bundles it in the EXE.
    try:
        with open(os.path.join(resource_directory(), "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "unknown"

def find_settings_file():
    # The settings file is looked for next to the EXE first, then in the current folder
    # (where versions up to 1.0.0.7 looked for it).
    candidates = []
    for folder in (app_directory(), os.getcwd()):
        path = os.path.join(folder, SETTINGS_FILE_NAME)
        if path not in candidates:
            candidates.append(path)
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(f"{SETTINGS_FILE_NAME} not found in: " + ", ".join(candidates))

def get_secret(name, settings_value):
    # Returns a secret from, in this order: the environment variable CPHC_<NAME>,
    # the Windows Credential Manager (service "Customer_Platform_Health_Check", user <name>),
    # then the value of the settings file.
    value = os.environ.get(f"CPHC_{name.upper()}")
    if value:
        return value
    if keyring is not None:
        try:
            value = keyring.get_password(APP_NAME, name)
        except Exception as e:
            logging.warning(f"get_secret() :- the Credential Manager could not be read for {name}: {e}")
            value = None
        if value:
            return value
    return settings_value

def quote_schema(name):
    # Quotes a schema name for SQL. A simple name (letters, digits, _ and $) is lowercased
    # first, as PostgreSQL does for an unquoted name, so the same schema is found as before;
    # any other name is quoted as it is, which also prevents SQL injection.
    name = str(name)
    if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', name):
        name = name.lower()
    return '"' + name.replace('"', '""') + '"'

def problem_items(general_rows, app_rows):
    # Lists the checks that are not OK, as "Check: status" lines.
    problems = []
    headers = general_rows[0]
    for row in general_rows[1:]:
        for header, status in zip(headers, row):
            if status_exit_code(status) != EXIT_OK:
                problems.append(f"{header}: {status}")
    for row in app_rows[1:]:
        if status_exit_code(row[1]) != EXIT_OK:
            problems.append(f"{row[0]}: {row[1]}")
    return problems

def should_notify(previous_state, exit_code, now, repeat_hours):
    # A notification is sent when the overall status changes (including back to OK after
    # an alert), and again every repeat_hours while the same problem lasts.
    previous_code = (previous_state or {}).get("exit_code")
    if exit_code == EXIT_OK:
        return previous_code not in (None, EXIT_OK)
    if previous_code != exit_code:
        return True
    last_sent = (previous_state or {}).get("last_sent")
    if not last_sent:
        return True
    return now - datetime.fromisoformat(last_sent) >= timedelta(hours=float(repeat_hours))

def notification_message(host_name, exit_code, problems, report_path, version):
    label = EXIT_LABELS[exit_code]
    subject = f"[{label}] Customer Platform Health Check - {host_name}"
    lines = [f"Host: {host_name}", f"Overall status: {label} (exit code {exit_code})"]
    if problems:
        lines.append("")
        lines.append("Checks that are not OK:")
        lines.extend(f"- {problem}" for problem in problems)
    else:
        lines.append("")
        lines.append("Every check is OK again.")
    lines.append("")
    lines.append(f"Report: {report_path}")
    lines.append(f"Customer_Platform_Health_Check.exe version {version}")
    return subject, "\n".join(lines)

def send_email(email_settings, subject, body):
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = email_settings["from"]
    message["To"] = ", ".join(email_settings["to"])
    message.set_content(body)
    host = email_settings["smtp_host"]
    security = email_settings.get("security", "starttls")
    port = int(email_settings.get("smtp_port") or (465 if security == "ssl" else 587))
    smtp_class = smtplib.SMTP_SSL if security == "ssl" else smtplib.SMTP
    with smtp_class(host, port, timeout=30) as smtp:
        if security == "starttls":
            smtp.starttls()
        password = get_secret("smtp_password", email_settings.get("password"))
        if email_settings.get("user"):
            smtp.login(email_settings["user"], password)
        smtp.send_message(message)

def send_webhook(url, subject, body):
    # Teams or Slack incoming webhook: a JSON message with a "text" field.
    response = requests.post(url, json={"text": f"{subject}\n\n{body}"}, timeout=HTTP_TIMEOUT)
    response.raise_for_status()

def notify(notification_settings, state_path, host_name, exit_code, problems, report_path, version, now=None):
    # Sends the e-mail and/or webhook notification when should_notify() says so, and keeps
    # the last notified status in state_path. Returns the list of channels that were used.
    settings = notification_settings or {}
    if not settings.get("enabled"):
        return []
    now = now or datetime.now()
    levels = settings.get("levels") or ["WARN", "KO", "ERR"]
    # A level that is not in "levels" is handled like OK: it neither alerts nor repeats.
    effective_code = exit_code if EXIT_LABELS[exit_code] in levels else EXIT_OK

    previous_state = {}
    if os.path.isfile(state_path):
        try:
            with open(state_path, encoding="utf-8") as f:
                previous_state = json.load(f)
        except (OSError, ValueError) as e:
            logging.warning(f"notify() :- the notification state could not be read: {e}")

    state = {"exit_code": effective_code, "last_sent": previous_state.get("last_sent")}
    if previous_state.get("exit_code") != effective_code:
        state["last_sent"] = None
    sent = []
    if should_notify(previous_state, effective_code, now, settings.get("repeat_hours", 24)):
        subject, body = notification_message(host_name, exit_code, problems, report_path, version)
        email_settings = settings.get("email") or {}
        if email_settings.get("smtp_host") and email_settings.get("to"):
            try:
                send_email(email_settings, subject, body)
                sent.append("email")
            except Exception as e:
                logging.error(f"notify() :- the e-mail could not be sent: {e}")
        webhook_url = get_secret("webhook_url", settings.get("webhook_url"))
        if webhook_url:
            try:
                send_webhook(webhook_url, subject, body)
                sent.append("webhook")
            except Exception as e:
                logging.error(f"notify() :- the webhook could not be called: {e}")
        if sent:
            state["last_sent"] = now.isoformat()
            logging.info(f"notify() :- {EXIT_LABELS[exit_code]} notification sent by {', '.join(sent)}.")

    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f)
    return sent

def status_exit_code(status):
    # Maps one status of the report to an exit code. "N/A" (check not applicable) counts as OK.
    status = str(status).strip()
    if status.startswith(("OK", "N/A")):
        return EXIT_OK
    if status.startswith("WARN"):
        return EXIT_WARN
    if status.startswith("KO"):
        return EXIT_KO
    # "ERR", "Global Status: ERR" (disk space), None or any unexpected value.
    return EXIT_ERR

def global_exit_code(statuses):
    # Most severe first: KO, then ERR, then WARN, then OK.
    codes = {status_exit_code(status) for status in statuses}
    for code in (EXIT_KO, EXIT_ERR, EXIT_WARN):
        if code in codes:
            return code
    return EXIT_OK

# Names of the files written by the health check, used by the retention cleanup.
LOG_FILE_PATTERN = r'^Customer_Platform_Health_Check_(\d{8}_\d{6})\.log$'

def report_file_pattern(host_name):
    return rf'^{re.escape(host_name)}_(\d{{8}}_\d{{6}})\.html$'

def cleanup_old_outputs(folder, host_name, retention_days, now=None):
    # Deletes the HTML reports and log files written by the health check that are
    # older than retention_days, based on the timestamp in their name. Only files
    # whose name matches exactly what the health check writes are deleted.
    # retention_days <= 0 disables the cleanup. Returns the list of deleted files.
    if retention_days is None or int(retention_days) <= 0:
        return []
    now = now or datetime.now()
    limit = now - timedelta(days=int(retention_days))
    patterns = [re.compile(LOG_FILE_PATTERN, re.IGNORECASE),
                re.compile(report_file_pattern(host_name), re.IGNORECASE)]
    deleted = []
    for name in os.listdir(folder):
        for pattern in patterns:
            match = pattern.match(name)
            if not match:
                continue
            try:
                written_on = datetime.strptime(match.group(1), "%Y%m%d_%H%M%S")
            except ValueError:
                break
            if written_on < limit:
                path = os.path.join(folder, name)
                try:
                    os.remove(path)
                    deleted.append(name)
                except OSError as e:
                    logging.warning(f"cleanup_old_outputs() :- could not delete {path}: {e}")
            break
    return deleted

def any_value_set(value):
    # True when a settings object returned by the console holds at least one non-empty value.
    if isinstance(value, dict):
        return any(any_value_set(v) for v in value.values())
    if isinstance(value, list):
        return any(any_value_set(v) for v in value)
    return value not in (None, "", False)

class Platform():

    def __init__(self, css_database, css_user, css_password, css_host, css_port, console_restURL, console_user, console_password, console_api_key, warnDays, dashboard_url,
                 sync_css_license_keys=False, imaging_check_mode="read"):
        self.css_database = css_database
        self.css_user = css_user
        self.css_password = css_password
        self.css_host = css_host
        self.css_port = int(css_port)

        self.console_restURL = console_restURL
        self.console_user = console_user
        self.console_password = console_password
        self.console_api_key = console_api_key
        self.warnDays = int(warnDays)
        self.dashboard_url = dashboard_url
        # When True, the license key of the console is copied into the CSS of every
        # analyzed application before it is checked. Off by default: the health check
        # then only reads the CSS.
        self.sync_css_license_keys = bool(sync_css_license_keys)
        # "read": only reads the imaging settings of the console (default).
        # "validate": also sends them back to the console (PUT) to have them validated.
        self.imaging_check_mode = imaging_check_mode if imaging_check_mode in ("read", "validate") else "read"
        # Answers of the console that are used by several checks, fetched once per run.
        self._console_license_result = None
        self._console_is_2x = None

    def console_license_response(self):
        # GET api/settings/license, done once per run: the license key is used both to
        # check the console license and (optionally) to update the CSS.
        if self._console_license_result is None:
            url = f"{self.console_restURL}api/settings/license"
            auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
            headers = {"X-API-KEY": self.console_api_key}
            try:
                self._console_license_result = ("response", requests.request("get", url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT))
            except Exception as e:
                self._console_license_result = ("error", e)
        kind, value = self._console_license_result
        if kind == "error":
            raise value
        return value

    #this function updates the CSS port number inside Customer_Platform_Health_Check_Settings.json file.
    def update_css_details(self, json_file, host_name):

        try:
            method = "get"
            url=f"{self.console_restURL}api/settings/measurement-settings"            
            auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
            headers = {"X-API-KEY": self.console_api_key}

            rsp = requests.request(method, url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT)
            # print(rsp.status_code)
            if rsp.status_code == 200:
                data = json.loads(rsp.text) 
                port_no = data["database"]["port"]
                host_name = data["database"]["host"]
                # print(port_no)

                with open(json_file, "r") as a_file:
                    json_object = json.load(a_file)
                json_object["css"]["port"] = port_no
                json_object["css"]["host"] = host_name
                self.css_host = host_name
                self.css_port = port_no

                with open(json_file, "w") as a_file:
                    json.dump(json_object, a_file)

                    print(f"updated the CSS port number as {port_no} and hostname as {host_name} inside Customer_Platform_Health_Check_Settings.json file.")
                    logging.info(f"updated the CSS port number as {port_no} and hostname as {host_name} inside Customer_Platform_Health_Check_Settings.json file.")

            else:
                port_no = 2282

                with open(json_file, "r") as a_file:
                    json_object = json.load(a_file)
                json_object["css"]["port"] = port_no
                json_object["css"]["host"] = host_name
                self.css_host = host_name
                self.css_port = port_no

                with open(json_file, "w") as a_file:
                    json.dump(json_object, a_file)

                    print(f"updated the CSS port number as {port_no} and hostname as {host_name} inside Customer_Platform_Health_Check_Settings.json file.")
                    logging.info(f"updated the CSS port number as {port_no} and hostname as {host_name} inside Customer_Platform_Health_Check_Settings.json file.")

        except Exception as e:
            print('some exception has occured! while executing update_css_details() function.\n Please resolve them or contact developers.')
            logging.error('some exception has occured! while executing update_css_details() function.\n Please resolve them or contact developers.')
            print(e)
            logging.error(e)
   
    def get_applications_from_console(self):
        method = "get"
        url=f"{self.console_restURL}api/applications"
        auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
        headers = {"X-API-KEY": self.console_api_key}

        try:
            #fetching the Application list and details.
            rsp = requests.request(method, url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT)
            # print(rsp.status_code)
            if rsp.status_code == 200:
                apps = json.loads(rsp.text) 
                apps_dict = {}
                for app in apps['applications']:
                    app_name = app["name"]
                    app_guid = app["guid"]
                    apps_dict[app_name] = app_guid
                return apps_dict
        except Exception as e:
            logging.error("get_applications_from_console() :- some exception has occured while getting applications from console! \n Please resolve them or contact developers")
            print('get_applications_from_console() :- some exception has occured while getting applications from console! \n Please resolve them or contact developers')
            logging.error(e)
            print(e)

    def get_the_license_from_the_console(self):
        try:
            rsp = self.console_license_response()
            # print(rsp.status_code)
            if rsp.status_code == 200:
                data = json.loads(rsp.text) 
                if data["license"]:
                    return data["license"]
                else:
                    return 0
        except Exception as e:
            logging.error("get_the_license_from_the_console() :- some exception has occured while getting application license from the console! \n Please resolve them or contact developers")
            print('get_the_license_from_the_console() :- some exception has occured while getting application license from the console! \n Please resolve them or contact developers')
            logging.error(e)
            print(e)

    def get_local_schema(self, guid):
        # Returns the name of the local schema of the application,
        # NOT_ANALYZED when the console answers but the application has no local schema yet,
        # or None when the console could not be read (error, timeout...).
        url=f"{self.console_restURL}api/aic/applications/{guid}"
        auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
        headers = {"X-API-KEY": self.console_api_key}

        try:
            #fetching the app schemas.
            rsp = requests.get(url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT)
            # print(rsp.status_code)
            if rsp.status_code == 200:
                data = json.loads(rsp.text) 

                for schema in data.get("schemas") or []:
                    if schema.get("type") == 'local':
                        local_schema = schema["name"]
                        logging.info(f'local schema = [{local_schema}]')                  
                        return local_schema 

                logging.info(f'no local schema for application guid [{guid}]: the application has not been analyzed yet.')
                return NOT_ANALYZED
            else:
                print("Some error has occured! While fetching local schema.")
                print(rsp.text)
                logging.error(f'get_local_schema() :- status code {rsp.status_code} while fetching the local schema of application guid [{guid}].')

        except Exception as e:
            print('some exception has occured! While fetching local schema.\n Please resolve them or contact developers')
            print(e)
            logging.error(f'get_local_schema() :- exception while fetching the local schema of application guid [{guid}]: {e}')
        return None

    def update_application_license_key(self, app_local_schema, console_license_key):

        connection = None
        try:
            # Establish a connection to the PostgreSQL server
            connection = psycopg2.connect(
                host=self.css_host,
                port=self.css_port,
                dbname=self.css_database,
                user=self.css_user,
                password=self.css_password
            )
            connection.autocommit = True 
            # Create a cursor object to execute SQL queries
            cursor = connection.cursor()
            # if '.' in application_name:
            #     application_name = application_name.replace('.','_')
            # if '-' in application_name:
            #     application_name = application_name.replace('-','_')
            # Execute a simple query to fetch the license key from css
            cursor.execute(f"select * from {quote_schema(app_local_schema)}.sys_licenses")
            # Fetch the result
            result = cursor.fetchone()
            if result is None:
                query = f"INSERT INTO {quote_schema(app_local_schema)}.sys_licenses (license_code, license_id) VALUES(%s, 0)"
                cursor.execute(query, (console_license_key,))
            else:                    
                query = f"UPDATE {quote_schema(app_local_schema)}.sys_licenses SET license_code=%s WHERE license_code IS DISTINCT FROM %s"
                cursor.execute(query, (console_license_key, console_license_key))

            connection.commit()
            cursor.close()
        except Exception as e:
            logging.error(f"update_application_license_key() :- some exception has occured while updating application license in the CSS for the local schema named {app_local_schema} ! \nPlease resolve them or contact developers")
            print(f'update_application_license_key() :- some exception has occured while updating application license in the CSS for the local schema named {app_local_schema} ! \n Please resolve them or contact developers')
            logging.error(e)
            print(e)
        finally:
            if connection is not None:
                connection.close()

    def check_postgres_status(self):
        try:
            # Establish a connection to the PostgreSQL server
            connection = psycopg2.connect(
                host=self.css_host,
                port=self.css_port,
                dbname=self.css_database,
                user=self.css_user,
                password=self.css_password
            )
            # Create a cursor object to execute SQL queries
            cursor = connection.cursor()
            # Execute a simple query to fetch the current PostgreSQL version
            cursor.execute("SELECT version();")
            # Fetch the result
            result = cursor.fetchone()
            logging.info("check_postgres_status() :- OK - the database is up and accept connection.")
            # print("OK the database is up and accept connection.")
            # Close the cursor and connection
            cursor.close()
            connection.close()

            return f"OK {result}"
        
        except Exception as e:
            logging.info("check_postgres_status() :- KO - the database is not accepting connection).")
            logging.error(f"check_postgres_status() :- PostgreSQL connection failed: {e}")
            # print("KO the database is not accepting connection.")
            # print("PostgreSQL connection failed:", e)
            return "KO - the database is not accepting connection"

    def calculate_remaining_days(self, date_string):
        # Get the current date
        current_date = datetime.now().date()

        # Parse the given date string. Only the "YYYY-MM-DD" part is used, so that
        # a timestamp such as "2026-12-31T00:00:00Z" is accepted too.
        given_date = datetime.strptime(date_string[:10], "%Y-%m-%d").date()

        # Calculate the difference between the given date and the current date
        remaining_days = (given_date - current_date).days

        return remaining_days

    def expiry_date_from_license_key(self, license_key):
        # License key format: fields separated by ';', each field made of values
        # separated by ':', e.g. "CAST_PS:1;EFP:20261231:WWWYUEQQ".
        # The expiration date is a YYYYMMDD value inside a field. Only values that
        # are whole fields of 8 digits and valid dates are kept; if several are
        # found, the earliest one is returned so that the first expiry is alerted.
        dates = []
        for field in str(license_key).split(';'):
            for value in field.split(':'):
                value = value.strip()
                if re.fullmatch(r'\d{8}', value):
                    try:
                        dates.append(datetime.strptime(value, "%Y%m%d").date())
                    except ValueError:
                        pass
        if not dates:
            return None
        return min(dates).isoformat()

    def license_expiry_status(self, caller, date_string):
        # Builds the report status from the expiration date ("YYYY-MM-DD").
        # The expiration date and the remaining days are always shown, so that the
        # report and the log give the same information.
        if not date_string:
            status = 'WARN - Expiration date of the license key is unknown'
            logging.info(f'{caller}() :- {status}')
            return status
        date_string = str(date_string)[:10]
        remaining_days = self.calculate_remaining_days(date_string)
        # The license stays valid until the end of its expiration day.
        if remaining_days < 0:
            status = f'KO - License key has expired on {date_string}'
        elif remaining_days == 0:
            status = f'WARN - License key expires today ({date_string}, valid until the end of the day)'
        elif remaining_days < self.warnDays:
            status = f'WARN - License key expires on {date_string} ({remaining_days} days left, alert threshold: {self.warnDays} days)'
        else:
            status = f'OK - License key expires on {date_string} ({remaining_days} days left)'
        logging.info(f'{caller}() :- {status}')
        return status

    def check_the_license_key_in_css(self, app_local_schema):
        connection = None
        try:
            # Establish a connection to the PostgreSQL server
            connection = psycopg2.connect(
                host=self.css_host,
                port=self.css_port,
                dbname=self.css_database,
                user=self.css_user,
                password=self.css_password
            )
            # Create a cursor object to execute SQL queries
            cursor = connection.cursor()
            # if '.' in application_name:
            #     application_name = application_name.replace('.','_')
            # if '-' in application_name:
            #     application_name = application_name.replace('-','_')
            # Execute a simple query to fetch the license key from css
            cursor.execute(f"select * from {quote_schema(app_local_schema)}.sys_licenses")
            # Fetch the result
            result = cursor.fetchone()
            cursor.close()

            if result is None or not result[1]:
                logging.info("check_the_license_key_in_css() :- KO - at the date of the check the license key is not set.")
                return 'KO - License key is not set'

            date_string = self.expiry_date_from_license_key(result[1])
            if date_string:
                return self.license_expiry_status('check_the_license_key_in_css', date_string)

            logging.info("check_the_license_key_in_css() :- WARN - the expiration date could not be read from the license key.")
            return 'WARN - Expiration date not found in the license key'
        except Exception as e:
            logging.error("check_the_license_key_in_css() :- ERR - some error occurred that prevented to get the status -> "+str(e))
            if app_local_schema is None:
                return STATUS_NOT_ANALYZED
            # print("ERR some error occurred that prevented to get the status -> ",e)
            # print("PostgreSQL connection failed:", e)
            return 'ERR'
        finally:
            if connection is not None:
                connection.close()

    def check_the_license_key_in_console(self):

        try:
            rsp = self.console_license_response()
            if rsp.status_code != 200:
                # The console answers but gives no license: its initial configuration is not done.
                status = f"KO - Imaging Console Initial configuration is not done (HTTP status {rsp.status_code})"
                logging.info(f'check_the_license_key_in_console() :- {status}')
                return status
            license_key_details = json.loads(rsp.text)

            if not license_key_details.get("license"):
                logging.info('check_the_license_key_in_console() :- KO - at the date of the check the license key is not set.')
                # print('KO at the date of the check the license key has expired or is not set.')
                return 'KO - License key is not set'
            else:
                # logging.info("check_the_license_key_in_console() :- License Key:" + str(license_key_details["license"]))
                # print("License Key:", license_key_details["license"])
                # logging.info("check_the_license_key_in_console() :- Expiry Date:" + str(license_key_details["expirationDate"]))
                # print("Expiry Date:", license_key_details["expirationDate"])

                return self.license_expiry_status('check_the_license_key_in_console', license_key_details.get("expirationDate"))
        except Exception as e:
            logging.error("check_the_license_key_in_console() :- ERR - some error occurred that prevented to get the status -> "+str(e))
            return 'ERR'

    def check_diskspace(self):
        try:
            details = {}
            global_status = "OK"
    
            for partition in psutil.disk_partitions(all=False):
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                    percent_free = 100 - usage.percent
    
                    drive = partition.mountpoint
    
                    if percent_free < 5:
                        status = "KO"
                    elif percent_free < 10:
                        status = "WARN"
                    else:
                        status = "OK"
    
                    details[drive] = f"{drive}: {status} - ({percent_free:.1f}% free space remaining)"
                    logging.info(details[drive])
    
                    if status == "KO":
                        global_status = "KO"
                    elif status == "WARN" and global_status != "KO":
                        global_status = "WARN"
    
                except PermissionError:
                    details[partition.mountpoint] = f"{partition.mountpoint}: SKIPPED (permission denied)"
                    logging.warning(details[partition.mountpoint])
    
            sorted_drives = sorted(details.keys(), key=lambda x: x.upper())
    
            report = global_status + "==> \n"
            report += "\n".join(details[d] for d in sorted_drives)
            return report
    
        except Exception as e:
            logging.error(f"check_diskspace(): ERR - exception occurred: {e}")
            return f"Global Status: ERR\n(check_diskspace exception: {e})"


    def is_aip_console_version_2x(self):
        # Asked once per run: the HDED and imaging checks both need it.
        if self._console_is_2x is None:
            self._console_is_2x = self._read_console_is_2x()
        return self._console_is_2x

    def _read_console_is_2x(self):

        method = "get"
        url=f"{self.console_restURL}api/"
        auth = HTTPBasicAuth(self.console_user, self.console_password)
        headers = {"X-API-KEY": self.console_api_key}

        try:
            rsp = requests.request(method, url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT)
            # print(rsp.status_code)
            if rsp.status_code == 200:
                res = json.loads(rsp.text) 
                aip_console_version = res["apiVersion"]

                # Extract the major version using a regular expression
                match = re.match(r'^(\d+)\.\d+\.\d+', aip_console_version)
                
                if match:
                    major_version = int(match.group(1))
                    return major_version == 2
            return False

        except Exception as e:
            logging.error("check_aip_console_version() :- ERR - some error occurred while checking aip console version -> "+str(e))
            return False

    def check_HDED(self):
        try:
            def check_HDED_status(service_name_substring):
                # Returns (status, service name) for the first service whose name contains
                # service_name_substring, or ('ERR', substring) when there is none.
                for service in psutil.win_service_iter():
                    service_name = service.name()
                    if service_name_substring.lower() in service_name.lower():
                        try:
                            status = psutil.win_service_get(service_name).status()
                            if status == 'running':
                                logging.info(f"check_HDED() :- OK - '{service_name}' service is running.")
                                return 'OK', service_name
                            else:
                                logging.error(f"check_HDED() :- KO - '{service_name}' service is not running.")
                                return 'KO', service_name
                        except Exception as e:
                            logging.error(f"check_HDED() :- ERR - '{service_name}' service could not be read: {e}")
                            return 'ERR', service_name
                logging.error(f"check_HDED() :- ERR - no service whose name contains '{service_name_substring}' was found.")
                return 'ERR', service_name_substring

            def check_REST_Client_status(url):
                try:
                    response = requests.get(url, timeout=HTTP_TIMEOUT)
                    if response.status_code == 200:
                        logging.info(f"check_REST_Client_status() :- OK - status code is '{response.status_code}' and '{url}' is working.")
                        return 'OK'
                    else:
                        logging.error(f"check_REST_Client_status() :- KO - status code is '{response.status_code}' and '{url}' is not working.")
                        return 'KO'
                except Exception as e:
                    logging.error(f"check_REST_Client_status() :- ERR - some exception has occured while executing this function: "+ str(e))
                    return 'ERR'
                
            if self.is_aip_console_version_2x():

                service_name_substring = "hded"
                HDED_service_status, service_name = check_HDED_status(service_name_substring)

                url = f"{self.dashboard_url}static/default.html"
                HDED_url_status = check_REST_Client_status(url)

                if HDED_service_status == 'OK' and HDED_url_status == 'OK':
                    return 'OK'
                elif HDED_service_status == 'KO':
                    return f"KO - '{service_name}' service is not running."
                elif HDED_service_status == 'ERR':
                    return f"ERR - '{service_name}' service was not found."
                elif HDED_url_status == 'KO':
                    return f"KO - '{url}' is not working."
                elif HDED_url_status == 'ERR':
                    return f"ERR - while accessing the url - '{url}'." 
                
            else:
                return "N/A for AIP Console Version-1.X"

        except Exception as e:
            logging.error("check_HDED() :- some exception has occured while executing this function:"+ str(e))
            return f"ERR - 'hded' service was not found.\n{e}"        

    def check_imaging_loaded(self):

        if self.is_aip_console_version_2x():

            method = "get"
            url=f"{self.console_restURL}api/settings/imaging-settings"
            auth = HTTPBasicAuth(self.console_user, self.console_password)
            headers = {"X-API-KEY": self.console_api_key}

            try:
                rsp = requests.request(method, url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT)
                # print(rsp.status_code)
                if rsp.status_code == 200:
                    imaging_details = json.loads(rsp.text) 
                    if not any_value_set(imaging_details):
                        logging.info("check_imaging_loaded() :- KO - the imaging settings are not set in the console.")
                        return 'KO - Imaging settings are not set'
                    if self.imaging_check_mode == "read":
                        logging.info("check_imaging_loaded() :- OK - the imaging settings are set (read only check).")
                        return 'OK'
                    # "validate" mode: send the same settings back so that the console validates them.
                    rsp_2 = requests.request('PUT', url, auth=auth, json=imaging_details, headers=headers, timeout=HTTP_TIMEOUT)
                    if rsp_2.status_code == 202:
                        logging.info("check_imaging_loaded() :- OK - imaging is loaded.")
                        return 'OK'
                    else:
                        logging.info(f"check_imaging_loaded() :- KO - status code {rsp_2.status_code} {rsp_2.reason} - imaging is not loaded.")
                        return f'KO - status code {rsp_2.status_code} {rsp_2.reason}'
                else:
                    logging.error(f"check_imaging_loaded() :- KO - status code {rsp.status_code} {rsp.reason} - imaging is not loaded.")
                    return f'KO - status code {rsp.status_code} {rsp.reason}'

            except Exception as e:
                logging.error("check_imaging_loaded() :- ERR - some error occurred that prevented to get the status -> "+str(e))
                return f'ERR - {e}'
            
        else:
            return "N/A for AIP Console Version-1.X"
        
    def create_html_table(self, data, data_general_status, host_name, current_date_time, exe_version, exit_code=None):
        
        table_html = ""
        if exit_code is not None:
            # Overall status first, so that the result is seen without reading the tables.
            label = EXIT_LABELS[exit_code]
            color = {"OK": "#1B7F3B", "WARN": "#E67E00"}.get(label, "red")
            table_html += (f"<p style='font-size:1.3em;'><b>Overall status:</b> "
                           f"<span style='color:{color}; font-weight:bold;'>{label}</span> (exit code {exit_code})</p>")
        table_html += f"<p> <b>Hostname:</b> {html.escape(str(host_name))} </p>" 
        table_html += f"<p> <b>CSS Host:</b> {self.css_host} <b>Database:</b> {self.css_database} <b>Port:</b> {self.css_port} </p>" 
        table_html += f"<p> <b>Console rest URL:</b> {self.console_restURL} <b>Dashboard URL:</b> {self.dashboard_url} </p>" 
                
        table_html += f"<p> <b>Generated on:</b> {current_date_time} <b>Customer_Platform_Health_Check.exe: </b> {exe_version} </p> <br/>" 
        table_html += f"</p> <br/>"

        # License alert banner: lists every license that is about to expire, has expired,
        # is not set or has no readable expiration date. Other errors (database down,
        # local schema not found...) stay in the tables only.
        def is_license_alert(status):
            status = str(status)
            return status.startswith(("WARN", "KO")) and "license" in status.lower()

        license_col = data_general_status[0].index("License Key in Console")
        license_alerts = []
        for row in data_general_status[1:]:
            if is_license_alert(row[license_col]):
                license_alerts.append(f"Console: {row[license_col]}")
        for row in data[1:]:
            if is_license_alert(row[1]):
                license_alerts.append(f"{row[0]}: {row[1]}")
        if license_alerts:
            table_html += "<div style='border:2px solid #E67E00; background-color:#FFF3E0; padding:8px; margin-bottom:12px;'>\n"
            table_html += f"<p style='margin:0; color:#E67E00; font-weight:bold;'>LICENSE ALERT ({len(license_alerts)})</p>\n<ul style='margin:4px 0 0 0;'>\n"
            for alert in license_alerts:
                table_html += f"  <li>{html.escape(alert)}</li>\n"
            table_html += "</ul>\n</div>\n"

        table_html += f"<table style='border:1px solid black; border-collapse: collapse;'>\n"  # Adding 'border' attribute to add borders

        # Create table header
        header_row = data_general_status[0]
        table_html += "  <tr>\n"
        for header in header_row:
            header = html.escape(str(header))
            table_html += f"    <th style='border:1px solid black; border-collapse: collapse;'>&nbsp&nbsp{header}&nbsp&nbsp</th>\n"
        table_html += "  </tr>\n"      
      
        # Create table rows
        for row in data_general_status[1:]:
            table_html += "  <tr>\n"
            row = [html.escape(str(value)).replace("\n", "<br/>") for value in row]
            for i in range(len(row)):
                if row[i].startswith("WARN"):
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> <span style='color:#E67E00; font-weight:bold;'>{row[i][:4]} </span><span style='color:black;'>{row[i][4:]}</span>\n  </td>"
                elif row[i].startswith("KO"):
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> <span style='color:red;'>{row[i][:2]}</span><span style='color:black;'>{row[i][2:]}</span>\n  </td>"
                elif row[i].startswith("ERR"):
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> <span style='color:red;'>{row[i][:3]}</span><span style='color:black;'>{row[i][3:]}</span>\n  </td>"

                else:
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'>{row[i]}</td>\n"

            table_html += "  </tr>\n"
        table_html += "</table>"   
           
        table_html += f"</p> <br/>"
        table_html += f"<table style='border:1px solid black; border-collapse: collapse;'>\n"  # Adding 'border' attribute to add borders
        # Create table header
        header_row = data[0]
        table_html += "  <tr>\n"
        for header in header_row:
            header = html.escape(str(header))
            table_html += f"    <th style='border:1px solid black; border-collapse: collapse;'>&nbsp&nbsp{header}&nbsp&nbsp</th>\n"
        table_html += "  </tr>\n"
        
        # Create table rows
        for row in data[1:]:
            table_html += "  <tr>\n"
            row = [html.escape(str(value)).replace("\n", "<br/>") for value in row]
            for i in range(len(row)):
                if i == 0:
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse;'> {row[i]}</td>\n"
                elif row[i].startswith("WARN"):
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> <span style='color:#E67E00; font-weight:bold;'>{row[i][:4]} </span><span style='color:black;'>{row[i][4:]}</span>\n  </td>"
                elif row[i].startswith("KO"):
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> <span style='color:red;'>{row[i][:2]}</span><span style='color:black;'>{row[i][2:]}</span>\n  </td>"
                elif row[i].startswith("ERR") or row[i].startswith("N/A"):
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> <span style='color:red;'>{row[i][:3]}</span><span style='color:black;'>{row[i][3:]}</span>\n  </td>"
                else:
                    table_html += f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'>{row[i]}</td>\n"

            table_html += "  </tr>\n"
        table_html += "</table>"
        
        return table_html


def run_checks(platform_obj):
    # Runs every check and returns the two tables of the report:
    # the general status table and the application table (each with its header row).
    table_data_general_status = [["CSS Status", "DiskSpace in attached disk drives", "License Key in Console", "Engineering/Health Dashboard", "Imaging settings in Console"]]
    table_data = [["Application Name", "License Key in CSS"]]

    logging.info('checking platform health.....')
    DiskSpace_status = platform_obj.check_diskspace()
    CSS_Status = platform_obj.check_postgres_status()
    Console_LK_status = platform_obj.check_the_license_key_in_console()
    HDED_status = platform_obj.check_HDED()
    Imaging_is_loaded = platform_obj.check_imaging_loaded()

    logging.info('-----------------------------------------------------------------------------------------')

    applications = platform_obj.get_applications_from_console()
    console_license_key = platform_obj.get_the_license_from_the_console()

    if applications:
        for application, app_guid in sorted(applications.items(), key=lambda x: x[0].lower()):
            app_local_schema = platform_obj.get_local_schema(app_guid)
            if app_local_schema == NOT_ANALYZED:
                logging.info(f'{application} :- {STATUS_NOT_ANALYZED}')
                table_data.append([application, STATUS_NOT_ANALYZED])
            elif app_local_schema is not None:
                logging.info(f'checking platform health for {application}.....')
                logging.info(f'checking app_local_schema {app_local_schema}.....')

                # Only when enabled in the settings, and only a real key: if the console call failed (None)
                # or returned no key (0 / ""), the key already stored in the CSS must be kept.
                if platform_obj.sync_css_license_keys and console_license_key:
                    platform_obj.update_application_license_key(app_local_schema, console_license_key)

                CSS_LK_status = platform_obj.check_the_license_key_in_css(app_local_schema)
                table_data.append([application, CSS_LK_status])
            else:
                logging.info(f'Not able to get app_local_schema [{app_local_schema}] for application [{application}] / app_guid [{app_guid}].....')
                table_data.append([application, 'KO - Not able to get local schema'])

            logging.info('-----------------------------------------------------------------------------------------')
    else:
        table_data.append(['N/A', 'N/A'])

    logging.info('-----------------------------------------------------------------------------------------')

    table_data_general_status.append([CSS_Status, DiskSpace_status, Console_LK_status, HDED_status, Imaging_is_loaded])
    return table_data_general_status, table_data


def main():
    # Runs the health check and returns its exit code (0 = OK, 1 = WARN, 2 = KO, 3 = ERR).
    exit_code = EXIT_ERR
    try:
        settings_path = find_settings_file()
        with open(settings_path) as f:
            # returns JSON object as a dictionary
            data = json.load(f)

        # Write logs to a file. Create output filename based on the file name and timestamp.
        # Logging is set up first, so that every later message (secrets, checks) goes to this file.
        html_file_path = data['html_file_path']
        current_time = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = os.path.join(html_file_path, f'Customer_Platform_Health_Check_{current_time}.log')
        logging.basicConfig(filename=log_path, level=logging.INFO, format="%(asctime)s %(message)s", filemode='w', force=True)

        css_database = data['css']['database']
        css_user = data['css']['user']
        css_password = get_secret('css_password', data['css']['password'])
        css_host = data['css']['host']
        css_port = data['css']['port']
        console_restURL = data['console']['restURL']
        console_user = data['console']['standalone_version']['user']
        console_password = get_secret('console_password', data['console']['standalone_version']['password'])
        console_api_key = get_secret('console_api_key', data['console']['enterprise_version']['api_key'])
        warnDays = data['warnDays']
        dashboard_url = data['dashboard_url']
        # Optional settings (older settings files do not have them).
        sync_css_license_keys = data.get('sync_css_license_keys', False)
        imaging_check_mode = data.get('imaging_check_mode', 'read')
        retention_days = data.get('retention_days', 30)
        notification_settings = data.get('notifications', {})
        version = read_version()
        exe_version = f'Version-{version}'
        logging.info(f'Customer_Platform_Health_Check {exe_version} - settings file: {settings_path}')

        platform_obj = Platform(css_database, css_user, css_password, css_host, css_port, console_restURL, console_user, console_password, console_api_key, warnDays, dashboard_url,
                                sync_css_license_keys=sync_css_license_keys, imaging_check_mode=imaging_check_mode)

        current_date_time = datetime.now()
        host_name = socket.gethostname().strip().lower()

        table_data_general_status, table_data = run_checks(platform_obj)
        all_statuses = table_data_general_status[1] + [row[1] for row in table_data[1:]]
        overall_exit_code = global_exit_code(all_statuses)

        # Generate the HTML report
        html_table = platform_obj.create_html_table(table_data, table_data_general_status, host_name, current_date_time, exe_version, exit_code=overall_exit_code)

        # Write HTML to a file. Create output filename based on the host name and timestamp
        current_time = datetime.now().strftime("%Y%m%d_%H%M%S")
        local_html_path = os.path.join(html_file_path, f'{host_name}_{current_time}.html')
        with open(local_html_path, "w") as file:
            file.write(html_table)

        print(f"report for {host_name} is created and saved at location -> {local_html_path}")
        logging.info(f"report for {host_name} is created and saved at location -> {local_html_path}")
        exit_code = overall_exit_code

        # Notify by e-mail and/or webhook when the overall status calls for it.
        try:
            notify(notification_settings, os.path.join(html_file_path, NOTIFICATION_STATE_FILE_NAME), host_name,
                   exit_code, problem_items(table_data_general_status, table_data), local_html_path, version)
        except Exception as e:
            logging.error(f"notify() :- the notification could not be sent: {e}")

        # Delete the reports and logs older than retention_days (the current ones are kept).
        try:
            deleted = cleanup_old_outputs(html_file_path, host_name, retention_days)
            if deleted:
                logging.info(f"{len(deleted)} report and log file(s) older than {retention_days} days deleted.")
        except Exception as e:
            logging.error(f"cleanup_old_outputs() :- the old reports and logs could not be deleted: {e}")

    except Exception as e:
        print('some exception has occured! while executing __main__ function.\n Please resolve them or contact developers.')
        logging.error('some exception has occured! while executing __main__ function.\n Please resolve them or contact developers.')
        print(e)
        logging.error(e)

    print(f"exit code: {exit_code}")
    logging.info(f"exit code: {exit_code} (0 = OK, 1 = WARN, 2 = KO, 3 = ERR)")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
