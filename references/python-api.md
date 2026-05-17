# Python API（Host 端）

控制端 SDK，跑在你 PC 上。**必须在已激活的 uv venv 里**安装与运行（`uv pip install frida-tools`，参考 [installation.md](installation.md)）。

⚠ **如果脚本用 Java/ObjC bridge**：Frida 17.x 起 bridge 不再 auto-load。`session.create_script(JS_TEXT)` 加载的脚本若引用 `Java` / `ObjC` 全局会报 `ReferenceError`，**必须先用 `frida-compile` 把 agent 跟 bridge bundle 成单文件 JS** 再 load。详见 [js-api-bridges.md](js-api-bridges.md) "17.x 重大变化"。

## 顶级模块

```python
import frida

frida.__version__              # '17.9.10'
frida.get_local_device()       # 本机
frida.get_usb_device()         # USB（首个）
frida.get_usb_device(timeout=2)
frida.get_remote_device()      # 默认 127.0.0.1:27042
frida.get_device_manager()     # DeviceManager
frida.get_device(id='emulator-5554')
frida.enumerate_devices()      # 列所有 device
```

`Device` 对象就是后续所有操作的入口。

## Device

```python
device = frida.get_usb_device()

device.id                      # 'usb-...'
device.name                    # 'Pixel 6'
device.type                    # 'local' | 'remote' | 'usb'
device.is_lost                 # 设备掉线则 True

# 进程
device.enumerate_processes()   # [Process(pid, name), ...]   ⚠ name 是 process name（如 'Settings'），不是 identifier
device.enumerate_applications()# [Application(identifier, name, pid, parameters), ...]   ⚠ identifier 是包名（如 'com.android.settings'），pid 为 0 表示未运行
device.get_process('com.x.app')# 单进程，多匹配会报 ProcessNotFoundError
device.get_process(12345)      # 按 PID

# spawn / attach / kill / resume
pid = device.spawn(['com.target.app'])   # spawn 接受 application identifier (包名)
session = device.attach(pid)
# ... script.load() ...
device.resume(pid)                       # spawn 后必须 resume

device.kill(pid)

# ⚠ attach 不接受 application identifier！它只认 process name 或 PID。
#   常见错误：device.attach('com.android.settings')
#             → ProcessNotFoundError: unable to find process with name 'com.android.settings'
#   原因：Android 上 process name 通常是 App 显示名（'Settings'），不是包名。
#
# 正确做法 1: 按 process name（如果你知道）
device.attach('Settings')

# 正确做法 2（推荐生产）: 用 enumerate_applications 查 PID，再按 PID attach
PACKAGE = 'com.android.settings'
app = next((a for a in device.enumerate_applications() if a.identifier == PACKAGE), None)
if not app or not app.pid:
    raise RuntimeError(f'{PACKAGE} not running; use device.spawn([PACKAGE])')
session = device.attach(app.pid)
```

### spawn 选项

```python
# spawn 时设置环境变量（Linux/macOS）
pid = device.spawn(
    program='./binary',
    argv=['./binary', '-x'],
    envp=[f'{k}={v}' for k, v in os.environ.items()],
    cwd='/tmp',
    stdio='inherit'           # 'inherit' | 'pipe'
)

# Android: spawn package
pid = device.spawn('com.target.app')
# 等同于:
pid = device.spawn(['com.target.app'])
```

### 监听设备/进程事件

```python
def on_spawn_added(spawn):
    print('+ spawn', spawn.pid, spawn.identifier)
    device.resume(spawn.pid)

def on_child_added(child):
    print('+ child', child.pid, child.path)

device.on('spawn-added', on_spawn_added)
device.on('child-added', on_child_added)
device.on('process-crashed', lambda c: print('crash', c))
device.on('output', lambda pid, fd, data: print(fd, data))
device.on('lost', lambda: print('device lost'))

# 启用 spawn 网关（拦截所有新 spawn）
device.enable_spawn_gating()
device.enumerate_pending_spawn()
device.disable_spawn_gating()
```

`spawn_gating` 配合 `spawn-added` 监听，可以等任意进程出生再 attach。**抓初始化早期代码、follow `exec` 的 child 必备。**

## Session

`device.attach(pid)` 返回 Session。

```python
session = device.attach(pid)
session.is_detached
session.detach()

# Script 创建
script = session.create_script(source_code)
script = session.create_script_from_bytes(compiled_bytes)
script = session.compile_script(source_code, name='agent')  # 返回 bytes

# 大型脚本用 compile_script 预编译，create_script_from_bytes 加载，省启动时间

# Children gating (跟踪进程 fork/exec 的子进程)
session.enable_child_gating()
session.disable_child_gating()
session.on('detached', lambda reason: print('detached:', reason))
```

### Detach reason

`session.on('detached', cb)` 的 reason：
- `'application-requested'` — 你主动 detach 的
- `'process-terminated'` — 进程死了
- `'process-replaced'` — exec() 后被替换
- `'server-terminated'` — frida-server 挂了
- `'device-lost'` — USB 断开

## Script

```python
script = session.create_script("""
  Interceptor.attach(Module.getGlobalExportByName('open'), {
    onEnter(args) { send(args[0].readUtf8String()); }
  });
""")

script.on('message', on_message)
script.on('destroyed', lambda: print('script destroyed'))
script.load()                  # 必须调，否则 JS 不运行
# ... 用一会儿 ...
script.unload()
```

### message handler

```python
def on_message(message, data):
    # message 是 dict
    # data 是 bytes 或 None（如果 send 的第二个参数有 binary payload）
    if message['type'] == 'send':
        payload = message['payload']
        print('[send]', payload)
        if data:
            print('  + binary', len(data), 'bytes')
    elif message['type'] == 'error':
        print('[!] error:')
        print(' ', message['description'])
        print(' ', message['stack'])
        print(' ', message.get('fileName'), message.get('lineNumber'))

script.on('message', on_message)
```

### 给 script 发消息

```python
# JS: recv('event-type', payload => { ... }).wait();
script.post({'type': 'event-type', 'payload': 42})
script.post({'type': 'bin'}, b'\x00\x01\x02')   # 带 binary payload
```

### Exports（RPC）

JS 端：
```javascript
rpc.exports = {
  hello(name) { return `hi ${name}`; },
  add(a, b)   { return a + b; }
};
```

Python 端：
```python
script.load()
api = script.exports_sync       # 或 script.exports (deprecated alias)
print(api.hello('frida'))       # 'hi frida'
print(api.add(2, 3))            # 5

# 异步版本（asyncio）
api_async = script.exports
result = await api_async.hello('async')
```

RPC 函数返回 Promise 在 JS 端：
```javascript
rpc.exports = {
  async download() {
    const data = await fetchFromTarget();
    return data;
  }
};
```

## Streams

文件传输 / pipe 给 target：

```python
# 不常用，看 frida-tools 里 frida-push.py 实现作参考
```

## Compile-once 模式（生产环境推荐）

```python
import frida

# 1. 把脚本预编译成 bytes（启动加速）
bytes_blob = frida.compile_script(
    source='./agent/index.js',
    name='agent',
    runtime='qjs'              # 'qjs' (默认) | 'v8'
)
# 也可以用 frida-compile CLI 提前编译

# 2. 多次使用同一份 bytes
def run():
    session = frida.get_usb_device().attach('com.x.app')
    script = session.create_script_from_bytes(bytes_blob)
    # ...
```

## 完整骨架（生产可用）

```python
#!/usr/bin/env python3
import argparse, sys, frida, threading

def on_message(message, data):
    if message['type'] == 'send':
        print(message['payload'])
    else:
        print(message, file=sys.stderr)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('target')
    ap.add_argument('--spawn', action='store_true')
    ap.add_argument('--usb', action='store_true')
    ap.add_argument('--script', required=True)
    args = ap.parse_args()

    device = frida.get_usb_device(timeout=3) if args.usb else frida.get_local_device()

    pid = None
    if args.spawn:
        pid = device.spawn(args.target)
        session = device.attach(pid)
    else:
        session = device.attach(args.target)

    with open(args.script) as f:
        source = f.read()
    script = session.create_script(source)

    detached = threading.Event()
    def on_detached(reason, crash=None):
        print(f'detached: {reason}', file=sys.stderr)
        detached.set()
    session.on('detached', on_detached)

    script.on('message', on_message)
    script.load()

    if pid:
        device.resume(pid)

    try:
        detached.wait()
    except KeyboardInterrupt:
        pass
    finally:
        try: script.unload()
        except: pass
        try: session.detach()
        except: pass

if __name__ == '__main__':
    main()
```

用法：
```bash
python tool.py com.target.app --usb --spawn --script agent.js
```

## DeviceManager（高级）

监听设备插拔：

```python
mgr = frida.get_device_manager()
mgr.on('added', lambda d: print('+', d.name))
mgr.on('removed', lambda d: print('-', d.name))
mgr.on('changed', lambda: print('changed'))

# 远程
mgr.add_remote_device('1.2.3.4:27042')
mgr.remove_remote_device('1.2.3.4:27042')
```

## 异常类型

```python
frida.ProcessNotFoundError
frida.ProcessNotRespondingError
frida.InvalidArgumentError
frida.PermissionDeniedError
frida.AddressInUseError
frida.TimedOutError
frida.NotSupportedError
frida.ProtocolError
frida.TransportError
frida.ServerNotRunningError
frida.ExecutableNotFoundError
frida.ExecutableNotSupportedError
```

抓异常做 retry / 友好报错很有用。

## 性能 tips

1. **大量消息频繁 send 会拖慢**：用 batch（JS 侧累积，setTimeout 批量 send）或 `Memory.copy` 到大 buffer 一次性 send + binary payload。
2. **`exports_sync` 比 `exports` 快**（在同步代码里）。需要异步才用 `exports`。
3. **多次 attach 同一进程**：复用 Device，不要每次 `get_usb_device()`。
4. **预编译脚本**：用 `frida-compile` 出 bytes，`create_script_from_bytes` 加载。
