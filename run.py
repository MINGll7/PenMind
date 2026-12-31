"""Launch the installed loopback-only app. One process per Windows profile."""
from pathlib import Path
import argparse
import json
import os
import socket
import sys
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".deps"))
DEFAULT = Path(os.environ.get('LOCALAPPDATA',Path.home()))/'PenMind'/'library'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=DEFAULT)
    parser.add_argument('--port',type=int,default=49371)
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    import uvicorn
    from server.main import build
    from server import location
    profile=args.data.resolve()
    data=location.current(profile)
    data.mkdir(exist_ok=True,parents=True)
    try:
        lease=location.ServiceLease(data)
    except OSError:
        client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(40):
            try:
                marker=location.current(profile)/'service.port'
                url='http://127.0.0.1:'+str(int(marker.read_text()))+'/'
                if json.load(client.open(url+'health',timeout=.5)).get('app')=='PenMind':
                    if not args.no_browser:
                        webbrowser.open(url)
                    return
            except (OSError, ValueError):
                pass
            time.sleep(.25)
        raise RuntimeError('未能锁定知识库，请检查目录写入权限或稍后再试。')
    if not (ROOT/'dist'/'index.html').exists():
        raise RuntimeError('缺少本地页面，请先重新构建前端。')
    listener=socket.socket()
    if os.name=='nt':
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
    try:
        listener.bind(('127.0.0.1',args.port))
    except OSError:
        listener.bind(('127.0.0.1',0))
    port=listener.getsockname()[1]
    app=build(profile,port,shutdown=lambda:setattr(server,'should_exit',True),lease=lease)
    cfg=uvicorn.Config(app,host='127.0.0.1',port=port,access_log=False,log_config=None,
                       proxy_headers=False,timeout_graceful_shutdown=2)
    server=uvicorn.Server(cfg)
    lease.marker.write_text(str(port))
    url=f'http://127.0.0.1:{port}/'
    if not args.no_browser:
        import threading
        def open_page():
            for _ in range(150):
                if server.started:
                    webbrowser.open(url)
                    return
                time.sleep(.1)
        threading.Thread(target=open_page,daemon=True).start()
    else:
        print(url,flush=True)
    try:
        server.run(sockets=[listener])
    finally:
        lease.close()


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        if not sys.stderr and os.name=='nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(0,str(exc),'笔记性 · 启动失败',16)
        else:
            raise
