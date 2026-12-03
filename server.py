"""RepoLens single-host application server. Run python server.py --help."""
import argparse
import json
import mimetypes
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import requests
import accounts
import analysis_service
import ranks
import jobs
import database
from local_config import load_local_env

ROOT = Path(__file__).resolve().parent
STATIC = {'index.html','app.js','personal.js','project.js','activity.js','base.css','tokens.css','style.css','assets/mark.svg'}
REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')
EMPTY = dict(user=None, models=[], runs=[], favorites=[], defaultId='')


def valid_slug(value):
    if not isinstance(value,str) or not REPO.fullmatch(value) or value.split('/')[1] in ('.','..'):
        raise ValueError('请输入有效的公开 GitHub 仓库地址')
    return value.lower()


def wechat_enabled():
    return (os.getenv('REPOLENS_ENABLE_WECHAT')=='1' and all(os.getenv(x) for x in ('WECHAT_APP_ID','WECHAT_APP_SECRET','REPOLENS_PUBLIC_ORIGIN')))


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        # OAuth codes, state and other query parameters must stay out of logs.
        self.log_message('%s %s %s', self.command, self.path.partition('?')[0][:180], code)

    def reply(self, status, data, mime='application/json; charset=utf-8', headers=()):
        if not isinstance(data,bytes):
            data=json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' https://avatars.githubusercontent.com https://github.com; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        for key,value in headers:
            self.send_header(key,value)
        self.end_headers()
        self.wfile.write(data)

    def cookie(self,name):
        cookies=SimpleCookie()
        cookies.load(self.headers.get('Cookie',''))
        return cookies[name].value if name in cookies else ''

    def set_cookie(self,name,value,age):
        secure='; Secure' if self.server.origin.startswith('https://') else ''
        return ('Set-Cookie',f'{name}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax{secure}')

    def state(self, uid):
        result=dict(accounts.state(uid) if uid else EMPTY)
        tracked={x['slug'].lower() for x in result['favorites']+result['runs']}
        result['revisions']=ranks.revisions(tracked) if tracked else {}
        result['wechatAvailable']=wechat_enabled()
        return result

    def dispatch(self):
        path,_,query=self.path.partition('?')
        origin=self.server.origin
        if self.headers.get('Host','').lower()!=urlsplit(origin).netloc.lower() and self.headers.get('Host','').lower() not in self.server.local_hosts:
            return self.reply(403,{'error':'请求主机不正确'})
        if self.command=='POST' and self.headers.get('Origin') not in (None, origin) and not (self.headers.get('Host','') in self.server.local_hosts and self.headers.get('Origin')=='http://'+self.headers['Host']):
            return self.reply(403,{'error':'请求来源不正确'})
        if path=='/healthz' and self.command=='GET':
            if database.mysql_enabled():
                db=database.mysql_connection()
                try:
                    with db.cursor() as cur: cur.execute('SELECT 1')
                finally: db.close()
            return self.reply(200,{'status':'ok'})
        if self.command=='GET' and not path.startswith('/api/'):
            file=path.lstrip('/') or 'index.html'
            if file not in STATIC and not re.fullmatch(r'assets/owners/[A-Za-z0-9-]+\.webp',file):
                return self.reply(404,{'error':'找不到页面'})
            target=ROOT/file
            if not target.is_file():
                return self.reply(404,{'error':'找不到文件'})
            return self.reply(200,target.read_bytes(),mimetypes.guess_type(file)[0] or 'application/octet-stream')
        token=self.cookie('repolens_session')
        uid=accounts.user_id(token) if token else None
        if self.command=='GET':
            params=parse_qs(query)
            if path in ('/api/activity','/api/history','/api/report','/api/job','/api/notifications','/api/jobs'):
                if not uid: return self.reply(401,{'error':'请先登录'})
                page=max(1,int(params.get('page',['1'])[0]))
                if path=='/api/history':
                    return self.reply(200,accounts.history(uid,page,20,params.get('slug',[None])[0]))
                if path=='/api/report' or path=='/api/job':
                    key=params.get('id',[''])[0]
                    item=accounts.run(uid,key) if path=='/api/report' else jobs.get_job(uid,key)
                    return self.reply(200,item) if item else self.reply(404,{'error':'未找到记录'})
                if path=='/api/notifications': return self.reply(200,jobs.notification_page(uid,page,20))
                if path=='/api/jobs': return self.reply(200,jobs.job_page(uid,page,20))
                return self.reply(200,{'unread':jobs.unread_count(uid),'latest':jobs.notifications(uid,1),
                                       'jobs':jobs.list_jobs(uid,10)})
            if path=='/api/state': return self.reply(200,self.state(uid))
            if path=='/api/ranking': return self.reply(200,ranks.ranking())
            if path=='/api/catalog':
                slug=valid_slug(params.get('slug',[''])[0])
                return self.reply(200,self.server.catalog(slug))
            if path=='/api/repo':
                slug=valid_slug(params.get('slug',[''])[0])
                return self.reply(200,self.server.repo(slug))
            if path=='/api/wechat/callback':
                state=params.get('state',[''])[0]
                if not wechat_enabled() or not state or not secrets.compare_digest(self.cookie('repolens_flow'),state):
                    raise ValueError('微信登录已过期，请返回登录页重新扫码')
                code=params.get('code',[''])[0]
                if not code: raise ValueError('未收到微信授权')
                response=requests.get('https://api.weixin.qq.com/sns/oauth2/access_token',params=dict(appid=os.environ['WECHAT_APP_ID'],secret=os.environ['WECHAT_APP_SECRET'],code=code,grant_type='authorization_code'),timeout=12,allow_redirects=False)
                openid=response.json().get('openid') if response.status_code==200 else None
                if not openid: raise ValueError('微信授权失败，请重新登录')
                new_token=accounts.finish_wechat(state,openid,uid)
                return self.reply(303,b'',headers=[('Location','/#/auth?oauth=1'),self.set_cookie('repolens_flow','',0),self.set_cookie('repolens_session',new_token,604800)])
            return self.reply(404,{'error':'找不到接口'})
        if self.headers.get_content_type()!='application/json': return self.reply(415,{'error':'需要 JSON 请求'})
        length=int(self.headers.get('Content-Length','0'))
        if length<0 or length>65536: return self.reply(413,{'error':'请求过大'})
        d=json.loads(self.rfile.read(length) or b'{}')
        if not isinstance(d,dict): raise ValueError('请求格式不正确')
        if path in ('/api/register','/api/login'):
            if not self.server.allow_auth(self.client_address[0]): return self.reply(429,{'error':'请求过于频繁，请稍后再试'})
            new_token=(accounts.register(d.get('name',''),d.get('email',''),d.get('password','')) if path.endswith('register')
                       else accounts.login(d.get('login',''),d.get('password','')))
            return self.reply(200,self.state(accounts.user_id(new_token)),headers=[self.set_cookie('repolens_session',new_token,604800)])
        if path=='/api/wechat/start':
            if not wechat_enabled(): return self.reply(503,{'error':'管理员尚未配置微信网站应用'})
            state=accounts.begin_wechat(uid)
            q=urlencode(dict(appid=os.environ['WECHAT_APP_ID'],redirect_uri=origin+'/api/wechat/callback',response_type='code',scope='snsapi_login',state=state))
            return self.reply(200,{'url':'https://open.weixin.qq.com/connect/qrconnect?'+q+'#wechat_redirect'},headers=[self.set_cookie('repolens_flow',state,600)])
        if not uid: return self.reply(401,{'error':'请先登录'})
        if path=='/api/logout':
            accounts.logout(token)
            return self.reply(200,self.state(None),headers=[self.set_cookie('repolens_session','',0)])
        if path=='/api/profile': accounts.complete_profile(uid,d['name'],d['email'],d['password'])
        elif path=='/api/model': accounts.save_model(uid,d)
        elif path=='/api/model/delete': accounts.delete_model(uid,d['id'])
        elif path=='/api/model/default': accounts.set_default(uid,d['id'])
        elif path=='/api/model/test':
            if d.get('id') and not d.get('key'):
                saved=accounts.model_secret(uid,d['id'])
                if saved['endpoint']==d.get('endpoint') and saved['provider']==d.get('provider'): d['key']=saved['key']
            analysis_service.test_model(d)
            return self.reply(200,{'ok':True})
        elif path=='/api/favorite':
            slug=valid_slug(d.get('slug'))
            enabled=d.get('enabled')
            if not isinstance(enabled,bool): raise ValueError('收藏状态不正确')
            version=self.server.repo(slug)['version'] if enabled else ''
            accounts.favorite(uid,slug,version,enabled)
        elif path=='/api/generate':
            slug=valid_slug(d.get('slug'))
            job=jobs.enqueue(uid,slug,d['modelId'])
            return self.reply(202,job)
        elif path=='/api/notifications/read':
            if d.get('all') is not True and not isinstance(d.get('id'),str): raise ValueError('通知编号无效')
            jobs.mark_read(uid,None if d.get('all') is True else d['id'])
            return self.reply(200,{'unread':jobs.unread_count(uid)})
        else: return self.reply(404,{'error':'找不到接口'})
        return self.reply(200,self.state(uid))

    def handle_api(self):
        try: self.dispatch()
        except (BrokenPipeError,ConnectionResetError): pass
        except (KeyError,TypeError): self.reply(400,{'error':'所需资料不完整'})
        except ValueError as exc: self.reply(400,{'error':str(exc)[:500]})
        except requests.RequestException: self.reply(502,{'error':'上游服务暂时不可用'})
        except Exception as exc:
            self.log_error('internal error: %s',type(exc).__name__)
            self.reply(500,{'error':'服务处理失败，请稍后重试'})
    do_GET=do_POST=handle_api


class Service:
    def catalog(self,slug):
        return analysis_service.public_skill_catalog(slug)

    def repo(self,slug):
        observed=time.time()
        info=analysis_service.repo_info(slug)
        ranks.note_revision(slug,info['version'],info.get('observedAt',observed))
        return info

    def allow_auth(self,address):
        now=time.monotonic()
        with self.lock:
            times=self.attempts[address]
            while times and times[0]<now-60: times.popleft()
            if len(times)>=20: return False
            times.append(now)
            return True


class App(Service,ThreadingHTTPServer):
    pass


def initialize(app,directory,origin):
    if os.getenv('REPOLENS_ENV')=='production' and not os.getenv('REPOLENS_REDIS_URL'):
        raise RuntimeError('Production requires REPOLENS_REDIS_URL')
    directory.mkdir(exist_ok=True,parents=True)
    accounts.init(directory)
    ranks.init(directory)
    jobs.init()
    app.origin=os.getenv('REPOLENS_PUBLIC_ORIGIN',origin).rstrip('/')
    app.local_hosts=set()
    app.lock=threading.Lock()
    app.attempts=defaultdict(deque)


def create_server(host,port,directory,scheduler=True):
    if os.getenv('REPOLENS_ENV')=='production':
        raise RuntimeError('Production web entry point is wsgi:application')
    app=App((host,port),Handler)
    initialize(app,directory,f'http://{host}:{app.server_port}')
    app.local_hosts={f'127.0.0.1:{app.server_port}',f'localhost:{app.server_port}'}
    if scheduler: ranks.start(directory,accounts.tracked_slugs)
    return app


if __name__=='__main__':
    load_local_env()
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default=os.getenv('REPOLENS_HOST','127.0.0.1'))
    parser.add_argument('--port',type=int,default=os.getenv('REPOLENS_PORT','18765'))
    parser.add_argument('--data',type=Path,default=Path(os.getenv('REPOLENS_DATA',str(Path.home()/'.repolens'))))
    args=parser.parse_args()
    create_server(args.host,args.port,args.data).serve_forever()
