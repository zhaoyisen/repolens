"""Opt-in end-to-end storage test. Uses only an explicitly selected test schema and Redis namespace."""
import io
import json
import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

from cryptography.fernet import Fernet
import database
import ranks
import worker
import wsgi
import test_analysis_service as fixtures


@unittest.skipUnless(os.getenv('REPOLENS_TEST_MYSQL_URL') and os.getenv('REPOLENS_TEST_REDIS_URL'),
                     'Requires disposable MySQL 8 and Redis 7')
class DeploymentFlow(unittest.TestCase):
    def test_production_request_queue_cache_and_fallback(self):
        mysql=os.environ['REPOLENS_TEST_MYSQL_URL']
        self.assertRegex(urlsplit(mysql).path,r'^/repolens_test_[a-zA-Z0-9_]+$')
        suffix=secrets.token_hex(5)
        fixture=fixtures.AnalysisTests()
        fixture.setUp()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,{
            'REPOLENS_ENV':'production','REPOLENS_MYSQL_URL':mysql,'REPOLENS_GITHUB_TOKEN':'',
            'REPOLENS_REDIS_URL':os.environ['REPOLENS_TEST_REDIS_URL'],
            'REPOLENS_REDIS_NAMESPACE':'repolens_test_'+suffix,'REPOLENS_DATA':directory,
            'REPOLENS_PUBLIC_ORIGIN':'https://example.test',
            'REPOLENS_FERNET_KEY':Fernet.generate_key().decode()}), patch('analysis_service.requests.request',fixture.handle):
            database.migrate()
            app=wsgi.create_app()

            def api(path, payload=None, cookie=''):
                env={}
                setup_testing_defaults(env)
                route,_,query=path.partition('?')
                env.update(PATH_INFO='/api/'+route,QUERY_STRING=query,HTTP_HOST='example.test',HTTP_COOKIE=cookie)
                if payload is not None:
                    raw=json.dumps(payload).encode()
                    env.update(REQUEST_METHOD='POST',CONTENT_TYPE='application/json',CONTENT_LENGTH=str(len(raw)),
                               HTTP_ORIGIN='https://example.test', **{'wsgi.input':io.BytesIO(raw)})
                head=[]
                result=json.loads(b''.join(app(env,lambda status,headers:head.extend([int(status.split()[0]),dict(headers)]))))
                return head[0],head[1],result

            users=[]
            for label in ('a','b'):
                name=label+suffix
                status,headers,_=api('register',dict(name=name,email=name+'@example.org',password='test-password-abc'))
                self.assertEqual(status,200)
                cookie=headers['Set-Cookie'].split(';')[0]
                status,_,state=api('model',dict(**fixture.model,name='fixture',isDefault=True),cookie)
                self.assertEqual(status,200)
                payload=dict(slug='acme/atlas',modelId=state['defaultId'])
                status,_,task=api('generate',payload,cookie)
                self.assertEqual(status,202)
                self.assertEqual(api('generate',payload,cookie)[2]['id'],task['id'])
                users.append((cookie,task['id']))
            for _ in users:
                self.assertTrue(worker.run_once())
            runs=[]
            for cookie,task in users:
                result=api('job?id='+task,cookie=cookie)[2]
                self.assertEqual(result['status'],'succeeded',result.get('error'))
                runs.append(result['runId'])
                self.assertEqual(api('activity',cookie=cookie)[2]['unread'],1)
            urls=[url for url,_ in fixture.requests]
            self.assertEqual(sum(u.endswith('/chat/completions') for u in urls),2)
            self.assertEqual(sum('raw.githubusercontent.com/' in u and u.endswith('/SKILL.md') for u in urls),1)
            self.assertEqual(api('report?id='+runs[0],cookie=users[1][0])[0],404)
            now=int(time.time())
            ranks._publish([dict(slug='acme/atlas',stars=12,created=now-3600,description='Map tool',language='Python')],now)
            self.assertEqual(api('ranking')[2]['measuredCount'],1)
            with patch.dict(os.environ,{'REPOLENS_REDIS_URL':'redis://127.0.0.1:1/0'}):
                self.assertEqual(api('ranking')[2]['measuredCount'],1)
                self.assertEqual(api('report?id='+runs[0],cookie=users[0][0])[0],200)
