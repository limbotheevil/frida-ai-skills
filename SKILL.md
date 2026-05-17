---
name: frida
description: Frida 动态插桩工具包（dynamic instrumentation toolkit）完整知识库 — JavaScript/Python API、Interceptor/Stalker/Memory/Module、ObjC/Java bridge、frida-trace 等 CLI 工具、Android/iOS 部署、SSL pinning bypass、root/JB 检测绕过、反检测对策。**只要用户提到 Frida、frida-server、frida-gadget、frida-trace、动态插桩、hook 函数、注入脚本、运行时分析，或在做 Android/iOS 逆向、移动 App 安全分析、绕过 SSL pinning、dump 内存、追踪原生函数调用、ObjC.classes / Java.use / Java.perform 调用、Interceptor.attach / Stalker.follow 编写，都要使用本 skill。** 涵盖 Frida 17.x 最新 API。
metadata:
  type: skill
  version: 17.9.10
  source: https://frida.re/docs/
---

# Frida 知识库

Frida 是一个跨平台动态插桩工具包，让你把 JavaScript 注入到 Windows/macOS/Linux/iOS/Android 的原生进程里，在不重新编译、不重启的前提下 hook 函数、读写内存、追踪执行流。本 skill 覆盖 Frida 17.x 全栈知识。

## 何时用本 skill

只要任务涉及以下任意一项，立即查阅本 skill：

- 写 Frida JavaScript / Python 脚本（Interceptor.attach、Stalker.follow、Module.getExportByName、Memory.read*、NativeFunction、ObjC.classes、Java.use 等）
- Android / iOS 逆向：hook Java/ObjC 方法、绕过 SSL pinning、绕过 root/JB 检测、dump class、trace 系统调用
- 选型决策：injected (frida-server) vs embedded (Gadget) vs preloaded
- 部署 frida-server 到设备 / 嵌入 frida-gadget 到 APK
- 用 frida-trace、frida-ps、frida-discover、gum-graft 等 CLI 工具
- 排查常见错误：PTRACE 权限、task_for_pid、Python 版本不匹配、多进程歧义
- 反检测：进程被目标识别为 Frida 注入、端口 27042 被检测、Cloak 用法

## 核心心智模型

Frida 的运行时由**两层**构成，理解这个分层能避免 80% 的迷惑：

1. **frida-gum**（C 层引擎）：实际做 hook、tracing、code generation 的底层。提供 Interceptor、Stalker、Memory 等原语。
2. **GumJS**（嵌入 V8/QuickJS 的 JS 运行时）：把 gum 暴露成 JS API。你写的 `Interceptor.attach(...)` 实际是 gum 的薄包装。

**Host / Target 分离**：
- **Host**（你的开发机）跑 Python/Node.js 控制端，通过 `frida.attach()` / `frida.spawn()` 建立 session。
- **Target**（被插桩的进程）里跑你的 JS 脚本，由 GumJS 解释。
- 两端通过 `send()` / `recv()` 异步消息或 `rpc.exports` 同步 RPC 通信。

**三种运行模式（详见 [architecture.md](references/architecture.md)）**：
| 模式 | 何时用 | 关键限制 |
|---|---|---|
| Injected (frida-server) | 越狱 iOS、root Android、桌面平台 | 需要能注入到已运行进程 |
| Embedded (Gadget) | 非越狱 iOS、非 root Android | 需要重打包目标 APP |
| Preloaded | 用 LD_PRELOAD / DYLD_INSERT_LIBRARIES 启动时注入 | 平台依赖 |

## 任务路由表

按你要做的事查对应文档：

| 任务 | 文档 |
|---|---|
| 理解架构、选择运行模式 | [architecture.md](references/architecture.md) |
| 安装 host 端 / 部署 frida-server 到 Android / 嵌入 Gadget | [installation.md](references/installation.md) |
| 用 frida-trace / frida-ps / frida-discover 等 CLI | [tools.md](references/tools.md) |
| 进程信息、模块枚举、内存读写、NativePointer | [js-api-core.md](references/js-api-core.md) |
| **Hook 原生函数**、修改参数、调用函数指针、replace | [js-api-interceptor.md](references/js-api-interceptor.md) |
| Stalker 代码追踪、指令级 trace、事件过滤 | [js-api-stalker.md](references/js-api-stalker.md) |
| ObjC.classes（iOS）、Java.use / Java.perform（Android） | [js-api-bridges.md](references/js-api-bridges.md) |
| Python 端：frida.attach / spawn / Device / Script | [python-api.md](references/python-api.md) |
| send / recv / rpc.exports 双向通信 | [messaging-rpc.md](references/messaging-rpc.md) |
| **实战 playbook**：SSL pinning bypass、root/JB 检测绕过、dump class、内存搜索 | [playbooks.md](references/playbooks.md) |
| 反检测：被目标检测为 Frida、Cloak、Stalker 隐藏 | [anti-detection.md](references/anti-detection.md) |
| 最佳实践、常见坑、错误排查 | [troubleshooting.md](references/troubleshooting.md) |

## 写脚本的最小骨架

**JavaScript 端**（target 进程内运行）：
```javascript
// 等待模块加载后 hook
const open = Module.getGlobalExportByName('open');
Interceptor.attach(open, {
  onEnter(args) {
    const path = args[0].readUtf8String();
    send({ event: 'open', path });
  },
  onLeave(retval) {
    // retval 是 NativePointer，可以 retval.replace(ptr(-1)) 修改返回值
  }
});
```

**Python 端**（host 控制脚本，**必须在显式激活的 uv venv 里运行**，详见 [installation.md](references/installation.md)）：
```python
# 准备环境（一次）：
#   uv venv
#   .\.venv\Scripts\Activate.ps1     (Windows) 或 source .venv/bin/activate (Unix)
#   uv pip install frida-tools
# 运行（始终在激活态下）：
#   python this_script.py
import frida, sys

def on_message(msg, data):
    if msg['type'] == 'send':
        print('[*]', msg['payload'])
    elif msg['type'] == 'error':
        print('[!]', msg['stack'])

device = frida.get_usb_device()           # 或 frida.get_local_device()

# ⚠ device.attach() 接受 process name 或 PID，不接受 application identifier
# 用 enumerate_applications 找当前 PID（生产推荐）
app = next((a for a in device.enumerate_applications()
            if a.identifier == 'com.target.app'), None)
if not app or not app.pid:
    raise RuntimeError('app not running; use device.spawn([identifier]) instead')
session = device.attach(app.pid)
# 或 spawn 模式：
#   pid = device.spawn(['com.target.app']); session = device.attach(pid)
#   ... script.load() ...
#   device.resume(pid)

# ⚠ Frida 17.x bridge 加载规则（按使用方式区分）：
#   - frida CLI（frida / frida-trace 一行命令）→ Java.* / ObjC.* 直接可用，CLI 自动注入 bridge
#   - Python / Node.js session.create_script (本段)：脚本若用 Java.* / ObjC.*，必须先 frida-compile
#       bundle 成 _agent.js（含 frida-java-bridge / frida-objc-bridge 依赖），再 load
#       纯 Native hook（无 Java/ObjC）任何方式都可直接 load
#   详见 references/js-api-bridges.md "17.x 重大变化"
with open('script.js') as f:                # 纯 Native；若用 Java/ObjC 这里应是 '_agent.js'（compiled）
    script = session.create_script(f.read())
script.on('message', on_message)
script.load()
sys.stdin.read()  # 阻塞防止退出
```

## 编写 Frida 脚本时的关键原则

这些原则在 [troubleshooting.md](references/troubleshooting.md) 详述，先记住：

1. **不要依赖 hardcoded 地址**。用 `Module.getExportByName` / `Module.findExportByName`、`DebugSymbol.findFunctionsNamed`、`ApiResolver` 动态解析。地址跨设备/版本不稳定。
2. **`onEnter` / `onLeave` 中的 `this` 是 per-invocation**。在 `onEnter` 里 `this.x = ...` 在 `onLeave` 能拿到，跨线程安全。
3. **写字符串前先 `Memory.allocUtf8String` 重新分配**。直接 `writeUtf8String` 可能写到只读段或越界。
4. **`Memory.alloc` 出来的内存的生命周期跟着 JS 对象**。GC 掉就释放，需要存活就挂到全局或 `this` 上。
5. **`NativeFunction` 在 `Java.perform` / `ObjC.schedule` 外调用要小心 ABI**。线程模型不同会崩。
6. **优先 `Module.getGlobalExportByName`**（17.x 新 API，跨模块查找），它比手动遍历 `Process.enumerateModules` 快。
7. **`Interceptor.attach` 的 callback 不要做耗时操作**。原线程被阻塞。要做大量计算用 `Worker` 或把数据 send 到 host 处理。

## 🔄 Skill 自更新

Frida 迭代快（17.x 约每月一个 patch）。本 skill 内嵌轻量自更新框架：

- [VERSION](VERSION) — 当前对齐版本 + 已验证的 host/device 测试基线
- [UPDATE.md](UPDATE.md) — 给 Claude / 人按版本类型走的更新 playbook
- [scripts/check_updates.py](scripts/check_updates.py) — 拉 GitHub latest release 对比本地版本，输出 PATCH/MINOR/MAJOR 决策

**触发**：用户说"更新 Frida skill" / "check frida updates" / "Frida skill 是不是过期了"时，按 [UPDATE.md](UPDATE.md) 流程：先跑 `python scripts/check_updates.py`，按退出码（10 MAJOR / 11 MINOR / 12 PATCH / 0 OK）决定后续。**绝不自动 commit references/ 改动**——生成 PROPOSAL → 用户 review → apply → 跑 real-device-tests 回归。

## 版本提示

本知识库对齐 **Frida 17.9.10**（2026-05 最新）。Frida 17 相对 16 的主要变化：
- `Module.getExportByName` 已替换早期的 `Module.findExportByName` 主调用方式
- 新增 `Module.getGlobalExportByName` 跨模块全局查找
- `Thread.attachThreadObserver` / `Process.attachModuleObserver` 等观察者 API
- `Stalker` 的 `trustThreshold` 默认调整、新增 `queueDrainInterval`
- Swift API 和 Go API 已是一等公民
- `gum-graft` 工具用于 static binary patching

旧版（16.x 及以下）脚本可能需要 API rename，遇到 `is not a function` 优先怀疑 API 名称变更。

## 进一步阅读

- 官方文档：https://frida.re/docs/
- JS API 完整参考：https://frida.re/docs/javascript-api/
- Python API：https://frida.re/docs/python-api/（或 `pydoc frida`）
- 源码（frida-core / frida-gum / frida-tools）：https://github.com/frida
- News & releases：https://frida.re/news/
