"""TestRail: Platform WebExtensions > About:addons Navigation and functionality.

Cases: C617019, C617020, C617021, C617024, C617025, C617026, C617046, C617047,
C617048, C617049. Each test follows its case's steps in order.

**Expected failures (xfail).** Some cases check behaviour that Firefox
Nightly 164 does not have. Those tests assert the full spec and are marked
``xfail(raises=AssertionError)`` with the cause, so they report XFAIL while
the behaviour is missing and XPASS if Firefox fixes or restores it. Any other
error (page not loading, timeouts) still fails them.

- C617021 (100-character limit): Firefox bug. ``moz-input-search``
  overrides ``inputTemplate()`` without the ``maxlength`` binding of its
  parent ``moz-input-text``, so the ``maxlength="100"`` that about:addons
  sets never reaches the inner ``<input>`` (the limit came from bug
  1424279, Firefox 59).
- C617026, C617046–C617049 (keyboard shortcuts): about:addons in Nightly
  164 has no handler for Ctrl/Cmd+F or ``/`` (``search-addons.mjs`` only
  listens for Enter), and its Disable / Enable / Remove buttons have no
  accesskeys (``remove-addon-button``, ``disable-addon-button`` and
  ``enable-addon-button`` in ``aboutAddons.ftl`` have no ``.accesskey``),
  so Alt+Shift+D/E/R do nothing. These cases look obsolete.

**Where the spec no longer matches Firefox or AMO** (the tests assert the
current equivalent):

- The Add-ons Manager shortcut is no longer Ctrl+Shift+A (that now opens
  "Search tabs"). Tests read the live binding of ``key_openAddons``.
- C617019: AMO no longer has an OS filter and drops the ``platform`` /
  ``appver`` parameters when it redirects the search URL, so the test
  checks what Firefox *sends* (recorded in chrome context) instead of the
  AMO filter state.
- C617024 step 4: the sidebar button is "<Firefox> Settings" (spec:
  "Firefox Options").

**Data.** C617019–C617021 search stage AMO. C617024 and C617046–C617049
build their own extension (with a toolbar button) on the fly, so they need
no AMO data. C617025 installs from the recommendations feed by design, and
skips if the feed returns no theme.
"""

import platform
import random
import string
import time
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.select import Select
from selenium.webdriver.support.wait import WebDriverWait

from pages.desktop.about_addons import AboutAddons
from pages.desktop.frontend.search import Search
from pages.desktop.toolbar.permission_prompt import PermissionPrompt
from pages.desktop.toolbar.toolbar import Toolbar
from scripts.addon_builder import (
    build_dictionary_xpi,
    build_langpack_xpi,
    build_xpi,
    mv2_manifest,
)
from scripts.addon_install import (
    accept_popup_notification,
    get_installed_addon,
    install_xpi_file_via_chrome,
    install_xpi_silently,
)
from scripts.kbd import (
    chrome_key_chord,
    describe_chord,
    primary_modifier,
    send_chord,
    send_chord_in_chrome,
)
from scripts.request_recorder import recorded_requests, start_recording_requests

AMO_SEARCH_PATH = '/firefox/search'
# What Firefox puts in the search URL's `platform` parameter (Services.appinfo.OS)
EXPECTED_PLATFORM = {'Darwin': 'Darwin', 'Windows': 'WINNT', 'Linux': 'Linux'}[
    platform.system()
]

KEYBOARD_SHORTCUTS_REMOVED = (
    'about:addons in Firefox Nightly 164 has no keyboard handler for this: '
    'the Disable/Enable/Remove buttons have no accesskeys (aboutAddons.ftl) and '
    'nothing handles Ctrl/Cmd+F or "/" (search-addons.mjs listens only for Enter). '
    'The case looks obsolete.'
)
SEARCH_MAXLENGTH_BUG = (
    'Firefox bug: moz-input-search overrides inputTemplate() without the '
    'maxlength binding of moz-input-text, so about:addons\' maxlength="100" '
    'never reaches the inner <input> and more than 100 characters are accepted '
    '(regression of the limit added in bug 1424279).'
)


# -------- helpers ---------------------------------------------------------


def _eventually(condition, timeout=5, interval=0.25):
    """Poll ``condition`` until it is truthy or ``timeout`` passes; return the
    last result. Lets tests turn "did X happen?" into a plain ``assert``."""
    end = time.monotonic() + timeout
    result = condition()
    while not result and time.monotonic() < end:
        time.sleep(interval)
        result = condition()
    return result


def _install_toolbar_extension(
    selenium, base_url, tmp_path, addon_id, name, allow_private=False
):
    """Build an extension with a toolbar button (``browser_action`` pinned to
    the navigation bar), install it through the normal install prompt and
    close the post-install door-hanger. Needs ``@pytest.mark.unsigned_addons``.
    """
    manifest = mv2_manifest(
        name,
        addon_id,
        [],
        browser_action={'default_title': name, 'default_area': 'navbar'},
    )
    install_xpi_file_via_chrome(selenium, build_xpi(tmp_path, manifest))
    prompt = PermissionPrompt(selenium, base_url).wait_for_prompt()
    if allow_private:
        prompt.allow_private_browsing()
    prompt.click_primary()
    prompt.dismiss_post_install()
    installed = get_installed_addon(selenium, addon_id)
    assert installed and installed['isActive'], f'Setup: {addon_id} not installed'


def _switch_to_new_tab(selenium, handles_before, timeout=20):
    WebDriverWait(selenium, timeout).until(
        lambda d: len(d.window_handles) > len(handles_before),
        message='No new tab opened',
    )
    new = [h for h in selenium.window_handles if h not in handles_before][-1]
    selenium.switch_to.window(new)
    return new


def _open_amo_search_results(selenium, base_url, handles_before):
    """Switch to the AMO search tab opened from about:addons and wait for the
    results to render. Returns the AMO ``Search`` page object."""
    _switch_to_new_tab(selenium, handles_before)
    WebDriverWait(selenium, 30).until(
        EC.url_contains(AMO_SEARCH_PATH),
        message=f'Did not land on AMO search; URL is {selenium.current_url}',
    )
    assert selenium.current_url.startswith(base_url), selenium.current_url
    page = Search(selenium, base_url).wait_for_page_to_load()
    page.results_info  # waits for the "N results found for …" header
    return page


def _sent_search_params(selenium):
    """Query parameters of the search URL Firefox requested (before AMO's
    redirect), from the chrome-context request recorder."""
    requests_seen = recorded_requests(selenium)
    assert requests_seen, 'Firefox sent no AMO search request'
    return {k: v[0] for k, v in parse_qs(urlparse(requests_seen[0]).query).items()}


def _read_results(selenium):
    """``[{'name', 'slug'}]`` of the AMO search results, read in one script:
    the list re-renders while AMO finishes loading, which makes reading it
    element by element go stale."""
    return selenium.execute_script(
        """
        return [...document.querySelectorAll('.SearchResult-link')].map(a => ({
            name: a.textContent.trim(),
            slug: a.getAttribute('href').replace(/\\/$/, '').split('/').pop(),
        }));
        """
    )


def _result_count(search_page):
    text = search_page.results_info.text  # e.g. '1,543 results found for "privacy"'
    return int(text.split(' ')[0].replace(',', '')), text


def _firefox_major_version(selenium):
    return int(selenium.capabilities['browserVersion'].split('.')[0])


# -------- C617019 / C617020 / C617021: search ------------------------------


@pytest.mark.webext
@pytest.mark.unsigned_addons
@pytest.mark.parametrize(
    'view, submit',
    [
        pytest.param('extension', 'enter', id='extensions-enter'),
        pytest.param('extension', 'magnifier', id='extensions-magnifier'),
        pytest.param('theme', 'enter', id='themes'),
        pytest.param('dictionary', 'enter', id='dictionaries'),
        pytest.param('locale', 'enter', id='language-packs'),
    ],
)
def test_addons_manager_search_TC_ID_C617019(selenium, base_url, tmp_path, view, submit):
    """Search from the Add-ons Manager header opens AMO search results in a
    new tab. Run from Extensions with Enter and with the magnifier, and from
    Themes, Dictionaries and Languages (the case's note: "same search
    criteria apply to Themes, Dictionaries, Language packs")."""
    term = 'dark'
    # The Dictionaries / Languages panels only show when one is installed
    if view == 'dictionary':
        install_xpi_silently(selenium, build_dictionary_xpi(tmp_path))
    elif view == 'locale':
        install_xpi_silently(
            selenium, build_langpack_xpi(tmp_path, selenium.capabilities['browserVersion'])
        )
    # Step 1 — Add-ons Manager is loaded
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    # Step 2 — select the panel, type the term, press Enter / click magnifier
    page.open_category(view)
    page.type_in_search_box(term)
    assert page.search_state['value'] == term
    start_recording_requests(selenium, AMO_SEARCH_PATH)
    handles = selenium.window_handles
    if submit == 'enter':
        page.submit_search_with_enter()
    else:
        page.click_search_magnifier()
    amo = _open_amo_search_results(selenium, base_url, handles)

    # The search query is transferred in the URL, with platform and appversion
    sent = _sent_search_params(selenium)
    assert sent.get('q') == term, sent
    assert sent.get('platform') == EXPECTED_PLATFORM, sent
    assert sent.get('appver') == selenium.capabilities['browserVersion'], sent
    assert parse_qs(urlparse(selenium.current_url).query).get('q') == [term]

    # The term is in AMO's search box; the result count is shown
    assert amo.find_element(*amo._search_box_locator).get_attribute('value') == term
    count, header = _result_count(amo)
    assert count > 0 and f'"{term}"' in header, header

    # Results match the term
    names = [r['name'] for r in _read_results(selenium)]
    assert names, 'No search results listed'
    matching = [n for n in names if term in n.lower()]
    assert term in names[0].lower(), f'Top result does not match {term!r}: {names}'
    assert len(matching) >= len(names) // 2, f'Most results do not match {term!r}: {names}'

    # Pagination is present when more than 25 results are returned
    has_pagination = bool(amo.find_elements(By.CSS_SELECTOR, '.Paginate'))
    assert has_pagination == (count > 25), f'{count} results, pagination={has_pagination}'

    # Sort by = Relevance, Add-on type = All
    assert Select(amo.filter_by_sort).first_selected_option.text == 'Relevance'
    assert Select(amo.filter_by_type).first_selected_option.text == 'All'


@pytest.mark.webext
def test_full_text_search_TC_ID_C617020(selenium, base_url, variables):
    """Searching an add-on's complete name opens AMO results with that add-on
    on top, and every listed result is compatible with this Firefox."""
    full_name = variables['search_term']  # 'Flagfox' on stage
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    page.open_category('extension')
    page.type_in_search_box(full_name)
    handles = selenium.window_handles
    page.submit_search_with_enter()
    _open_amo_search_results(selenium, base_url, handles)

    results = _read_results(selenium)
    assert results, 'No search results listed'
    assert results[0]['name'] == full_name, (
        f"{full_name!r} is not the top result: {[r['name'] for r in results][:5]}"
    )

    # Only results compatible with this Firefox are listed: check each result's
    # current version against the AMO API.
    major = _firefox_major_version(selenium)
    incompatible = []
    for result in results:
        slug = result['slug']
        data = requests.get(f'{base_url}/api/v5/addons/addon/{slug}/', timeout=30).json()
        compat = (data.get('current_version') or {}).get('compatibility', {}).get('firefox')
        if not compat:
            incompatible.append((slug, 'no Firefox compatibility'))
            continue
        low = int(compat['min'].split('.')[0])
        high = compat['max']
        if low > major or (high != '*' and int(high.split('.')[0]) < major):
            incompatible.append((slug, f"{compat['min']}–{high}"))
    assert not incompatible, f'Results not compatible with Firefox {major}: {incompatible}'


@pytest.mark.webext
@pytest.mark.xfail(reason=SEARCH_MAXLENGTH_BUG, raises=AssertionError)
def test_search_input_stops_at_100_characters_TC_ID_C617021(selenium, base_url):
    """Step 2, first half: the search box stops receiving characters at 100.
    Types 150 characters with real key events and expects 100."""
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    page.open_category('extension')
    page.type_in_search_box(''.join(random.choices(string.ascii_lowercase, k=150)))
    state = page.search_state
    assert len(state['input_value']) == 100, (
        f"The search box accepted {len(state['input_value'])} characters"
    )


@pytest.mark.webext
def test_search_input_edit_and_submit_100_characters_TC_ID_C617021(selenium, base_url):
    """Step 2, second half, and step 3: a 100-character query can be edited
    (delete / change characters), and submitting it opens AMO search results
    in a new tab with that query."""
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    page.open_category('extension')
    text = ''.join(random.choices(string.ascii_lowercase, k=100))
    page.type_in_search_box(text)
    assert page.search_state['value'] == text

    # The user is able to delete or change the characters entered
    page.press_keys(Keys.BACKSPACE * 3)
    assert page.search_state['value'] == text[:-3]
    page.press_keys('xyz')
    text = text[:-3] + 'xyz'
    assert page.search_state['value'] == text

    # Step 3 — Enter opens AMO search results for the query in a new tab
    start_recording_requests(selenium, AMO_SEARCH_PATH)
    handles = selenium.window_handles
    page.submit_search_with_enter()
    amo = _open_amo_search_results(selenium, base_url, handles)
    assert _sent_search_params(selenium).get('q') == text
    assert amo.find_element(*amo._search_box_locator).get_attribute('value') == text
    _, header = _result_count(amo)  # "0 results found for …" is fine ("if any")
    assert text in header, header


# -------- C617024: navigation from "Manage Extension" ----------------------


@pytest.mark.webext
@pytest.mark.unsigned_addons
def test_navigation_from_manage_extension_TC_ID_C617024(selenium, base_url, tmp_path):
    addon_id = 'c617024@amo-tests.mozilla.org'
    name = 'Navigation C617024'
    # Start on a real page: Firefox reuses an empty about:blank tab for
    # about:addons instead of opening a new one.
    selenium.get('about:robots')
    start_tab = selenium.current_window_handle
    _install_toolbar_extension(selenium, base_url, tmp_path, addon_id, name)
    toolbar = Toolbar(selenium, base_url)

    def manage_extension_from_toolbar():
        """Step 1: right-click the extension's toolbar button → Manage
        Extension. about:addons opens (in a new tab when it is not open yet)
        on the extension's detail page."""
        handles = selenium.window_handles
        toolbar.open_extension_button_context_menu(addon_id)
        toolbar.click_toolbar_context_manage_extension()
        if not any(
            'about:addons' in (selenium.switch_to.window(h) or selenium.current_url)
            for h in handles
        ):
            _switch_to_new_tab(selenium, handles)
        page = AboutAddons(selenium, base_url).wait_for_page_to_load()
        return page.wait_for_detail(addon_id)

    def close_addons_manager():
        selenium.close()
        selenium.switch_to.window(start_tab)

    # Step 1, about:addons not open yet — Manage Extension launches it in a
    # new tab on the extension's detail page
    handles_before = selenium.window_handles
    page = manage_extension_from_toolbar()
    assert len(selenium.window_handles) == len(handles_before) + 1
    assert page.current_view[0] == 'detail'
    # (Firefox disables Back on a detail page that about:addons was opened
    # on directly — there is no previous view to go back to — so step 2 is
    # run from the other step-1 situation below.)

    # Step 1, about:addons already open (on Extensions) — Manage Extension
    # switches to it and shows the detail page in the same tab
    page.open_category('extension')
    addons_tab = selenium.current_window_handle
    selenium.switch_to.window(start_tab)
    handles_before = selenium.window_handles
    page = manage_extension_from_toolbar()
    assert selenium.current_window_handle == addons_tab
    assert len(selenium.window_handles) == len(handles_before)

    # Step 2a — Back (click) returns to the Extensions page
    page.click_back_button()
    WebDriverWait(selenium, 10).until(
        lambda _: page.current_view == ('list', 'extension'),
        message=f'Back did not return to Extensions: {page.current_view}',
    )
    # Step 2b — the same with keyboard Tab + Enter
    selenium.switch_to.window(start_tab)
    page = manage_extension_from_toolbar()
    page.activate_back_button_with_keyboard()
    WebDriverWait(selenium, 10).until(
        lambda _: page.current_view == ('list', 'extension'),
        message=f'Keyboard Back did not return to Extensions: {page.current_view}',
    )

    # Step 3 — close, repeat step 1, then go through the panels
    close_addons_manager()
    page = manage_extension_from_toolbar()
    for view, expected_view in (
        ('discover', 'discover'),
        ('extension', 'list'),
        ('theme', 'list'),
        ('plugin', 'list'),
    ):
        page.open_category(view)
        assert page.current_view == (expected_view, view), page.current_view
        if view != 'discover':
            assert page.page_heading, f'{view} panel has no heading'

    # Step 4 — close, repeat step 1, then Settings and Add-ons Support
    close_addons_manager()
    page = manage_extension_from_toolbar()
    addons_tab = selenium.current_window_handle
    handles = selenium.window_handles
    page.click_settings_button()
    _switch_to_new_tab(selenium, handles)
    WebDriverWait(selenium, 10).until(
        EC.url_contains('about:preferences'),
        message=f'Settings did not open about:preferences: {selenium.current_url}',
    )
    selenium.close()
    selenium.switch_to.window(addons_tab)
    handles = selenium.window_handles
    page.click_support_button()
    _switch_to_new_tab(selenium, handles)
    WebDriverWait(selenium, 30).until(
        EC.url_contains('install-and-manage-add-ons'),
        message=f'Add-ons Support did not open the SUMO page: {selenium.current_url}',
    )
    assert selenium.current_url.startswith('https://support.mozilla.org/')


# -------- C617025: install / uninstall in fullscreen ------------------------


def _accept_install(selenium, firefox, firefox_notifications, theme=False):
    accept_popup_notification(
        selenium,
        firefox.browser.wait_for_notification(firefox_notifications.AddOnInstallConfirmation),
    )
    if not theme:
        accept_popup_notification(
            selenium,
            firefox.browser.wait_for_notification(firefox_notifications.AddOnInstallComplete),
        )


def _user_addons(selenium, addon_type):
    """IDs of installed, non-built-in add-ons of ``addon_type``."""
    with selenium.context(selenium.CONTEXT_CHROME):
        return selenium.execute_async_script(
            """
            const [type, cb] = arguments;
            const { AddonManager } = ChromeUtils.importESModule(
                'resource://gre/modules/AddonManager.sys.mjs');
            AddonManager.getAddonsByTypes([type]).then(list => cb(
                list.filter(a => !a.isBuiltin && !a.temporarilyInstalled)
                    .map(a => ({ id: a.id, active: a.isActive }))));
            """,
            addon_type,
        )


def _is_fullscreen(selenium):
    with selenium.context(selenium.CONTEXT_CHROME):
        return selenium.execute_script('return window.fullScreen;')


def _remove_addon_from_list(selenium, base_url, view, expected_id):
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    page.open_category(view)
    page.click_more_options_for(expected_id)
    page.click_more_options_remove_addon()
    WebDriverWait(selenium, 10).until(EC.alert_is_present())
    selenium.switch_to.alert.accept()
    # The removal stays pending (with Undo) until the page is left
    selenium.get('about:addons')
    AboutAddons(selenium, base_url).wait_for_page_to_load()
    addon_type = 'extension' if view == 'extension' else 'theme'
    assert _eventually(
        lambda: expected_id not in [a['id'] for a in _user_addons(selenium, addon_type)],
        timeout=10,
    ), f'{expected_id} was not removed'


def _install_card_and_get_id(selenium, card, addon_type, firefox, firefox_notifications):
    before = {a['id'] for a in _user_addons(selenium, addon_type)}
    card.install_button.click()
    _accept_install(selenium, firefox, firefox_notifications, theme=addon_type == 'theme')
    if len(selenium.window_handles) > 1:
        selenium.switch_to.window(selenium.window_handles[0])
    new = _eventually(
        lambda: [a for a in _user_addons(selenium, addon_type) if a['id'] not in before],
        timeout=15,
    )
    assert new, f'The {addon_type} was not installed'
    return new[0]['id']


@pytest.mark.webext
def test_install_uninstall_in_fullscreen_TC_ID_C617025(
    selenium, base_url, firefox, firefox_notifications
):
    selenium.get('about:blank')
    with selenium.context(selenium.CONTEXT_CHROME):
        selenium.execute_script('window.fullScreen = true;')
    assert _eventually(lambda: _is_fullscreen(selenium)), 'Browser did not enter fullscreen'

    # Step 1 — open the Add-ons Manager with its keyboard shortcut; it opens on
    # Recommendations (the last section used, in a new profile)
    modifiers, key = chrome_key_chord(selenium, 'key_openAddons')
    send_chord_in_chrome(selenium, modifiers, key)
    WebDriverWait(selenium, 10).until(
        lambda d: any(
            'about:addons' in (d.switch_to.window(h) or d.current_url) for h in d.window_handles
        ),
        message=f'{describe_chord(modifiers, key)} did not open about:addons',
    )
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    assert page.current_view[0] == 'discover', page.current_view

    # Step 2 — install and uninstall an extension and a theme from Recommendations
    cards = page.addon_cards_items
    extension = next((c for c in cards if c.is_extension_card()), None)
    theme = next((c for c in cards if not c.is_extension_card()), None)
    if extension is None or theme is None:
        pytest.skip('Recommendations feed returned no extension or no theme this run')
    ext_id = _install_card_and_get_id(selenium, extension, 'extension', firefox, firefox_notifications)
    _remove_addon_from_list(selenium, base_url, 'extension', ext_id)
    page = AboutAddons(selenium, base_url)
    page.open_category('discover')
    theme = next(c for c in page.addon_cards_items if not c.is_extension_card())
    theme_id = _install_card_and_get_id(selenium, theme, 'theme', firefox, firefox_notifications)
    _remove_addon_from_list(selenium, base_url, 'theme', theme_id)
    assert _is_fullscreen(selenium), 'Browser left fullscreen during step 2'

    # Steps 3–4 — Extensions: install a recommended extension, then remove it
    page = AboutAddons(selenium, base_url)
    page.open_category('extension')
    card = next(c for c in page.recommended_cards('extensions') if c.is_extension_card())
    ext_id = _install_card_and_get_id(selenium, card, 'extension', firefox, firefox_notifications)
    _remove_addon_from_list(selenium, base_url, 'extension', ext_id)

    # Steps 5–6 — Themes: install a recommended theme (applied), then remove it
    page = AboutAddons(selenium, base_url)
    page.open_category('theme')
    card = page.recommended_cards('themes')[0]
    theme_id = _install_card_and_get_id(selenium, card, 'theme', firefox, firefox_notifications)
    assert any(
        a['id'] == theme_id and a['active'] for a in _user_addons(selenium, 'theme')
    ), 'The installed theme was not applied'
    _remove_addon_from_list(selenium, base_url, 'theme', theme_id)
    assert _is_fullscreen(selenium), 'Browser left fullscreen during steps 3–6'


# -------- C617026: search bar focus shortcuts -------------------------------


@pytest.mark.webext
@pytest.mark.xfail(reason=KEYBOARD_SHORTCUTS_REMOVED, raises=AssertionError)
def test_search_bar_focus_shortcuts_TC_ID_C617026(selenium, base_url):
    # Step 1 — about:addons opens
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    # Step 2 — Ctrl/Cmd+F moves focus to the search bar
    page.focus_away_from_search()
    send_chord(selenium, [primary_modifier()], 'f')
    assert _eventually(lambda: page.search_state['focused']), (
        'Ctrl/Cmd+F did not focus the search bar'
    )
    # Step 3 — type, move focus elsewhere, press "/": focus returns to the
    # search bar with the caret right after the text
    page.press_keys('text')
    page.focus_away_from_search()
    page.press_keys('/')
    assert _eventually(lambda: page.search_state['focused']), '"/" did not focus the search bar'
    state = page.search_state
    assert state['value'] == 'text', state
    assert state['selection_start'] == len('text'), state


# -------- C617046–C617049: detail-page keyboard shortcuts --------------------


def _open_detail_via_hamburger(selenium, base_url, addon_id):
    """Steps 1–4 of C617046/C617047: hamburger → Add-ons → Extensions → the
    extension's detail page."""
    toolbar = Toolbar(selenium, base_url)
    toolbar.click_panel_ui_menu()
    page = toolbar.click_panel_ui_extensions_and_themes()
    page.open_category('extension')
    return page.open_addon_detail(addon_id)


def _open_detail_in_private_window(selenium, base_url, addon_id):
    """Steps 1–5 of C617048/C617049: hamburger → New Private Window →
    about:addons → Extensions → the extension's detail page."""
    selenium.switch_to.window(Toolbar(selenium, base_url).open_new_private_window())
    with selenium.context(selenium.CONTEXT_CHROME):
        assert selenium.execute_script(
            "return PrivateBrowsingUtils.isWindowPrivate(window);"
        ), 'The new window is not a private window'
    selenium.get('about:addons')
    page = AboutAddons(selenium, base_url).wait_for_page_to_load()
    page.open_category('extension')
    return page.open_addon_detail(addon_id)


def _assert_disable_enable_shortcuts(selenium, base_url, page, addon_id, name):
    toolbar = Toolbar(selenium, base_url)
    # Alt+Shift+D: "(disabled)" next to the name, extension inactive and its
    # toolbar button gone
    send_chord(selenium, [Keys.ALT, Keys.SHIFT], 'd')
    assert _eventually(lambda: '(disabled)' in (page.addon_name_text(addon_id) or '')), (
        f'Alt+Shift+D did not disable the extension: name is {page.addon_name_text(addon_id)!r}'
    )
    assert not get_installed_addon(selenium, addon_id)['isActive']
    assert not toolbar.is_extension_button_on_toolbar(addon_id)
    # Alt+Shift+E: back to enabled
    send_chord(selenium, [Keys.ALT, Keys.SHIFT], 'e')
    assert _eventually(lambda: page.addon_name_text(addon_id) == name), (
        f'Alt+Shift+E did not enable the extension: name is {page.addon_name_text(addon_id)!r}'
    )
    assert get_installed_addon(selenium, addon_id)['isActive']
    assert toolbar.is_extension_button_on_toolbar(addon_id)


def _assert_remove_shortcut(selenium, page, addon_id):
    # Alt+Shift+R: removed, back on "Manage Your Extensions"
    send_chord(selenium, [Keys.ALT, Keys.SHIFT], 'r')
    assert _eventually(lambda: get_installed_addon(selenium, addon_id) is None), (
        'Alt+Shift+R did not remove the extension'
    )
    assert page.current_view == ('list', 'extension'), page.current_view
    assert page.page_heading == 'Manage Your Extensions', page.page_heading


@pytest.mark.webext
@pytest.mark.unsigned_addons
@pytest.mark.xfail(reason=KEYBOARD_SHORTCUTS_REMOVED, raises=AssertionError)
def test_detail_page_enable_disable_shortcuts_TC_ID_C617046(selenium, base_url, tmp_path):
    addon_id, name = 'c617046@amo-tests.mozilla.org', 'Shortcuts C617046'
    selenium.get('about:blank')
    _install_toolbar_extension(selenium, base_url, tmp_path, addon_id, name)
    page = _open_detail_via_hamburger(selenium, base_url, addon_id)
    _assert_disable_enable_shortcuts(selenium, base_url, page, addon_id, name)


@pytest.mark.webext
@pytest.mark.unsigned_addons
@pytest.mark.xfail(reason=KEYBOARD_SHORTCUTS_REMOVED, raises=AssertionError)
def test_detail_page_remove_shortcut_TC_ID_C617047(selenium, base_url, tmp_path):
    addon_id, name = 'c617047@amo-tests.mozilla.org', 'Shortcuts C617047'
    selenium.get('about:blank')
    _install_toolbar_extension(selenium, base_url, tmp_path, addon_id, name)
    page = _open_detail_via_hamburger(selenium, base_url, addon_id)
    _assert_remove_shortcut(selenium, page, addon_id)


@pytest.mark.webext
@pytest.mark.unsigned_addons
@pytest.mark.xfail(reason=KEYBOARD_SHORTCUTS_REMOVED, raises=AssertionError)
def test_detail_page_enable_disable_shortcuts_private_TC_ID_C617048(
    selenium, base_url, tmp_path
):
    addon_id, name = 'c617048@amo-tests.mozilla.org', 'Shortcuts C617048'
    selenium.get('about:blank')
    # Allowed in private windows, so it is "visible in the browser" there
    _install_toolbar_extension(
        selenium, base_url, tmp_path, addon_id, name, allow_private=True
    )
    page = _open_detail_in_private_window(selenium, base_url, addon_id)
    _assert_disable_enable_shortcuts(selenium, base_url, page, addon_id, name)


@pytest.mark.webext
@pytest.mark.unsigned_addons
@pytest.mark.xfail(reason=KEYBOARD_SHORTCUTS_REMOVED, raises=AssertionError)
def test_detail_page_remove_shortcut_private_TC_ID_C617049(selenium, base_url, tmp_path):
    addon_id, name = 'c617049@amo-tests.mozilla.org', 'Shortcuts C617049'
    selenium.get('about:blank')
    _install_toolbar_extension(
        selenium, base_url, tmp_path, addon_id, name, allow_private=True
    )
    page = _open_detail_in_private_window(selenium, base_url, addon_id)
    _assert_remove_shortcut(selenium, page, addon_id)
