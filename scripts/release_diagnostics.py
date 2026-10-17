"""Finite release failure categories; never return subprocess/log text or arguments."""
from __future__ import annotations

import re


def categories(value: str | bytes | None) -> list[str]:
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    text = (value or '')[-1048576:]
    result = set()
    for status in ('400', '401', '403', '404', '409', '413', '422', '429', '500', '502', '503', '504'):
        if re.search(r'\bHTTP(?:/\d(?:\.\d)?)?[ :]+%s\b' % status, text, re.I):
            result.add('http_' + status)
    known = {
        'integration_permission': 'Resource not accessible by integration',
        'api_rate_limit': 'API rate limit exceeded',
        'release_not_found': 'release not found',
        'already_exists': 'already_exists',
        'authentication_required': 'authentication required',
        'authentication_invalid': 'Bad credentials',
        'forbidden': 'Forbidden',
        'not_found': 'Not Found',
        'permission_denied': 'Permission denied',
        'access_denied': 'Access denied',
        'network_connect': 'error connecting to',
        'network_refused': 'connection refused',
        'network_reset': 'connection reset',
        'network_proxy': 'proxyconnect',
        'network_unreachable': 'network is unreachable',
        'network_eof': 'unexpected EOF',
        'authentication_token_unset': 'set the GH_TOKEN environment variable',
        'authentication_login_required': 'please run: gh auth login',
        'cli_no_repository': 'not a git repository',
        'network_timeout': 'context deadline exceeded',
        'network_dns': 'no such host',
        'network_tls': 'certificate signed by unknown authority',
        'unknown_cli_flag': 'unknown flag:',
        'manifest_identity': 'Invalid release manifest identity',
        'manifest_assets': 'Manifest does not contain the exact required artifacts',
        'artifact_changed': 'Release asset changed:',
        'checksum_invalid': 'Invalid checksum receipt:',
        'test_report_invalid': 'Release test report is empty or contains failures',
        'test_summary_changed': 'Test summary differs from its report',
        'checkout_changed': 'Publication checkout differs from the tested commit',
        'checkout_dirty': 'Tracked files changed after checkout;',
        'tag_changed': 'Remote tag moved; refusing publication',
        'duplicate_release': 'More than one release has the selected tag',
        'draft_unreadable': 'Created draft is not readable;',
        'not_prerelease': 'Refusing to modify a non-preview release',
        'asset_incomplete': 'Published asset is incomplete:',
        'asset_digest_changed': 'Published bytes are immutable:',
        'uploaded_asset_missing': 'Uploaded release asset was not found:',
        'publication_unconfirmed': 'Release visibility was not confirmed after publication',
        'release_identity_changed': 'Release identity changed during publication',
        'module_tomllib_missing': "No module named 'tomllib'",
        'module_scripts_missing': "No module named 'scripts'",
        'executable_gh_missing': "No such file or directory: 'gh'",
        'file_missing': 'FileNotFoundError:',
    }
    for category, literal in known.items():
        if literal.casefold() in text.casefold():
            result.add(category)
    # Old publisher hid stderr. Its traceback can still identify a finite
    # operation, without copying filenames, command arguments or token values.
    for verb in ('create', 'upload', 'edit'):
        if re.search(r"['\"]gh['\"],\s*['\"]release['\"],\s*['\"]" + verb + r"['\"]", text):
            result.add('gh_release_' + verb + '_failed')
    if re.search(r"['\"]gh['\"],\s*['\"]api['\"]", text):
        result.add('gh_api_failed')
    if 'CalledProcessError:' in text:
        result.add('subprocess_failed')
    return sorted(result)


def operation(args) -> str:
    args = tuple(args)
    if args[:2] == ('gh', 'release') and len(args) > 2 and args[2] in ('create', 'upload', 'edit'):
        return 'gh_release_' + args[2]
    if args[:2] == ('gh', 'api'):
        return 'gh_api'
    if args and args[0] == 'git':
        return 'git'
    return 'subprocess'


class CommandFailure(RuntimeError):
    def __init__(self, args, stderr, returncode):
        self.diagnostic = {'operation': operation(args), 'categories': categories(stderr),
                           'returncode': returncode if type(returncode) is int and -255 <= returncode <= 255 else None}
        super().__init__('Release command failed: ' + self.diagnostic['operation'] + '; categories=' +
                         ','.join(self.diagnostic['categories'] or ['unclassified']))
