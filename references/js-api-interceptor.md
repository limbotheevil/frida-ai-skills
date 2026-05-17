# JavaScript API: Interceptor & NativeFunction

Frida 最常用的 hook 机制。Interceptor 做 inline hook（在目标函数入口插入跳板），NativeFunction 让你从 JS 调原生函数。

## Interceptor.attach

最常用的 API：在函数入口/出口插回调。**不替换函数**，原函数照常执行。

```javascript
const listener = Interceptor.attach(target, {
  onEnter(args) {
    // args 是 NativePointer[] 形态的参数数组（按 native calling convention 解析）
    // this 是 per-invocation 对象，能挂数据传给 onLeave
    this.path = args[0].readUtf8String();
  },
  onLeave(retval) {
    // retval 是 NativePointer，是返回值
    console.log(`open('${this.path}') = ${retval.toInt32()}`);
    // 修改返回值：
    retval.replace(ptr(-1));
  }
});

// 取消
listener.detach();

// 批量取消
Interceptor.detachAll();
```

### target 的形式

```javascript
const addr = Module.getGlobalExportByName('open');
Interceptor.attach(addr, { ... });

// 也可以直接传地址
Interceptor.attach(ptr('0x12345'), { ... });

// 也可以传 CModule 的 symbol（更快，C 实现的 hook）
const cm = new CModule(`...`);
Interceptor.attach(addr, cm);
```

### args 操作

`args[N]` 是 NativePointer。读写各种类型：

```javascript
onEnter(args) {
  // 读
  const p = args[0];                          // NativePointer 本身就是 pointer
  const n = args[1].toInt32();                // 当 int 读
  const big = args[2].readU64();              // *(uint64_t*)args[2]
  const str = args[3].readUtf8String();
  
  // 修改：直接替换 NativePointer
  args[0] = ptr(0x1337);                      // 改地址
  args[1] = ptr(42);                          // 改 int 参数
  
  // 字符串：要先分配，并防 GC
  const newStr = Memory.allocUtf8String('hijack');
  this.newStr = newStr;                       // ★ 关键，挂在 this 防 GC
  args[2] = newStr;
}
```

⚠ **生命周期陷阱**：`Memory.alloc` 出来的内存 GC 时释放。如果只挂在局部变量，`onEnter` 返回时就可能被 GC，原函数读到野指针。解决：挂在 `this`（per-invocation 持久）、挂全局、或 `Memory.alloc` 后立即写入并尽快返回。

### retval 操作

```javascript
onLeave(retval) {
  console.log('ret = ' + retval);              // toString 自动 hex
  
  // 修改返回值
  retval.replace(ptr(0));                     // 改成 0
  retval.replace(int64(-1));                  // 改成 -1
  
  // 注意：retval 是个"句柄"，retval.replace(x) 后，下游看到的是 x
  //       但你的 JS 局部变量 retval 还是原 retval 对象，不能 retval = ptr(0)
}
```

### 寄存器 / 完整 context

`this.context` 给你完整 CPU 状态：

```javascript
onEnter(args) {
  // arm64
  console.log('x0 = ' + this.context.x0);
  console.log('lr = ' + this.context.lr);
  console.log('pc = ' + this.context.pc);
  console.log('sp = ' + this.context.sp);
  
  // x86_64
  // this.context.rax / rbx / rcx / rsp / rip ...
  
  // 写回去能改寄存器（onLeave 也行）
  this.context.x0 = ptr(0x42);
}
```

### Backtrace

```javascript
onEnter(args) {
  const bt = Thread.backtrace(this.context, Backtracer.ACCURATE)
                  .map(DebugSymbol.fromAddress)
                  .join('\n  ');
  console.log('called from:\n  ' + bt);
}
```

`ACCURATE`: 用 frame pointer，准确但优化代码可能没 fp。  
`FUZZY`: 启发式扫栈，有误报但 cover 优化代码。  
不传 context 拿当前栈，传 `this.context` 拿被 hook 处的栈。

### Inline hook 限制

Interceptor 在函数入口的前 16 字节（x86/arm 视架构）写跳板。如果：
- 目标函数太短，hook 不下（罕见）
- 入口附近有跳转目标（很罕见）
- ARM Thumb / ARM 切换处对齐问题

可以试 `Interceptor.attach` 改 hook 偏移：直接传 `ptr('0xADDR')` 而不是函数起始也是合法的（hook 中间也行）。

### onLeave 时机

`onLeave` 在函数返回**前**执行（实际是在 trampoline 里）。对 noreturn 函数（如 `exit`、抛异常）不会触发。

### attach 返回值的 listener

```javascript
const l = Interceptor.attach(addr, { ... });
l.detach();
Interceptor.flush();   // 立刻确保跳板代码 flush 到 icache（detach 后建议）
```

## Interceptor.replace

**完全替换**函数实现。不再调用原函数（除非你在替换函数里手动调）。

```javascript
const origOpen = new NativeFunction(
  Module.getGlobalExportByName('open'),
  'int', ['pointer', 'int', 'int']
);

const newOpen = new NativeCallback((pathPtr, flags, mode) => {
  const path = pathPtr.readUtf8String();
  if (path.startsWith('/secret')) {
    return -1;                                 // EACCES
  }
  return origOpen(pathPtr, flags, mode);       // 调原函数
}, 'int', ['pointer', 'int', 'int']);

Interceptor.replace(
  Module.getGlobalExportByName('open'),
  newOpen
);

// 撤销
Interceptor.revert(Module.getGlobalExportByName('open'));
```

**注意保留 NativeCallback 引用**：被 GC 后跳板就指向无效代码。挂全局变量、放数组。

### replaceFast

更快的 replace，适合极高频 hook（每秒百万次）。语义略不同：
- 只能 hook 函数入口替换，不能 chain 旧实现一样方便
- 内存 layout 更紧凑

```javascript
Interceptor.replaceFast(addr, newImpl);
```
绝大多数场景用 `replace` 就够。

## NativeFunction

把一个 native function 地址封装成可调用的 JS 函数。

```javascript
const open = new NativeFunction(
  Module.getGlobalExportByName('open'),
  'int',                          // 返回类型
  ['pointer', 'int', 'int']       // 参数类型
);

const fd = open(Memory.allocUtf8String('/tmp/x'), 0, 0);
```

### 类型

字符串形式（推荐）：
- `'void'`, `'bool'`, `'char'`, `'uchar'`, `'int'`, `'uint'`, `'long'`, `'ulong'`
- `'int8'`, `'uint8'`, `'int16'`, `'uint16'`, `'int32'`, `'uint32'`, `'int64'`, `'uint64'`
- `'float'`, `'double'`
- `'pointer'`
- 复合：`['pointer', 'int', 'int']` 表示 struct，按平台 ABI pass。

### ABI

第 4 个参数是 options：

```javascript
const f = new NativeFunction(addr, 'int', ['int'], {
  abi: 'stdcall',           // Windows x86: 'sysv'|'unix64'|'win64'|'vfp'|'stdcall'|'thiscall'|'fastcall'|'mscdecl'
  exceptions: 'propagate',  // 'steal' (默认，吞异常返回错误) | 'propagate'
  scheduling: 'cooperative',// 'exclusive' (默认) | 'cooperative'
  traps: 'none'             // 'none' (默认) | 'all' (允许 Stalker trace 进去)
});
```

绝大多数 hook 场景默认值就够。

### 调用进 Java / ObjC 上下文

在 `Java.perform` / `ObjC.schedule` callback 外调 NativeFunction 一般 OK（attached 到主线程）。但如果原函数依赖 Java/ObjC runtime（如 JNI call），必须在 `Java.perform` 内。

## NativeCallback

JS 函数 → 原生函数指针。给 `Interceptor.replace`、注册 native callback 用。

```javascript
const cb = new NativeCallback(function (a, b) {
  console.log('called with', a, b);
  return a.add(b);
}, 'int', ['int', 'int']);

// cb 现在是 NativePointer，可以传给原生 API
```

⚠ **必须保留引用**。被 GC 后函数指针指向回收的代码段。

## SystemFunction

像 NativeFunction，但返回值带 errno / lastError：

```javascript
const sysopen = new SystemFunction(addr, 'int', ['pointer', 'int', 'int']);
const r = sysopen(pathPtr, 0, 0);
// r = { value: <retval>, errno: <int> }   (POSIX)
// r = { value: <retval>, lastError: <int> } (Windows)
```
适合需要看 errno 的系统调用。

## 实战模式

### 模式 1: 简单 hook + log

```javascript
Interceptor.attach(Module.getGlobalExportByName('open'), {
  onEnter(args) {
    console.log('open(' + args[0].readUtf8String() + ')');
  }
});
```

### 模式 2: 修改参数（替换文件路径）

```javascript
Interceptor.attach(Module.getGlobalExportByName('open'), {
  onEnter(args) {
    if (args[0].readUtf8String() === '/etc/hosts') {
      const fake = Memory.allocUtf8String('/tmp/fake_hosts');
      this.fake = fake;                      // 防 GC
      args[0] = fake;
    }
  }
});
```

### 模式 3: 修改返回值（绕过检查）

```javascript
Interceptor.attach(Module.getGlobalExportByName('access'), {
  onLeave(retval) {
    retval.replace(ptr(0));                  // access() 总返回 0（可访问）
  }
});
```

### 模式 4: 调用原函数变体

```javascript
const orig = new NativeFunction(addr, 'int', ['pointer']);

const newImpl = new NativeCallback((arg) => {
  console.log('intercepted');
  const r = orig(arg);                       // 调原函数
  console.log('orig returned', r);
  return r + 1;                              // 篡改返回
}, 'int', ['pointer']);

Interceptor.replace(addr, newImpl);
```

### 模式 5: 条件 hook（基于栈/参数）

```javascript
Interceptor.attach(target, {
  onEnter(args) {
    const caller = this.returnAddress;       // 调用者地址
    const callerModule = Process.findModuleByAddress(caller);
    if (callerModule && callerModule.name === 'libtarget.so') {
      // 只关心从 libtarget.so 来的调用
      this.interesting = true;
      console.log('relevant call');
    }
  },
  onLeave(retval) {
    if (this.interesting) {
      console.log('  ret = ' + retval);
    }
  }
});
```

`this.returnAddress` 是 LR / 栈上 return addr。

### 模式 6: hook 多次（多个 listener 叠加）

```javascript
const l1 = Interceptor.attach(addr, { onEnter() { console.log('A'); }});
const l2 = Interceptor.attach(addr, { onEnter() { console.log('B'); }});
// 两个 listener 都会触发；detach 时单独管理
```

## 常见坑

| 坑 | 症状 | 原因 / 修复 |
|---|---|---|
| 字符串 GC | App 崩 / 读到乱码 | `Memory.alloc*` 结果挂 `this` 或全局 |
| `args[0] = ptr(123)` 后参数没变 | hook 没生效 | 检查是否真的是该 arg 的位置（ABI），用 `console.log(args[0])` 先确认 |
| `retval = ptr(0)` 没生效 | 必须 `retval.replace(ptr(0))`，赋值替换的是 JS 变量 |
| onLeave 没触发 | 函数 noreturn / 抛异常 / longjmp |
| 大量 hook 后慢 | hook 累积，flush + 检视 detach；性能敏感用 CModule |
| Thumb / ARM 切换处 hook 崩 | 地址要带 thumb bit（最低位）；用 `Module.getExportByName` 通常自动处理 |
| spawn 后 attach 太晚 | 用 `device.spawn` + `script.load` + `device.resume` 顺序 |
