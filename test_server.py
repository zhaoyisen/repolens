import json
import tempfile
import threading
import unittest
from test_environment import LocalTestCase
from pathlib import Path
from unittest.mock import patch
import requests
import server
import worker


class WebFlow(LocalTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.http = server.create_server('127.0.0.1', 0, Path(self.tmp.name), scheduler=False)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:' + str(self.http.server_port)
        self.client = requests.Session()
        self.client.trust_env = False

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.client.close()
        self.tmp.cleanup()

    def post(self, route, **data):
        return self.client.post(self.base + '/api/' + route, json=data, timeout=5)

    def test_account_scope_and_report(self):
        self.assertEqual(self.post('generate').status_code, 401)
        self.assertEqual(self.post('register', name='alice',email='alice@example.com',password='correct-example-password').status_code, 200)
        self.assertEqual(self.post('model', name='Test', provider='DeepSeek', model='test-model',endpoint='https://api.deepseek.com',key='unit-test-key',isDefault=True).status_code,200)
        state=self.client.get(self.base+'/api/state').json()
        self.assertNotIn('unit-test-key',json.dumps(state))
        model_id=state['defaultId']
        slug='obra/superpowers'
        old={'slug':slug,'version':'a'*40,'body':'功能与场景','sources':[]}
        submitted=self.post('generate',slug=slug,modelId=model_id)
        self.assertEqual(submitted.status_code,202)
        key=submitted.json()['id']
        self.assertEqual(self.post('generate',slug=slug,modelId=model_id).json()['id'],key)
        with patch('analysis_service.generate',return_value=old):
            self.assertTrue(worker.run_once())
        job=self.client.get(self.base+'/api/job',params={'id':key}).json()
        self.assertEqual(job['status'],'succeeded',job.get('error'))
        run_id=job['runId']
        report=self.client.get(self.base+'/api/report',params={'id':run_id}).json()
        self.assertEqual(report['body'],old['body'])
        self.assertNotIn('body',self.client.get(self.base+'/api/history').json()['items'][0])
        self.assertNotIn('body',self.client.get(self.base+'/api/state').json()['runs'][0])
        self.assertEqual(self.client.get(self.base+'/api/activity').json()['unread'],1)
        self.post('notifications/read',all=True)
        self.assertEqual(self.client.get(self.base+'/api/activity').json()['unread'],0)
        self.post('logout')
        self.post('register',name='bob',email='bob@example.com',password='correct-example-password')
        self.assertFalse(self.client.get(self.base+'/api/state').json()['runs'])
        self.assertEqual(self.client.get(self.base+'/api/job',params={'id':key}).status_code,404)
        self.assertEqual(self.client.get(self.base+'/api/report',params={'id':run_id}).status_code,404)
        self.assertEqual(self.client.get(self.base+'/api/notifications').json()['total'],0)
        self.assertEqual(self.post('generate',slug=slug,modelId=model_id).status_code,400)
        self.assertEqual(self.client.get(self.base+'/accounts.py').status_code,404)
