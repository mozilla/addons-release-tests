""" This file contains fixtures in order for the tests to run
    Example of fixtures used:
    - firefox_options: in which we customize the configuration
    - selenium: which sets up basic things for the browser"""

import os

import json
import zipfile

from io import IOBase

import pytest
import requests

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support.wait import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from pages.desktop.frontend.home import Home
from pages.desktop.frontend.login import Login
from pages.desktop.developers.devhub_home import DevHubHome

# Window resolutions
DESKTOP = (1920, 1080)


class RetryableService(Service):
    """A geckodriver Service that can be started more than once.

    pytest-selenium retries `driver_class(**driver_kwargs)` up to
    `max_driver_init_attempts` times, reusing the *same* Service instance.
    Selenium's `Service.stop()` closes `log_output`, so the second attempt
    passes an already closed file to `subprocess.Popen` and blows up with
    `ValueError: I/O operation on closed file` - which then masks the real
    reason the first attempt failed. Reopen the log before each start."""

    def start(self):
        log_output = self.log_output
        if isinstance(log_output, IOBase) and log_output.closed:
            self.log_output = open(log_output.name, "a+", encoding="utf-8")
        super().start()


@pytest.fixture
def firefox_service(driver_path, driver_args, driver_log):
    """Overrides pytest-selenium's fixture to add `--allow-system-access` and to
    use a retry-safe Service.

    `--allow-system-access` is what enables `selenium.context(CONTEXT_CHROME)`,
    which the install/webext tests rely on to drive browser chrome. It used to
    be set as a Firefox argument (`-remote-allow-system-access`) through
    capabilities, but geckodriver 0.37 rejects that with
    `InvalidArgumentException: Argument --remote-allow-system-access can't be
    set via capabilities` and exposes it as a geckodriver flag instead.

    Note the copy of `driver_args`: pytest-selenium's `driver_kwargs` builds the
    Chrome/Edge/IE services too, and a Chromium `Service` appends its own
    `--log-path=...` to whatever list it is handed. Sharing one list would leak
    that flag into geckodriver's command line, which then exits with status 64."""
    service_args = list(driver_args or []) + ["--allow-system-access"]
    return RetryableService(
        executable_path=driver_path, service_args=service_args, log_output=driver_log
    )


@pytest.fixture(scope="session")
def waf_bypass_addon(tmp_path_factory, variables):
    header_value = os.environ.get(variables["FXA_CI_HEADER"], "")

    addon_dir = tmp_path_factory.mktemp("waf_bypass_addon")

    # Note: this addon's webRequest listener is gated by Firefox's
    # `extensions.webextensions.restrictedDomains` pref. Mozilla domains like
    # `accounts.firefox.com` and `addons.mozilla.org` are on that list by
    # default, which is why the listener fires on dev (FxA stage at
    # `accounts.stage.mozaws.net`, not restricted) but not on stage
    # (FxA prod at `accounts.firefox.com`, restricted). The `firefox_options`
    # fixture clears that pref for non-prod runs so this addon can apply the
    # header on `accounts.firefox.com`.
    manifest = {
        "manifest_version": 2,
        "name": "WAF Bypass Header",
        "version": "1.0",
        "browser_specific_settings": {
            "gecko": {
                "id": "waf-bypass@amo-tests.mozilla.org",
            },
        },
        "permissions": [
            "webRequest",
            "webRequestBlocking",
            "<all_urls>",
        ],
        "background": {
            "scripts": ["background.js"],
            "persistent": True,
        },
    }

    background_js = f"""
const HEADER_NAME = "fxa-ci";
const HEADER_VALUE = "{header_value}";

if (HEADER_VALUE) {{
  browser.webRequest.onBeforeSendHeaders.addListener(
    function(details) {{
      const headers = details.requestHeaders.filter(
        (h) => h.name.toLowerCase() !== HEADER_NAME
      );
      headers.push({{ name: HEADER_NAME, value: HEADER_VALUE }});
      return {{ requestHeaders: headers }};
    }},
    {{ urls: ["<all_urls>"] }},
    ["blocking", "requestHeaders"]
  );
}}
"""

    (addon_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (addon_dir / "background.js").write_text(background_js, encoding="utf-8")

    addon_zip = addon_dir / "waf_bypass_addon.zip"

    with zipfile.ZipFile(addon_zip, "w") as zip_file:
        zip_file.write(addon_dir / "manifest.json", "manifest.json")
        zip_file.write(addon_dir / "background.js", "background.js")

    return str(addon_zip)


@pytest.fixture(scope="session")
def base_url(base_url, variables):
    """ Returns the base url depending on the environment used"""
    return variables["base_url"]


@pytest.fixture(scope="session")
def sensitive_url(request, base_url):
    """Override sensitive url check"""
    return False


@pytest.fixture
def firefox_options(firefox_options, base_url, variables, request):
    """Firefox options.

    These options configure firefox to allow for addon installation,
    as well as allowing it to run headless.

    'extensions.install.requireBuiltInCerts', False: This allows extensions to
        be installed with a self-signed certificate.
    'xpinstall.signatures.required', True (dev/stage): only signed add-ons
        (dev-root signed, see 'xpinstall.signatures.dev-root') can be
        installed permanently. Tests marked `unsigned_addons` flip this to
        False so they can install add-ons built on the fly.
    'extensions.webapi.testing', True: This is needed for whitelisting
        mozAddonManager
    '-foreground': Firefox will run in the foreground with priority
    '-headless': Firefox will run headless

    """
    user_agent = os.environ.get("CUSTOM_USER_AGENT")
    if user_agent:
        # Use a custom user-agent if one is provided in the environment, which
        # allows the test to be identified as such where necessary.
        firefox_options.set_preference("general.useragent.override", user_agent)
    # for prod installation tests, we do not need to set special prefs, so we
    # separate the browser set-up based on the AMO environments
    if base_url == "https://addons.mozilla.org":
        firefox_options.add_argument("-foreground")
        firefox_options.log.level = "trace"
        # Clear the WebExtensions restricted-domain list so the waf_bypass_addon
        # can attach its `webRequest` listener to Mozilla domains that are
        # restricted by default. Without this, prod runs hit the FxA captcha
        # on `accounts.firefox.com` because the addon's listener is silently
        # skipped on restricted domains.
        firefox_options.set_preference("extensions.webextensions.restrictedDomains", "")
        # Since Firefox 164, accounts.firefox.com is blocked by a separate
        # "fxa" extension guard rather than restrictedDomains; clear it too.
        firefox_options.set_preference("extensions.guards.fxa", "")
        firefox_options.set_preference(
            "extensions.getAddons.discovery.api_url",
            variables["extensions_getAddons_discovery_api_url"],
        )
        firefox_options.set_preference("extensions.getAddons.cache.enabled", True)
        firefox_options.set_preference(
            "extensions.getAddons.get.url",
            variables["extensions_getAddons_get_url"],
        )
        firefox_options.set_preference(
            "extensions.update.url",
            variables["extensions_update_url"]
        )
        firefox_options.set_preference(
            "extensions.update.background.url",
            variables["extensions_update_background_url"]
        )
    else:
        # dev/stage tests require Firefox Nightly (signed addons use dev-root
        # certs that release Firefox treats as corrupt). Without explicit
        # binary_location, selenium picks the first Firefox on PATH which on
        # CI's cimg/python:3.14-browsers image is the pre-installed release.
        if os.path.exists("/Applications/Firefox Nightly.app/Contents/MacOS/firefox"):
            firefox_options.binary_location = "/Applications/Firefox Nightly.app/Contents/MacOS/firefox"
        elif os.path.exists(r"C:\Program Files\Firefox Nightly\firefox.exe"):
            firefox_options.binary_location = r"C:\Program Files\Firefox Nightly\firefox.exe"
        elif os.path.exists("/usr/bin/firefox-nightly"):
            firefox_options.binary_location = "/usr/bin/firefox-nightly"
        firefox_options.set_preference("extensions.install.requireBuiltInCerts", False)
        # Tests marked `unsigned_addons` install add-ons built on the fly
        # through the normal install flow, so they need the permission
        # prompt (a temporary install skips it). The prompt's content does
        # not depend on signing, but unsigned installs add an extra
        # "unverified extension" warning line.
        unsigned_addons = request.node.get_closest_marker("unsigned_addons") is not None
        firefox_options.set_preference("xpinstall.signatures.required", not unsigned_addons)
        firefox_options.set_preference(
            "extensions.langpacks.signatures.required", not unsigned_addons
        )
        firefox_options.set_preference("xpinstall.signatures.dev-root", True)
        firefox_options.set_preference("extensions.webapi.testing", True)
        firefox_options.set_preference("ui.popup.disable_autohide", True)
        firefox_options.set_preference("devtools.console.stdout.content", True)
        # Clear the WebExtensions restricted-domain list so the waf_bypass_addon
        # can attach its `webRequest` listener to Mozilla domains that are
        # restricted by default. Without this, stage runs hit the FxA captcha
        # on `accounts.firefox.com` because the addon's listener is silently
        # skipped on restricted domains.
        firefox_options.set_preference("extensions.webextensions.restrictedDomains", "")
        # Since Firefox 164, accounts.firefox.com is blocked by a separate
        # "fxa" extension guard rather than restrictedDomains; clear it too.
        firefox_options.set_preference("extensions.guards.fxa", "")
        firefox_options.set_preference(
            "extensions.getAddons.discovery.api_url",
            variables["extensions_getAddons_discovery_api_url"],
        )
        
        firefox_options.set_preference(
            "extensions.getAddons.get.url",
            variables["extensions_getAddons_get_url"],
        )
        firefox_options.set_preference(
            "extensions.update.url", variables["extensions_update_url"]
        )
        if os.environ.get("MOZ_HEADLESS"):
            firefox_options.add_argument("-headless")
        firefox_options.log.level = "trace"
    # Marionette's recommended prefs replace the about:addons search URL with
    # a dummy ("http://%(server)s/extensions-dummy/repositoryBrowseURL") that
    # is not a valid URL, so searching from about:addons threw a TypeError and
    # never opened AMO. Point it at the AMO instance under test, in the format
    # Firefox ships with (q, platform and appver are filled in by Firefox).
    firefox_options.set_preference(
        "extensions.getAddons.search.browseURL",
        f"{base_url}/%LOCALE%/firefox/search?q=%TERMS%&platform=%OS%&appver=%VERSION%",
    )
    return firefox_options


@pytest.fixture
def firefox_notifications(notifications):
    return notifications


@pytest.fixture(
    scope="function",
    params=[DESKTOP],
    ids=["Desktop"],
)
def selenium(selenium, base_url, session_auth, request, waf_bypass_addon):
    """Fixture to set a custom resolution for tests running on Desktop
    and handle browser sessions when needed"""
    selenium.install_addon(waf_bypass_addon, temporary=True)
    selenium.set_window_size(*request.param)
    # establishing actions  based on markers
    create_session = request.node.get_closest_marker("create_session")
    login = request.node.get_closest_marker("login")
    clear_session = request.node.get_closest_marker("clear_session")
    # this is used when we want to open an AMO page with a sessionid
    # cookie (i.e. a logged-in user) already set
    if create_session:
        # need to set the url context if we want to apply a cookie
        # in order to avoid InvalidCookieDomainException error
        selenium.get(base_url)
        # set the sessionid cookie
        selenium.add_cookie(
            {
                "name": "sessionid",
                "value": session_auth,
            }
        )
    # this is used when we want to start the browser with a normal login
    # mostly used for the scope of getting the session cookie and storing it for later use
    if login:
        home = Home(selenium, base_url).open().wait_for_page_to_load()
        home.header.click_login()
        home.wait.until(
            EC.visibility_of_element_located((By.NAME, "email")),
            message=f"FxA email input field was not displayed in {selenium.current_url}",
        )
        user = login.args[0]
        Login(selenium, base_url).account(user)
        home.wait.until(
            EC.url_contains("addons"),
            message=f"AMO could not be loaded in {selenium.current_url}",
        )
        session_cookie = selenium.get_cookie("sessionid")
        with open(user + ".txt", "w") as file:
            file.write(session_cookie["value"])
    yield selenium

    # delete the user session and files created for a test suite;
    # this is normally used in the last test of a suite to handle the clean-up part
    if clear_session:
        # clear session by calling the DELETE session API
        delete_session = requests.delete(
            url=f"{base_url}/api/v5/accounts/session/",
            headers={"Authorization": f"Session {session_auth}"},
        )
        assert (
            delete_session.status_code == 200
        ), f"Actual status code was {delete_session.status_code}"
        # test that session was invalidated correctly accessing the account with the deleted session
        get_user = requests.get(
            url=f"{base_url}/api/v5/accounts/profile/",
            headers={"Authorization": f"Session {session_auth}"},
        )
        assert (
            get_user.status_code == 401
        ), f"Actual status code was {get_user.status_code}"
        assert (
            "Valid user session not found matching the provided session key."
            in get_user.text
        ), f"Actual response message was {get_user.text}"
        user_file = create_session.args[0]
        if os.path.exists(f"{user_file}.txt"):
            os.remove(f"{user_file}.txt")
        else:
            # fail if the file does not exist
            raise FileNotFoundError("The file does not exist")


@pytest.fixture(scope="function")
def session_auth(request):
    """Fixture that reads and returns the sessionid cookie; to be used as a
    standalone fixture for in API tests that require authentication and
    also complements the selenium fixture  when we want to start
    the browser with an active user session"""
    marker = request.node.get_closest_marker("create_session")
    # the user file is passed in the test as a marker argument
    if marker:
        user_file = marker.args[0]
        with open(f"{user_file}.txt", "r") as file:
            sessionid = str(file.read())
        return sessionid


@pytest.fixture
def wait(selenium):
    """A preset wait to be used in test methods. Removes the necessity to declare a
    WebDriverWait whenever we need to wait for certain conditions to happen in a test"""
    return WebDriverWait(
        selenium, 10, ignored_exceptions=StaleElementReferenceException
    )


@pytest.fixture
def delete_themes(selenium, base_url):
    """Use this fixture in devhub theme submission tests when we want to
    immediately delete the theme once the test has completed"""
    yield

    page = DevHubHome(selenium, base_url).open().wait_for_page_to_load()
    manage_addons = page.click_my_addons_header_link()
    manage_addons.click_on_my_themes()
    while len(manage_addons.addon_list) > 0:
        addon = manage_addons.addon_list[0]
        edit = addon.click_addon_name()
        manage = edit.click_manage_versions_link()
        delete = manage.delete_addon()
        delete.input_delete_confirmation_string()
        delete.confirm_delete_addon()
