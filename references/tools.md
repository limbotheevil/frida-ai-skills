# Frida CLI 工具集

`pip install frida-tools` 后能用到的 8 个命令行工具。

## frida (REPL)

交互式 JS REPL，注入到目标后给你一个 prompt。

```bash
frida <target>                          # 本地附加（进程名/PID）
frida -U <target>                       # USB 设备
frida -H 1.2.3.4:27042 <target>         # 远程
frida -n process_name                   # 显式按名字
frida -p 12345                          # 按 PID
frida -F                                # 前台 App（移动端常用）
frida -f com.x.y                        # spawn 模式（17.x 默认 spawn 后立即 resume；旧版要 --no-pause）
frida -f com.x.y --pause                # ⚠ 17.x 新：保留 spawn 后的暂停，REPL 里 %resume 才继续
                                        #    （旧版默认是 pause，要 --no-pause 立即 resume；现已颠倒）
frida -l script.js <target>             # 注入脚本
frida -l script.js -q                   # quiet 模式：跑完脚本就退，不进 REPL（适合一次性 batch / CI）
frida -l script.js -q -t inf            # quiet + 永不超时（持续监控直到 Ctrl+C 或目标退出）
frida -l script.js -q -t 30             # quiet + 30 秒后强制退
frida -l script.js --exit-on-error      # 脚本异常时退码 1（CI 友好）
frida -l script.js --kill-on-exit       # frida 退出时杀掉 spawn 出来的进程
frida -l script.js --runtime=v8 <t>     # 选运行时（v8 / qjs，默认 qjs）
frida --auto-perform <target>           # REPL 里输入的代码自动用 Java.perform 包裹（Android 方便）
frida -O options.json <target>          # 复杂选项
```

⚠ **17.x 重大变化 — spawn 默认行为反过来了**：旧版 `frida -f app` 后进程是 paused，必须 `--no-pause` 才 resume；17.x 删了 `--no-pause`，默认就立即 resume，需要保留 pause 时用 `--pause`。老博客/教程里的 `--no-pause` 在 17.x 上会报"unrecognized arguments"。

REPL 内常用命令：`%load script.js`、`%reload`、`%resume`、`%help`、`?` 查对象、Tab 补全。

## frida-ps

列进程。

```bash
frida-ps                    # 本机所有进程
frida-ps -U                 # USB 设备
frida-ps -U -a              # 只列应用（Android/iOS 用户态 App）
frida-ps -U -ai             # 包括已安装但未运行
frida-ps -U -i              # 只看已安装 App
frida-ps -H 127.0.0.1:31337 # 远程 server（改了端口时）
frida-ls-devices            # 先看有哪些设备
```

## frida-trace

**最常用的快速分析工具**。指定函数 pattern，自动生成 `onEnter/onLeave` handler 文件并 hook，实时输出调用日志。

### 基础

```bash
# 跟踪所有 open 系列调用，目标是 chrome
frida-trace -U -i "open*" -N com.android.chrome

# -i / -x = include / exclude （glob）
# -N 进程名，-p PID，-f spawn
# -U USB，-H remote
```

### 关键 flag

| flag | 含义 | 例子 |
|---|---|---|
| `-i PATTERN` | include 原生函数 | `-i "SSL_read"` `-i "libssl.so!SSL_*"` `-i "!malloc"` |
| `-x PATTERN` | exclude | `-x "*alloc"` |
| `-j METHOD` | include Java 方法（Android） | `-j "com.x.Foo!*"` `-j "*!login*"` |
| `-J METHOD` | exclude Java | |
| `-m METHOD` | include ObjC 方法（iOS） | `-m "-[NSURL *]"` |
| `-M METHOD` | exclude ObjC | |
| `-a MOD!OFFSET` | trace 未导出函数（按偏移） | `-a "libjpeg.so!0x4793c"` |
| `-T NAME` | include 线程 | |
| `-q` | 静默（不输出"Started tracing N functions"） | |
| `-d` | 装饰输出（显示 module 名） | |
| `--decorate` | 同上长形式 | |
| `-o FILE` | 输出到文件 | |
| `-S` | 用 spawn 模式 | |
| `-D ID` | 选指定 device id | |
| `-F` | 前台 App | |
| `-c FOLDER` | handler 目录（默认 `./__handlers__`） | |

**Glob 语法**：`MODULE!FUNCTION`、`!FUNCTION`（任意 module）、`MODULE!`（整个 module）。星号通配。

### 自定义 handler

trace 会在 `./__handlers__/<module>/<function>.js` 生成模板：
```javascript
defineHandler({
  onEnter(log, args, state) {
    log('open() called');
    log('  path: ' + args[0].readUtf8String());
    log('  flags: ' + args[1].toInt32());
  },
  onLeave(log, retval, state) {
    log('  retval: ' + retval.toInt32());
  }
});
```
编辑这个文件，frida-trace 会自动热重载。`state` 是 per-thread 持久对象。

### 顺序敏感

`-i` 和 `-x` 按命令行顺序累积应用：
```bash
# 先包含所有 SSL_*, 再排除 SSL_pending
frida-trace -i "SSL_*" -x "SSL_pending" -U com.x.app

# 先排除整库，再加回一个
frida-trace -x "libssl.so!*" -i "libssl.so!SSL_read" -U com.x.app
```
这个顺序敏感的设计能让你精确切片。

## frida-discover

发现进程内部函数（基于 Stalker 采样，找内部 callee）。

```bash
frida-discover -U -n com.x.app
```
输出按调用次数排序的内部函数。用来找"那个我不知道叫啥的关键函数"。

## frida-ls-devices

```bash
frida-ls-devices
# Id        Type    Name
# local     local   Local System
# tcp       remote  Local TCP
# emulator-5554  usb  Pixel 6 ...
```
拿 device id 后可以 `frida -D <id>`。

## frida-kill

```bash
frida-kill -U <pid_or_name>
```
通过 frida-server 干掉目标进程。

## frida-create

脚手架。

```bash
frida-create agent      # 创建一个 TypeScript / JS 项目模板
```
生成的项目含 `tsconfig.json`、`agent/`、用 `frida-compile` 打包。

## frida-compile

把 TypeScript / 多文件 JS 项目编译成单个 agent.js。

```bash
frida-compile agent/index.ts -o _agent.js -w
# -w 监视变化自动重编
# -c 压缩
# -S 不要 sourcemap
```

`frida-create agent` 出来的项目可直接 `npm run build` / `npm run watch`，背后就是这个工具。

## gum-graft

**Frida 17 新工具**。把 Frida 脚本"焊死"到二进制里，实现静态 patching —— 输出的二进制运行时自带插桩，不依赖任何 frida-server / gadget。

```bash
gum-graft -o patched_binary original_binary script.js
```
适合分发自带 hook 的 binary，或者做 long-running 监控。

## 工具组合的常见 workflow

**快速摸底（不写一行 JS）**：
```bash
frida-ps -U -a                                    # 找到 App
frida-trace -U -i "SSL_read" -i "SSL_write" -F    # 看网络
frida-trace -U -j "com.x.crypto.*!*" -F           # 看加密类
frida-discover -U -F                              # 找重点函数
```

**编写自定义脚本**：
```bash
frida-create agent
cd agent
npm install
npm run watch                                     # 一个终端
frida -U -l _agent.js -F                          # 另一个终端
```

**远程设备 + 改端口**：
```bash
# device 上: ./frida-server -l 0.0.0.0:31337
frida-ps -H 192.168.1.10:31337
frida -H 192.168.1.10:31337 -F
```
