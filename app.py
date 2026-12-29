"""Local UI. One server handles JSON requests; only the timed sampler runs separately."""
import argparse
import ctypes as ct
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from queue import Queue, Empty

import psutil
from pulse import Store, inspect_pid, observe, compare, decode, encode, duration

ROOT = Path(__file__).resolve().parent


def visible_apps():
    """User-requested picker. Never read window titles or command lines."""
    result = {}
    user = ct.windll.user32
    user.IsWindowVisible.argtypes = [ct.c_void_p]
    user.GetWindowThreadProcessId.argtypes = [ct.c_void_p, ct.POINTER(ct.c_ulong)]
    callback = ct.WINFUNCTYPE(ct.c_int, ct.c_void_p, ct.c_void_p)

    @callback
    def check(hwnd, _):
        if user.IsWindowVisible(hwnd):
            pid = ct.c_ulong()
            user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            if pid.value and pid.value not in result:
                try:
                    result[pid.value] = psutil.Process(pid.value).name()
                except (psutil.Error, OSError):
                    pass
        return 1

    user.EnumWindows(check, None)
    return sorted(result.items(), key=lambda pair: pair[1].casefold())


class Session:
    def __init__(self, folder):
        self.demo = decode((ROOT/'example.csv').read_text(encoding='utf-8-sig'))
        self.store = Store(folder/'history.sqlite3')
        self.pending = None
        self.queue = Queue()
        self.stop = threading.Event()
        self.msg = ''
        self.close = False
        self.last = time.monotonic()
        self.target = {}

    def collect(self,pid,data):
        try:
            self.queue.put(observe(pid,data,self.store.device,self.stop))
        except ValueError as error:
            self.queue.put(str(error))
        except Exception:
            self.queue.put('读取失败，请检查进程是否仍在运行，或改用普通桌面应用。')

    def finish(self):
        if self.pending is None:
            return
        try:
            result = self.queue.get_nowait()
        except Empty:
            return
        self.pending = None
        if self.stop.is_set():
            self.msg = '已取消，未保存'
        elif isinstance(result,str):
            self.msg = result
        else:
            try:
                self.store.add([result])
                self.msg = '采样完成 · 已保存到本机'
            except (ValueError,sqlite3.Error):
                self.msg = '保存失败，请检查空间或导出并清理记录。'

    def handle(self, action, data):
        self.last = time.monotonic()
        self.finish()
        if action == 'quit':
            self.close = True
            self.stop.set()
            return {}
        if action == 'stop':
            self.stop.set()
            return {}
        if action == 'apps':
            return dict(apps=visible_apps())
        if action == 'read':
            pid = data['pid']
            self.target = dict(pid=pid, **inspect_pid(pid))
            return self.target
        if action == 'start':
            if self.pending is not None:
                raise ValueError('已有采样正在进行')
            data['task_ms'] = duration(data.get('task_ms'))
            if not self.target or any(self.target[k]!=data[k] for k in ['pid','app','created']):
                raise ValueError('请重新读取进程')
            if str(data.get('seconds')) not in ('5','15','30','60','120'):
                raise ValueError('窗口时长无效')
            self.stop.clear()
            self.msg = '采样中'
            self.pending = time.monotonic()+int(data['seconds'])
            threading.Thread(target=self.collect,args=(data['pid'],data),daemon=True).start()
            return {}
        if action == 'import':
            incoming = decode(data['text'])
            if any(x['device']=='DEMO' for x in incoming):
                raise ValueError('内置示例不能导入真实记录')
            return dict(count=self.store.add(incoming))
        if action == 'timing':
            if data.get('demo'):
                raise ValueError('示例记录只读')
            self.store.set_duration(data['id'],data['task_ms'])
            return {}
        if action == 'delete':
            self.store.delete(data['id'])
            return {}
        if action == 'status':
            return dict(message=self.msg,left=None if self.pending is None else max(0,round(self.pending-time.monotonic())))
        if action not in ('list','compare','export'):
            raise ValueError('未知操作')
        rows = self.demo if data.get('demo') else self.store.rows()
        if action == 'compare':
            return compare(rows,data['sample'],data['a'],data['b'])
        if action == 'export':
            return dict(csv=encode(rows))
        return dict(rows=rows,device=self.store.device)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def send(self,code,content,mime='application/json'):
        if mime=='application/json':
            content=json.dumps(content,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(content)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        assets = {'/':('index.html','text/html'),'/ui.js':('ui.js','text/javascript'),'/ui.css':('ui.css','text/css')}
        if self.path not in assets or self.headers.get('Host')!=self.server.host:
            return self.send(404,{})
        name,mime=assets[self.path]
        self.send(200,(ROOT/name).read_bytes(),mime)

    def do_POST(self):
        if (self.headers.get('Host')!=self.server.host or self.headers.get('Origin')!='http://'+self.server.host
                or not hmac.compare_digest(self.headers.get('X-Pulse','').encode(),self.server.key.encode())
                or self.headers.get('Content-Type')!='application/json' or not self.path.startswith('/api/')):
            return self.send(403,{})
        try:
            size=int(self.headers.get('Content-Length',-1))
            if not 0<size<=4*1024*1024:
                raise ValueError('输入过大，请分批导入')
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError('需要对象')
            result=self.server.session.handle(self.path[5:],data)
        except psutil.Error:
            return self.send(400,{'error':'无法读取目标。请确认 PID，并选择有权访问的普通桌面应用。'})
        except ValueError as exc:
            return self.send(400,{'error':str(exc)[:180]})
        except Exception:
            return self.send(400,{'error':'操作失败，请检查输入和文件权限'})
        self.send(200,result)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--data-dir',type=Path,default=Path(os.environ.get('LOCALAPPDATA',Path.home()))/'VersionPulse')
    args=parser.parse_args()
    args.data_dir.mkdir(parents=True,exist_ok=True)
    session=Session(args.data_dir)
    try:
        with HTTPServer(('127.0.0.1',0),Handler) as srv:
            srv.timeout=.4
            srv.session=session
            srv.host='127.0.0.1:'+str(srv.server_port)
            srv.key=secrets.token_urlsafe(32)
            url='http://'+srv.host+'/#'+srv.key
            print('VersionPulse | local session URL (do not share):\n'+url+'\nPress Ctrl+C to exit.',flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            while not session.close and time.monotonic()-session.last<600:
                srv.handle_request()
                session.finish()
    except KeyboardInterrupt:
        pass
    finally:
        session.stop.set()
        session.store.db.close()


if __name__=='__main__':
    main()
