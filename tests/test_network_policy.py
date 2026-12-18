"""Exercise the real HTTPX/HTTPcore adapter without outbound network traffic."""
import os
import socket
import ssl
import unittest
from unittest.mock import AsyncMock, patch

import httpcore
import httpx

from tayori.attachments.network import PinnedBackend, PinnedTransport, policy_mode
from tayori.attachments.hosted import check_url


def records(*ips):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "",
             (ip,443,0,0) if ":" in ip else (ip,443)) for ip in ips]


class Stream(httpcore.AsyncMockStream):
    def __init__(self, ip):
        super().__init__([b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nfile"])
        self.ip=ip
        self.sent=b""
        self.tls=None
        self.closed=False

    def get_extra_info(self, info):
        if info=="server_addr":
            return (self.ip,443)
        return super().get_extra_info(info)

    async def write(self, buffer, timeout=None):
        self.sent+=buffer

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.tls=(server_hostname,ssl_context.verify_mode,ssl_context.check_hostname)
        return self

    async def aclose(self):
        self.closed=True


class Delegate(httpcore.AsyncNetworkBackend):
    def __init__(self, peer=None):
        self.peer=peer
        self.dials=[]
        self.stream=None

    async def connect_tcp(self, host, port, **kwargs):
        self.dials.append((host,port))
        self.stream=Stream(self.peer or host)
        return self.stream


class NetworkPolicy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"HOSTED_FILE_POLICY":"public","HOSTED_FILE_DOMAINS":"openai.com",
                                   "HOSTED_FILE_PRIVATE_DOMAINS":"","HOSTED_FILE_PRIVATE_CIDRS":""})
        env.start()
        self.addCleanup(env.stop)

    async def connect(self, ips, mode="public", host="cdn.example.com", delegate=None):
        delegate=delegate or Delegate()
        resolver=AsyncMock(return_value=records(*ips))
        with patch("tayori.attachments.network.anyio.getaddrinfo",resolver):
            stream=await PinnedBackend(host,mode,delegate).connect_tcp(host,443,timeout=1)
        return stream,delegate,resolver

    def test_default_and_strict(self):
        with patch.dict(os.environ):
            os.environ.pop("HOSTED_FILE_POLICY",None)
            self.assertEqual(policy_mode(),"public")
        self.assertEqual(check_url("https://cdn.new.example/file"),"cdn.new.example")
        with self.assertRaisesRegex(ValueError,"DOMAIN_REJECTED"):
            check_url("https://cdn.new.example/file","strict")
        self.assertEqual(check_url("https://files.openai.com/file","strict"),"files.openai.com")
        for url in ("http://cdn.example.com","https://user:secret@cdn.example.com","https://cdn.example.com:8443"):
            with self.assertRaisesRegex(ValueError,"INVALID_URL"):
                check_url(url)

    async def test_real_adapter_pins_dns_and_preserves_tls(self):
        delegate=Delegate()
        resolver=AsyncMock(side_effect=[records("93.184.216.34"),records("127.0.0.1")])
        with patch("tayori.attachments.network.anyio.getaddrinfo",resolver):
            async with httpx.AsyncClient(transport=PinnedTransport("cdn.example.com","public",delegate),trust_env=False) as client:
                response=await client.get("https://cdn.example.com/image.png?secret=test")
        self.assertEqual(response.content,b"file")
        resolver.assert_awaited_once_with("cdn.example.com.",443,type=socket.SOCK_STREAM)
        self.assertEqual(delegate.dials,[("93.184.216.34",443)])
        self.assertEqual(delegate.stream.tls,("cdn.example.com",ssl.CERT_REQUIRED,True))
        self.assertIn(b"Host: cdn.example.com",delegate.stream.sent)

    async def test_private_and_mixed_dns_never_dial(self):
        for ips in [("127.0.0.1",),("169.254.169.254",),("10.0.0.5",),("100.64.0.1",),
                    ("168.63.129.16",),("::1",),("::ffff:127.0.0.1",),("fe80::1",),("fd00:ec2::254",),
                    ("93.184.216.34","192.168.1.2"),("224.0.0.1",),("2002:7f00:1::",)]:
            with self.subTest(ips=ips):
                delegate=Delegate()
                with self.assertRaisesRegex(ValueError,"ADDRESS_BLOCKED"):
                    await self.connect(ips,delegate=delegate)
                self.assertEqual(delegate.dials,[])
        with self.assertRaisesRegex(ValueError,"ADDRESS_BLOCKED"):
            await self.connect(["192.168.1.3"],mode="strict",host="files.openai.com")

    async def test_trusted_requires_both_host_and_cidr(self):
        with patch.dict(os.environ,{"HOSTED_FILE_PRIVATE_DOMAINS":"nas.example.com","HOSTED_FILE_PRIVATE_CIDRS":"192.168.1.0/24,fd12::/64"}):
            for ip in ("192.168.1.2","fd12::2"):
                _,delegate,_=await self.connect([ip],mode="trusted",host="nas.example.com")
                self.assertEqual(delegate.dials,[(ip,443)])
            for host,ip in (("other.example.com","192.168.1.2"),("nas.example.com","192.168.2.2"),("nas.example.com","169.254.169.254")):
                with self.assertRaisesRegex(ValueError,"ADDRESS_BLOCKED"):
                    await self.connect([ip],mode="trusted",host=host)
            with self.assertRaisesRegex(ValueError,"ADDRESS_BLOCKED"):
                await self.connect(["192.168.1.2"],mode="public",host="nas.example.com")
        with patch.dict(os.environ,{"HOSTED_FILE_PRIVATE_CIDRS":"0.0.0.0/0"}):
            with self.assertRaisesRegex(ValueError,"POLICY_INVALID"):
                PinnedBackend("nas.example.com","trusted")

    async def test_ipv6_and_peer_check(self):
        _,delegate,_=await self.connect(["2606:4700::1111"])
        self.assertEqual(delegate.dials,[("2606:4700::1111",443)])
        delegate=Delegate(peer="127.0.0.1")
        with self.assertRaisesRegex(ValueError,"ADDRESS_BLOCKED"):
            await self.connect(["93.184.216.34"],delegate=delegate)
        self.assertTrue(delegate.stream.closed)


if __name__=="__main__":
    unittest.main(verbosity=2)
