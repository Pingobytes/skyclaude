"""Test only: run SkyClaude on the private compositor. All input goes to its
fake-input protocol; /dev/uinput (the real desktop) is never opened."""
import os, socket, struct, sys, threading
assert os.environ["WAYLAND_DISPLAY"]=="skynest" and os.environ.get("SKYTEST")
import evdev
from evdev import ecodes as e
class Wl:
    def __init__(s):
        s.s=socket.socket(socket.AF_UNIX); s.s.connect(os.environ["XDG_RUNTIME_DIR"]+"/skynest"); s.lock=threading.Lock()
        s.req(1,1,struct.pack("<I",2)); s.req(1,0,struct.pack("<I",3)); buf=b""; gid=None; done=False
        while not done:
            buf+=s.s.recv(65536)
            while len(buf)>=8:
                o,w=struct.unpack_from("<II",buf); n=w>>16
                if len(buf)<n: break
                b=buf[8:n]; buf=buf[n:]
                if o==2 and w&0xffff==0:
                    g,l=struct.unpack_from("<II",b); name=b[8:8+l-1].decode(); v=struct.unpack_from("<I",b,8+(l+3)//4*4)[0]
                    if name=="org_kde_kwin_fake_input": gid,ver=g,v
                elif o==3: done=True
        assert gid,"no fake input"
        s.req(2,0,struct.pack("<I",gid)+s.st("org_kde_kwin_fake_input")+struct.pack("<II",min(ver,4),4))
        s.req(4,0,s.st("skytest")+s.st("test"))
        threading.Thread(target=lambda:[None for _ in iter(lambda:s.s.recv(65536),b"")],daemon=True).start()
    def st(s,t):
        b=t.encode()+b"\0"; return struct.pack("<I",len(b))+b+b"\0"*(-len(b)%4)
    def req(s,o,op,b=b""):
        with s.lock: s.s.sendall(struct.pack("<II",o,(len(b)+8)<<16|op)+b)
wl=None
class Fake:
    def __init__(s,*a,**k):
        global wl
        wl=wl or Wl(); s.q=[]
    def write(s,t,c,v): s.q.append((t,c,v))
    def syn(s):
        q,s.q=s.q,[]; a={c:v for t,c,v in q if t==e.EV_ABS}
        if a: wl.req(4,9,struct.pack("<ii",a[e.ABS_X]*256,a[e.ABS_Y]*256))
        for t,c,v in q:
            if t==e.EV_KEY: wl.req(4,2 if c>=0x110 else 10,struct.pack("<II",c,v))
            if t==e.EV_REL: wl.req(4,3,struct.pack("<Ii",0 if c==e.REL_WHEEL else 1,-v*15*256))
    def close(s): pass
evdev.UInput=Fake
import skyclaude.linux.kwin as k, skyclaude.linux.uinput as u, skyclaude.linux.video as v
import skyclaude.linux.screen as sc
for m in (k,u,v,sc): m.screen_locked=lambda: False  # this compositor has no lock screen
import skyclaude.linux.monitor as mon
def deaf(monitor, _esc):  # your real mouse and keyboard belong to the real desktop
    monitor._ready.set()
    while not monitor._stop.wait(0.01 if os.environ.get("SKYTEST_MOUSE") else None):
        monitor.handle("mouse_move", None, False)  # SKYTEST_MOUSE=1: a hand that never leaves the mouse
mon.run=deaf
import skyclaude.sky as sky
stop0=sky.Session.stop
async def stop(self):
    f=self.ring.newest()
    if f: open(os.environ["SKYTEST"]+"/last.jpg","wb").write(f.jpeg)
    await stop0(self)
sky.Session.stop=stop
if __name__=="__main__":
    sys.exit(sky.main(sys.argv[1:]))
