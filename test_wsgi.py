"""Exercise the exact WSGI adapter without starting a network listener."""
import io
import json
import os
import tempfile
import unittest
from test_environment import LocalTestCase
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

import wsgi


class WsgiTest(LocalTestCase):
    def test_origin_cookies_static_and_isolation(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'REPOLENS_ENV':'test','REPOLENS_MYSQL_URL':'','REPOLENS_PUBLIC_ORIGIN':'https://example.test',
            'REPOLENS_DATA':directory}):
            app=wsgi.create_app()

            def request(path,body=None,**headers):
                env={}
                setup_testing_defaults(env)
                env.update(PATH_INFO=path,HTTP_HOST='example.test',**headers)
                if body is not None:
                    raw=json.dumps(body).encode()
                    env.update(REQUEST_METHOD='POST',CONTENT_TYPE='application/json',
                               CONTENT_LENGTH=str(len(raw)), **{'wsgi.input':io.BytesIO(raw)})
                status=[]
                response=b''.join(app(env,lambda code,values: status.extend((int(code.split()[0]),dict(values)))))
                return (*status,response)

            self.assertEqual(request('/healthz')[0],200)
            self.assertEqual(request('/activity.js')[0],200)
            self.assertEqual(request('/.env')[0],404)
            self.assertEqual(request('/api/register',{},HTTP_ORIGIN='http://example.test')[0],403)
            status,headers,_=request('/api/register',dict(name='tester',email='tester@example.test',password='test-example-password'))
            self.assertEqual(status,200)
            self.assertIn('Secure',headers['Set-Cookie'])
            cookie=headers['Set-Cookie'].split(';')[0]
            self.assertEqual(request('/api/history',HTTP_COOKIE=cookie)[0],200)
            self.assertEqual(request('/api/history')[0],401)
