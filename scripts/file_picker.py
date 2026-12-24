"""Replace Firefox's native file picker with a stub, from chrome context.

The OS file dialog cannot be driven through Marionette. Registering a stub
``@mozilla.org/filepicker;1`` component makes the next picker Firefox opens
"select" a file we choose and confirm at once, so a test can click the real
UI button ("Load Temporary Add-on…", "Install Add-on From File…") and let
Firefox run its own code path from there.

The stub stays registered for the rest of the browser session; each test
gets a fresh browser, so it does not leak between tests. Calling
:func:`mock_file_picker` again only changes the file it returns.
"""

_MOCK_FILE_PICKER_JS = """
const path = arguments[0];
globalThis.__amoMockPickerPath = path;
if (!globalThis.__amoMockPickerRegistered) {
  const registrar = Components.manager.QueryInterface(Ci.nsIComponentRegistrar);
  function MockFilePicker() {}
  MockFilePicker.prototype = {
    QueryInterface: ChromeUtils.generateQI(['nsIFilePicker']),
    init() {},
    appendFilters() {},
    appendFilter() {},
    defaultString: '',
    defaultExtension: '',
    filterIndex: 0,
    displayDirectory: null,
    displaySpecialDirectory: '',
    get file() { return new FileUtils.File(globalThis.__amoMockPickerPath); },
    get fileURL() { return Services.io.newFileURI(this.file); },
    get files() { return [this.file][Symbol.iterator](); },
    open(callback) {
      Services.tm.dispatchToMainThread(() => callback.done(Ci.nsIFilePicker.returnOK));
    },
  };
  registrar.registerFactory(
    Components.ID('{b3a1c4f0-6a9e-4c7e-9a52-c2d0a1e0c0de}'),
    'AMO release tests mock file picker',
    '@mozilla.org/filepicker;1',
    { createInstance: iid => new MockFilePicker().QueryInterface(iid) }
  );
  globalThis.__amoMockPickerRegistered = true;
}
"""


def mock_file_picker(driver, path):
    """Make every file picker Firefox opens from now on return ``path``
    (a file, e.g. an unpacked extension's ``manifest.json`` or an ``.xpi``)."""
    with driver.context(driver.CONTEXT_CHROME):
        driver.execute_script(_MOCK_FILE_PICKER_JS, str(path))
