# Best Practices & Troubleshooting

## Best Practices

### 1. 字符串分配的生命周期

**❌ 错**：
```javascript
Interceptor.attach(open, {
  onEnter(args) {
    args[0] = Memory.allocUtf8String('/tmp/fake');
    // 函数返回 onEnter 后，本地 alloc 没引用 → GC → 野指针
  }
});
```

**✅ 对**：
```javascript
Interceptor.attach(open, {
  onEnter(args) {
    const fake = Memory.allocUtf8String('/tmp/fake');
    this.fake = fake;          // 挂 this（per-invocation 持久）
    args[0] = fake;
  }
});
```

**也对**（要让 buffer 跨多次调用存活）：
```javascript
const persistent = Memory.allocUtf8String('forever');
Interceptor.attach(open, {
  onEnter(args) { args[0] = persistent; }
});
```

### 2. 重复读 args 的开销

`args[N]` 不是普通数组下标，每次都查 native ABI 转换。频繁读同一个：

**❌**：
```javascript
onEnter(args) {
  if (args[0].isNull()) return;
  console.log(args[0].toInt32());
  send(args[0].readUtf8String());
}
```

**✅**：
```javascript
onEnter(args) {
  const a0 = args[0];
  if (a0.isNull()) return;
  console.log(a0.toInt32());
  send(a0.readUtf8String());
}
```

### 3. 避免硬编码地址

**❌**：
```javascript
Interceptor.attach(ptr('0x12345'), { ... });   // 跨设备/版本必崩
```

**✅**（按优先级）：
```javascript
let addr = Module.findGlobalExportByName('target_func');
if (!addr) addr = DebugSymbol.fromName('target_func').address;
if (!addr) {
  const r = new ApiResolver('module');
  const m = r.enumerateMatches('exports:libtarget.so!target_func*')[0];
  if (m) addr = m.address;
}
if (!addr) throw new Error('cannot resolve target_func');
Interceptor.attach(addr, { ... });
```

对未导出函数用模块基址 + 偏移（依然不稳，至少限定到 module 版本）：
```javascript
const m = Process.getModuleByName('libtarget.so');
const offset = 0x1234;        // 通过 IDA 静态分析得到
const addr = m.base.add(offset);
```

### 4. 不在 hook callback 里做重活

`onEnter`/`onLeave` 阻塞被 hook 的线程。慢操作（大量 send、复杂计算、Java 反射）会让 App 卡顿甚至 ANR。

**轻量化做法**：
- 用 `send` 把数据扔给 host 处理
- 用 `Worker` 在另一个 JS thread 做计算
- 用 CModule 写 C 实现热路径
- 对极高频 hook 用 `Interceptor.replaceFast`

### 5. spawn vs attach 时机

**永远 spawn 抓初始化代码**（SSL pinning、root detection、anti-debug、加固解密）：
```python
pid = device.spawn(['com.target.app'])
session = device.attach(pid)
script.load()
device.resume(pid)
```

attach 在已运行进程上，错过 `Application.onCreate`、`JNI_OnLoad`、动态库 ctor。

### 6. Handle JS 异常，否则崩进程

```javascript
Interceptor.attach(target, {
  onEnter(args) {
    try {
      // 你的逻辑
    } catch (e) {
      send({ error: e.message, stack: e.stack });
    }
  }
});
```

未捕获异常会让 Frida 关闭脚本（且 detach reason 可能不直观）。

### 7. 用 ModuleMap 加速地址归属判断

```javascript
// 慢
function isInteresting(addr) {
  const m = Process.findModuleByAddress(addr);
  return m && m.name.startsWith('libtarget');
}

// 快（一次性建索引，反复用）
const map = new ModuleMap(m => m.name.startsWith('libtarget'));
function isInteresting(addr) { return map.has(addr); }
```

### 8. 大数据用 binary payload

```javascript
// ❌ 大 buffer base64 → JSON 膨胀 33%
send({ data: base64Encode(bigBuf) });

// ✅ 第 2 参数走零拷贝
send({ kind: 'mem' }, bigBuf);
```

### 9. 预编译生产脚本

启动慢？用 `frida-compile` 或 Python `frida.compile_script` 预编译，部署 bytes，节省 V8/QuickJS 启动解析时间。

### 10. 用 rpc.exports 而不是无脑 send/recv

结构化 RPC 比手工消息路由清晰，host 端原生异常传播：

```javascript
// JS
rpc.exports = {
  async dumpClass(name) {
    const C = Java.use(name);
    return C.class.getDeclaredMethods().map(m => m.toString());
  }
};
```
```python
print(api.dump_class('com.x.Y'))
```

---

## Troubleshooting

### "Unable to connect to remote frida-server"

排查顺序：
1. `adb devices` 看设备在不在
2. `adb shell ps -A | grep frida` 看 server 在不在
3. `adb shell /data/local/tmp/frida-server --version` 看版本
4. host: `pip show frida` 看 host 版本
5. **版本不一致**：升级或降级到匹配
6. 端口被改：`frida-ps -H 127.0.0.1:31337`
7. `adb forward tcp:27042 tcp:27042` 强制转发
8. SELinux：`adb shell getenforce`, `adb shell setenforce 0`（要 root）

### "frida: error: unrecognized arguments: --no-pause"

`--no-pause` flag 在 Frida 17.x 已**移除**。旧版 spawn 后默认是 paused，要 `--no-pause` 才立即 resume；17.x 把语义反过来：默认就立即 resume，要保持 pause 用 `--pause`。

| 旧（≤ 16.x） | 新（17.x） |
|---|---|
| `frida -U -f app -l hook.js`（pause） | `frida -U -f app -l hook.js --pause` |
| `frida -U -f app -l hook.js --no-pause`（立即 resume） | `frida -U -f app -l hook.js`（默认就立即 resume） |

老博客 / GitHub gist / README 大量带 `--no-pause`，直接删掉那个 flag 即可。

### "ReferenceError: 'Java' is not defined" / "'ObjC' is not defined"

**Frida 17.x 起 Java / ObjC bridge 不再 auto-load** 到每个脚本。这是 17.0 的破坏性变化。症状：脚本一加载就抛 `ReferenceError`，hook 一个都装不上。

**影响范围**：仅当你用 Python / Node.js `session.create_script(JS_TEXT)` 加载脚本时出现。`frida -U -l script.js` CLI 模式不受影响（CLI 自动注入 bridge 兜底）。

**修复**：用 `frida-compile` 把脚本和 bridge bundle 成单文件 JS：

```bash
# 一次性
npm init -y && npm install frida-java-bridge
# agent.js 顶部：
#   import Java from 'frida-java-bridge';
# 然后：
frida-compile agent.js -o _agent.js
```

Python 端 load `_agent.js`（不是 agent.js）。完整工作流见 [js-api-bridges.md](js-api-bridges.md#标准-bundle-工作流一次设置反复用)。

### "ProcessNotFoundError: unable to find process with name 'com.x.app'"（attach 时）

`device.attach()` 的参数是 **process name** 或 **PID**，**不接受 application identifier**（包名）。Android 上 process name 通常和包名不同：

| Application identifier | Process name |
|---|---|
| `com.android.settings` | `Settings` |
| `com.google.android.apps.maps` | `Maps` |
| `com.android.calculator2` | `Calculator` |

**修复**：用 `enumerate_applications()` 查当前 PID，再按 PID attach：

```python
PACKAGE = 'com.android.settings'
app = next((a for a in device.enumerate_applications() if a.identifier == PACKAGE), None)
if not app or not app.pid:
    raise RuntimeError(f'{PACKAGE} not running')
session = device.attach(app.pid)
```

`device.spawn([PACKAGE])` 接受 identifier，是另一回事（spawn 用 identifier，attach 用 PID/name）。

### Java.perform 的 callback 永远不执行（Java.available 是 true）

**症状**：spawn 模式下 `Java.perform(cb)` 调用了，但 `cb` 从未触发，即便 `Java.available === true` 且等 10s+。

**根因**：`Java.perform` 在 `factory.loader === null` 时把 `cb` 推入 `_pendingVmOps`，等内部钩到 ClassLoader 创建时机才 drain。某些 Android 版本 / ROM 上这个唤醒信号不可靠（实测 Android 16 + Pixel 9 + LineageOS）。

**修复**：改用 `Java.performNow`，它直接在 VM 上执行 `cb`，并在 loader=null 时通过 `ActivityThread.currentApplication()` 主动初始化 factory.loader：

```javascript
// ❌ spawn 模式可能不触发：
Java.perform(() => { ... });

// ✅ spawn 模式安全：
Java.performNow(() => { ... });
```

attach 已运行 App 时两者都行；**spawn 默认用 `performNow`**。

### "ambiguous name; it matches: ..."

`frida.attach('chrome')` 命中多个进程：
```python
# 用 PID 精确
session = frida.attach(12345)

# 或者用完整名 / 标识符
session = device.attach('com.android.chrome')
```

### "Failed to attach: ptrace ... operation not permitted"

Linux 上 ptrace 默认限制非 child：
```bash
sudo sysctl kernel.yama.ptrace_scope=0
```
永久：写 `/etc/sysctl.d/10-ptrace.conf` `kernel.yama.ptrace_scope = 0`

### macOS "task_for_pid returned '(os/kern) failure'"

SIP / 签名问题：
```bash
sudo security authorizationdb write system.privilege.taskport allow
```
不行就把目标二进制复制到非系统路径：
```bash
cp /usr/bin/cat /tmp/cat && frida -n cat /tmp/cat
```

### "ImportError: dynamic module does not define init function"

Python 版本/解释器不匹配 frida 包的 ABI。**根本原因 99% 是没在显式激活的 venv 里跑**：装 frida 时是 .venv 里的 3.11，跑脚本时 shell 没激活 venv，python 落到了系统 3.12 / conda base，C extension 加载失败。

**先诊断当前到底在哪个解释器**：
```bash
# Windows
where python
# macOS / Linux
which python
```
如果不是 `.venv\Scripts\python.exe`（Windows）或 `.venv/bin/python`（Unix），就是没激活或激活错了。

**正确做法 —— 用 uv 重建 .venv，显式激活，再装**：
```bash
# 1. 卸掉之前可能装到系统的污染
pip uninstall -y frida frida-tools

# 2. 项目目录里重建 .venv（先删旧的）
deactivate 2>/dev/null
rm -rf .venv                                  # Windows: rmdir /s /q .venv
uv venv                                       # 用 uv 默认 Python；若仍报相同 ABI 错，再加 --python 3.12 之类显式指定

# 3. 显式激活
.\.venv\Scripts\Activate.ps1                  # Windows PowerShell
# 或 source .venv/bin/activate                # macOS/Linux
# Prompt 前应出现 (.venv) 标记，再验一次 where/which python

# 4. 激活态下装
uv pip install frida-tools

# 5. 激活态下跑脚本
python my_script.py
```

详见 [installation.md](installation.md)。

**临时应急（不推荐，治标不治本）**：
```bash
python --version
pip install --force-reinstall --upgrade frida frida-tools
```
裸 pip 治标不治本，下次切 Python 必复发。

### "Script.load() does not return" / 卡住

通常是 spawn 模式忘了 resume：
```python
pid = device.spawn(['com.x.app'])
session = device.attach(pid)
script.load()
device.resume(pid)         # ★ 别漏
```

### "Failed to spawn: process did not initialize within X seconds"

- App 启动卡在某个初始化逻辑（被你 hook 卡了？）
- 增大超时：`device.spawn(..., on_uninitialized_timeout=60)` 不存在，实际通过 `frida.get_device(timeout=…)` 控制
- 检查是不是 SELinux 拦截

### Java.use 报 ClassNotFoundException

- 类还没加载（提前 hook）→ 用 spawn 模式 + `Java.perform`
- 多 ClassLoader → 用 `Java.enumerateClassLoaders` 逐个找：
  ```javascript
  Java.enumerateClassLoaders({
    onMatch(loader) {
      try {
        Java.classFactory.loader = loader;
        const C = Java.use('com.x.HiddenClass');
        console.log('found in', loader);
      } catch (e) {}
    },
    onComplete() {}
  });
  ```
- 加固 → 类是运行时解密的，要等加密器把类加载到 ClassLoader 后再 hook

### "Java.perform crash" / `Error: VM not available`

调用 Java API 前没 attach 到 JVM。`Java.perform` 应该包裹**所有** Java 操作。

### Stalker 后进程卡死

- 减小 follow 范围（exclude 系统库）
- 降低 event granularity（不要 `exec: true`）
- 调高 `Stalker.queueCapacity`
- 用 `onCallSummary` 代替 `onReceive`

### "RPC peer disconnected" / session unexpectedly closed

- frida-server 崩了：去 device 看 dmesg / logcat
- target 进程死了
- USB 断开
- frida-server 被 App 杀了（root detection 反过来杀 frida-server）

### Android 上 Frida-server 启动后 App 闪退

被检测到。立即对策：
1. 改 frida-server 进程名
2. 换非默认端口
3. 看 `anti-detection.md`

### NSURLSessionTask 没被 hook 到

iOS 上很多网络走 NSURLSession 的 task delegate，hook delegate 实例方法时要先 `Java.choose` 类似地找运行时实例，或者 hook 创建时机：

```javascript
const URLSession = ObjC.classes.NSURLSession;
const orig = URLSession['- dataTaskWithRequest:completionHandler:'].implementation;
URLSession['- dataTaskWithRequest:completionHandler:'].implementation = ObjC.implement(
  URLSession['- dataTaskWithRequest:completionHandler:'],
  function (self, sel, req, completion) {
    const r = new ObjC.Object(req);
    console.log(r.URL().absoluteString().toString());
    return orig(self, sel, req, completion);
  }
);
```

### hook 似乎生效但行为没变

- 漏 hook：用 `frida-trace` 全 scan，看你以为的入口是否被实际调用
- 多线程：另一个线程没经过你 hook 的路径
- inline 编译：Java 方法被 JIT/AOT inline 了 → `Java.deoptimizeEverything()`
- 多处冗余检查：grep 关键字找全所有点
- 时序：你 hook 时机太晚，目标早就跑完了 → spawn

### "AttributeError: 'frida' object has no attribute 'find_module_by_name'"

Frida 17.x 改了 API。旧 16.x 代码：
- `Module.findExportByName(null, name)` → `Module.findGlobalExportByName(name)`
- `Memory.protect(...)` 签名变化（看官方 changelog）

升级时跑一次 `pyflakes` / TS 检查找出过时调用。

### 不知道函数地址 / 名字

```bash
# Android Java
frida-trace -U -j '*!*Login*' -F        # 看类名包含 Login 的所有方法
frida-trace -U -j '*Auth*!*' -F

# Native（按字符串里的关键字猜函数）
frida-trace -U -i '*decrypt*' -i '*verify*' -F

# 静态分析（首选）：IDA / Ghidra / jadx 离线找
```

### 测脚本时频繁重连慢

写一个 watch 脚本：
```bash
frida -U -F -l agent.js --runtime=qjs    # qjs 比 v8 启动快
```
或用 `frida-compile -w` 监视变化自动编译。

### Crash 后没有有用信息

```javascript
Process.setExceptionHandler(d => {
  console.log('CRASH:');
  console.log(JSON.stringify(d, null, 2));
  console.log(Thread.backtrace(d.context, Backtracer.ACCURATE)
    .map(DebugSymbol.fromAddress).join('\n'));
  return false;
});
```

---

## 调试技巧

### hexdump

```javascript
console.log(hexdump(addr, { offset: 0, length: 64, header: true, ansi: true }));
```

### 看符号

```javascript
const sym = DebugSymbol.fromAddress(addr);
console.log(`${sym.moduleName}!${sym.name} +${addr.sub(sym.address)}`);
```

### 反汇编几条

```javascript
let p = addr;
for (let i = 0; i < 5; i++) {
  const inst = Instruction.parse(p);
  console.log(p, inst.mnemonic, inst.opStr);
  p = p.add(inst.size);
}
```

### Java：dump 一个对象所有字段

```javascript
function dump(obj) {
  const cls = obj.getClass();
  const fields = cls.getDeclaredFields();
  fields.forEach(f => {
    f.setAccessible(true);
    console.log(`  ${f.getName()} = ${f.get(obj)}`);
  });
}
```

### 监听所有进程生命周期事件

```python
device.on('spawn-added', lambda s: print('+', s))
device.on('child-added', lambda c: print('  +', c))
device.on('process-crashed', lambda c: print('!', c))
device.enable_spawn_gating()
```

### 把日志写到文件

```python
def on_message(msg, data):
    line = json.dumps(msg) + '\n'
    open('frida.log', 'a').write(line)
script.on('message', on_message)
```
