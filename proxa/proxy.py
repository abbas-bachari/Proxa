from urllib.parse import urlparse, quote
from typing import Tuple, Optional

import requests
from requests.exceptions import ProxyError, ConnectTimeout, ReadTimeout

from .ip_info import IpInfo
from .utils import is_valid_ip


class Proxy:
    """
    Represents a single proxy configuration with helpers to convert it
    to formats used by various libraries (Telethon, requests, ...).

    Parameters
    ----------
    proxy : str | dict
        Either a proxy URL string (e.g. "http://user:pass@host:port") or a
        dict with keys: 'type', 'host', 'port', 'user', 'password'.
    """

    def __init__(self, proxy: str | dict):
        if isinstance(proxy, dict):
            self.type = proxy.get("type", "http")
            self.host = proxy.get("host")
            self.port = self._coerce_port(proxy.get("port"))
            self.user = proxy.get("user")
            self.password = proxy.get("password")
        elif isinstance(proxy, str):
            if "://" not in proxy:
                proxy = "http://" + proxy
            parsed = urlparse(proxy)
            self.type = parsed.scheme or "http"
            self.host = parsed.hostname
            self.port = self._safe_port(parsed)          # ← اصلاح #۱
            self.user = parsed.username
            self.password = parsed.password
        else:
            raise TypeError(f"Proxy must be str or dict, got {type(proxy).__name__}")

        if not self.host or not self.port:
            raise ValueError(f"Invalid proxy data: {proxy!r}")

    @staticmethod
    def _coerce_port(value) -> Optional[int]:
        """Convert a port value to int, tolerating None/''. Raises ValueError on junk."""
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as e:
            raise ValueError(f"Invalid port: {value!r}") from e

    @staticmethod
    def _safe_port(parsed) -> Optional[int]:
        """urlparse exposes .port that raises ValueError on invalid ports."""
        try:
            return parsed.port
        except ValueError as e:
            raise ValueError(f"Invalid port in proxy URL: {parsed}") from e

    # ------------------------------------------------------------------ #
    # Serializers                                                         #
    # ------------------------------------------------------------------ #

    @property
    def url(self) -> str:
        """Full proxy URL with URL-encoded credentials (issue #۳)."""
        if self.user and self.password:
            user = quote(self.user, safe="")
            pwd  = quote(self.password, safe="")
            return f"{self.type}://{user}:{pwd}@{self.host}:{self.port}"
        return f"{self.type}://{self.host}:{self.port}"

    @property
    def for_telethon(self) -> dict:
        data = {
            "proxy_type": self.type,
            "addr": self.host,
            "port": self.port,
            "rdns": True,
        }
        if self.user and self.password:
            data["username"] = self.user
            data["password"] = self.password
        return data

    @property
    def for_requests(self) -> dict[str, str]:
        url = self.url
        return {"http": url, "https": url}

    def to_dict(self) -> dict:                        # ← اصلاح #۹
        data = {"type": self.type, "host": self.host, "port": self.port}
        if self.user and self.password:
            data["user"] = self.user
            data["password"] = self.password
        return data

    # ------------------------------------------------------------------ #
    # Health check                                                        #
    # ------------------------------------------------------------------ #

    _ENDPOINTS = [
        ("http://ip-api.com/json/",        "json",  {"ip": "query", "country": "country", "cc": "countryCode"}),
        ("https://ipwho.is",               "json",  {"ip": "ip",    "country": "country", "cc": "country_code"}),
        ("https://api.myip.com",           "json",  {"ip": "ip",    "country": "country", "cc": "cc"}),
        ("http://httpbin.org/ip",          "json",  {"ip": "origin"}),
        ("https://icanhazip.com",          "text",  None),
        ("https://api.ipify.org/",         "text",  None),
    ]

    def check(self, timeout: float = 5) -> Tuple[bool, Optional[IpInfo], Optional[str]]:
        """
        Verify the proxy by querying one of several public IP services.

        Returns
        -------
        ok : bool
        ip_info : IpInfo | None
        error : str | None
            Description of the last error, if any.
        """
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
        }

        last_error: str | None = None

        with requests.Session() as session:                   # ← اصلاح #۸
            session.proxies.update(self.for_requests)
            session.headers.update(headers)

            for address, kind, mapping in self._ENDPOINTS:
                try:
                    response = session.get(address, timeout=timeout)
                    response.raise_for_status()                # ← اصلاح #۴

                    ip_info = self._parse_response(response, address, kind, mapping)
                    if ip_info is not None:
                        return True, ip_info, None

                except (ProxyError, ConnectTimeout, ReadTimeout) as e:
                    # پروکسی کار نمی‌کند؛ رفتن به سرویس بعدی هم بی‌فایده است
                    return False, None, f"{type(e).__name__}: {e}"
                except Exception as e:                        # noqa: BLE001
                    last_error = f"{address}: {type(e).__name__}: {e}"
                    continue

        return False, None, last_error or "All services failed"

    @staticmethod
    def _parse_response(response, address: str, kind: str, mapping) -> Optional[IpInfo]:
        if kind == "text":
            ip = response.text.strip()
            return IpInfo(ip, source=address) if is_valid_ip(ip) else None

        data = response.json()
        if not isinstance(data, dict):
            return None

        ip = data.get(mapping["ip"])
        if not ip:
            return None

        # httpbin گاهی چند IP را با کاما برمی‌گرداند
        if isinstance(ip, str) and "," in ip:
            ip = ip.split(",", 1)[0].strip()

        if not is_valid_ip(ip):
            return None

        country = data.get(mapping.get("country")) if mapping.get("country") else None
        cc      = data.get(mapping.get("cc"))      if mapping.get("cc")      else None
        return IpInfo(ip, country, cc, source=address)

    # ------------------------------------------------------------------ #

    def __repr__(self) -> str:
        return f"<Proxy {self.url}>"

    def __str__(self) -> str:
        return self.url