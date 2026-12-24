"""TestRail: Platform WebExtensions > Extensions install/uninstall (install
dialog cases) and > Optional permissions request dialog.

Every add-on is built on the fly (``scripts.addon_builder``) and installed
through the normal install path, so these tests need no AMO data. The XPIs
are unsigned, hence ``unsigned_addons`` (the TestRail preconditions also set
``xpinstall.signatures.required`` to false). Because of that, the prompt also
shows an "unverified extension" warning that a signed add-on would not get.

Where the TestRail wording no longer matches Firefox, the assertions follow
the current Nightly UI (checked on 164.0a1):

- the header is "Add <name>" (no trailing "?")
- "This extension will have permission to:" is now "Required permissions:"
- "Run in Private Windows" is now the "Allow extension to run in private
  windows" checkbox, listed under "Optional settings:"
- ``<all_urls>`` is a single "Access your data for all websites" row; the
  "This extension wants permission to add and change information..." line
  under it is no longer shown
- the optional-permission prompt says "<name> requests additional settings"
  and "New permissions:" (not "requests additional permissions" / "It wants
  to:"), with "Deny" / "Allow" buttons
- "Learn more" links to the SUMO redirector
  ``https://support.mozilla.org/1/firefox/<version>/<os>/<locale>/extension-permissions``,
  not straight to the KB article
"""

import json

import pytest

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from pages.desktop.toolbar.permission_prompt import PermissionPrompt
from scripts.addon_builder import build_xpi, mv2_manifest
from scripts.addon_install import (
    get_extension_url,
    get_installed_addon,
    install_xpi_file_via_chrome,
)

ALL_URLS_TEXT = 'Access your data for all websites'
PRIVATE_BROWSING_LABEL = 'Allow extension to run in private windows'
TABS_TEXT = 'Access browser tabs'
BOOKMARKS_TEXT = 'Read and modify bookmarks'

FIVE_HOSTS = [
    '*://*.reddit.com/*',
    '*://www.reddit.com/*',
    '*://np.reddit.com/*',
    '*://amp.reddit.com/*',
    '*://i.reddit.com/*',
]
FIVE_DOMAINS = [
    'reddit.com',
    'www.reddit.com',
    'np.reddit.com',
    'amp.reddit.com',
    'i.reddit.com',
]
SEVEN_HOSTS = FIVE_HOSTS + ['*://www.mozilla.org/*', '*://example.com/*']
SEVEN_DOMAINS = FIVE_DOMAINS + ['www.mozilla.org', 'example.com']


# Each case: (TestRail case id, permissions, expected required-permission rows
# in display order).
# A row is (text, domains); domains is None for rows without a bulleted list.
INSTALL_DIALOG_CASES = [
    pytest.param(
        'C2898125',
        [],
        [],
        id='TC_ID_C2898125-no_permissions',
    ),
    pytest.param(
        'C2898126',
        ['tabs', 'bookmarks'],
        [(BOOKMARKS_TEXT, None), (TABS_TEXT, None)],
        id='TC_ID_C2898126-no_host_permissions',
    ),
    pytest.param(
        'C2899510',
        ['tabs', 'bookmarks', '<all_urls>'],
        [(ALL_URLS_TEXT, None), (BOOKMARKS_TEXT, None), (TABS_TEXT, None)],
        id='TC_ID_C2899510-all_urls',
    ),
    pytest.param(
        'C2899863',
        ['tabs', '*://*.google.com/*'],
        [('Access your data for sites in google.com domains', None), (TABS_TEXT, None)],
        id='TC_ID_C2899863-one_host_permission',
    ),
    pytest.param(
        'C2899864',
        ['tabs'] + FIVE_HOSTS,
        [('Access your data for sites in 5 domains', FIVE_DOMAINS), (TABS_TEXT, None)],
        id='TC_ID_C2899864-two_to_five_host_permissions',
    ),
    pytest.param(
        'C2899865',
        ['tabs'] + SEVEN_HOSTS,
        [('Access your data for sites in 7 domains', SEVEN_DOMAINS), (TABS_TEXT, None)],
        id='TC_ID_C2899865-six_or_more_host_permissions',
    ),
    pytest.param(
        'C2899866',
        # With <all_urls>, the individual host permissions are not listed.
        ['tabs'] + SEVEN_HOSTS + ['<all_urls>'],
        [(ALL_URLS_TEXT, None), (TABS_TEXT, None)],
        id='TC_ID_C2899866-six_or_more_hosts_and_all_urls',
    ),
]


def _assert_common_install_prompt(prompt, addon_name):
    assert prompt['header'] == f'Add {addon_name}', prompt['header']
    assert prompt['addon_name'] == addon_name
    assert prompt['optional_title'] == 'Optional settings:'
    assert [row['checkbox_label'] for row in prompt['optional']] == [
        PRIVATE_BROWSING_LABEL
    ], prompt['optional']
    href = prompt['learn_more_href'] or ''
    assert href.startswith('https://support.mozilla.org/') and href.endswith(
        '/extension-permissions'
    ), f'Unexpected "Learn more" link: {href!r}'
    assert prompt['secondary_button'] == 'Cancel'
    assert prompt['primary_button'] == 'Add'


@pytest.mark.webext
@pytest.mark.unsigned_addons
@pytest.mark.parametrize('case, permissions, expected_rows', INSTALL_DIALOG_CASES)
def test_install_permission_dialog(
    selenium, base_url, tmp_path, case, permissions, expected_rows
):
    """Install an add-on that declares ``permissions``, check the install
    prompt (header, permission rows in order, host list scrolling,
    private-browsing checkbox, Learn more, Cancel/Add), click Add, then
    check the add-on is installed and the post-install prompt no longer
    offers the private-browsing checkbox."""
    addon_name = f'Permission Dialog {case}'
    addon_id = f'{case.lower()}@amo-tests.mozilla.org'
    xpi = build_xpi(tmp_path, mv2_manifest(addon_name, addon_id, permissions))

    # Step 1 — start the install; the install prompt is displayed
    install_xpi_file_via_chrome(selenium, xpi)
    page = PermissionPrompt(selenium, base_url).wait_for_prompt()
    prompt = page.read()

    # Step 2 — check the prompt content
    _assert_common_install_prompt(prompt, addon_name)
    if expected_rows:
        assert prompt['required_title'] == 'Required permissions:'
    else:
        # No permissions: the permissions heading is left out entirely.
        assert prompt['required_title'] is None, prompt['required_title']
    actual_rows = [(row['text'], row['domains'] or None) for row in prompt['required']]
    assert actual_rows == expected_rows, json.dumps(prompt['required'], indent=2)

    for row in prompt['required']:
        if not row['domains']:
            continue
        assert row['domains_border'] not in (None, 'none'), 'Domain list has no border'
        if len(row['domains']) >= 6:
            assert row['domains_scrollable_class'] and row['domains_overflow'], (
                'A list of 6+ domains should scroll'
            )
            before, after = page.scroll_domains_list()
            assert after > before, f'Domain list did not scroll ({before} -> {after})'
        else:
            assert not row['domains_scrollable_class'] and not row['domains_overflow'], (
                'A list of up to 5 domains should not scroll'
            )

    # Step 3 — Add: the add-on is installed and the post-install prompt shows
    page.click_primary()
    post_install = page.wait_for_post_install()
    assert post_install['header'] == f'{addon_name} was added.', post_install
    assert not post_install['has_private_browsing_checkbox'], (
        'The private-browsing checkbox should only be in the install prompt'
    )
    installed = get_installed_addon(selenium, addon_id)
    assert installed and installed['isActive'], f'Add-on not installed: {installed}'


OPTIONAL_ORIGINS = FIVE_HOSTS + [
    '*://www.mozilla.org/*',
    'http://example.com/*',
    'https://en.wikipedia.org/*',
]
OPTIONAL_DOMAINS = FIVE_DOMAINS + ['www.mozilla.org', 'example.com', 'en.wikipedia.org']

# Stand-in for the TestRail add-on's options page: one button whose click
# (a real user gesture, which permissions.request() requires) asks for the
# optional host permissions and writes the outcome to #result.
OPTIONS_HTML = (
    '<!doctype html><meta charset="utf-8">'
    '<button id="grant">Grant host permissions</button>'
    '<output id="result"></output>'
    '<script src="options.js"></script>'
)
OPTIONS_JS = """
const ORIGINS = %s;
document.getElementById('grant').addEventListener('click', async () => {
  const out = document.getElementById('result');
  try {
    out.textContent = String(await browser.permissions.request({ origins: ORIGINS }));
  } catch (e) {
    out.textContent = 'error: ' + e.message;
  }
});
""" % json.dumps(OPTIONAL_ORIGINS)


@pytest.mark.webext
@pytest.mark.unsigned_addons
def test_optional_permission_request_dialog_TC_ID_C2899867(
    selenium, base_url, tmp_path
):
    """Install an add-on with only optional host permissions, request them
    from its options page, and check the optional-permission prompt: header,
    one host row listing all 8 domains in a bordered, scrollable list, and
    Deny/Allow. Allowing resolves ``permissions.request()`` with ``true``."""
    addon_name = 'Optional Permissions C2899867'
    addon_id = 'c2899867@amo-tests.mozilla.org'
    manifest = mv2_manifest(
        addon_name,
        addon_id,
        optional_permissions=OPTIONAL_ORIGINS,
        options_ui={'page': 'options.html'},
    )
    xpi = build_xpi(
        tmp_path, manifest, {'options.html': OPTIONS_HTML, 'options.js': OPTIONS_JS}
    )

    # Step 1 — install the add-on
    install_xpi_file_via_chrome(selenium, xpi)
    page = PermissionPrompt(selenium, base_url).wait_for_prompt()
    page.click_primary()
    page.wait_for_post_install()

    # Step 2 — request the optional host permissions from the options page
    selenium.get(get_extension_url(selenium, addon_id, 'options.html'))
    selenium.find_element(By.ID, 'grant').click()
    prompt = page.wait_for_prompt().read()

    # Step 3 — check the optional permission request prompt
    assert prompt['header'] == f'{addon_name} requests additional settings', prompt['header']
    assert prompt['required_title'] == 'New permissions:'
    assert len(prompt['required']) == 1, json.dumps(prompt['required'], indent=2)
    host_row = prompt['required'][0]
    assert host_row['text'] == 'Access your data for sites in 8 domains'
    assert host_row['domains'] == OPTIONAL_DOMAINS
    assert host_row['domains_border'] not in (None, 'none'), 'Domain list has no border'
    assert host_row['domains_scrollable_class'] and host_row['domains_overflow']
    before, after = page.scroll_domains_list()
    assert after > before, f'Domain list did not scroll ({before} -> {after})'
    assert prompt['secondary_button'] == 'Deny'
    assert prompt['primary_button'] == 'Allow'

    # Allow grants the permissions back to the extension
    page.click_primary()
    WebDriverWait(selenium, 10).until(
        EC.text_to_be_present_in_element((By.ID, 'result'), 'true'),
        message='permissions.request() did not resolve with true after Allow',
    )
