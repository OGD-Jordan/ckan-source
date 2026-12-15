# encoding: utf-8

"""Additional middleware used by the Flask app stack."""
import hashlib
from typing import Any

import six
from urllib.parse import parse_qs, unquote, urlparse

import sqlalchemy as sa

from ckan.common import CKANConfig, config
from ckan.types import CKANApp


class RootPathMiddleware(object):
    '''
    Prevents the SCRIPT_NAME server variable conflicting with the ckan.root_url
    config. The routes package uses the SCRIPT_NAME variable and appends to the
    path and ckan addes the root url causing a duplication of the root path.
    This is a middleware to ensure that even redirects use this logic.
    '''
    def __init__(self, app: CKANApp):
        self.app = app

    def __call__(self, environ: Any, start_response: Any):
        # Prevents the variable interfering with the root_path logic
        if 'SCRIPT_NAME' in environ:
            environ['SCRIPT_NAME'] = ''

        return self.app(environ, start_response)

from datetime import datetime
import re
_TRACKING_PATH = re.compile(r'^(?:/[a-z]{2}(?:[_-][A-Za-z]{2,4})?)?/_tracking/?$')


class TrackingMiddleware(object):

    def __init__(self, app: CKANApp, config: CKANConfig):
        self.app = app
        # Reuse CKAN's engine (and its pool limits) instead of a second pool
        # per worker. Falls back to a new engine if the model isn't bound.
        import ckan.model as model
        self.engine = model.meta.engine or sa.create_engine(
            config.get('sqlalchemy.url'))

    def __call__(self, environ: Any, start_response: Any) -> Any:
        path = environ['PATH_INFO']
        method = environ.get('REQUEST_METHOD')
        # Pages post to <site root>_tracking, and the site root may carry the
        # language (/en/_tracking, /ar/_tracking): accept those too.
        if method == 'POST' and _TRACKING_PATH.match(path or ''):
            # do the tracking
            # get the post data
            try:
                length = int(environ.get('CONTENT_LENGTH') or 0)
            except ValueError:
                length = 0
            payload = six.ensure_str(
                environ['wsgi.input'].read(min(length, 4096)) if length else b'',
                errors='replace')
            data = {k: v[0] for k, v in parse_qs(payload).items()}
            start_response('200 OK', [('Content-Type', 'text/html')])
            if data.get('type') not in ('page', 'resource') or not data.get('url'):
                return []
            # we want a unique anonomized key for each user so that we do
            # not count multiple clicks from the same user.
            key = ''.join([
                environ.get('HTTP_USER_AGENT', ''),
                environ.get('REMOTE_ADDR', ''),
                environ.get('HTTP_ACCEPT_LANGUAGE', ''),
                environ.get('HTTP_ACCEPT_ENCODING', ''),
            ])
            key = hashlib.md5(six.ensure_binary(key)).hexdigest()
            # store key/data here
            sql = '''INSERT INTO tracking_raw
                     (user_key, url, tracking_type, access_timestamp)
                     VALUES (%s, %s, %s, %s)'''
            self.engine.execute(sql, key, data['url'][:2000], data['type'], datetime.now())
            return []
        return self.app(environ, start_response)


class HostHeaderMiddleware(object):
    '''
        Prevent the `Host` header from the incoming request to be used
        in the `Location` header of a redirect.
    '''
    def __init__(self, app: CKANApp):
        self.app = app

    def __call__(self, environ: Any, start_response: Any) -> Any:
        path_info = environ[u'PATH_INFO']
        if path_info in ['/login_generic', '/user/login',
                         '/user/logout', '/user/logged_in',
                         '/user/logged_out']:
            site_url = config.get('ckan.site_url')
            parts = urlparse(site_url)
            environ['HTTP_HOST'] = str(parts.netloc)
        return self.app(environ, start_response)
