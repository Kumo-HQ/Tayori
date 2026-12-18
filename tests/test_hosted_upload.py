"""Hosted upload diagnostics: URL validation, network failure redaction and unchanged transfer."""
import hashlib
import logging
import os
import socket
import ssl
import unittest
from unittest.mock import patch

import httpx

from tayori.attachments import tools, hosted


class HostedUpload(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"HOSTED_FILE_POLICY":"strict","HOSTED_FILE_DOMAINS":"oaiusercontent.com,openai.com"})
        env.start()
        self.addCleanup(env.stop)
        self.file={"download_url":"https://files.oaiusercontent.com/private-path.png?sig=private-token",
                   "file_id":"private-file-id","mime_type":"image/png","file_name":"sample.png"}

    def assert_safe(self,error,code,hostname=None):
        message=str(error.exception)
        self.assertIn(code,message)
        if hostname: self.assertIn(hostname,message)
        for secret in ("private-path","private-token","private-file-id","private-password","https://","?sig="):
            self.assertNotIn(secret,message)
        return message

    async def test_domain_rejection_before_network(self):
        with patch.object(tools.httpx,"AsyncClient") as client:
            for hostname in ("file.storage.example","oaiusercontent.com.evil.example","notopenai.com"):
                with self.assertRaises(ValueError) as error:
                    await tools.upload_hosted_attachment(self.file|{"download_url":f"https://{hostname}/private-path?sig=private-token"})
                message=self.assert_safe(error,"HOSTED_FILE_DOMAIN_REJECTED",hostname)
                self.assertIn("Effective HOSTED_FILE_DOMAINS: oaiusercontent.com, openai.com",message)
            client.assert_not_called()

    async def test_invalid_url_rejection_before_network(self):
        urls=["http://files.oaiusercontent.com/private-path?sig=private-token",
              "https://files.oaiusercontent.com:9999/private-path?sig=private-token",
              "https://files.oaiusercontent.com:bad/private-path?sig=private-token",
              "https://username:private-password@files.oaiusercontent.com/private-path?sig=private-token",
              "https://[bad/private-path?sig=private-token",
              "https://files.oaiusercontent.com/private-path\n?sig=private-token",
              "https://files.oaiusercontent.com%2e/private-path?sig=private-token",
              "https://files.oaiusercontent.com\\evil.example/private-path?sig=private-token"]
        with patch.object(tools.httpx,"AsyncClient") as client:
            for url in urls:
                with self.subTest(url=url.split("?")[0].split("@")[-1]):
                    with self.assertRaises(ValueError) as error:
                        await tools.upload_hosted_attachment(self.file|{"download_url":url})
                    self.assert_safe(error,"HOSTED_FILE_INVALID_URL")
            client.assert_not_called()

    async def test_allowlist_configuration(self):
        with patch.dict(os.environ,{"HOSTED_FILE_DOMAINS":" Files.Example.Test , openai.com , * , https://invalid.example"}):
            self.assertEqual(hosted.allowed_domains(),("files.example.test","openai.com"))
            self.assertEqual(hosted.check_url("https://sub.files.example.test/a"),"sub.files.example.test")
            with self.assertRaises(ValueError) as error: hosted.check_url("https://oaiusercontent.com/a")
            self.assert_safe(error,"HOSTED_FILE_DOMAIN_REJECTED","oaiusercontent.com")
        with patch.dict(os.environ,{"HOSTED_FILE_DOMAINS":""}):
            with self.assertRaises(ValueError) as error: hosted.check_url("https://openai.com/a")
            self.assertIn("(none configured)",self.assert_safe(error,"HOSTED_FILE_DOMAIN_REJECTED"))

    async def run_transport(self,handler):
        original=httpx.AsyncClient
        with patch.object(tools.httpx,"AsyncClient",side_effect=lambda **kw: original(**(kw|{"transport":httpx.MockTransport(handler)}))) as client:
            try:
                return await tools.upload_hosted_attachment(self.file)
            finally:
                kw=client.call_args.kwargs
                from tayori.attachments.network import PinnedTransport
                self.assertIsInstance(kw.pop("transport"),PinnedTransport)
                self.assertEqual(kw,{"timeout":15,"follow_redirects":False,"trust_env":False})

    async def test_status_and_redirect_redaction(self):
        for status,code in [(302,"HOSTED_FILE_REDIRECT_BLOCKED"),(403,"HOSTED_FILE_REFERENCE_UNAVAILABLE"),
                            (410,"HOSTED_FILE_REFERENCE_UNAVAILABLE"),(500,"HOSTED_FILE_HTTP_FAILED")]:
            calls=[]
            def handler(request):
                calls.append(request.url.host)
                return httpx.Response(status,headers={"location":"https://redirect.example/private-path?sig=private-token"},content=b"private-token")
            with self.assertRaises(ValueError) as error:
                await self.run_transport(handler)
            message=self.assert_safe(error,code,"files.oaiusercontent.com")
            self.assertIn(f"HTTP {status}",message)
            if status==302: self.assertIn("redirect.example",message)
            self.assertEqual(calls,["files.oaiusercontent.com"])

    async def test_public_redirects_and_insecure_redirect_rejection(self):
        payload=b"\x89PNG\r\n\x1a\nfixture"
        calls=[]
        def handler(request):
            calls.append(request.url.host)
            if request.url.host=="files.oaiusercontent.com":
                return httpx.Response(302,headers={"location":"https://new-cdn.example/image.png?sig=private-token",
                                                   "set-cookie":"secret=private-token"})
            self.assertNotIn("cookie",request.headers)
            self.assertNotIn("authorization",request.headers)
            return httpx.Response(200,content=payload)
        with patch.dict(os.environ,{"HOSTED_FILE_POLICY":"public"}), patch.object(tools,"store_attachment",return_value={"ok":True}) as store:
            self.assertEqual(await self.run_transport(handler),{"ok":True})
            store.assert_called_once_with("sample.png","image/png",payload)
            self.assertEqual(calls,["files.oaiusercontent.com","new-cdn.example"])
            with self.assertRaises(ValueError) as error:
                await self.run_transport(lambda request:httpx.Response(302,headers={"location":"http://new-cdn.example/private-path?sig=private-token"}))
            self.assert_safe(error,"HOSTED_FILE_INVALID_URL","new-cdn.example")

    async def test_network_failures_redacted(self):
        scenarios=[
            (httpx.ConnectError("private-token"),socket.gaierror(socket.EAI_NONAME,"private-path"),"HOSTED_FILE_DNS_FAILED"),
            (httpx.ConnectError("getaddrinfo failed; private-token"),None,"HOSTED_FILE_DNS_FAILED"),
            (httpx.ConnectError("private-token"),ssl.SSLError("private-path"),"HOSTED_FILE_TLS_FAILED"),
            (httpx.ConnectTimeout("private-token"),None,"HOSTED_FILE_TIMEOUT"),
            (httpx.ConnectError("private-token"),None,"HOSTED_FILE_CONNECTION_FAILED"),
            (httpx.ReadError("private-token"),None,"HOSTED_FILE_DOWNLOAD_FAILED"),
        ]
        for exc,cause,code in scenarios:
            def handler(request):
                if cause: raise exc from cause
                raise exc
            with self.assertRaises(ValueError) as error:
                await self.run_transport(handler)
            self.assert_safe(error,code,"files.oaiusercontent.com")

    async def test_success_bytes_and_no_signed_url_log(self):
        payload=b"\x89PNG\r\n\x1a\nfixture"
        def handler(request):
            self.assertEqual(str(request.url),self.file["download_url"])
            return httpx.Response(200,content=payload,headers={"content-type":"image/png"})
        with patch.object(tools,"store_attachment",return_value={"sha256":hashlib.sha256(payload).hexdigest()}) as store:
            with self.assertNoLogs("httpx",level=logging.INFO):
                result=await self.run_transport(handler)
            store.assert_called_once_with("sample.png","image/png",payload)
            self.assertEqual(result["sha256"],hashlib.sha256(payload).hexdigest())
        # Scoped suppression must not change ordinary HTTP logging.
        with self.assertLogs("httpx",level=logging.INFO) as records:
            logging.getLogger("httpx").info("normal log")
        self.assertIn("normal log",records.output[0])


if __name__=="__main__":
    unittest.main()
