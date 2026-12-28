"""Programmatic add-on install helpers for webext tests.

The standard AMO "Add to Firefox" button is only present on the latest
version card. Older versions only expose a plain download link, which
Firefox treats as a file save rather than an install. To exercise the
update flow we need a way to start the install of an arbitrary version
*through the same chrome path* the UI uses — which is what
``AddonManager.installAddonFromAOM`` does. This helper triggers it from
Marionette's chrome context, leaving the standard install confirmation
door-hanger for foxpuppet to drive.
"""


def install_from_xpi_url(driver, xpi_url):
    """Kick off a Firefox add-on install for ``xpi_url`` and return when
    the install permission door-hanger is showing.

    The caller is expected to accept (or cancel) the door-hanger using
    foxpuppet's ``firefox.browser.wait_for_notification`` API.

    Returns the chrome-side result string for diagnostics
    (``installAddonFromAOM called`` on the happy path).
    """
    return driver.execute_async_script(
        """
        const callback = arguments[arguments.length - 1];
        const url = arguments[0];
        (async () => {
            try {
                const { AddonManager } = ChromeUtils.importESModule(
                    "resource://gre/modules/AddonManager.sys.mjs"
                );
                const win = Services.wm.getMostRecentWindow('navigator:browser');
                const install = await AddonManager.getInstallForURL(url, {
                    triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(),
                });
                if (!install) { callback('no install returned'); return; }
                AddonManager.installAddonFromAOM(
                    win.gBrowser.selectedBrowser,
                    Services.io.newURI(url),
                    install
                );
                callback('installAddonFromAOM called');
            } catch (e) {
                callback('error: ' + e.message);
            }
        })();
        """,
        xpi_url,
    )


def accept_popup_notification(driver, notification, button="primary"):
    """Click a FoxPuppet popup-notification door-hanger button via JS.

    Firefox Nightly 153+ renders the popup-notification buttons as
    ``<moz-button>`` custom elements. FoxPuppet's ``.install()`` /
    ``.close()`` / ``.allow()`` methods call Marionette's native
    ``WebElement.click()``, which first tries to scroll the element into
    view and throws ``ElementNotInteractableException: Element <moz-button
    ...> could not be scrolled into view`` on the moz-button shadow DOM
    (reproduces on Linux CI and on macOS with Nightly 154+).

    A JS ``.click()`` bypasses Marionette's scroll-into-view. The real
    command handler lives on the inner shadow ``<button>``, so we click that
    when present and fall back to the host element otherwise.

    ``button`` selects which door-hanger button to press: ``"primary"``
    (accept/install), ``"secondary"`` (cancel) or ``"close"``.
    """
    finder = {
        "primary": notification.find_primary_button,
        "secondary": notification.find_secondary_button,
        "close": notification.find_close_button,
    }[button]
    with driver.context(driver.CONTEXT_CHROME):
        host = finder()
        driver.execute_script(
            """
            const host = arguments[0];
            const inner = host.shadowRoot && host.shadowRoot.querySelector('button');
            (inner || host).click();
            """,
            host,
        )


def install_older_version_via_chrome(driver, xpi_url):
    """Switch into chrome context and call :func:`install_from_xpi_url`.

    The chrome-context switch is what makes the call reach Firefox's
    command system — see ``scripts.kbd`` for the same trick applied to
    chrome-level keyboard shortcuts.
    """
    with driver.context(driver.CONTEXT_CHROME):
        return install_from_xpi_url(driver, xpi_url)


def install_xpi_file_via_chrome(driver, xpi_path):
    """Start a normal (non-temporary) install of a local XPI file.

    Unlike ``selenium.install_addon(..., temporary=True)``, this goes through
    the same path as a user install, so the permission door-hanger is shown.
    Returns with that door-hanger open. Unsigned XPIs need the
    ``unsigned_addons`` marker.
    """
    from pathlib import Path

    return install_older_version_via_chrome(driver, Path(xpi_path).resolve().as_uri())


def get_installed_addon(driver, addon_id):
    """Return ``{'id', 'name', 'isActive'}`` for an installed add-on, or
    ``None`` if Firefox does not have it installed."""
    with driver.context(driver.CONTEXT_CHROME):
        return driver.execute_async_script(
            """
            const callback = arguments[arguments.length - 1];
            const { AddonManager } = ChromeUtils.importESModule(
                "resource://gre/modules/AddonManager.sys.mjs"
            );
            AddonManager.getAddonByID(arguments[0]).then(
                a => callback(a ? { id: a.id, name: a.name, isActive: a.isActive } : null),
                e => callback(null)
            );
            """,
            addon_id,
        )


def get_extension_url(driver, addon_id, path):
    """Return the ``moz-extension://<uuid>/<path>`` URL of an installed,
    running extension (the uuid is random per profile)."""
    with driver.context(driver.CONTEXT_CHROME):
        return driver.execute_script(
            "return WebExtensionPolicy.getByID(arguments[0]).getURL(arguments[1]);",
            addon_id,
            path,
        )
