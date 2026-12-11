import ctypes, time
from app import hotkeys

user32 = ctypes.windll.user32
class KEYBDINPUT(ctypes.Structure):
    _fields_=[("wVk",ctypes.c_ushort),("wScan",ctypes.c_ushort),("dwFlags",ctypes.c_ulong),("time",ctypes.c_ulong),("dwExtraInfo",ctypes.c_void_p)]
class U(ctypes.Union): _fields_=[("ki",KEYBDINPUT)]
class I(ctypes.Structure): _fields_=[("type",ctypes.c_ulong),("u",U)]
def send(vk, up):
    i=I(); i.type=1; i.u.ki.wVk=vk; i.u.ki.dwFlags=2 if up else 0
    user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(I))

# 1) SendInput 后 GetAsyncKeyState 能否看到
send(0x78, False)
time.sleep(0.05)
state = user32.GetAsyncKeyState(0x78)
send(0x78, True)
print("F9 async state while injected down:", hex(state & 0xFFFF))

# 2) 轮询器能否收到 press/release
events=[]
p = hotkeys.HotkeyPoller("right ctrl", lambda: events.append("press"), lambda: events.append("release"))
print("poller valid:", p.valid, p.combo)
p.start()
time.sleep(0.2)
send(0xA3, False); time.sleep(0.35); send(0xA3, True); time.sleep(0.35)
p.stop()
print("events:", events)