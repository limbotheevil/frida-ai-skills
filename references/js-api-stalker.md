# JavaScript API: Stalker (代码追踪)

Stalker 是 Frida 的 **dynamic recompilation** 引擎。Interceptor 只能 hook 函数入口；Stalker 能让你**追踪线程执行的每一条指令、每一次 call/ret、每一个基本块**。代价是慢——线程性能下降几十到几百倍。

## 工作原理（30 秒理解）

Stalker 不真的"单步执行"。它在执行前，把目标线程要跑的代码块**重写到 Frida 的代码缓存里**，重写过程中可以：
- 在每条指令前/后插桩
- 监视基本块边界、call、ret
- 完全改写指令流

线程实际跑的是改造过的拷贝；原代码不动。每个 thread 独立 follow，可以同时追多个。

支持架构：x86 (ia32/x64)、ARM (arm/thumb)、ARM64 (aarch64)。MIPS 部分支持。

## 最小例子

```javascript
Stalker.follow(Process.getCurrentThreadId(), {
  events: {
    call: true,        // 收集 call 指令
    ret: false,
    exec: false,       // 每条指令（巨慢）
    block: false,      // 每个 basic block 入口
    compile: false     // 编译时（适合 transform 自定义代码）
  },
  onReceive(events) {
    const parsed = Stalker.parse(events);
    for (const e of parsed) {
      // e: ['call', fromAddr, toAddr, depth] 或类似
      console.log(JSON.stringify(e));
    }
  },
  onCallSummary(summary) {
    // 聚合的 call 计数 { '0x1234': 100, '0x5678': 50, ... }
    console.log(JSON.stringify(summary));
  }
});

// ... 让目标跑一会儿 ...

Stalker.unfollow(Process.getCurrentThreadId());
Stalker.flush();         // 强制清空 event queue
Stalker.garbageCollect();// 回收 codecache（在所有线程都 unfollow 后）
```

## events 字段

| 类型 | 触发时机 | 性能 |
|---|---|---|
| `call` | 每次 `call` / `bl` 指令 | 中 |
| `ret` | 每次 `ret` | 中 |
| `exec` | 每条指令 | 极慢，慎用 |
| `block` | 进入 basic block | 较慢 |
| `compile` | Stalker 编译某 block 时（一次性） | 快 |

`onReceive(events)` 收到 binary blob（ArrayBuffer），用 `Stalker.parse(events)` 解析成数组：

```javascript
const parsed = Stalker.parse(events, {
  annotate: true,        // 把 type 加上
  stringify: false       // 不把地址转字符串
});
// [{ type: 'call', location: ptr, target: ptr, depth: 3 }, ...]
```

`onCallSummary(summary)`: Stalker 已经聚合好的 `{ targetAddr: count }`。**性能远高于 onReceive call**，做"哪些函数被调到了"统计就用这个。

## 限定追踪范围

整线程追太慢。常用模式：在 hook 里 follow，函数返回时 unfollow。

```javascript
const target = Module.getGlobalExportByName('decrypt');
const tid = Process.getCurrentThreadId();   // 主线程示意

Interceptor.attach(target, {
  onEnter(args) {
    Stalker.follow(Process.getCurrentThreadId(), {
      events: { call: true, ret: true },
      onCallSummary(s) { 
        for (const k in s) console.log(k, s[k]); 
      }
    });
  },
  onLeave(retval) {
    Stalker.unfollow(Process.getCurrentThreadId());
    Stalker.flush();
  }
});
```
只追踪 `decrypt()` 内部执行的所有 call，不污染整个 App。

## Stalker.exclude

排除整段范围，Stalker 进入这片地址时**不再 instrument**（直接 jump 回原代码运行）：

```javascript
const libc = Process.getModuleByName('libc.so');
Stalker.exclude({ base: libc.base, size: libc.size });
// 进入 libc 时 Stalker 让它原生跑，回到外面再恢复追踪
```
减小开销 + 减少噪音。对所有不想追的系统库都 exclude。

## Transform（核心威力）

`transform: iterator => {...}` 允许你**改写每个 basic block**。在编译期一次性，运行时无开销。

```javascript
Stalker.follow(tid, {
  transform(iterator) {
    let inst;
    while ((inst = iterator.next()) !== null) {
      // inst 是 Instruction 对象（看 Instruction.parse 的字段）
      
      // 在指令前后插入回调
      iterator.putCallout(ctx => {
        console.log('about to run: ' + inst.address + ' ' + inst.mnemonic);
      });
      
      iterator.keep();   // 保留原指令
      // 或者：跳过（不调 keep），相当于 NOP
      // 或者：插入自己的指令：
      //   iterator.putBytes([0x90]);
      //   ARM/x86 writer 可用
    }
  }
});
```

`putCallout` 的 callback 拿到 CPU context，能改寄存器、读内存等。开销大（每次都进 JS），用 sparingly。

### 用例：只在某个范围内 trace

```javascript
const start = Module.getGlobalExportByName('target_func');
const size = 0x200;
const inRange = a => a.compare(start) >= 0 && a.compare(start.add(size)) < 0;

Stalker.follow(tid, {
  transform(it) {
    let inst;
    while ((inst = it.next())) {
      if (inRange(inst.address)) {
        it.putCallout(ctx => {
          console.log(inst.address, inst.mnemonic, inst.opStr);
        });
      }
      it.keep();
    }
  }
});
```

### 用例：counter（统计某指令执行次数）

```javascript
const counters = {};
Stalker.follow(tid, {
  transform(it) {
    let inst;
    while ((inst = it.next())) {
      const key = inst.address.toString();
      it.putCallout(() => { counters[key] = (counters[key]||0) + 1; });
      it.keep();
    }
  }
});
```
极慢但精确。

## Call Probe

针对**指定函数地址**的极轻量追踪：每次 call 到这个地址时调回调。比 `Interceptor.attach` 还轻，不修改目标代码（用 Stalker 已有的 trampoline）。

```javascript
const probe = Stalker.addCallProbe(targetAddr, ctx => {
  // ctx 是 GumCpuContext
  console.log('hit @ ' + ctx.pc);
});

Stalker.removeCallProbe(probe);
```
要先在某线程 `follow`，probe 才生效。

## 性能 & 内存调优

```javascript
Stalker.trustThreshold = 1;     // -1 = 永远重 instrument; 0 = 永不重；N = 验证 N 次后信任
                                // 默认 1，loops 友好
Stalker.queueCapacity = 16384;  // event queue 大小
Stalker.queueDrainInterval = 250; // 队列每 250ms 排空一次（ms）
```

`trustThreshold` 大幅影响性能：
- `-1`：每次执行都重 instrument basic block，最准确（适合自修改代码）
- `0`：disable trust，等同 -1 但语义清晰
- `1`（默认）：验证 1 次后信任，loops 飞快
- 更大：更激进，但自修改代码可能错

## Stalker.invalidate

强制重新 instrument 某地址范围（比如目标解密后代码变了）：

```javascript
Stalker.invalidate(addr);              // 当前线程
Stalker.invalidate(tid, addr);         // 指定线程
```

## 完整模板

```javascript
function traceFunction(target, options = {}) {
  const tid = Process.getCurrentThreadId();
  let depth = 0;

  const interesting = (a) => {
    // 过滤：只关心非系统模块
    const m = Process.findModuleByAddress(a);
    return m && !m.path.startsWith('/system/') && !m.path.startsWith('/apex/');
  };

  Interceptor.attach(target, {
    onEnter() {
      depth++;
      if (depth === 1) {
        Stalker.follow(tid, {
          events: { call: true, ret: true },
          onCallSummary(s) {
            for (const k of Object.keys(s)) {
              if (interesting(ptr(k))) {
                const sym = DebugSymbol.fromAddress(ptr(k));
                console.log(`  ${sym} x${s[k]}`);
              }
            }
          }
        });
      }
    },
    onLeave() {
      depth--;
      if (depth === 0) {
        Stalker.unfollow(tid);
        Stalker.flush();
      }
    }
  });
}

traceFunction(Module.getGlobalExportByName('SSL_read'));
```

## 限制 & 注意

- Stalker 不能 follow **正在等待 syscall** 的线程，要等线程返回用户态
- **多线程 Stalker** 是 per-thread，互不影响，但 `transform` callback 在 JS 单线程跑会争用
- Self-modifying / JIT 代码：调高 `trustThreshold=-1`，或在 patch 后 `invalidate`
- **不要在 Stalker callback 里做重活**，发送 send() 异步给 host 处理
- ARM Thumb / arm32 模式切换：Stalker 自动处理，但 hook 偏移要带 thumb bit
- 内存占用：codecache 会涨。`Stalker.garbageCollect()` 在所有线程 unfollow 后清

## 何时用 Stalker，何时不用

✅ 用：
- 想知道某函数内部调到了哪些 callee（用 onCallSummary）
- 追自定义虚机 / 解释器
- 自修改代码分析
- 找 anti-debug 的 detection 点

❌ 不用：
- 单点 hook → 用 Interceptor
- 整个 App 一直跑 Stalker → 太慢，App 会 ANR
- 只想看几个函数调用次数 → frida-trace 或 Interceptor 计数
