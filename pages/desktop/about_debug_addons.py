"""about:debugging ("This Firefox" runtime page) and the extension toolbox
that its Inspect button opens.

about:debugging is a React app whose ``qa-*`` class names are stable hooks
(they exist for Firefox's own tests). Extension cards are found by
extension ID rather than name, so a card can still be found after a reload
renames the extension.
"""

import re

from pypom import Page, Region
from selenium.common.exceptions import NoSuchElementException, StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC


class AboutDebug(Page):
    URL = 'about:debugging#/runtime/this-firefox'

    # The runtime heading is "<Firefox build name> (<version>)", e.g.
    # "Firefox Nightly (164.0a1)". It used to be a <label> containing
    # "Mozilla Firefox", which recent builds no longer render.
    _runtime_name_locator = (By.CSS_SELECTOR, 'h1.qa-runtime-name')
    _temporary_extensions_pane_locator = (By.ID, 'debug-target-pane-temporaryExtension')
    _temporary_extensions_title_locator = (
        By.XPATH,
        "//div[@id='debug-target-pane-temporaryExtension']/preceding-sibling::summary",
    )
    _load_temporary_addon_button_locator = (
        By.CSS_SELECTOR,
        '.qa-temporary-extension-install-button',
    )
    _temporary_extension_cards_locator = (
        By.CSS_SELECTOR,
        '#debug-target-pane-temporaryExtension .qa-debug-target-item',
    )

    def navigate(self):
        """Open about:debugging on the "This Firefox" runtime page.

        (pypom's ``open()`` prefixes the AMO ``base_url``, so it cannot be
        used for an about: page.)
        """
        self.driver.get(self.URL)
        return self.wait_for_page_to_load()

    def wait_for_page_to_load(self):
        self.wait.until(
            EC.visibility_of_element_located(self._runtime_name_locator),
            message='About Debug Page was not loaded',
        )
        self.wait.until(
            EC.visibility_of_element_located(self._load_temporary_addon_button_locator),
            message='The Temporary Extensions section was not displayed',
        )
        return self

    @property
    def runtime_name(self):
        return self.find_element(*self._runtime_name_locator).text

    @property
    def load_temporary_addon_button(self):
        return self.find_element(*self._load_temporary_addon_button_locator)

    def click_load_temporary_addon(self):
        """Click "Load Temporary Add-on…". This opens the OS file picker,
        so stub it first with ``scripts.file_picker.mock_file_picker``."""
        self.load_temporary_addon_button.click()

    @property
    def temporary_extensions_count(self):
        """N from the "Temporary Extensions (N)" section heading."""
        title = self.find_element(*self._temporary_extensions_title_locator).text
        match = re.search(r'Temporary Extensions \((\d+)\)', title)
        assert match, f'Unexpected Temporary Extensions heading: {title!r}'
        return int(match.group(1))

    @property
    def temporary_extensions(self):
        return [
            DebugTargetCard(self, root=el)
            for el in self.find_elements(*self._temporary_extension_cards_locator)
        ]

    def find_temporary_extension(self, extension_id):
        """Return the card for ``extension_id``, or ``None``."""
        for card in self.temporary_extensions:
            try:
                if card.extension_id == extension_id:
                    return card
            except (StaleElementReferenceException, NoSuchElementException):
                # Cards re-render when the list changes; skip a stale one,
                # the caller's wait will retry.
                continue
        return None

    def wait_for_temporary_extension(self, extension_id, name=None):
        """Wait until ``extension_id`` is listed under Temporary Extensions
        (showing ``name``, if given) and return its card."""

        def _card(_):
            card = self.find_temporary_extension(extension_id)
            if card is None:
                return False
            try:
                return card if name is None or card.name == name else False
            except StaleElementReferenceException:
                return False

        expected = f' with name {name!r}' if name else ''
        return self.wait.until(
            _card,
            message=f'{extension_id}{expected} was not listed under Temporary Extensions',
        )

    def wait_for_temporary_extension_removed(self, extension_id):
        self.wait.until(
            lambda _: self.find_temporary_extension(extension_id) is None,
            message=f'{extension_id} is still listed under Temporary Extensions',
        )


class DebugTargetCard(Region):
    """One extension card in an about:debugging target list."""

    _name_locator = (By.CSS_SELECTOR, '.debug-target-item__name')
    _field_locator = (By.CSS_SELECTOR, '.fieldpair')
    _field_title_locator = (By.CSS_SELECTOR, '.fieldpair__title')
    _field_description_locator = (By.CSS_SELECTOR, '.fieldpair__description')
    _inspect_button_locator = (By.CSS_SELECTOR, '.qa-debug-target-inspect-button')
    _reload_button_locator = (By.CSS_SELECTOR, '.qa-temporary-extension-reload-button')
    _remove_button_locator = (By.CSS_SELECTOR, '.qa-temporary-extension-remove-button')

    @property
    def name(self):
        return self.find_element(*self._name_locator).text

    def _field(self, title):
        for field in self.find_elements(*self._field_locator):
            titles = field.find_elements(*self._field_title_locator)
            if titles and titles[0].text.strip() == title:
                return field.find_element(*self._field_description_locator).text.strip()
        return None

    @property
    def extension_id(self):
        return self._field('Extension ID')

    @property
    def internal_uuid(self):
        return self._field('Internal UUID')

    @property
    def location(self):
        return self._field('Location')

    def click_inspect(self):
        self.find_element(*self._inspect_button_locator).click()

    def click_reload(self):
        self.find_element(*self._reload_button_locator).click()

    def click_remove(self):
        self.find_element(*self._remove_button_locator).click()


class ExtensionToolbox(Page):
    """The DevTools toolbox for an extension, opened by Inspect.

    It opens in its own chrome window (``windowtype="devtools:toolbox"``),
    not a tab, so it is only visible as a chrome-context window handle.
    The toolbox UI itself lives in an ``about:devtools-toolbox`` <browser>
    inside that window.
    """

    _READ_TOOLBOX_JS = """
    const frame = document.querySelector('browser[src="about:devtools-toolbox"]');
    const doc = frame && frame.contentDocument;
    return {
        window_type: document.documentElement.getAttribute('windowtype'),
        window_title: document.title,
        toolbox_title: doc ? doc.title : null,
        tabs: doc ? [...doc.querySelectorAll('.devtools-tab')].map(t => t.textContent.trim()) : [],
    };
    """

    def wait_for_toolbox_window(self, known_chrome_handles):
        """Wait for a chrome window that is not in ``known_chrome_handles``
        and whose toolbox has rendered its tabs; return its state as
        ``{'handle', 'window_type', 'window_title', 'toolbox_title', 'tabs'}``.

        Leaves the driver in content context, on the original window.
        """
        original = self.driver.current_window_handle
        with self.driver.context(self.driver.CONTEXT_CHROME):
            original_chrome = self.driver.current_window_handle
            self.wait.until(
                lambda d: [h for h in d.window_handles if h not in known_chrome_handles],
                message='Inspect did not open a toolbox window',
            )
            handle = next(
                h for h in self.driver.window_handles if h not in known_chrome_handles
            )
            self.driver.switch_to.window(handle)
            try:
                state = self.wait.until(
                    lambda d: (lambda s: s if s['tabs'] else False)(
                        d.execute_script(self._READ_TOOLBOX_JS)
                    ),
                    message='The extension toolbox did not finish loading',
                )
            finally:
                self.driver.switch_to.window(original_chrome)
        self.driver.switch_to.window(original)
        state['handle'] = handle
        return state
