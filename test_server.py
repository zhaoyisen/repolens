import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import requests
import server


class WebFlow(unittest.TestCase):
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
        with patch('analysis_service.generate',return_value=old):
            before=self.post('generate',slug=slug,modelId=model_id).json()['runs'][0]
        with patch('analysis_service.repo_info',return_value={'slug':slug,'version':'b'*40}):
            self.assertEqual(self.client.get(self.base+'/api/repo',params={'slug':slug}).status_code,200)
        changed=self.client.get(self.base+'/api/state').json()
        self.assertEqual(changed['runs'],[before])
        self.assertNotEqual(before['version'],changed['revisions'][slug])
        with patch('analysis_service.generate',return_value={**old,'version':'b'*40}) as refresh:
            after=self.post('generate',slug=slug,modelId=model_id).json()
        self.assertEqual(refresh.call_args.args[2],before)
        self.assertEqual(after['runs'][1],before)
        self.assertEqual(after['runs'][0]['version'],after['revisions'][slug])
        self.post('logout')
        self.post('register',name='bob',email='bob@example.com',password='correct-example-password')
        self.assertFalse(self.client.get(self.base+'/api/state').json()['runs'])
        self.assertNotEqual(self.post('generate',slug='obra/superpowers',modelId=model_id).status_code,200)
        self.assertEqual(self.client.get(self.base+'/accounts.py').status_code,404)
