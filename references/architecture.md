# Frida 架构 & 三种运行模式

## 分层架构

Frida 是一个分层系统，从下到上：

```
┌─────────────────────────────────────────────────┐
│ Host 端 (你的开发机)                              │
│ ┌──────────┐  ┌──────────┐  ┌──────────┐         │
│ │ Python   │  │ Node.js  │  │ Swift/Go │  ...    │
│ │ frida-py │  │ frida-node│ │ bindings │         │
│ └────┬─────┘  └────┬─────┘  └────┬─────┘         │
│      └────────────┬┴────────────┘                │
│             frida-core (C, 控制端 SDK)            │
└──────────────┬──────────────────────────────────┘
               │ TCP/USB/Pipe (frida-core 协议)
┌──────────────┴──────────────────────────────────┐
│ Target 端 (被插桩进程)                            │
│   ┌──────────────────────────────────────────┐  │
│   │ GumJS (V8 / QuickJS 嵌入式 JS 运行时)     │  │
│   │   - 你的 JS 脚本在这里运行                  │  │
│   │   - 暴露 Interceptor / Stalker / ... API   │  │
│   └─────────────────┬────────────────────────┘  │
│                     ▼                            │
│   ┌──────────────────────────────────────────┐  │
│   │ frida-gum (C 引擎)                        │  │
│   │   - Interceptor: inline hook              │  │
│   │   - Stalker: dynamic recompilation        │  │
│   │   - Memory / Module / Symbol resolver     │  │
│   │   - 代码生成 (X86Writer, Arm64Writer, ...)│  │
│   └──────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

关键点：
- **你写的 JS** 是跑在 target 进程内的，不是 host 上。GumJS 解释 JS，调用 gum 做实际工作。
- **JS 单线程**，但回调可能从任意目标线程触发（onEnter/onLeave 在被 hook 函数的调用线程上）。Frida 内部有 lock，但耗时操作会阻塞业务线程。
- **frida-core** 处理 host↔target 的协议、注入、生命周期；你不直接接触它。

## 三种运行模式

### 1. Injected mode (frida-server)

最经典、最强大的模式。`frida-server` 作为 daemon 运行在目标设备上（rooted Android、jailbroken iOS、桌面 Linux/macOS/Windows），默认监听 `localhost:27042`。Host 通过 USB 或 TCP 连过去。

```
Host (PC)  ──USB/TCP──▶  frida-server (daemon)
                              │
                              │ spawn / attach / inject
                              ▼
                         Target Process (注入 GumJS)
```

**何时用**：
- 你能 root / 越狱设备
- 桌面平台分析
- 任何能拿到 ptrace / task_for_pid 权限的场景

**部署**：
```bash
# 1. 从 GitHub releases 下匹配 ABI 的 frida-server
adb push frida-server-17.9.10-android-arm64 /data/local/tmp/frida-server
adb shell chmod 755 /data/local/tmp/frida-server
adb shell "su -c /data/local/tmp/frida-server &"

# 2. host 验证
frida-ps -U
```

**优点**：spawn/attach 都行；不需要修改 APK；JS 实时下发。
**缺点**：需要 root/JB；frida-server 进程容易被检测（进程名、端口、注入特征）。详见 [anti-detection.md](anti-detection.md)。

### 2. Embedded mode (frida-gadget)

把 `frida-gadget`（一个共享库）嵌进目标 App 一起打包，App 启动时 dlopen 这个库，gadget 内自带 GumJS 运行时。

```
重打包的 APP
   └── lib/arm64-v8a/libfrida-gadget.so  ◀── 嵌入
       └── 启动时 dlopen，加载 GumJS
            ├── Listen mode: 监听端口等 host 连接
            └── Script mode: 直接跑文件系统上的 .js
```

**何时用**：
- 非 root Android / 非越狱 iOS
- CI / 自动化测试，App 启动就自动注入
- 不想/不能跑 frida-server

**部署（Android）**：
1. 用 `apktool` 反编译 APK
2. 把 `libfrida-gadget.so` 放到 `lib/<abi>/`
3. 让某个 native lib 在加载时把 gadget dlopen（或者直接添加 `System.loadLibrary("frida-gadget")` 到主 Activity）
4. 写 `libfrida-gadget.config.so` 控制行为（listen / script）
5. 重签名、安装

**部署（iOS，非 JB）**：
- Frida 12.7.12+ 支持 Developer Disk Image 挂载的非越狱设备自动 Gadget 注入
- 需要 iOS 13+、`~/.cache/frida/gadget-ios.dylib` 缓存
- 实际仍是把 gadget 注入到可调试 App

**配置示例**（`libfrida-gadget.config.so`）：
```json
{
  "interaction": {
    "type": "listen",
    "address": "127.0.0.1",
    "port": 27042,
    "on_port_conflict": "fail",
    "on_load": "wait"
  }
}
```

或者 script 模式（无 host）：
```json
{
  "interaction": {
    "type": "script",
    "path": "/data/local/tmp/payload.js",
    "on_change": "reload"
  }
}
```

### 3. Preloaded mode

复用系统的动态加载机制（`LD_PRELOAD` / `DYLD_INSERT_LIBRARIES`）把 gadget 注入进程启动时刻。本质上还是 gadget，但触发方式不同。

**Linux**：
```bash
LD_PRELOAD=./libfrida-gadget.so ./target_binary
```

**macOS**（需要禁用 SIP 或 binary 不受保护）：
```bash
DYLD_INSERT_LIBRARIES=./libfrida-gadget.dylib ./target_binary
```

**何时用**：
- 容器、自动化环境
- 你完全控制启动脚本但不能改二进制

## 选型决策树

```
设备是否 rooted / jailbroken？
├── 是 ──▶ Injected (frida-server)  ✅ 首选
└── 否
    ├── 能重签名/重打包 APP？
    │   ├── 能 ──▶ Embedded (Gadget)
    │   └── 不能
    │       └── 是 debuggable=true 的 App？
    │           ├── 是 ──▶ iOS 非越狱自动 Gadget（仅 iOS）
    │           └── 否 ──▶ 走不通，要么找漏洞 root，要么换设备
    └── 能控制启动命令？
        └── 是 ──▶ Preloaded
```

## Spawn vs Attach

无论哪种 mode，host 端都有两种切入方式：

- **Attach**: 进程已经在跑，injection 完成后 hook 已经初始化的代码
  ```python
  session = frida.get_usb_device().attach('com.target.app')
  ```
  缺点：错过早期初始化（如 `JNI_OnLoad`、`+[NSObject load]`、构造函数）。

- **Spawn**: Frida 启动进程并暂停在入口，你 load 完脚本后再 resume
  ```python
  device = frida.get_usb_device()
  pid = device.spawn(['com.target.app'])
  session = device.attach(pid)
  script = session.create_script(...)
  script.load()
  device.resume(pid)
  ```
  优点：能 hook 到最早的代码。**抓 SSL pinning、root detection、anti-debug 几乎一定要 spawn。**

## Frida 仓库分布

`github.com/frida` 下的主要子项目（你迟早会查源码）：
- **frida** — meson 顶层，把所有子项目编出 release artifact
- **frida-core** — 控制端 C SDK、IPC 协议、设备发现、注入器
- **frida-gum** — hook / tracing 引擎，C 实现
- **frida-tools** — frida CLI / frida-trace / frida-ps Python 实现
- **frida-python** — Python 绑定
- **frida-node** — Node.js 绑定
- **frida-swift** / **frida-go** — 官方一等绑定
- **frida-clr** / **frida-qml** — .NET / Qt 绑定
- **frida-objc-bridge** / **frida-java-bridge** — ObjC.classes / Java.use 实现，纯 JS

修改/调研内部行为时，**先看 frida-gum 和 frida-core**。
