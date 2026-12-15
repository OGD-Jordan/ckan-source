# encoding: utf-8
from __future__ import annotations

from ckan.types import Context
from typing import Any, Optional
from urllib.parse import urlsplit
import re
from ckan.common import CKANConfig
import logging

import ckan.plugins as p

log = logging.getLogger(__name__)
ignore_empty = p.toolkit.get_validator('ignore_empty')
unicode_safe = p.toolkit.get_validator('unicode_safe')

ALLOWED_SCHEMES = ('http', 'https')
# Browsers drop ASCII tab/newline anywhere in a URL and strip leading and
# trailing C0 control characters and spaces before parsing the scheme, so
# "java\tscript:" still runs as javascript:. Normalise the same way.
_STRIPPED_CHARS = re.compile(r'[\t\n\r]')
_C0_AND_SPACE = ''.join(chr(c) for c in range(0x21))


def safe_page_url(url: Any) -> Optional[str]:
    '''Return url if it is an absolute http(s) URL, otherwise None.'''
    if not url or not isinstance(url, str):
        return None
    normalised = _STRIPPED_CHARS.sub('', url).strip(_C0_AND_SPACE)
    try:
        parts = urlsplit(normalised)
    except ValueError:
        return None
    if parts.scheme.lower() not in ALLOWED_SCHEMES or not parts.netloc:
        return None
    return normalised


def page_url_validator(value: Any) -> Any:
    if value and safe_page_url(value) is None:
        raise p.toolkit.Invalid(
            p.toolkit._('Please provide a valid http:// or https:// URL'))
    return value


class WebPageView(p.SingletonPlugin):
    '''This plugin makes views of web pages, using an <iframe> tag'''

    p.implements(p.IConfigurer, inherit=True)
    p.implements(p.IResourceView, inherit=True)
    p.implements(p.ITemplateHelpers)

    def get_helpers(self) -> dict[str, Any]:
        return {'webpage_view_safe_url': safe_page_url}

    def update_config(self, config: CKANConfig):
        p.toolkit.add_template_directory(config, 'theme/templates')

    def info(self) -> dict[str, Any]:
        return {'name': 'webpage_view',
                'title': p.toolkit._('Website'),
                'schema': {'page_url': [ignore_empty, unicode_safe,
                                        page_url_validator]},
                'iframed': False,
                'icon': 'link',
                'always_available': True,
                'default_title': p.toolkit._('Website'),
                }

    def can_view(self, data_dict: dict[str, Any]):

        resource = data_dict['resource']
        return (resource.get('format', '').lower() in ['html', 'htm'] or
                resource['url'].split('.')[-1] in ['html', 'htm'])

    def view_template(self, context: Context, data_dict: dict[str, Any]):
        return 'webpage_view.html'

    def form_template(self, context: Context, data_dict: dict[str, Any]):
        return 'webpage_form.html'
