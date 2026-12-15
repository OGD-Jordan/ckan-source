# encoding: utf-8
"""Email alerts for unhandled exceptions (HTTP 500).

Called from the Flask error handler. Alerts are sent on a background thread
so the user's request is never delayed by SMTP, and they are throttled so a
recurring error cannot flood the mailbox:

* the same error (exception type + code location) at most once per
  ``ckan.error_alerts.throttle_seconds`` (default 900) per worker process;
* at most ``ckan.error_alerts.max_per_hour`` alerts per worker process.

Only safe request details are included: no cookies, no Authorization
header, no form data.
"""
from __future__ import annotations

import logging
import os
import smtplib
import socket
import threading
import time
import traceback
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid
from typing import Any, Optional

from ckan.common import config

log = logging.getLogger(__name__)

_lock = threading.Lock()
_last_sent: dict[str, float] = {}
_suppressed: dict[str, int] = {}
_sent_times: list[float] = []

_SAFE_HEADERS = ('User-Agent', 'Referer', 'Accept-Language', 'Host',
                 'X-Forwarded-For', 'X-Real-Ip', 'Content-Type')


def _recipients() -> list[str]:
    value = config.get('ckan.error_alerts.email_to') or ''
    if isinstance(value, str):
        value = value.replace(',', ' ').split()
    return [v.strip() for v in value if v and v.strip()]


def _signature(exc: BaseException) -> str:
    tb = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ \
        else []
    where = '%s:%s' % (tb[-1].filename, tb[-1].lineno) if tb else '?'
    return '%s@%s' % (type(exc).__name__, where)


def _allowed(signature: str) -> tuple[bool, int]:
    """Throttle check. Returns (send?, occurrences suppressed since last)."""
    now = time.time()
    throttle = int(config.get('ckan.error_alerts.throttle_seconds') or 900)
    max_per_hour = int(config.get('ckan.error_alerts.max_per_hour') or 30)
    with _lock:
        _sent_times[:] = [t for t in _sent_times if now - t < 3600]
        last = _last_sent.get(signature)
        if (last is not None and now - last < throttle) \
                or len(_sent_times) >= max_per_hour:
            _suppressed[signature] = _suppressed.get(signature, 0) + 1
            return False, 0
        _last_sent[signature] = now
        _sent_times.append(now)
        return True, _suppressed.pop(signature, 0)


def _request_details() -> dict[str, Any]:
    details: dict[str, Any] = {}
    try:
        from flask import has_request_context, request
        if not has_request_context():
            return details
        details['URL'] = request.url
        details['Method'] = request.method
        details['Endpoint'] = request.endpoint or '-'
        details['Client IP'] = request.headers.get('X-Forwarded-For') \
            or request.remote_addr or '-'
        for name in _SAFE_HEADERS:
            if request.headers.get(name):
                details[name] = request.headers.get(name)
        try:
            from ckan.common import current_user
            details['User'] = getattr(current_user, 'name', None) \
                or 'anonymous'
        except Exception:
            details['User'] = '-'
    except Exception:
        pass
    return details


def _build_message(exc: BaseException, details: dict[str, Any],
                   suppressed: int) -> tuple[str, str]:
    site = config.get('ckan.site_url') or socket.gethostname()
    message = str(exc).strip().splitlines()[0][:150] if str(exc) else ''
    subject = '[%s] 500 error: %s %s' % (
        site.replace('https://', '').replace('http://', '').rstrip('/'),
        type(exc).__name__, message)
    lines = [
        'An unhandled exception returned HTTP 500.',
        '',
        'Time:      %s' % time.strftime('%Y-%m-%d %H:%M:%S %Z'),
        'Site:      %s' % site,
        'Server:    %s (pid %s)' % (socket.gethostname(), os.getpid()),
        'Exception: %s: %s' % (type(exc).__name__, exc),
    ]
    if suppressed:
        lines.append('Repeats:   this error also occurred %d more time(s) '
                     'since the last alert (throttled)' % suppressed)
    lines.append('')
    lines.append('Request')
    lines.append('-------')
    lines.extend('%-16s %s' % (k + ':', v) for k, v in details.items())
    tb = ''.join(traceback.format_exception(type(exc), exc,
                                            exc.__traceback__))
    lines += ['', 'Traceback', '---------', tb[-12000:]]
    return subject[:250], '\n'.join(lines)


def _send(recipients: list[str], subject: str, body: str) -> None:
    try:
        mail_from = config.get('error_email_from') \
            or config.get('smtp.mail_from')
        msg = MIMEText(body, 'plain', 'utf-8')
        msg['Subject'] = subject
        msg['From'] = mail_from
        msg['To'] = ', '.join(recipients)
        msg['Date'] = formatdate(localtime=True)
        msg['Message-ID'] = make_msgid()

        server = config.get('smtp.server') or 'localhost'
        host, _, port = server.partition(':')
        smtp = smtplib.SMTP(host, int(port or 25), timeout=30)
        try:
            smtp.ehlo()
            if config.get('smtp.starttls'):
                smtp.starttls()
                smtp.ehlo()
            if config.get('smtp.user'):
                smtp.login(config.get('smtp.user'),
                           config.get('smtp.password'))
            smtp.sendmail(mail_from, recipients, msg.as_string())
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
    except Exception as e:
        # never raise from here; just leave a trace in the log
        log.warning('Could not send error alert email: %r', e)


def report_exception(exc: Optional[BaseException]) -> None:
    """Email an alert for ``exc`` (a 500). Never raises."""
    try:
        if exc is None:
            return
        recipients = _recipients()
        if not recipients:
            return
        ok, suppressed = _allowed(_signature(exc))
        if not ok:
            return
        subject, body = _build_message(exc, _request_details(), suppressed)
        threading.Thread(target=_send, args=(recipients, subject, body),
                         name='ckan-error-alert', daemon=True).start()
    except Exception as e:
        log.warning('Error alert failed: %r', e)
