"""Build throwaway WebExtension XPIs on the fly for webext tests.

Building the add-on inside the test removes any dependency on live AMO data
(the discovery feed, specific listed add-ons). The resulting XPI is unsigned,
so a test that installs it permanently must be marked ``unsigned_addons``
(see ``firefox_options`` in ``tests/conftest.py``).
"""

import json
import zipfile
from pathlib import Path


def build_xpi(directory, manifest, files=None, filename='addon.xpi'):
    """Write ``manifest`` (a dict) plus any extra ``files`` into an XPI.

    ``files`` maps archive paths to text content, e.g.
    ``{'options.html': '<button>...</button>'}``.
    Returns the XPI ``Path``.
    """
    xpi_path = Path(directory) / filename
    with zipfile.ZipFile(xpi_path, 'w') as xpi:
        xpi.writestr('manifest.json', json.dumps(manifest))
        for name, content in (files or {}).items():
            xpi.writestr(name, content)
    return xpi_path


def mv2_manifest(name, addon_id, permissions=None, **extra):
    """Return a minimal Manifest V2 dict with a fixed gecko id.

    MV2 is used on purpose: its host permissions are granted at install
    time and listed in the install prompt. MV3 host permissions are
    optional by default and would not show up as required permissions.
    """
    manifest = {
        'manifest_version': 2,
        'name': name,
        'version': '1.0',
        'browser_specific_settings': {'gecko': {'id': addon_id}},
    }
    if permissions is not None:
        manifest['permissions'] = permissions
    manifest.update(extra)
    return manifest


def write_unpacked(directory, manifest, files=None):
    """Write an unpacked extension (``manifest.json`` plus ``files``) into
    ``directory``, creating it if needed; return the ``manifest.json`` Path.

    Unpacked extensions can be edited on disk and then reloaded from
    about:debugging; call again with a changed manifest to do that.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    for name, content in (files or {}).items():
        (directory / name).write_text(content, encoding='utf-8')
    return manifest_path
