"""TestRail: Platform WebExtensions > About:debugging.

Every test loads its own unpacked extension, built on the fly in
``tmp_path``, by clicking the real "Load Temporary Add-on…" button. The OS
file picker that button opens cannot be driven through Marionette, so
``scripts.file_picker.mock_file_picker`` swaps in a stub picker that returns
the extension's ``manifest.json``; from there Firefox runs its normal
temporary-install code. Temporary add-ons need no signing.

The always-present WAF Bypass helper is also a temporary extension, so the
section starts with one entry; tests find their card by extension ID and
compare counts relative to the starting count.

Where the TestRail wording no longer matches Firefox (checked on Nightly
164.0a1):

- C617041: Inspect opens the toolbox in a **separate window**, not a tab.
  Its title is "Toolbox - Extension / <inspected document title>" (for an
  extension with a generated background page, "Web Extension Fallback
  Document"), not the extension name, so the test links the toolbox to the
  extension through the Internal UUID in the window title instead.
- C617041 calls the button "Debug" in its title and "Inspect" in its steps;
  the UI says "Inspect".
"""

import os

import pytest

from pages.desktop.about_debug_addons import AboutDebug, ExtensionToolbox
from scripts.addon_builder import mv2_manifest, write_unpacked
from scripts.addon_install import get_installed_addon
from scripts.file_picker import mock_file_picker

BACKGROUND_JS = "console.log('about:debugging test extension loaded');"


def _manifest(addon_id, name):
    return mv2_manifest(name, addon_id, background={'scripts': ['background.js']})


def _load_temporary_extension(selenium, base_url, extension_dir, addon_id, name):
    """Steps 1–3 shared by every case: open about:debugging, click "Load
    Temporary Add-on…", pick the extension. Returns ``(page, card,
    count_before)``."""
    manifest_path = write_unpacked(
        extension_dir, _manifest(addon_id, name), {'background.js': BACKGROUND_JS}
    )
    # Step 1 — about:debugging loads
    page = AboutDebug(selenium, base_url).navigate()
    count_before = page.temporary_extensions_count
    # Steps 2–3 — "Load Temporary Add-on…" and pick the manifest
    mock_file_picker(selenium, manifest_path)
    page.click_load_temporary_addon()
    card = page.wait_for_temporary_extension(addon_id, name)
    return page, card, count_before


@pytest.mark.webext
def test_load_temporary_extension_TC_ID_C617039(selenium, base_url, tmp_path):
    """Load an unpacked extension through "Load Temporary Add-on…"; it is
    listed under Temporary Extensions and is installed and running."""
    addon_id = 'c617039@amo-tests.mozilla.org'
    name = 'About Debugging C617039'
    extension_dir = tmp_path / 'extension'

    page, card, count_before = _load_temporary_extension(
        selenium, base_url, extension_dir, addon_id, name
    )

    assert page.runtime_name, 'The runtime heading is empty'
    assert page.temporary_extensions_count == count_before + 1
    assert card.name == name
    assert card.extension_id == addon_id
    # samefile, not string equality: Location uses the OS's path format
    # (backslashes and drive-letter case on the Windows CI executor).
    assert os.path.samefile(card.location, extension_dir), card.location
    installed = get_installed_addon(selenium, addon_id)
    assert installed and installed['isActive'], f'Add-on not running: {installed}'


@pytest.mark.webext
def test_reload_temporary_extension_TC_ID_C617040(selenium, base_url, tmp_path):
    """Load an extension, rename it on disk, click Reload: the new name is
    shown in about:debugging and Firefox runs the reloaded extension."""
    addon_id = 'c617040@amo-tests.mozilla.org'
    name = 'About Debugging C617040'
    new_name = 'About Debugging C617040 Reloaded'
    extension_dir = tmp_path / 'extension'

    page, card, _ = _load_temporary_extension(
        selenium, base_url, extension_dir, addon_id, name
    )

    # Step 4 — change the extension, then Reload
    write_unpacked(extension_dir, _manifest(addon_id, new_name))
    card.click_reload()
    page.wait_for_temporary_extension(addon_id, new_name)
    installed = get_installed_addon(selenium, addon_id)
    assert installed and installed['name'] == new_name, installed
    assert installed['isActive']


@pytest.mark.webext
def test_inspect_temporary_extension_TC_ID_C617041(selenium, base_url, tmp_path):
    """Load an extension and click Inspect: a DevTools toolbox for that
    extension opens (in its own window) with its panels available."""
    addon_id = 'c617041@amo-tests.mozilla.org'
    name = 'About Debugging C617041'

    page, card, _ = _load_temporary_extension(
        selenium, base_url, tmp_path / 'extension', addon_id, name
    )
    internal_uuid = card.internal_uuid
    with selenium.context(selenium.CONTEXT_CHROME):
        chrome_handles = selenium.window_handles

    # Step 4 — Inspect opens the extension toolbox
    card.click_inspect()
    toolbox = ExtensionToolbox(selenium, base_url).wait_for_toolbox_window(chrome_handles)

    assert toolbox['window_type'] == 'devtools:toolbox', toolbox
    assert f'moz-extension://{internal_uuid}/' in toolbox['window_title'], (
        f'Toolbox is not for this extension (uuid {internal_uuid}): {toolbox}'
    )
    assert toolbox['toolbox_title'].startswith('Toolbox - Extension / '), toolbox
    for panel in ('Inspector', 'Console', 'Debugger'):
        assert panel in toolbox['tabs'], f'{panel} missing from toolbox: {toolbox["tabs"]}'


@pytest.mark.webext
def test_remove_temporary_extension_TC_ID_C617042(selenium, base_url, tmp_path):
    """With a temporary extension listed, click Remove: it disappears from
    the list and is uninstalled."""
    addon_id = 'c617042@amo-tests.mozilla.org'
    name = 'About Debugging C617042'

    # Step 1 — be on about:debugging with an extension listed
    page, card, count_before = _load_temporary_extension(
        selenium, base_url, tmp_path / 'extension', addon_id, name
    )

    # Step 2 — Remove
    card.click_remove()
    page.wait_for_temporary_extension_removed(addon_id)
    assert page.temporary_extensions_count == count_before
    assert get_installed_addon(selenium, addon_id) is None, 'Add-on is still installed'
