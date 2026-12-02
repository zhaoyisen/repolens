"""Gunicorn entry point. The application shares routing with the development server."""
import io
import ipaddress
import logging
import os
from email.message import Message
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from server import Handler, Service, initialize


class Request(Handler):
    def __init__(self, environ, service):
        self.command = environ['REQUEST_METHOD']
        self.server = service
        self.path = environ['PATH_INFO']
        if environ.get('QUERY_STRING'):
            self.path += '?' + environ['QUERY_STRING']
        self.headers = Message()
        for name, value in environ.items():
            if name.startswith('HTTP_'):
                self.headers[name[5:].replace('_','-')] = value
        self.headers['Content-Type'] = environ.get('CONTENT_TYPE','')
        self.headers['Content-Length'] = environ.get('CONTENT_LENGTH') or '0'
        # In production the loopback-only published port is behind the designated proxy,
        # which overwrites X-Real-IP. Never parse a client-supplied forwarding chain.
        address = environ.get('REMOTE_ADDR','')
        if os.getenv('REPOLENS_TRUST_PROXY') == '1':
            try:
                address = str(ipaddress.ip_address(self.headers['X-Real-IP']))
            except (ValueError,TypeError):
                pass
        self.client_address = (address,0)
        self.rfile = environ['wsgi.input']
        self.wfile = io.BytesIO()
        self.response_headers = []

    def send_response(self, code):
        self.status = f'{code} {HTTPStatus(code).phrase}'
        self.response_headers.clear()

    def send_header(self, name, value):
        self.response_headers.append((name,value))

    def end_headers(self):
        pass

    def log_error(self, fmt, *args):
        logging.error(fmt, *args)


def create_app():
    service = Service()
    origin = os.environ['REPOLENS_PUBLIC_ORIGIN']
    if os.getenv('REPOLENS_ENV') == 'production' and urlsplit(origin).scheme != 'https':
        raise RuntimeError('REPOLENS_PUBLIC_ORIGIN must use HTTPS')
    initialize(service,Path(os.getenv('REPOLENS_DATA','/tmp/repolens')),origin)
    def application(environ,start_response):
        req = Request(environ,service)
        if req.command in ('GET','POST'):
            req.handle_api()
        else:
            req.reply(405,{'error':'Method not allowed'})
        start_response(req.status,req.response_headers)
        return [req.wfile.getvalue()]
    return application
