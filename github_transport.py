"""Per-request forward proxy settings for RepoLens' first-party GitHub reads."""
import os
from urllib.parse import urlsplit

from requests.exceptions import InvalidProxyURL


_HOSTS = {"api.github.com", "github.com", "raw.githubusercontent.com", "docs.github.com"}


def is_github_url(url):
    origin = urlsplit(url)
    return origin.scheme == "https" and origin.netloc in _HOSTS


def proxy_options(url):
    proxy = os.getenv("REPOLENS_GITHUB_PROXY", "").strip()
    if not proxy or not is_github_url(url):
        return {}
    try:
        parsed = urlsplit(proxy)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.port == 0
                or parsed.path not in ("", "/") or "?" in proxy or "#" in proxy or "\\" in proxy
                or any(ord(ch) <= 32 or ord(ch) == 127 for ch in proxy)):
            raise ValueError
    except ValueError:
        # Proxy URLs may contain credentials. Never echo the configured value.
        raise InvalidProxyURL("Invalid REPOLENS_GITHUB_PROXY") from None
    return {"proxies": {"https": proxy}}
