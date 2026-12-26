"""Public network is never used. Exercise urllib exceptions, retries and artifact integrity."""

import hashlib
import io
import socket
import ssl
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from lindoma.core import model_transport as mt


class Response(io.BytesIO):
    def __init__(self, data, size=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(size if size is not None else len(data))}


class Transport(unittest.TestCase):
    def setUp(self):
        self.target = Path(self.enterContext(TemporaryDirectory())) / "model.part"
        self.origins = frozenset({"models.silero.ai"})
        self.url = "https://models.silero.ai/private-path?signature=do-not-disclose"
        self.raw = b"model-bytes"
        self.pin = hashlib.sha256(self.raw).hexdigest()
        self.opener = Mock()
        self.enterContext(patch.object(mt, "build_opener", return_value=self.opener))
        self.pause = self.enterContext(patch.object(mt, "_pause_for_retry"))

    def run_transfer(self, **kw):
        return mt.stream_artifact(
            self.url,
            self.target,
            origins=self.origins,
            expected_sha256=kw.pop("pin", self.pin),
            **kw,
        )

    def test_wrapped_dns_or_certificate_preserves_only_public_hostname(self):
        for reason, code in [
            (socket.gaierror(socket.EAI_NONAME, "private-path"), "dns"),
            (ssl.SSLCertVerificationError("private-path"), "tls_certificate"),
            (ssl.SSLError("private-path"), "tls"),
            (OSError("Tunnel connection failed: 407 private-path"), "proxy_auth"),
        ]:
            with self.subTest(code=code):
                self.opener.open.reset_mock()
                self.opener.open.side_effect = URLError(reason)
                with self.assertRaises(mt.DownloadError) as caught:
                    self.run_transfer()
                e = caught.exception
                self.assertEqual((e.code, e.host, e.attempts), (code, "models.silero.ai", 1))
                self.assertNotIn("private-path", str(e))
                self.assertNotIn("signature", str(e))
                self.assertFalse(self.target.exists())
                self.assertEqual(self.opener.open.call_count, 1)

    def test_transient_default_route_retried_once(self):
        self.opener.open.side_effect = [
            URLError(socket.gaierror(socket.EAI_AGAIN, "x")),
            Response(self.raw),
        ]
        self.assertEqual(self.run_transfer(), len(self.raw))
        self.assertEqual(self.target.read_bytes(), self.raw)
        self.pause.assert_called_once()
        self.assertEqual([x.args[0] for x in self.opener.open.call_args_list], [self.url, self.url])

    def test_never_retry_http_authorization_or_long_retry_after(self):
        for status, headers in (
            (403, {}),
            (407, {}),
            (429, {"Retry-After": "120"}),
            (503, {"Retry-After": "invalid"}),
        ):
            with self.subTest(status=status):
                self.opener.open.side_effect = HTTPError(self.url, status, "hidden", headers, None)
                with self.assertRaises(mt.DownloadError) as caught:
                    self.run_transfer()
                self.assertEqual(caught.exception.attempts, 1)
                self.assertEqual(
                    caught.exception.code, "proxy_auth" if status == 407 else f"http_{status}"
                )
        self.pause.assert_not_called()

    def test_partial_transfer_restarted_and_full_digest_checked(self):
        self.opener.open.side_effect = [Response(b"obsolete", len(self.raw)), Response(self.raw)]
        self.assertEqual(self.run_transfer(), len(self.raw))
        self.assertEqual(self.target.read_bytes(), self.raw)

    def test_integrity_on_second_attempt_cleans_only_staged_bytes(self):
        self.opener.open.side_effect = [URLError(TimeoutError()), Response(b"bad")]
        with self.assertRaises(mt.DownloadError) as caught:
            self.run_transfer()
        self.assertEqual((caught.exception.code, caught.exception.attempts), ("integrity", 2))
        self.assertFalse(self.target.exists())
        self.target.write_bytes(b"existing")
        self.opener.open.side_effect = [Response(self.raw)]
        with self.assertRaises(FileExistsError):
            self.run_transfer()
        self.assertEqual(self.target.read_bytes(), b"existing")

    def test_no_retry_unpinned_or_permanent_failure(self):
        self.opener.open.side_effect = URLError(ConnectionRefusedError())
        with self.assertRaises(mt.DownloadError) as caught:
            self.run_transfer(pin=None)
        self.assertEqual(
            (caught.exception.code, caught.exception.attempts), ("connection_refused", 1)
        )
        self.opener.open.side_effect = URLError(ConnectionResetError())
        with self.assertRaises(mt.DownloadError) as caught:
            self.run_transfer()
        self.assertEqual(
            (caught.exception.code, caught.exception.attempts), ("connection_reset", 2)
        )

    def test_cancellation_between_attempts_does_not_contact_again(self):
        self.opener.open.side_effect = [Response(b"short", len(self.raw)), Response(self.raw)]
        self.pause.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            self.run_transfer()
        self.assertEqual(self.opener.open.call_count, 1)
        self.assertFalse(self.target.exists())

    def test_redirect_host_is_checked_and_safe_diagnostic(self):
        from urllib.request import Request

        class RedirectThenFail:
            def __init__(self, h):
                self.h = h

            def open(inner, url, timeout):
                inner.h.redirect_request(
                    Request(url), None, 302, "", {}, "https://relay.example/path?secret=hidden"
                )
                raise URLError(ssl.SSLCertVerificationError("sensitive"))

        with patch.object(mt, "build_opener", side_effect=RedirectThenFail):
            with self.assertRaises(mt.DownloadError) as caught:
                self.run_transfer()
            self.assertEqual(caught.exception.code, "origin")
            with self.assertRaises(mt.DownloadError) as caught:
                mt.open_trusted(self.url, self.origins | {"relay.example"})
            self.assertEqual(
                (caught.exception.code, caught.exception.host), ("tls_certificate", "relay.example")
            )
            self.assertNotIn("hidden", str(caught.exception))
