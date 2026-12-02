"""Local container health probe; use the configured Host without going through the proxy."""
import os
from urllib.parse import urlsplit
from http.client import HTTPConnection

if __name__ == '__main__':
    conn=HTTPConnection('127.0.0.1',8000,timeout=5)
    conn.request('GET','/healthz',headers={'Host':urlsplit(os.environ['REPOLENS_PUBLIC_ORIGIN']).netloc})
    raise SystemExit(0 if conn.getresponse().status==200 else 1)
