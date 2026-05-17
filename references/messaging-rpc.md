# Messaging & RPC（Host ↔ Target 通信）

Frida 的两端通信有三套机制：单向 **send**、双向 **send/recv**、以及结构化 **rpc.exports**。

## send (target → host)

JS 端（target）发任意 JSON 可序列化值：

```javascript
send(1337);                          // number
send('hello');                       // string  
send({ event: 'open', path: '/x' }); // object
send({ kind: 'data' }, payload);     // 第 2 个参数 = ArrayBuffer，作为 binary 一起发
```

Python 端（host）收：
```python
def on_message(message, data):
    # message['type'] == 'send'
    # message['payload'] = JS 发的 JSON 值
    # data 是 bytes 或 None
    print(message['payload'], len(data) if data else 0)

script.on('message', on_message)
```

### binary payload

二进制大数据走 `data` 参数，不进 JSON（性能、avoid base64 膨胀）：

```javascript
// target
const buf = ptr('0x1234').readByteArray(4096);
send({ type: 'dump', addr: '0x1234' }, buf);
```
```python
# host
def on_message(msg, data):
    if msg['payload']['type'] == 'dump':
        open(f"{msg['payload']['addr']}.bin", 'wb').write(data)
```

### error 消息

target 抛未捕获异常会被 Frida 包成 type='error' 的 message：
```python
# message['type'] == 'error'
# message['description'], message['stack'], message['fileName'], message['lineNumber'], message['columnNumber']
```
所以 host 端 `on_message` 一般要分支处理 send / error。

## recv (host → target)

Target 端等 host 发的消息：

```javascript
recv('event-type', function (msg) {
  // msg.payload = host 发的内容
  console.log(msg.payload);
});
// 立刻返回，不阻塞。一次 recv 接一条消息，要继续就再 recv。
```

**类型过滤**：第 1 参数是消息 `type` 字段值，只接匹配的。`recv(cb)` 不过滤接所有。

Host 端发：
```python
script.post({'type': 'event-type', 'payload': 42})
# 带 binary
script.post({'type': 'cmd'}, b'\x00\x01')
```

JS 端拿 binary：
```javascript
recv('cmd', function (msg, data) {
  // data 是 ArrayBuffer
  console.log(new Uint8Array(data));
});
```

### 阻塞等待 (op.wait)

`recv` 返回一个 `op` 对象，`op.wait()` 阻塞直到消息到。能在 onEnter 里做"暂停-请示-继续"：

```javascript
Interceptor.attach(target, {
  onEnter(args) {
    send({ q: 'should I tamper?', arg: args[0].toInt32() });
    const op = recv('reply', msg => {
      if (msg.payload === 'yes') {
        args[0] = ptr(0);
      }
    });
    op.wait();    // 阻塞当前线程直到 host 发 reply
  }
});
```

Host 端配合：
```python
def on_message(msg, data):
    if msg['payload'].get('q'):
        # 简单决策后 reply
        script.post({'type': 'reply', 'payload': 'yes'})
```

⚠ `op.wait()` 阻塞**当前线程**。如果该线程持锁，会死锁。仅在能接受阻塞的场景用。

## rpc.exports (双向 RPC，推荐)

最干净的结构化 API。Target 端声明函数：

```javascript
// target.js
rpc.exports = {
  // 同步函数
  hello(name) {
    return `hi ${name}`;
  },

  // 异步函数（推荐用 async）
  async dumpMemory(addr, size) {
    const a = ptr(addr);
    const data = a.readByteArray(parseInt(size));
    return data;     // ArrayBuffer 会作 binary 高效返回
  },

  // 抛错就在 host 端变成 Exception
  riskyOp() {
    throw new Error('boom');
  },

  // 名字 camelCase → host 端可能是 snake_case（python 友好），看 binding
  listModules() {
    return Process.enumerateModules().map(m => m.name);
  }
};
```

Host (Python)：
```python
script.load()
api = script.exports_sync     # sync 版本

print(api.hello('frida'))                # 'hi frida'
print(api.list_modules())                # ['libc.so', ...]  注意命名转换
                                         # camelCase → snake_case
data = api.dump_memory('0x1234', 1024)   # bytes
try:
    api.risky_op()
except Exception as e:
    print('failed:', e)
```

⚠ **命名转换**：JS `dumpMemory` ↔ Python `dump_memory`。如果想保持原名用 `script.exports_sync.dumpMemory(...)` 也可以（双向都允许）。

### async exports

JS exports 函数返回 Promise（用 async）的，host 端用 `exports`（不带 sync）：

```python
# Python asyncio
api = script.exports
result = await api.dump_memory('0x1234', 1024)
```

### 在 exports 里跟 send 配合

```javascript
rpc.exports = {
  startMonitor() {
    Interceptor.attach(Module.getGlobalExportByName('open'), {
      onEnter(args) {
        send({ event: 'open', path: args[0].readUtf8String() });
      }
    });
    return 'started';
  },
  stopMonitor() {
    Interceptor.detachAll();
    return 'stopped';
  }
};
```
Host 端先 `api.start_monitor()`，然后通过 `script.on('message', ...)` 收持续事件，最后 `api.stop_monitor()`。

## 何时用哪个

| 需求 | 用什么 |
|---|---|
| Target 单向报告事件流 | `send(...)` + `script.on('message')` |
| Target 偶尔问 host 个问题（阻塞 OK） | `send + recv + op.wait()` |
| Host 调 target 函数拿结果（最常见） | `rpc.exports` |
| 传大块二进制 | `send(..., binary_buf)` 第 2 参 / rpc 返回 ArrayBuffer |
| Streaming 大 dump | 分块 send，host 累积 |

## 高效大块传输

```javascript
// 别这样（base64 膨胀 33%）
send({ data: base64Encode(bigBuf) });

// 这样（zero-copy 经底层 frida-core 协议）
send({ kind: 'mem-dump', addr: '0x...', size: bigBuf.byteLength }, bigBuf);
```

## 实战：拿 host LLM 决策 hook 行为

```javascript
// target
rpc.exports = {
  async classifyAndHook(addrStr) {
    const addr = ptr(addrStr);
    // 拿到附近反汇编
    const insns = [];
    let p = addr;
    for (let i = 0; i < 10; i++) {
      const inst = Instruction.parse(p);
      insns.push(`${inst.address} ${inst.mnemonic} ${inst.opStr}`);
      p = p.add(inst.size);
    }
    return insns.join('\n');
  }
};
```
```python
api = script.exports_sync
disasm = api.classify_and_hook('0x1234')
prompt = f"Is this a check function?\n{disasm}"
# ... 决策后回头 attach
```

适合做"自动逆向"流水线。

## 错误处理 patterns

### Target 端不要让异常抛出去

```javascript
Interceptor.attach(addr, {
  onEnter(args) {
    try {
      this.path = args[0].readUtf8String();
      send({ path: this.path });
    } catch (e) {
      send({ error: e.message });
    }
  }
});
```
否则进程可能 crash（取决于异常路径）。

### Host 端 message 路由

```python
class MessageHandler:
    def __init__(self):
        self.routes = {}
    def on(self, type_, fn):
        self.routes[type_] = fn
    def __call__(self, msg, data):
        if msg['type'] != 'send': 
            print(msg); return
        t = msg['payload'].get('type')
        fn = self.routes.get(t)
        if fn: fn(msg['payload'], data)

h = MessageHandler()
h.on('open', lambda p, d: print('open', p['path']))
h.on('crypto', lambda p, d: ...)
script.on('message', h)
```

## Limits

- **每条 message 默认有大小上限**（约几 MB，看 frida-core 配置）。大数据用 binary payload 或分块。
- **`script.post` 是异步**：发完立刻返回，target 何时收到不保证（很快但不同步）。
- **多个 `recv` 同一 type**：只有最近一个 callback 有效。
