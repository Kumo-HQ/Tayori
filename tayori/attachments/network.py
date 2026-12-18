"""Administrator-controlled outbound file policy and DNS-pinned HTTPS transport."""
import ipaddress
import os
import socket

import anyio
import httpcore
import httpx

MODES = ("strict", "public", "trusted")
PRIVATE_RANGES = tuple(ipaddress.ip_network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","fc00::/7"))
# Do not accept common platform-management or IPv6 transition addresses.
SPECIAL = tuple(ipaddress.ip_network(x) for x in ("168.63.129.16/32","fd00:ec2::254/128","2001::/32","2002::/16"))
GLOBAL_V6 = ipaddress.ip_network("2000::/3")


def policy_mode():
    mode=os.getenv("HOSTED_FILE_POLICY","public").strip().lower()
    if mode not in MODES:
        raise ValueError("HOSTED_FILE_POLICY_INVALID: set HOSTED_FILE_POLICY to public, strict or trusted")
    return mode


def trusted_hosts():
    # Exact hostnames, not a suffix wildcard. Only administrator configuration.
    return frozenset(x.strip().lower() for x in os.getenv("HOSTED_FILE_PRIVATE_DOMAINS","").split(",") if x.strip())


def trusted_networks():
    networks=[]
    for part in os.getenv("HOSTED_FILE_PRIVATE_CIDRS","").split(","):
        if not part.strip(): continue
        try:
            net=ipaddress.ip_network(part.strip(),strict=True)
            if not any(net.version==p.version and net.subnet_of(p) for p in PRIVATE_RANGES):
                raise ValueError()
        except ValueError:
            raise ValueError("HOSTED_FILE_POLICY_INVALID: private CIDRs must be explicit RFC1918 or IPv6 ULA networks") from None
        networks.append(net)
    return tuple(networks)


def normalized_ip(value):
    ip=ipaddress.ip_address(value)
    if ip.version==6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def in_networks(ip,networks):
    return any(ip.version==n.version and ip in n for n in networks)


def permitted(ip, host, mode, hosts, networks):
    if (ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified
            or ip.is_reserved or in_networks(ip,SPECIAL)):
        return False
    if ip.is_global and (ip.version==4 or ip in GLOBAL_V6):
        return True
    return mode=="trusted" and host in hosts and in_networks(ip,networks)


class PinnedBackend(httpcore.AsyncNetworkBackend):
    """Resolve once, validate every answer, connect only to a vetted numeric IP.

    HTTPcore retains the original origin hostname for TLS SNI/cert validation
    and the HTTP Host header. No proxies, UNIX sockets or DNS lookup on connect.
    """
    def __init__(self,hostname,mode,delegate=None):
        self.hostname=hostname
        self.mode=mode
        self.hosts=trusted_hosts() if mode=="trusted" else frozenset()
        self.networks=trusted_networks() if mode=="trusted" else ()
        self.delegate=delegate or httpcore.AnyIOBackend()

    async def connect_tcp(self,host,port,timeout=None,local_address=None,socket_options=None):
        if host!=self.hostname or port!=443:
            raise ValueError("HOSTED_FILE_ADDRESS_BLOCKED: unexpected connection target")
        def blocked():
            return ValueError(f"HOSTED_FILE_ADDRESS_BLOCKED: hostname '{host}' resolves to a non-public or unauthorized address")
        try:
            with anyio.fail_after(timeout):
                try:
                    addresses=[normalized_ip(host)]
                except ValueError:
                    # Absolute DNS name prevents resolver search suffixes for public names.
                    if "." not in host and not (self.mode=="trusted" and host in self.hosts):
                        raise blocked()
                    query=host+"." if "." in host else host
                    try:
                        records=await anyio.getaddrinfo(query,port,type=socket.SOCK_STREAM)
                    except OSError as exc:
                        raise httpcore.ConnectError("DNS resolution failed") from exc
                    addresses=[]
                    for family,_,_,_,addr in records:
                        if family not in (socket.AF_INET,socket.AF_INET6) or (family==socket.AF_INET6 and addr[3]):
                            raise blocked()
                        try: ip=normalized_ip(addr[0])
                        except ValueError: raise blocked() from None
                        if ip not in addresses: addresses.append(ip)
                if not addresses:
                    raise httpcore.ConnectError("DNS resolution failed")
                if not all(permitted(ip,host,self.mode,self.hosts,self.networks) for ip in addresses):
                    raise blocked()
                last=None
                for ip in addresses:
                    try:
                        stream=await self.delegate.connect_tcp(str(ip),port,timeout=timeout,local_address=local_address,socket_options=socket_options)
                    except (httpcore.ConnectError,httpcore.ConnectTimeout) as exc:
                        last=exc
                        continue
                    peer=stream.get_extra_info("server_addr")
                    try:
                        valid=peer is not None and normalized_ip(peer[0])==ip
                    except (ValueError,TypeError,IndexError):
                        valid=False
                    if not valid:
                        await stream.aclose()
                        raise blocked()
                    return stream
                raise last or httpcore.ConnectError("connection failed")
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout("connection timed out") from exc

    async def connect_unix_socket(self,*args,**kwargs):
        raise ValueError("HOSTED_FILE_ADDRESS_BLOCKED: UNIX sockets are not permitted")

    async def sleep(self,seconds):
        await self.delegate.sleep(seconds)


class PinnedTransport(httpx.AsyncHTTPTransport):
    """Use HTTPX's HTTPcore adapter with a pinned-version, guarded pool."""
    def __init__(self,hostname,mode,delegate=None):
        self._pool=httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(verify=True,trust_env=False),
            max_connections=1,max_keepalive_connections=0,retries=0,
            network_backend=PinnedBackend(hostname,mode,delegate),
        )
