import os
import html
import psutil
import psycopg2
import requests
import json
import re
import logging
import argparse
import copy
import difflib
import getpass
import smtplib
import socket
import ssl
import sys
import tempfile

from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from email.message import EmailMessage
from requests.auth import HTTPBasicAuth
import urllib3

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
EXIT_WARN = 1   # at least one WARNING, no CRITICAL and no ERROR
EXIT_KO = 2     # at least one CRITICAL
EXIT_ERR = 3    # at least one check could not be run (ERROR), or the report could not be generated

# Returned by get_local_schema() when the console answers but the application has no
# local schema: the application has been declared but never analyzed. This is not a problem.
# Parts of the platform that are not configured on this server (empty setting): their
# checks are not applicable, as in version 1.1.0.0. N/A counts as OK in the exit code.
STATUS_NO_CONSOLE = "N/A - Console URL not configured"
STATUS_NO_DASHBOARD = "N/A - Dashboard URL not configured"
STATUS_NO_CSS = "N/A - CSS not configured"

NOT_ANALYZED = "NOT_ANALYZED"
STATUS_NOT_ANALYZED = "OK - Application declared but no analysis run"

EXIT_LABELS = {EXIT_OK: "OK", EXIT_WARN: "WARNING", EXIT_KO: "CRITICAL", EXIT_ERR: "ERROR"}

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

# Certificate checking of the HTTPS calls to the console and the dashboard, set by
# configure_tls() from the "tls_verify" setting.
TLS_VERIFY = True

def configure_tls(verify):
    # verify True (default): certificates are checked against the Windows certificate store
    # (truststore), so certificates of an internal authority trusted by the server are accepted.
    # verify False: certificates of the console and the dashboard are not checked (self-signed).
    global TLS_VERIFY
    TLS_VERIFY = bool(verify)
    if TLS_VERIFY:
        try:
            import truststore
            truststore.inject_into_ssl()
        except Exception as e:
            logging.warning(f"configure_tls() :- the Windows certificate store could not be used: {e}")
    else:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        logging.warning("configure_tls() :- tls_verify is false: the certificates of the console and the dashboard are not checked.")

# Passwords encrypted in the CRYPTED2 format of the CAST tools (StringCrypter): AES-128-CBC
# with a fixed key and a zero IV, the text padded with zero bytes, written in uppercase hex
# after "CRYPTED2:". It hides a password from a casual look, it does not protect it: the key
# is public. The Windows Credential Manager is the safer place for a password.
CRYPTED_PREFIX = "CRYPTED2:"
_CRYPTED_KEY = bytes.fromhex("4E61427543726F646F726F7A6F726573")

def encrypt_crypted2(text):
    from Crypto.Cipher import AES
    data = text.encode("utf-8")
    data += b"\0" * (-len(data) % 16)
    return CRYPTED_PREFIX + AES.new(_CRYPTED_KEY, AES.MODE_CBC, iv=bytes(16)).encrypt(data).hex().upper()

def decrypt_crypted2(value):
    # Raises ValueError when the value is not a valid CRYPTED2 value.
    from Crypto.Cipher import AES
    try:
        encrypted = bytes.fromhex(value[len(CRYPTED_PREFIX):])
        text = AES.new(_CRYPTED_KEY, AES.MODE_CBC, iv=bytes(16)).decrypt(encrypted).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"not a valid {CRYPTED_PREFIX} value ({e})") from None
    return text.split("\0", 1)[0]

def parse_duration(text):
    # "30d1h", "2d", "12h30m" -> seconds (units: d, h, m, s). Raises ValueError otherwise.
    text = str(text).strip().lower()
    if not re.fullmatch(r"(\d+[dhms])+", text):
        raise ValueError(f"invalid duration \"{text}\" (expected for example 30d1h)")
    units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(number) * units[unit] for number, unit in re.findall(r"(\d+)([dhms])", text))

def format_duration(seconds):
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    return f"{days}d {hours}h {rest // 60}m"

def get_secret_with_source(name, settings_value):
    # Returns (secret, where it comes from), looking in this order: the environment
    # variable CPHC_<NAME>, the Windows Credential Manager (service
    # "Customer_Platform_Health_Check", user <name>), then the value of the settings file.
    value = os.environ.get(f"CPHC_{name.upper()}")
    if value:
        return value, f"environment variable CPHC_{name.upper()}"
    if keyring is not None:
        try:
            value = keyring.get_password(APP_NAME, name)
        except Exception as e:
            logging.warning(f"get_secret() :- the Credential Manager could not be read for {name}: {e}")
            value = None
        if value:
            return value, "Windows Credential Manager"
    if settings_value:
        return settings_value, "settings file"
    return settings_value, "not set"

def get_secret(name, settings_value):
    return get_secret_with_source(name, settings_value)[0]

def resolve_secret(name, settings_value):
    # Like get_secret_with_source(), and decrypts a CRYPTED2 value. Returns (secret, source);
    # when a CRYPTED2 value cannot be decrypted, the secret is None and the source says why.
    value, source = get_secret_with_source(name, settings_value)
    if isinstance(value, str) and value.startswith(CRYPTED_PREFIX):
        try:
            return decrypt_crypted2(value), f"{source} ({CRYPTED_PREFIX[:-1]})"
        except Exception as e:
            logging.error(f"resolve_secret() :- {name} could not be decrypted: {e}")
            return None, f"{source} ({CRYPTED_PREFIX[:-1]}, COULD NOT BE DECRYPTED: {e})"
    return value, source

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
        for header, status in zip(headers, row, strict=True):
            if status_exit_code(status) != EXIT_OK:
                problems.append(f"{header}: {status}")
    app_headers = app_rows[0]
    for row in app_rows[1:]:
        for header, status in zip(app_headers[1:], row[1:], strict=True):
            if status_exit_code(status) != EXIT_OK:
                # With one status column: "app: status", otherwise "app - column: status".
                label = row[0] if len(app_headers) == 2 else f"{row[0]} - {header}"
                problems.append(f"{label}: {status}")
    return problems

def all_statuses(general_rows, app_rows):
    # Every status of the report (general checks and every application column).
    return list(general_rows[1]) + [status for row in app_rows[1:] for status in row[1:]]

def write_json_report(path, host_name, generated_on, version, exit_code, general_rows, app_rows):
    # Machine-readable copy of the report, for monitoring tools.
    report = {
        "host": host_name,
        "generated_on": generated_on.isoformat(timespec="seconds"),
        "version": version,
        "status": EXIT_LABELS[exit_code],
        "exit_code": exit_code,
        "checks": dict(zip(general_rows[0], general_rows[1], strict=True)),
        "applications": [dict(zip(app_rows[0], row, strict=True)) for row in app_rows[1:]],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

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
    levels = settings.get("levels") or ["WARNING", "CRITICAL", "ERROR"]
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

def certificate_expiry(host, port, timeout=10):
    # Returns (expiration date in UTC, trusted). A certificate that this server does not
    # trust (self-signed...) is still read, so that its expiration date can be checked.
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                not_after = tls.getpeercert()["notAfter"]
        trusted = True
    except ssl.SSLCertVerificationError:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                der = tls.getpeercert(binary_form=True)
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as pem:
            pem.write(ssl.DER_cert_to_PEM_cert(der))
        try:
            not_after = ssl._ssl._test_decode_cert(pem.name)["notAfter"]
        finally:
            os.remove(pem.name)
        trusted = False
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), timezone.utc), trusted

def status_exit_code(status):
    # Maps one status of the report to an exit code. "N/A" (check not applicable) counts as OK.
    # The words of versions 1.0.0.x to 1.2.0.0 (WARN, KO, ERR) are still understood.
    status = str(status).strip()
    if status.startswith(("OK", "N/A")):
        return EXIT_OK
    if status.startswith("WARN"):          # WARNING (and WARN)
        return EXIT_WARN
    if status.startswith(("CRITICAL", "KO")):
        return EXIT_KO
    # "ERROR", "Global Status: ERROR" (disk space), None or any unexpected value.
    return EXIT_ERR

def global_exit_code(statuses):
    # Most severe first: CRITICAL, then ERROR, then WARNING, then OK.
    codes = {status_exit_code(status) for status in statuses}
    for code in (EXIT_KO, EXIT_ERR, EXIT_WARN):
        if code in codes:
            return code
    return EXIT_OK

# Names of the files written by the health check, used by the retention cleanup.
LOG_FILE_PATTERN = r'^Customer_Platform_Health_Check_(\d{8}_\d{6})\.log$'

def report_file_pattern(host_name):
    return rf'^{re.escape(host_name)}_(\d{{8}}_\d{{6}})\.(?:html|json)$'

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

def html_document(body, host_name, generated_on):
    # Complete HTML page around the report, declared and written in UTF-8, so that
    # application names with accents are shown correctly by every browser.
    title = html.escape(f"Health check {host_name} {generated_on:%Y-%m-%d %H:%M}")
    return ("<!DOCTYPE html>\n<html>\n<head>\n<meta charset=\"utf-8\">\n"
            f"<title>{title}</title>\n</head>\n<body>\n{body}\n</body>\n</html>\n")

STATUS_COLORS = {"WARNING": "#E67E00", "CRITICAL": "red", "ERROR": "red"}

def status_cell(value):
    # Table cell of the report; the leading status word (WARNING, CRITICAL, ERROR) is coloured.
    # value is already HTML-escaped.
    match = re.match(r"(WARNING|CRITICAL|ERROR)\b", value)
    if not match:
        return f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'>{value}</td>\n"
    word = match.group(1)
    weight = " font-weight:bold;" if word == "WARNING" else ""
    return (f"<td style='border:1px solid black; border-collapse: collapse; text-align: center;'> "
            f"<span style='color:{STATUS_COLORS[word]};{weight}'>{word}</span>"
            f"<span style='color:black;'>{value[len(word):]}</span>\n  </td>")

class Platform():

    def __init__(self, css_database, css_user, css_password, css_host, css_port, console_restURL, console_user, console_password, console_api_key, warnDays, dashboard_url,
                 sync_css_license_keys=False, imaging_check_mode="read",
                 disk_warn_percent=10, disk_ko_percent=5, disk_min_free_gb=0,
                 stale_analysis_days=0, certificate_warn_days=30, windows_services=None,
                 uptime_warn=None, uptime_ko=None):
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
        # Disk space: CRITICAL under disk_ko_percent % free, WARNING under disk_warn_percent % free
        # or under disk_min_free_gb GB free (0 = no minimum in GB).
        self.disk_warn_percent = float(disk_warn_percent)
        self.disk_ko_percent = float(disk_ko_percent)
        self.disk_min_free_gb = float(disk_min_free_gb or 0)
        # Last analysis: WARNING when the last snapshot is older than this (0 = check disabled).
        self.stale_analysis_days = int(stale_analysis_days or 0)
        # Console HTTPS certificate: WARNING when it expires within this number of days.
        self.certificate_warn_days = int(certificate_warn_days)
        # Windows services that must be running (parts of their names), e.g. ["CAST"].
        self.windows_services = list(windows_services or [])
        # Windows uptime: WARNING / CRITICAL when the server has been running for longer than these
        # durations ("30d1h"...). Empty or None = no limit; both empty = check disabled.
        self.uptime_warn = uptime_warn or None
        self.uptime_ko = uptime_ko or None
        # A part with an empty setting is not on this server (for example an analysis node
        # without console): its checks are N/A instead of ERROR.
        self.console_configured = bool(str(console_restURL or "").strip())
        self.dashboard_configured = bool(str(dashboard_url or "").strip())
        self.css_configured = bool(str(css_host or "").strip()) and bool(str(css_database or "").strip())
        # Answers of the console that are used by several checks, fetched once per run.
        self._console_license_result = None
        self._console_is_2x = None
        # Schemas of each application ({type: name}), filled by get_local_schema().
        self._schemas = {}

    def console_license_response(self):
        # GET api/settings/license, done once per run: the license key is used both to
        # check the console license and (optionally) to update the CSS.
        if self._console_license_result is None:
            url = f"{self.console_restURL}api/settings/license"
            auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
            headers = {"X-API-KEY": self.console_api_key}
            try:
                self._console_license_result = ("response", requests.request("get", url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY))
            except Exception as e:
                self._console_license_result = ("error", e)
        kind, value = self._console_license_result
        if kind == "error":
            raise value
        return value

    def get_applications_from_console(self):
        # Returns {application name: guid}, or None when the console could not be read
        # or is not configured.
        if not self.console_configured:
            logging.info("get_applications_from_console() :- N/A - console URL not configured.")
            return None
        url = f"{self.console_restURL}api/applications"
        auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
        headers = {"X-API-KEY": self.console_api_key}
        try:
            rsp = requests.request("get", url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY)
            if rsp.status_code != 200:
                logging.error(f"get_applications_from_console() :- status code {rsp.status_code} while reading the applications.")
                return None
            return {app["name"]: app["guid"] for app in json.loads(rsp.text)['applications']}
        except Exception as e:
            logging.error(f"get_applications_from_console() :- the applications could not be read from the console: {e}")
            return None

    def get_the_license_from_the_console(self):
        # Returns the license key of the console, 0 when no key is set,
        # or None when the console could not be read or is not configured.
        if not self.console_configured:
            return None
        try:
            rsp = self.console_license_response()
            if rsp.status_code != 200:
                return None
            return json.loads(rsp.text).get("license") or 0
        except Exception as e:
            logging.error(f"get_the_license_from_the_console() :- the license key could not be read from the console: {e}")
            return None

    def get_local_schema(self, guid):
        # Returns the name of the local schema of the application,
        # NOT_ANALYZED when the console answers but the application has no local schema yet,
        # or None when the console could not be read (error, timeout...).
        # The schemas of the application are kept for the other checks (last analysis).
        url = f"{self.console_restURL}api/aic/applications/{guid}"
        auth = HTTPBasicAuth(f'{self.console_user}', f'{self.console_password}')
        headers = {"X-API-KEY": self.console_api_key}
        try:
            rsp = requests.get(url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY)
            if rsp.status_code != 200:
                logging.error(f'get_local_schema() :- status code {rsp.status_code} while fetching the local schema of application guid [{guid}].')
                return None
            data = json.loads(rsp.text)
            schemas = {schema.get("type"): schema.get("name") for schema in data.get("schemas") or []}
            self._schemas[guid] = schemas
            if schemas.get("local"):
                logging.info(f'local schema = [{schemas["local"]}]')
                return schemas["local"]
            logging.info(f'no local schema for application guid [{guid}]: the application has not been analyzed yet.')
            return NOT_ANALYZED
        except Exception as e:
            logging.error(f'get_local_schema() :- exception while fetching the local schema of application guid [{guid}]: {e}')
            return None

    def update_application_license_key(self, app_local_schema, console_license_key):
        if not self.css_configured:
            return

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
            cursor = connection.cursor()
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
            logging.error(f"update_application_license_key() :- the license key could not be updated in the local schema {app_local_schema}: {e}")
        finally:
            if connection is not None:
                connection.close()

    def check_postgres_status(self):
        if not self.css_configured:
            logging.info(f"check_postgres_status() :- {STATUS_NO_CSS}")
            return STATUS_NO_CSS
        try:
            # Establish a connection to the PostgreSQL server
            connection = psycopg2.connect(
                host=self.css_host,
                port=self.css_port,
                dbname=self.css_database,
                user=self.css_user,
                password=self.css_password
            )
            cursor = connection.cursor()
            cursor.execute("SELECT version();")
            result = cursor.fetchone()
            logging.info("check_postgres_status() :- OK - the database is up and accepts connections.")
            cursor.close()
            connection.close()

            # result is a one-value row: ("PostgreSQL 13.0, compiled by ...",)
            return f"OK - {result[0]}"
        
        except Exception as e:
            logging.error(f"check_postgres_status() :- CRITICAL - PostgreSQL connection failed: {e}")
            return "CRITICAL - the database is not accepting connection"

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
            status = 'WARNING - Expiration date of the license key is unknown'
            logging.info(f'{caller}() :- {status}')
            return status
        date_string = str(date_string)[:10]
        remaining_days = self.calculate_remaining_days(date_string)
        # The license stays valid until the end of its expiration day.
        if remaining_days < 0:
            status = f'CRITICAL - License key has expired on {date_string}'
        elif remaining_days == 0:
            status = f'WARNING - License key expires today ({date_string}, valid until the end of the day)'
        elif remaining_days < self.warnDays:
            status = f'WARNING - License key expires on {date_string} ({remaining_days} days left, alert threshold: {self.warnDays} days)'
        else:
            status = f'OK - License key expires on {date_string} ({remaining_days} days left)'
        logging.info(f'{caller}() :- {status}')
        return status

    def check_the_license_key_in_css(self, app_local_schema):
        if not self.css_configured:
            return STATUS_NO_CSS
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
            cursor = connection.cursor()
            cursor.execute(f"select * from {quote_schema(app_local_schema)}.sys_licenses")
            result = cursor.fetchone()
            cursor.close()

            if result is None or not result[1]:
                logging.info("check_the_license_key_in_css() :- CRITICAL - at the date of the check the license key is not set.")
                return 'CRITICAL - License key is not set'

            date_string = self.expiry_date_from_license_key(result[1])
            if date_string:
                return self.license_expiry_status('check_the_license_key_in_css', date_string)

            logging.info("check_the_license_key_in_css() :- WARNING - the expiration date could not be read from the license key.")
            return 'WARNING - Expiration date not found in the license key'
        except Exception as e:
            logging.error("check_the_license_key_in_css() :- ERROR - some error occurred that prevented to get the status -> "+str(e))
            if app_local_schema is None:
                return STATUS_NOT_ANALYZED
            return 'ERROR'
        finally:
            if connection is not None:
                connection.close()

    def check_the_license_key_in_console(self):
        if not self.console_configured:
            logging.info(f"check_the_license_key_in_console() :- {STATUS_NO_CONSOLE}")
            return STATUS_NO_CONSOLE

        try:
            rsp = self.console_license_response()
            if rsp.status_code != 200:
                # The console answers but gives no license: its initial configuration is not done.
                status = f"CRITICAL - Imaging Console Initial configuration is not done (HTTP status {rsp.status_code})"
                logging.info(f'check_the_license_key_in_console() :- {status}')
                return status
            license_key_details = json.loads(rsp.text)

            if not license_key_details.get("license"):
                logging.info('check_the_license_key_in_console() :- CRITICAL - at the date of the check the license key is not set.')
                return 'CRITICAL - License key is not set'
            else:
                return self.license_expiry_status('check_the_license_key_in_console', license_key_details.get("expirationDate"))
        except Exception as e:
            logging.error("check_the_license_key_in_console() :- ERROR - some error occurred that prevented to get the status -> "+str(e))
            return 'ERROR'

    def check_diskspace(self):
        try:
            details = {}
            global_status = "OK"
    
            for partition in psutil.disk_partitions(all=False):
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                    percent_free = 100 - usage.percent
                    free_gb = usage.free / 1024 ** 3

                    drive = partition.mountpoint

                    if percent_free < self.disk_ko_percent:
                        status = "CRITICAL"
                    elif percent_free < self.disk_warn_percent or (self.disk_min_free_gb and free_gb < self.disk_min_free_gb):
                        status = "WARNING"
                    else:
                        status = "OK"

                    details[drive] = f"{drive}: {status} - ({percent_free:.1f}% free space remaining, {free_gb:.1f} GB)"
                    logging.info(details[drive])
    
                    if status == "CRITICAL":
                        global_status = "CRITICAL"
                    elif status == "WARNING" and global_status != "CRITICAL":
                        global_status = "WARNING"
    
                except PermissionError:
                    details[partition.mountpoint] = f"{partition.mountpoint}: SKIPPED (permission denied)"
                    logging.warning(details[partition.mountpoint])
    
            sorted_drives = sorted(details.keys(), key=lambda x: x.upper())
    
            report = global_status + "==>\n"
            report += "\n".join(details[d] for d in sorted_drives)
            return report
    
        except Exception as e:
            logging.error(f"check_diskspace(): ERROR - exception occurred: {e}")
            return f"Global Status: ERROR\n(check_diskspace exception: {e})"


    def is_aip_console_version_2x(self):
        # Asked once per run: the HDED and imaging checks both need it.
        if not self.console_configured:
            return False
        if self._console_is_2x is None:
            self._console_is_2x = self._read_console_is_2x()
        return self._console_is_2x

    def _read_console_is_2x(self):

        method = "get"
        url=f"{self.console_restURL}api/"
        auth = HTTPBasicAuth(self.console_user, self.console_password)
        headers = {"X-API-KEY": self.console_api_key}

        try:
            rsp = requests.request(method, url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY)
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
            logging.error("check_aip_console_version() :- ERROR - some error occurred while checking aip console version -> "+str(e))
            return False

    def check_HDED(self):
        # Engineering/Health Dashboard: its URL must answer and, when the HDED service is
        # installed on this server, the service must run. A dashboard installed on another
        # server (no local HDED service) is checked by its URL only.
        if not self.dashboard_configured:
            logging.info(f"check_HDED() :- {STATUS_NO_DASHBOARD}")
            return STATUS_NO_DASHBOARD
        if self.console_configured and not self.is_aip_console_version_2x():
            return "N/A for AIP Console Version-1.X"
        try:
            service_status, service_name = self._local_hded_service()
            url = f"{self.dashboard_url}static/default.html"
            url_status = self._dashboard_url_status(url)
        except Exception as e:
            logging.error(f"check_HDED() :- ERROR - the HDED check failed: {e}")
            return f"ERROR - the HDED check failed ({e})"

        if service_status == 'CRITICAL':
            return f"CRITICAL - '{service_name}' service is not running."
        if service_status == 'ERROR':
            return f"ERROR - '{service_name}' service could not be read."
        if url_status == 'CRITICAL':
            return f"CRITICAL - '{url}' is not working."
        if url_status == 'ERROR':
            return f"ERROR - while accessing the url - '{url}'."
        if service_status == 'NONE':
            return "OK - Dashboard answers (HDED service not on this server)"
        return 'OK'

    def _local_hded_service(self, name_part="hded"):
        # ('OK' / 'CRITICAL' / 'ERROR', service name) for the first local service whose name
        # contains name_part, or ('NONE', None) when there is none on this server.
        for service in psutil.win_service_iter():
            service_name = service.name()
            if name_part in service_name.lower():
                try:
                    status = psutil.win_service_get(service_name).status()
                except Exception as e:
                    logging.error(f"check_HDED() :- ERROR - '{service_name}' service could not be read: {e}")
                    return 'ERROR', service_name
                if status == 'running':
                    logging.info(f"check_HDED() :- OK - '{service_name}' service is running.")
                    return 'OK', service_name
                logging.error(f"check_HDED() :- CRITICAL - '{service_name}' service is not running.")
                return 'CRITICAL', service_name
        logging.info(f"check_HDED() :- no service whose name contains '{name_part}' on this server: only the dashboard URL is checked.")
        return 'NONE', None

    def _dashboard_url_status(self, url):
        try:
            response = requests.get(url, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY)
        except Exception as e:
            logging.error(f"check_HDED() :- ERROR - '{url}' could not be reached: {e}")
            return 'ERROR'
        if response.status_code == 200:
            logging.info(f"check_HDED() :- OK - status code is '{response.status_code}' and '{url}' is working.")
            return 'OK'
        logging.error(f"check_HDED() :- CRITICAL - status code is '{response.status_code}' and '{url}' is not working.")
        return 'CRITICAL'

    def check_imaging_loaded(self):
        if not self.console_configured:
            logging.info(f"check_imaging_loaded() :- {STATUS_NO_CONSOLE}")
            return STATUS_NO_CONSOLE

        if self.is_aip_console_version_2x():

            method = "get"
            url=f"{self.console_restURL}api/settings/imaging-settings"
            auth = HTTPBasicAuth(self.console_user, self.console_password)
            headers = {"X-API-KEY": self.console_api_key}

            try:
                rsp = requests.request(method, url, auth=auth, headers=headers, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY)
                if rsp.status_code == 200:
                    imaging_details = json.loads(rsp.text) 
                    if not any_value_set(imaging_details):
                        logging.info("check_imaging_loaded() :- CRITICAL - the imaging settings are not set in the console.")
                        return 'CRITICAL - Imaging settings are not set'
                    if self.imaging_check_mode == "read":
                        logging.info("check_imaging_loaded() :- OK - the imaging settings are set (read only check).")
                        return 'OK'
                    # "validate" mode: send the same settings back so that the console validates them.
                    rsp_2 = requests.request('PUT', url, auth=auth, json=imaging_details, headers=headers, timeout=HTTP_TIMEOUT, verify=TLS_VERIFY)
                    if rsp_2.status_code == 202:
                        logging.info("check_imaging_loaded() :- OK - imaging is loaded.")
                        return 'OK'
                    else:
                        logging.info(f"check_imaging_loaded() :- CRITICAL - status code {rsp_2.status_code} {rsp_2.reason} - imaging is not loaded.")
                        return f'CRITICAL - status code {rsp_2.status_code} {rsp_2.reason}'
                else:
                    logging.error(f"check_imaging_loaded() :- CRITICAL - status code {rsp.status_code} {rsp.reason} - imaging is not loaded.")
                    return f'CRITICAL - status code {rsp.status_code} {rsp.reason}'

            except Exception as e:
                logging.error("check_imaging_loaded() :- ERROR - some error occurred that prevented to get the status -> "+str(e))
                return f'ERROR - {e}'
            
        else:
            return "N/A for AIP Console Version-1.X"
        
    def check_last_analysis(self, guid):
        # Date of the last snapshot of the application, read in the central schema
        # (table dss_snapshots). WARNING when it is older than stale_analysis_days.
        if not self.css_configured:
            return STATUS_NO_CSS
        central_schema = self._schemas.get(guid, {}).get("central")
        if not central_schema:
            return "N/A - central schema unknown"
        connection = None
        try:
            connection = psycopg2.connect(host=self.css_host, port=self.css_port, dbname=self.css_database,
                                          user=self.css_user, password=self.css_password)
            cursor = connection.cursor()
            cursor.execute(f"select max(functional_date) from {quote_schema(central_schema)}.dss_snapshots")
            last = cursor.fetchone()[0]
            cursor.close()
        except Exception as e:
            logging.error(f"check_last_analysis() :- ERROR - the snapshots of {central_schema} could not be read: {e}")
            return "ERROR"
        finally:
            if connection is not None:
                connection.close()
        if last is None:
            return "WARNING - No snapshot found"
        last_date = last.date() if isinstance(last, datetime) else last
        days = (datetime.now().date() - last_date).days
        if days > self.stale_analysis_days:
            return f"WARNING - Last snapshot on {last_date.isoformat()} ({days} days ago, alert threshold: {self.stale_analysis_days} days)"
        return f"OK - Last snapshot on {last_date.isoformat()} ({days} days ago)"

    def check_console_certificate(self):
        # Expiration of the HTTPS certificate of the console (only for an https:// URL).
        url = urlparse(self.console_restURL)
        if url.scheme != "https":
            return None
        try:
            expiry, trusted = certificate_expiry(url.hostname, url.port or 443)
        except Exception as e:
            logging.error(f"check_console_certificate() :- ERROR - the certificate of {url.hostname} could not be read: {e}")
            return f"ERROR - certificate could not be read ({e})"
        days = (expiry.date() - datetime.now(timezone.utc).date()).days
        note = "" if trusted else ", not trusted by this server"
        if days < 0:
            status = f"CRITICAL - Certificate has expired on {expiry.date().isoformat()}{note}"
        elif days < self.certificate_warn_days:
            status = f"WARNING - Certificate expires on {expiry.date().isoformat()} ({days} days left{note})"
        else:
            status = f"OK - Certificate expires on {expiry.date().isoformat()} ({days} days left{note})"
        logging.info(f"check_console_certificate() :- {status}")
        return status

    def check_windows_uptime(self, now=None):
        # Time since the last start of Windows, compared with uptime_warn / uptime_ko.
        if not self.uptime_warn and not self.uptime_ko:
            return None
        try:
            boot = datetime.fromtimestamp(psutil.boot_time())
            uptime = ((now or datetime.now()) - boot).total_seconds()
            ko = parse_duration(self.uptime_ko) if self.uptime_ko else None
            warn = parse_duration(self.uptime_warn) if self.uptime_warn else None
        except Exception as e:
            logging.error(f"check_windows_uptime() :- ERROR - {e}")
            return f"ERROR - {e}"
        text = f"Up for {format_duration(uptime)} (since {boot:%Y-%m-%d %H:%M}"
        if ko is not None and uptime > ko:
            status = f"CRITICAL - {text}, alert threshold: {self.uptime_ko})"
        elif warn is not None and uptime > warn:
            status = f"WARNING - {text}, alert threshold: {self.uptime_warn})"
        else:
            status = f"OK - {text})"
        logging.info(f"check_windows_uptime() :- {status}")
        return status

    def check_windows_services(self):
        # Every Windows service whose name contains one of windows_services must be running.
        if not self.windows_services:
            return None
        try:
            services = [(service.name(), service.status()) for service in psutil.win_service_iter()]
        except Exception as e:
            logging.error(f"check_windows_services() :- ERROR - the Windows services could not be read: {e}")
            return f"ERROR - the Windows services could not be read ({e})"
        stopped, missing, running = [], [], 0
        for pattern in self.windows_services:
            matching = [(name, status) for name, status in services if pattern.lower() in name.lower()]
            if not matching:
                missing.append(pattern)
            for name, status in matching:
                if status == "running":
                    running += 1
                else:
                    stopped.append(f"{name} ({status})")
        if stopped:
            status = "CRITICAL - Not running: " + ", ".join(stopped)
        elif missing:
            status = "ERROR - No service found for: " + ", ".join(missing)
        else:
            status = f"OK - {running} service(s) running"
        logging.info(f"check_windows_services() :- {status}")
        return status

    def create_html_table(self, data, data_general_status, host_name, current_date_time, exe_version, exit_code=None):
        
        table_html = ""
        if exit_code is not None:
            # Overall status first, so that the result is seen without reading the tables.
            label = EXIT_LABELS[exit_code]
            color = {"OK": "#1B7F3B", "WARNING": "#E67E00"}.get(label, "red")
            table_html += (f"<p style='font-size:1.3em;'><b>Overall status:</b> "
                           f"<span style='color:{color}; font-weight:bold;'>{label}</span> (exit code {exit_code})</p>")
        table_html += f"<p> <b>Hostname:</b> {html.escape(str(host_name))} </p>" 
        table_html += f"<p> <b>CSS Host:</b> {self.css_host} <b>Database:</b> {self.css_database} <b>Port:</b> {self.css_port} </p>" 
        table_html += f"<p> <b>Console rest URL:</b> {self.console_restURL} <b>Dashboard URL:</b> {self.dashboard_url} </p>" 
                
        generated_on = current_date_time.strftime("%Y-%m-%d %H:%M:%S") if isinstance(current_date_time, datetime) else current_date_time
        table_html += f"<p> <b>Generated on:</b> {generated_on} <b>Customer_Platform_Health_Check.exe: </b> {exe_version} </p> <br/>"

        # License alert banner: lists every license that is about to expire, has expired,
        # is not set or has no readable expiration date. Other errors (database down,
        # local schema not found...) stay in the tables only.
        def is_license_alert(status):
            status = str(status)
            return status.startswith(("WARNING", "CRITICAL")) and "license" in status.lower()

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

        table_html += "<table style='border:1px solid black; border-collapse: collapse;'>\n"  # Adding 'border' attribute to add borders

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
            for value in row:
                table_html += status_cell(value)
            table_html += "  </tr>\n"
        table_html += "</table>"

        table_html += "<br/>"
        table_html += "<table style='border:1px solid black; border-collapse: collapse;'>\n"  # Adding 'border' attribute to add borders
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
            table_html += f"<td style='border:1px solid black; border-collapse: collapse;'> {row[0]}</td>\n"
            for value in row[1:]:
                table_html += status_cell(value)
            table_html += "  </tr>\n"
        table_html += "</table>"

        return table_html


def run_checks(platform_obj):
    # Runs every check and returns the two tables of the report:
    # the general status table and the application table (each with its header row).
    # Optional checks add a column only when they are enabled.
    general_headers = ["CSS Status", "DiskSpace in attached disk drives", "License Key in Console", "Engineering/Health Dashboard", "Imaging settings in Console"]

    logging.info('checking platform health.....')
    general_values = [
        platform_obj.check_postgres_status(),
        platform_obj.check_diskspace(),
        platform_obj.check_the_license_key_in_console(),
        platform_obj.check_HDED(),
        platform_obj.check_imaging_loaded(),
    ]
    certificate_status = platform_obj.check_console_certificate()
    if certificate_status is not None:
        general_headers.append("Console certificate")
        general_values.append(certificate_status)
    uptime_status = platform_obj.check_windows_uptime()
    if uptime_status is not None:
        general_headers.append("Windows uptime")
        general_values.append(uptime_status)
    services_status = platform_obj.check_windows_services()
    if services_status is not None:
        general_headers.append("Windows services")
        general_values.append(services_status)

    logging.info('-----------------------------------------------------------------------------------------')

    check_analyses = platform_obj.stale_analysis_days > 0
    table_data = [["Application Name", "License Key in CSS"] + (["Last analysis"] if check_analyses else [])]

    applications = platform_obj.get_applications_from_console()
    console_license_key = platform_obj.get_the_license_from_the_console()

    if applications:
        for application, app_guid in sorted(applications.items(), key=lambda x: x[0].lower()):
            app_local_schema = platform_obj.get_local_schema(app_guid)
            last_analysis = "N/A"
            if app_local_schema == NOT_ANALYZED:
                logging.info(f'{application} :- {STATUS_NOT_ANALYZED}')
                license_status = STATUS_NOT_ANALYZED
            elif app_local_schema is not None:
                logging.info(f'checking platform health for {application} (local schema {app_local_schema}).....')

                # Only when enabled in the settings, and only a real key: if the console call failed (None)
                # or returned no key (0 / ""), the key already stored in the CSS must be kept.
                if platform_obj.sync_css_license_keys and console_license_key:
                    platform_obj.update_application_license_key(app_local_schema, console_license_key)

                license_status = platform_obj.check_the_license_key_in_css(app_local_schema)
                if check_analyses:
                    last_analysis = platform_obj.check_last_analysis(app_guid)
            else:
                logging.info(f'Not able to get the local schema of application [{application}] / app_guid [{app_guid}].')
                license_status = 'CRITICAL - Not able to get local schema'
            table_data.append([application, license_status] + ([last_analysis] if check_analyses else []))

            logging.info('-----------------------------------------------------------------------------------------')
    else:
        table_data.append(['N/A'] * len(table_data[0]))

    logging.info('-----------------------------------------------------------------------------------------')

    return [general_headers, general_values], table_data


# Names used by versions 1.0.0.x to 1.2.0.0 for settings whose official name is the one
# of version 1.1.0.0: (path of the old name, path of the official name).
RENAMED_SETTINGS = [
    (("warnDays",), ("warnDays_license",)),
    (("disk_space", "warn_percent"), ("thresholds", "disk_space", "disk_space_warning")),
    (("disk_space", "ko_percent"), ("thresholds", "disk_space", "disk_space_critical")),
    (("disk_space", "min_free_gb"), ("thresholds", "disk_space", "disk_space_min_free_gb")),
    (("uptime", "warn"), ("thresholds", "windows", "uptime_warning")),
    (("uptime", "ko"), ("thresholds", "windows", "uptime_critical")),
]
# Notification levels of versions 1.0.0.8 to 1.2.0.0.
RENAMED_LEVELS = {"WARN": "WARNING", "KO": "CRITICAL", "ERR": "ERROR"}


def migrate_settings(data):
    # The official setting names are those of version 1.1.0.0 (warnDays_license,
    # thresholds...). The names of versions 1.0.0.x to 1.2.0.0 (warnDays, disk_space,
    # uptime) are still read. Returns (settings, notes): a copy with the official names,
    # and one warning per old name found.
    data = copy.deepcopy(data)
    notes = []
    if not isinstance(data, dict):
        return data, notes
    for old_path, new_path in RENAMED_SETTINGS:
        parent = data
        for key in old_path[:-1]:
            parent = parent.get(key) if isinstance(parent, dict) else None
        if not isinstance(parent, dict) or old_path[-1] not in parent:
            continue
        value = parent.pop(old_path[-1])
        old_name, new_name = ".".join(old_path), ".".join(new_path)
        target = data
        for key in new_path[:-1]:
            if not isinstance(target.get(key), dict):
                target[key] = {}
            target = target[key]
        if new_path[-1] in target:
            notes.append(f"{old_name}: name of versions 1.0.0.x to 1.2.0.0, ignored because {new_name} is also set; remove it")
        else:
            target[new_path[-1]] = value
            notes.append(f"{old_name}: name of versions 1.0.0.x to 1.2.0.0, read as {new_name}; rename it")
    # Remove the old groups once emptied.
    for group in ("disk_space", "uptime"):
        if data.get(group) == {}:
            del data[group]
    notifications = data.get("notifications")
    if isinstance(notifications, dict) and isinstance(notifications.get("levels"), list):
        levels = notifications["levels"]
        if any(level in RENAMED_LEVELS for level in levels):
            notifications["levels"] = [RENAMED_LEVELS.get(level, level) for level in levels]
            notes.append("notifications.levels: WARN / KO / ERR are the words of versions 1.0.0.8 to 1.2.0.0, "
                         "read as WARNING / CRITICAL / ERROR; rename them")
    return data, notes


def load_settings(settings_path):
    # Returns (settings, notes): the settings with the official names, and the warnings
    # about old names (see migrate_settings()).
    with open(settings_path) as f:
        return migrate_settings(json.load(f))


def with_final_slash(url):
    # The addresses of the checks are added after these URLs: they must end with "/".
    return url if not url or url.endswith("/") else url + "/"


def make_platform(data):
    # Creates the Platform from the settings, with the secrets read by resolve_secret().
    thresholds = data.get('thresholds', {})
    disk = thresholds.get('disk_space', {})
    uptime = thresholds.get('windows', {})
    return Platform(
        data['css']['database'], data['css']['user'],
        resolve_secret('css_password', data['css']['password'])[0],
        data['css']['host'], data['css']['port'],
        with_final_slash(data['console']['restURL']), data['console']['standalone_version']['user'],
        resolve_secret('console_password', data['console']['standalone_version']['password'])[0],
        resolve_secret('console_api_key', data['console']['enterprise_version']['api_key'])[0],
        data['warnDays_license'], with_final_slash(data['dashboard_url']),
        sync_css_license_keys=data.get('sync_css_license_keys', False),
        imaging_check_mode=data.get('imaging_check_mode', 'read'),
        disk_warn_percent=float(disk.get('disk_space_warning', 10)),
        disk_ko_percent=float(disk.get('disk_space_critical', 5)),
        disk_min_free_gb=float(disk.get('disk_space_min_free_gb', 0) or 0),
        stale_analysis_days=data.get('stale_analysis_days', 0),
        certificate_warn_days=data.get('certificate_warn_days', 30),
        windows_services=data.get('windows_services', []),
        uptime_warn=uptime.get('uptime_warning'),
        uptime_ko=uptime.get('uptime_critical'),
    )


# Description of every setting, used by validate_settings(). Each entry gives the type
# ("object", "str", "int", "number", "bool" or "list"), whether it is required, and
# optional constraints: min / max, choices, items (type of list items), duration (such
# as "30d1h", or empty), email (list of e-mail addresses), text_ok (a number may be
# written as a text, as in version 1.1.0.0: "10").
SETTINGS_SCHEMA = {
    "css": {"type": "object", "required": True, "fields": {
        "database": {"type": "str", "required": True},
        "user": {"type": "str", "required": True},
        "password": {"type": "str", "required": True},
        "host": {"type": "str", "required": True},
        "port": {"type": "int", "required": True, "min": 1, "max": 65535},
    }},
    "console": {"type": "object", "required": True, "fields": {
        "restURL": {"type": "str", "required": True},
        "standalone_version": {"type": "object", "required": True, "fields": {
            "user": {"type": "str", "required": True},
            "password": {"type": "str", "required": True},
        }},
        "enterprise_version": {"type": "object", "required": True, "fields": {
            "api_key": {"type": "str", "required": True},
        }},
    }},
    "dashboard_url": {"type": "str", "required": True},
    "warnDays_license": {"type": "int", "required": True, "min": 1},
    "html_file_path": {"type": "str", "required": True},
    "retention_days": {"type": "int", "min": 0},
    "sync_css_license_keys": {"type": "bool"},
    "imaging_check_mode": {"type": "str", "choices": ["read", "validate"]},
    "thresholds": {"type": "object", "fields": {
        "windows": {"type": "object", "fields": {
            "uptime_warning": {"type": "str", "duration": True},
            "uptime_critical": {"type": "str", "duration": True},
        }},
        "disk_space": {"type": "object", "fields": {
            "disk_space_warning": {"type": "number", "min": 0, "max": 100, "text_ok": True},
            "disk_space_critical": {"type": "number", "min": 0, "max": 100, "text_ok": True},
            "disk_space_min_free_gb": {"type": "number", "min": 0, "text_ok": True},
        }},
    }},
    "stale_analysis_days": {"type": "int", "min": 0},
    "certificate_warn_days": {"type": "int", "min": 0},
    "windows_services": {"type": "list", "items": "str"},
    "tls_verify": {"type": "bool"},
    "notifications": {"type": "object", "fields": {
        "enabled": {"type": "bool"},
        "levels": {"type": "list", "items": "str", "choices": ["WARNING", "CRITICAL", "ERROR"]},
        "repeat_hours": {"type": "number", "min": 0},
        "email": {"type": "object", "fields": {
            "smtp_host": {"type": "str"},
            "smtp_port": {"type": "int", "min": 1, "max": 65535},
            "security": {"type": "str", "choices": ["starttls", "ssl", "none"]},
            "user": {"type": "str"},
            "password": {"type": "str"},
            "from": {"type": "str"},
            "to": {"type": "list", "items": "str", "email": True},
        }},
        "webhook_url": {"type": "str"},
    }},
}

TYPE_NAMES = {"object": "an object { ... }", "str": "a text in quotes", "int": "a whole number",
              "number": "a number", "bool": "true or false (without quotes)", "list": "a list [ ... ]"}


def _has_type(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "str":
        return isinstance(value, str)
    if expected == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "bool":
        return isinstance(value, bool)
    if expected == "list":
        return isinstance(value, list)
    return True


def _check_setting(value, spec, path, errors, warnings):
    expected = spec["type"]
    if not _has_type(value, expected):
        # A number written as text ("2284") still works, because the code converts it.
        if expected in ("int", "number") and isinstance(value, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", value):
            if not spec.get("text_ok"):
                warnings.append(f"{path}: written as a text (\"{value}\"); write it as a number, without quotes")
            value = float(value) if expected == "number" else int(float(value))
        else:
            errors.append(f"{path}: must be {TYPE_NAMES[expected]}, found {json.dumps(value)}")
            return
    if expected == "object":
        fields = spec.get("fields", {})
        for name in value:
            if name not in fields:
                close = difflib.get_close_matches(name, list(fields), n=1)
                hint = f" (did you mean \"{close[0]}\"?)" if close else ""
                warnings.append(f"{path}.{name}: unknown setting, it is ignored{hint}".lstrip("."))
        for name, sub_spec in fields.items():
            sub_path = f"{path}.{name}" if path else name
            if name in value:
                _check_setting(value[name], sub_spec, sub_path, errors, warnings)
            elif sub_spec.get("required"):
                errors.append(f"{sub_path}: required setting is missing")
        return
    if "min" in spec and value < spec["min"]:
        errors.append(f"{path}: must be {spec['min']} or more, found {value}")
    if "max" in spec and value > spec["max"]:
        errors.append(f"{path}: must be {spec['max']} or less, found {value}")
    if expected == "list":
        for index, item in enumerate(value):
            if spec.get("items") and not _has_type(item, spec["items"]):
                errors.append(f"{path}[{index}]: must be {TYPE_NAMES[spec['items']]}, found {json.dumps(item)}")
            elif "choices" in spec and item not in spec["choices"]:
                errors.append(f"{path}[{index}]: must be one of {', '.join(spec['choices'])}, found {json.dumps(item)}")
            elif spec.get("email") and "@" not in item:
                warnings.append(f"{path}[{index}]: \"{item}\" does not look like an e-mail address")
    elif "choices" in spec and value not in spec["choices"]:
        errors.append(f"{path}: must be one of {', '.join(json.dumps(c) for c in spec['choices'])}, found {json.dumps(value)}")
    if spec.get("duration") and value:
        try:
            parse_duration(value)
        except ValueError as e:
            errors.append(f"{path}: {e}")


def validate_settings(data):
    # Checks the settings against SETTINGS_SCHEMA. Returns (errors, warnings), two lists of
    # messages that start with the path of the setting. An error is a setting that cannot
    # work (missing, wrong type, value not allowed); a warning is a setting that is probably
    # wrong (unknown name, number written as text).
    errors, warnings = [], []
    _check_setting(data, {"type": "object", "fields": SETTINGS_SCHEMA}, "", errors, warnings)
    thresholds = data.get("thresholds") if isinstance(data, dict) else None
    thresholds = thresholds if isinstance(thresholds, dict) else {}
    disk = thresholds.get("disk_space") if isinstance(thresholds.get("disk_space"), dict) else {}
    try:
        warn, critical = float(disk.get("disk_space_warning", 10)), float(disk.get("disk_space_critical", 5))
        if critical > warn:
            warnings.append(f"thresholds.disk_space: disk_space_critical ({disk.get('disk_space_critical')}) is higher than "
                            f"disk_space_warning ({disk.get('disk_space_warning', 10)}), so a drive goes straight to CRITICAL")
    except (TypeError, ValueError):
        pass
    windows = thresholds.get("windows") if isinstance(thresholds.get("windows"), dict) else {}
    if windows.get("uptime_warning") and windows.get("uptime_critical"):
        try:
            if parse_duration(windows["uptime_warning"]) > parse_duration(windows["uptime_critical"]):
                warnings.append(f"thresholds.windows: uptime_warning ({windows['uptime_warning']}) is longer than "
                                f"uptime_critical ({windows['uptime_critical']}), so the uptime goes straight to CRITICAL")
        except ValueError:
            pass
    return errors, warnings


def check_config(settings_path):
    # --check-config: checks the settings and shows which settings and secrets are used,
    # without running the checks. Returns 0 when everything looks right, 1 when there are
    # only warnings, 3 when a setting cannot work.
    print(f"Customer_Platform_Health_Check version {read_version()}")
    print(f"Settings file: {settings_path}")
    try:
        data, legacy_notes = load_settings(settings_path)
    except Exception as e:
        print(f"  ERROR - the settings file could not be read: {e}")
        return EXIT_ERR
    errors, warnings = validate_settings(data)
    warnings = legacy_notes + warnings
    print("Settings check:")
    for message in errors:
        print(f"  ERROR - {message}")
    for message in warnings:
        print(f"  WARNING - {message}")
    if not errors and not warnings:
        print("  OK - every setting is valid")

    try:
        not_configured = "not configured (its checks are N/A)"
        css_set = data['css']['host'] and data['css']['database']
        print(f"CSS: {data['css']['host']}:{data['css']['port']} database {data['css']['database']} user {data['css']['user']}"
              if css_set else f"CSS: {not_configured}")
        print(f"Console: {data['console']['restURL'] or not_configured}")
        print(f"Dashboard: {data['dashboard_url'] or not_configured}")
        output = data['html_file_path']
    except (KeyError, TypeError):
        # Already reported by the settings check.
        return EXIT_ERR
    writable = isinstance(output, str) and os.path.isdir(output) and os.access(output, os.W_OK)
    print(f"Reports and logs folder: {output} ({'writable' if writable else 'NOT WRITABLE OR MISSING'})")
    if not writable:
        errors.append("output folder")
        print(f"  ERROR - the reports and logs folder {output} does not exist or cannot be written")
    notifications = data.get('notifications') if isinstance(data.get('notifications'), dict) else {}
    email = notifications.get('email') if isinstance(notifications.get('email'), dict) else {}
    console = data['console'] if isinstance(data['console'], dict) else {}
    secrets = [
        ("css_password", data['css'].get('password')),
        ("console_password", (console.get('standalone_version') or {}).get('password')),
        ("console_api_key", (console.get('enterprise_version') or {}).get('api_key')),
        ("smtp_password", email.get('password')),
        ("webhook_url", notifications.get('webhook_url')),
    ]
    print("Secrets (values are not shown):")
    for name, settings_value in secrets:
        value, source = resolve_secret(name, settings_value)
        print(f"  {name}: {source}")
        if "COULD NOT BE DECRYPTED" in source:
            errors.append(f"{name} could not be decrypted")
    print(f"HTTPS certificates of the console and the dashboard: "
          f"{'checked (Windows certificate store)' if data.get('tls_verify', True) else 'NOT CHECKED (tls_verify is false)'}")
    channels = []
    if email.get('smtp_host') and email.get('to'):
        channels.append(f"e-mail to {', '.join(map(str, email['to']))} via {email['smtp_host']}")
    if get_secret('webhook_url', notifications.get('webhook_url')):
        channels.append("webhook")
    state = "enabled" if notifications.get('enabled') else "disabled"
    print(f"Notifications: {state}, channels: {', '.join(channels) or 'none'}")
    if notifications.get('enabled') and not channels:
        errors.append("notifications enabled without any channel")
        print("  ERROR - notifications enabled without any channel")
    if errors:
        return EXIT_ERR
    return EXIT_WARN if warnings else EXIT_OK


def test_notification(settings_path):
    # --test-notification: sends a test message on every configured channel.
    data, _ = load_settings(settings_path)
    notifications = data.get('notifications', {})
    host_name = socket.gethostname().strip().lower()
    subject = f"[TEST] Customer Platform Health Check - {host_name}"
    body = f"Test message sent by Customer_Platform_Health_Check version {read_version()} on {host_name}."
    results = []
    email = notifications.get('email') or {}
    if email.get('smtp_host') and email.get('to'):
        try:
            send_email(email, subject, body)
            results.append(("e-mail", "sent"))
        except Exception as e:
            results.append(("e-mail", f"FAILED: {e}"))
    webhook_url = get_secret('webhook_url', notifications.get('webhook_url'))
    if webhook_url:
        try:
            send_webhook(webhook_url, subject, body)
            results.append(("webhook", "sent"))
        except Exception as e:
            results.append(("webhook", f"FAILED: {e}"))
    if not results:
        print("No notification channel is configured (notifications.email or notifications.webhook_url).")
        return EXIT_ERR
    for channel, result in results:
        print(f"{channel}: {result}")
    return EXIT_OK if all(result == "sent" for _, result in results) else EXIT_ERR


def encrypt_password():
    # --encrypt: asks for a password twice and prints it in the CRYPTED2 format.
    password = getpass.getpass("Password to encrypt: ")
    if not password:
        print("ERROR - empty password")
        return EXIT_ERR
    if getpass.getpass("Same password again: ") != password:
        print("ERROR - the two passwords differ")
        return EXIT_ERR
    print(encrypt_crypted2(password))
    print("Paste this value in the settings file instead of the password.")
    return EXIT_OK


def parse_arguments(argv):
    parser = argparse.ArgumentParser(prog="Customer_Platform_Health_Check",
                                     description="Checks the health of a CAST platform and writes an HTML report.")
    parser.add_argument("--settings", help="path of the settings file (default: next to the EXE, then the current folder)")
    parser.add_argument("--check-config", action="store_true", help="show the settings and secrets that are used, without running the checks")
    parser.add_argument("--test-notification", action="store_true", help="send a test e-mail and/or webhook message")
    parser.add_argument("--encrypt", action="store_true", help="encrypt a password in the CRYPTED2 format of the CAST tools, to paste in the settings file")
    parser.add_argument("--version", action="version", version=f"%(prog)s {read_version()}")
    return parser.parse_args(argv)


def main(argv=None):
    # Runs the health check and returns its exit code (0 = OK, 1 = WARNING, 2 = CRITICAL, 3 = ERROR).
    args = parse_arguments(sys.argv[1:] if argv is None else argv)
    if args.encrypt:
        return encrypt_password()
    if args.check_config or args.test_notification:
        try:
            settings_path = args.settings or find_settings_file()
        except FileNotFoundError as e:
            print(f"ERROR - {e}")
            return EXIT_ERR
        return check_config(settings_path) if args.check_config else test_notification(settings_path)

    exit_code = EXIT_ERR
    try:
        settings_path = args.settings or find_settings_file()
        data, legacy_notes = load_settings(settings_path)

        # Logging is set up first, so that every later message (secrets, checks) goes to the log file.
        html_file_path = data['html_file_path']
        current_time = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = os.path.join(html_file_path, f'Customer_Platform_Health_Check_{current_time}.log')
        logging.basicConfig(filename=log_path, level=logging.INFO, format="%(asctime)s %(message)s", filemode='w', force=True)

        version = read_version()
        exe_version = f'Version-{version}'
        logging.info(f'Customer_Platform_Health_Check {exe_version} - settings file: {settings_path}')
        setting_errors, setting_warnings = validate_settings(data)
        setting_warnings = legacy_notes + setting_warnings
        for message in setting_errors:
            logging.error(f"settings :- ERROR - {message}")
        for message in setting_warnings:
            logging.warning(f"settings :- WARNING - {message}")

        configure_tls(data.get('tls_verify', True))
        platform_obj = make_platform(data)
        current_date_time = datetime.now()
        host_name = socket.gethostname().strip().lower()

        table_data_general_status, table_data = run_checks(platform_obj)
        overall_exit_code = global_exit_code(all_statuses(table_data_general_status, table_data))

        # HTML report, and its JSON copy (timestamped, plus <host>_latest.json at a fixed path).
        html_table = platform_obj.create_html_table(table_data, table_data_general_status, host_name, current_date_time, exe_version, exit_code=overall_exit_code)
        current_time = datetime.now().strftime("%Y%m%d_%H%M%S")
        local_html_path = os.path.join(html_file_path, f'{host_name}_{current_time}.html')
        with open(local_html_path, "w", encoding="utf-8") as file:
            file.write(html_document(html_table, host_name, current_date_time))
        for json_name in (f'{host_name}_{current_time}.json', f'{host_name}_latest.json'):
            write_json_report(os.path.join(html_file_path, json_name), host_name, current_date_time, version,
                              overall_exit_code, table_data_general_status, table_data)

        print(f"Report for {host_name} saved to {local_html_path}")
        logging.info(f"report for {host_name} is created and saved at location -> {local_html_path}")
        exit_code = overall_exit_code

        # Notify by e-mail and/or webhook when the overall status calls for it.
        try:
            notify(data.get('notifications', {}), os.path.join(html_file_path, NOTIFICATION_STATE_FILE_NAME), host_name,
                   exit_code, problem_items(table_data_general_status, table_data), local_html_path, version)
        except Exception as e:
            logging.error(f"notify() :- the notification could not be sent: {e}")

        # Delete the reports and logs older than retention_days (the current ones are kept).
        retention_days = data.get('retention_days', 30)
        try:
            deleted = cleanup_old_outputs(html_file_path, host_name, retention_days)
            if deleted:
                logging.info(f"{len(deleted)} report and log file(s) older than {retention_days} days deleted.")
        except Exception as e:
            logging.error(f"cleanup_old_outputs() :- the old reports and logs could not be deleted: {e}")

    except Exception as e:
        print(f"ERROR - the health check could not be completed: {e}")
        logging.error(f"main() :- ERROR - the health check could not be completed: {e}")

    print(f"Exit code: {exit_code} ({EXIT_LABELS[exit_code]})")
    logging.info(f"exit code: {exit_code} (0 = OK, 1 = WARNING, 2 = CRITICAL, 3 = ERROR)")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
