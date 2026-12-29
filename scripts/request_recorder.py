"""Record the URLs of outgoing HTTP requests from Firefox's chrome context.

Useful when the page a test lands on has been redirected and the test needs
the URL Firefox *originally* requested (for example, the about:addons search
sends ``platform`` and ``appver`` parameters that AMO drops when it
redirects). Recording happens in the parent process via the
``http-on-modify-request`` observer, so it sees requests from every tab.
"""

_START_JS = """
const pattern = new RegExp(arguments[0]);
if (Services.__amoRequestObserver) {
  Services.obs.removeObserver(Services.__amoRequestObserver, 'http-on-modify-request');
}
Services.__amoRecordedRequests = [];
Services.__amoRequestObserver = {
  observe(subject) {
    const url = subject.QueryInterface(Ci.nsIHttpChannel).URI.spec;
    if (pattern.test(url)) {
      Services.__amoRecordedRequests.push(url);
    }
  },
};
Services.obs.addObserver(Services.__amoRequestObserver, 'http-on-modify-request');
"""


def start_recording_requests(driver, url_regex):
    """Start (or restart) recording request URLs matching ``url_regex``."""
    with driver.context(driver.CONTEXT_CHROME):
        driver.execute_script(_START_JS, url_regex)


def recorded_requests(driver):
    """Return the URLs recorded since :func:`start_recording_requests`."""
    with driver.context(driver.CONTEXT_CHROME):
        return driver.execute_script('return Services.__amoRecordedRequests || [];')
