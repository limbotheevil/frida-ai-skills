# 反检测 (Anti-Anti-Frida)

App 越来越多有反 Frida 措施。这一篇按检测手段分类，给对策。

## 检测手段分类

### A. 进程层面

| 检测 | 何处 | 对策 |
|---|---|---|
| 进程名含 `frida` / `frida-server` / `gum` | `/proc/<pid>/cmdline`, `/proc/<pid>/status` | 改名（rename binary） |
| 端口 27042 / 27043 监听 | 扫 `/proc/net/tcp`、`netstat` | 改端口 `frida-server -l 0.0.0.0:31337` |
| frida-agent.so 加载 | `/proc/<pid>/maps`, `dl_iterate_phdr` | hook 这些 syscall 过滤；改 gadget 名 |
| 当前进程 maps 里有 frida-gum 字符串 | 扫自身 `/proc/self/maps` | hook `open(/proc/self/maps)` 过滤 |
| `/data/local/tmp/re.frida.server` 文件存在 | `stat` / `access` | 部署到别处 |

### B. 网络层面

| 检测 | 对策 |
|---|---|
| 探活 frida-server (D-Bus 协议) | 换端口，部分实现还能加 auth |
| 主动连本机 27042 验证 | 同上 |

### C. JS Runtime / Hook 痕迹

| 检测 | 何处 | 对策 |
|---|---|---|
| `Function.prototype.toString` 异常 | 检查关键函数源码 | 较难，自己改 GumJS（深水区） |
| 关键函数前几字节被改（inline hook 跳板） | CRC 自校验 | 用 Stalker 替代 inline；hook 那段校验逻辑 |
| Java 方法 implementation 被替换 | 反射检查 `Method.modifiers` 或调用 `getName/toString` 看异常 | hook 反射 API |

### D. Native 完整性

| 检测 | 对策 |
|---|---|
| `mprotect` 监测 RX 段被改 RW | 用 `Memory.patchCode` 而不是手动 protect |
| Stalker 引入的 codecache 段 | exclude 检测代码，或在被检测时停止 |
| 自校验 `.text` CRC | hook 校验函数返回固定值 |

---

## 基础工具：Cloak

Frida 内置的 **Cloak** 命名空间用于隐藏 Frida 自己的 thread/ranges：

```javascript
Cloak.addThread(tid)           // 把线程从 Process.enumerateThreads 隐藏
Cloak.removeThread(tid)
Cloak.hasThread(tid)
Cloak.addRange({ base, size })
Cloak.removeRange(range)
Cloak.hasRangeContaining(addr)
Cloak.clipRange(range)         // 从 range 减去已 cloak 部分
```

Frida 启动时自己已经 Cloak 掉自己的 thread/agent 段。但 App 自己直接读 `/proc/self/maps` 的，Cloak 不管用（看下面）。

---

## 对策实现

### 1. 改 frida-server 进程名 + 端口

```bash
# 1) 编译时改名 / 直接 mv
mv frida-server-17.9.10-android-arm64 srv

# 2) 不同端口
./srv -l 127.0.0.1:31337

# 3) host 用 -H 连
frida-ps -H 127.0.0.1:31337
```

Android 上的 frida-server 进程对外名字是 binary 文件名，所以改名生效。

### 2. 隐藏 `/proc/self/maps` 里的 frida 字符串

```javascript
// 拦截 read，把含 frida 的行过滤掉
const ___ = Module.findGlobalExportByName('read');
Interceptor.attach(___, {
  onEnter(args) {
    this.fd = args[0].toInt32();
    this.buf = args[1];
    this.size = args[2].toInt32();
  },
  onLeave(retval) {
    const n = retval.toInt32();
    if (n <= 0) return;
    // 判断这个 fd 是不是 /proc/self/maps（更稳的方法是 hook openat 记录 fd→path）
    const fdPath = ('/proc/self/fd/' + this.fd);
    try {
      const link = readlinkSync(fdPath);     // 见下方 helper
      if (link === '/proc/self/maps' || link.endsWith('/maps')) {
        let content = this.buf.readUtf8String(n);
        const cleaned = content.split('\n')
          .filter(l => !/frida|gum|gadget|re\.frida/i.test(l))
          .join('\n');
        // 写回（注意可能变短，要 null 填充或修正 retval）
        Memory.writeUtf8String(this.buf, cleaned);
        retval.replace(ptr(cleaned.length));
      }
    } catch (e) {}
  }
});
```

更稳的做法是 hook `openat` 记录每个 fd 对应的 path，避免 read 时再查 fd 链接。

### 3. 隐藏端口扫描

Hook `connect`：

```javascript
const connect = Module.getGlobalExportByName('connect');
Interceptor.attach(connect, {
  onEnter(args) {
    const sa = args[1];
    const family = sa.readU16();
    if (family === 2) {                        // AF_INET
      const port = sa.add(2).readU16();
      const portBE = ((port & 0xff) << 8) | (port >> 8);
      if (portBE === 27042 || portBE === 31337) {
        // 把目标改成无效地址，让连接失败
        sa.add(4).writeU32(0);                 // 0.0.0.0
      }
    }
  }
});
```

或者更彻底：让所有 connect 到 27042 的返回 ECONNREFUSED。

### 4. Bypass 自校验（CRC over .text）

App 自己读 `.text` 段算 CRC，发现被 hook 后 abort。两种应对：

**A. Hook 校验函数本身**（如果能找到）：
```javascript
Interceptor.replace(checkAddr, new NativeCallback(() => 1, 'int', []));
```

**B. 用 Stalker 替代 inline hook**：Stalker 不改原代码，只在副本上 instrument。校验本体看到的 .text 完整。
```javascript
// 不用 Interceptor.attach
const tid = Process.getCurrentThreadId();
Stalker.follow(tid, {
  transform(it) {
    let inst;
    while ((inst = it.next())) {
      if (inst.address.equals(targetFunc)) {
        it.putCallout(ctx => { /* hook 逻辑 */ });
      }
      it.keep();
    }
  }
});
```

### 5. Bypass Java 方法反射检测

```javascript
Java.perform(() => {
  const Method = Java.use('java.lang.reflect.Method');
  Method.invoke.implementation = function (...args) {
    const name = this.getName();
    if (name.includes('isVip') || name.includes('checkLicense')) {
      console.log('[+] reflection detection bypass: ' + name);
      return true;
    }
    return this.invoke(...args);
  };

  // toString / getName 之类如果检测 implementation pointer：
  Method.toString.implementation = function () {
    const s = this.toString();
    return s;
  };
});
```

### 6. Bypass ptrace anti-debug（Android native）

```javascript
const ptrace = Module.findGlobalExportByName('ptrace');
if (ptrace) {
  Interceptor.replace(ptrace, new NativeCallback(() => 0, 'long', ['int', 'int', 'pointer', 'pointer']));
}

// 同时 hook prctl(PR_SET_DUMPABLE, 0)
const prctl = Module.findGlobalExportByName('prctl');
if (prctl) {
  Interceptor.attach(prctl, {
    onEnter(args) {
      if (args[0].toInt32() === 4 /* PR_SET_DUMPABLE */) {
        args[1] = ptr(1);
      }
    }
  });
}
```

### 7. Bypass TracerPid 检测

App 读 `/proc/self/status` 看 `TracerPid:` 字段，非 0 表示被 attach。

```javascript
// 同 `/proc/self/maps` 处理，在 read 里改 TracerPid 行
```

---

## 使用 frida-gadget 反检测优势

frida-server 是 daemon，外部进程，反 Frida 容易发现（端口、进程）。**Gadget 直接嵌进 App**，没单独进程、没监听端口（除非配 listen mode），检测面小：

- 用 `script` mode（不 listen），完全离线运行 JS
- 改 `libfrida-gadget.so` 文件名
- 在 App 启动时 dlopen 后立即把自己从 maps 隐藏

```javascript
// 在 gadget script 入口
const me = Process.findRangeByAddress(ptr(Module.findGlobalExportByName('frida_agent_main')));
if (me) Cloak.addRange({ base: me.base, size: me.size });
```

---

## 高级：Patch + Repack vs Live Frida

如果 App 反检测严密，**改成静态 patch 也是一条路**：
- 用 `gum-graft` 把 Frida 脚本焊进 binary
- 用 IDA / Ghidra patch 关键检测函数 NOP
- 用 jadx + apktool 修改 smali 后重打包

静态 patch 没有 runtime artifact，反检测最难。但写一次跑一次，不灵活。

---

## 测试自己有没有被检测到

跑 [fridantiroot](https://github.com/devadvance/rootcloak) 测试 App 或者用 [pyrebox](https://github.com/Cisco-Talos/pyrebox)。或者最简单：把你的脚本注入完成后，手动看 App 行为是否正常。

---

## 心法

1. **越靠后的 detection 越难绕**：进程级最简单（改名/换端口），到 .text CRC + 多层校验就要逐个分析。
2. **优先静态分析定位检测点**：用 IDA / Ghidra 找 `frida`、`gum-js`、`27042`、`/system/xbin/su` 等硬编码字符串，xref 到检测函数。
3. **早 hook 早占位**：把反检测脚本放在 spawn + Java/JNI runtime 一可用就执行的位置。
4. **失败时优先怀疑遗漏的检测路径**：很多 App 多处冗余检查，少 hook 一个就 GG。`frida-trace -j '*!*detect*' -j '*!*verify*'` 帮你找出来。
5. **抓 stack trace 定位**：在 detection callback hook 处 `Thread.backtrace`，沿栈找上游调用。
