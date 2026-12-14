"""HTTP(S) helpers that tolerate old BMC web servers.

X9-era BMC firmware commonly offers only TLS 1.0 with RC4/3DES ciphers and a
self-signed 1024-bit certificate. Modern OpenSSL refuses that by default, so
the context here lowers the floor when certificate checking is off.
"""

import hashlib
import hmac
import http.client
import http.cookiejar
import ssl
import urllib.error
import urllib.parse
import urllib.request
import warnings

MAX_BODY = 8 * 1024 * 1024


class WebError(Exception):
    pass


def ssl_context(verify_tls=False):
    if verify_tls:
        return ssl.create_default_context()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # deliberately old: X9 firmware is TLS 1.0
        try:
            context.minimum_version = ssl.TLSVersion.TLSv1
        except (ValueError, AttributeError):
            pass
    try:
        context.set_ciphers("ALL:@SECLEVEL=0")
    except ssl.SSLError:
        pass
    # Some old BMCs reset the connection when offered newer extensions.
    context.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0)
    return context


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Refuses the connection, before any request is sent, unless the certificate's SHA-256 matches."""

    def __init__(self, host, *, cert_sha256, **kwargs):
        super().__init__(host, **kwargs)
        self.cert_sha256 = cert_sha256

    def connect(self):
        super().connect()
        actual = hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
        if not hmac.compare_digest(actual, self.cert_sha256):
            self.close()
            raise ssl.SSLError("BMC TLS certificate fingerprint mismatch")


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, context, cert_sha256):
        super().__init__(context=context)
        self.cert_sha256 = cert_sha256

    def https_open(self, request):
        return self.do_open(lambda host, **kwargs: PinnedHTTPSConnection(
            host, cert_sha256=self.cert_sha256, **kwargs), request,
            context=self._context)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class Session:
    """A cookie-keeping client for one BMC web interface.

    With `cert_sha256` the BMC's certificate must have that SHA-256 fingerprint (HTTPS only)."""

    def __init__(self, base_url, verify_tls=False, timeout=10, cert_sha256=""):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        if cert_sha256 and not self.base_url.startswith("https://"):
            raise WebError("a BMC certificate pin (web_cert_sha256) needs an https:// web address")
        context = ssl_context(verify_tls)
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            PinnedHTTPSHandler(context, cert_sha256) if cert_sha256 else urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(self.cookies),
            _NoRedirect(),
        )

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        """Returns (status, headers, body bytes). HTTP errors return their status, not raise.

        A dict is sent form-encoded; bytes are sent as they are (set Content-Type in headers).
        `method` overrides the default of POST with a body and GET without (Redfish needs PATCH)."""
        url = self.base_url + path
        body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
        request = urllib.request.Request(url, data=body, method=method or ("POST" if body is not None else "GET"))
        request.add_header("User-Agent", "Mozilla/5.0 (kvm-hub)")
        request.add_header("Referer", self.base_url + "/")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with self.opener.open(request, timeout=timeout or self.timeout) as response:
                payload = response.read(MAX_BODY + 1)
                status, response_headers = response.status, dict(response.headers)
        except urllib.error.HTTPError as error:
            payload = error.read(64 * 1024) if error.fp else b""
            status, response_headers = error.code, dict(error.headers or {})
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
            reason = getattr(error, "reason", error)
            raise WebError(f"cannot reach {self.base_url}: {reason}") from error
        if len(payload) > MAX_BODY:
            raise WebError("BMC web response is too large")
        return status, response_headers, payload

    def cookie(self, name):
        for cookie in self.cookies:
            if cookie.name == name:
                return cookie.value
        return None
