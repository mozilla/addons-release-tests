"""Add-on permission door-hangers in Firefox's browser chrome.

One page object covers both prompts that share the
``#addon-webext-permissions-notification`` popup:

- the **install** prompt ("Add <name>?" / "Required permissions:" / Cancel, Add)
- the **optional permission request** prompt, triggered by
  ``browser.permissions.request()`` ("<name> requests additional settings" /
  "New permissions:" / Deny, Allow)

and the post-install "<name> was added." door-hanger that follows an install.

The prompt is read in one chrome-context script (:meth:`read`) instead of
element by element: list rows mix HTML ``<li>`` text with XUL
``<label value=...>``, and one script call avoids many context switches.
"""

from pypom import Page
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC


_READ_PROMPT_JS = """
const n = arguments[0];
const visible = el => !!el && !el.hidden && el.getBoundingClientRect().height > 0;
const text = el => el ? el.textContent.trim() : '';
const rows = id => [...n.querySelectorAll(`#${id} > li`)].map(li => {
    const label = li.querySelector(':scope > label');
    const domains = li.querySelector(':scope > ul.webext-perm-domains-list');
    return {
        text: label ? label.getAttribute('value') : text(li),
        domains: domains ? [...domains.children].map(text) : [],
        domains_scrollable_class: !!domains && domains.classList.contains('scrollable-domains-list'),
        domains_overflow: !!domains && domains.scrollHeight > domains.clientHeight,
        domains_border: domains ? getComputedStyle(domains).borderTopStyle : null,
        checkbox_label: (li.querySelector('moz-checkbox') || {getAttribute: () => null}).getAttribute('label'),
    };
});
const button = sel => {
    const b = n.querySelector(sel);
    return visible(b) ? b.getAttribute('label') : null;
};
return {
    header: text(n.querySelector('.popup-notification-description')),
    addon_name: text(n.querySelector('.popup-notification-description-name')),
    intro: visible(n.querySelector('#addon-webext-perm-intro'))
        ? text(n.querySelector('#addon-webext-perm-intro')) : null,
    required_title: visible(n.querySelector('#addon-webext-perm-title-required'))
        ? text(n.querySelector('#addon-webext-perm-title-required')) : null,
    required: visible(n.querySelector('#addon-webext-perm-list-required'))
        ? rows('addon-webext-perm-list-required') : [],
    optional_title: visible(n.querySelector('#addon-webext-perm-title-optional'))
        ? text(n.querySelector('#addon-webext-perm-title-optional')) : null,
    optional: visible(n.querySelector('#addon-webext-perm-list-optional'))
        ? rows('addon-webext-perm-list-optional') : [],
    learn_more_href: (() => {
        const l = n.querySelector('.popup-notification-learnmore-link');
        return visible(l) ? l.getAttribute('href') : null;
    })(),
    primary_button: button('.popup-notification-primary-button'),
    secondary_button: button('.popup-notification-secondary-button'),
};
"""

_CLICK_MOZ_BUTTON_JS = """
const host = arguments[0];
const inner = host.shadowRoot && host.shadowRoot.querySelector('button');
(inner || host).click();
"""


class PermissionPrompt(Page):
    _notification_locator = (By.ID, 'addon-webext-permissions-notification')
    _primary_button_locator = (
        By.CSS_SELECTOR,
        '#addon-webext-permissions-notification .popup-notification-primary-button',
    )
    _secondary_button_locator = (
        By.CSS_SELECTOR,
        '#addon-webext-permissions-notification .popup-notification-secondary-button',
    )
    _domains_list_locator = (
        By.CSS_SELECTOR,
        '#addon-webext-permissions-notification ul.webext-perm-domains-list',
    )
    _post_install_notification_locator = (By.ID, 'appMenu-addon-installed-notification')

    def wait_for_prompt(self):
        with self.driver.context(self.driver.CONTEXT_CHROME):
            self.wait.until(
                EC.visibility_of_element_located(self._notification_locator),
                message='The add-on permission prompt was not displayed',
            )
        return self

    def read(self):
        """Return the prompt contents as a dict (see ``_READ_PROMPT_JS``).

        ``required`` / ``optional`` are lists of rows in display order; each
        row has ``text``, ``domains`` (bulleted host list, empty when none),
        the domain list's scroll/border state and, for the private-browsing
        row, ``checkbox_label``.
        """
        with self.driver.context(self.driver.CONTEXT_CHROME):
            notification = self.find_element(*self._notification_locator)
            return self.driver.execute_script(_READ_PROMPT_JS, notification)

    def scroll_domains_list(self):
        """Scroll the domain list down; return ``(scrollTop before, after)``.

        Covers the scrolling the TestRail cases check with the mouse wheel or
        scrollbar. Those are native input events that Marionette cannot send
        to a popup, so this sets ``scrollTop`` directly.
        """
        with self.driver.context(self.driver.CONTEXT_CHROME):
            domains = self.find_element(*self._domains_list_locator)
            return tuple(
                self.driver.execute_script(
                    """
                    const ul = arguments[0];
                    const before = ul.scrollTop;
                    ul.scrollTop = ul.scrollHeight;
                    return [before, ul.scrollTop];
                    """,
                    domains,
                )
            )

    def click_primary(self):
        """Add (install prompt) / Allow (optional permission prompt)."""
        self._click(self._primary_button_locator)

    def click_secondary(self):
        """Cancel (install prompt) / Deny (optional permission prompt)."""
        self._click(self._secondary_button_locator)

    def _click(self, locator):
        # Door-hanger buttons are <moz-button> elements that Marionette's
        # native click cannot scroll into view, so click them through JS
        # (same reason as scripts.addon_install.accept_popup_notification).
        with self.driver.context(self.driver.CONTEXT_CHROME):
            self.driver.execute_script(_CLICK_MOZ_BUTTON_JS, self.find_element(*locator))

    def wait_for_post_install(self):
        """Wait for the "<name> was added." door-hanger and return
        ``{'header', 'text', 'has_private_browsing_checkbox'}``."""
        with self.driver.context(self.driver.CONTEXT_CHROME):
            self.wait.until(
                EC.visibility_of_element_located(self._post_install_notification_locator),
                message='The post-install notification was not displayed',
            )
            notification = self.find_element(*self._post_install_notification_locator)
            return self.driver.execute_script(
                """
                const n = arguments[0];
                const visible = el => !!el && !el.hidden && el.getBoundingClientRect().height > 0;
                const pb = [...n.querySelectorAll('checkbox, moz-checkbox')].filter(
                    c => visible(c) && /private/i.test(c.getAttribute('label') || ''));
                return {
                    header: n.querySelector('.popup-notification-description').textContent.trim(),
                    text: n.querySelector('popupnotificationcontent').textContent.trim(),
                    has_private_browsing_checkbox: pb.length > 0,
                };
                """,
                notification,
            )

    _private_browsing_checkbox_locator = (
        By.CSS_SELECTOR,
        '#addon-webext-permissions-notification li.webext-perm-privatebrowsing moz-checkbox',
    )

    def allow_private_browsing(self):
        """Tick "Allow extension to run in private windows" in the install
        prompt (before clicking Add)."""
        with self.driver.context(self.driver.CONTEXT_CHROME):
            checkbox = self.find_element(*self._private_browsing_checkbox_locator)
            self.driver.execute_script(
                """
                const box = arguments[0];
                if (!box.checked) {
                    const input = box.shadowRoot && box.shadowRoot.querySelector('input');
                    (input || box).click();
                }
                return box.checked;
                """,
                checkbox,
            )
            assert checkbox.get_property('checked'), 'Private-browsing checkbox did not tick'

    def dismiss_post_install(self):
        """Close the "<name> was added." door-hanger with its OK button, so it
        does not cover toolbar items (``ui.popup.disable_autohide`` keeps it
        open otherwise)."""
        self.wait_for_post_install()
        with self.driver.context(self.driver.CONTEXT_CHROME):
            ok = self.find_element(
                By.CSS_SELECTOR,
                '#appMenu-addon-installed-notification .popup-notification-primary-button',
            )
            self.driver.execute_script(_CLICK_MOZ_BUTTON_JS, ok)
            self.wait.until(
                lambda d: not d.find_element(
                    *self._post_install_notification_locator
                ).is_displayed(),
                message='Post-install notification did not close',
            )
