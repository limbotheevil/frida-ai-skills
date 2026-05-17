# JavaScript API: Process / Module / Memory / Thread / NativePointer

Frida 17.x 的核心 API。所有这些都是 GumJS 提供的全局对象，target 进程内直接用。

## Frida & Script

```javascript
Frida.version              // "17.9.10"
Frida.heapSize             // GumJS 堆大小（bytes）

Script.runtime             // "QJS" | "V8"
Script.pin()               // 防止脚本被 unload
Script.unpin()
Script.bindWeak(obj, cb)   // GC 触发时调 cb
Script.nextTick(fn)        // 下一个 tick 执行
```

## Process

进程级信息和操作。

```javascript
Process.id                  // PID
Process.arch                // 'ia32' | 'x64' | 'arm' | 'arm64'
Process.platform            // 'windows' | 'darwin' | 'linux' | 'freebsd' | 'qnx' | 'barebone'
Process.pageSize            // 通常 4096 或 16384
Process.pointerSize         // 4 或 8
Process.codeSigningPolicy   // 'optional' | 'required'
Process.mainModule          // Module 对象（17.x 直接属性）

Process.getCurrentDir()
Process.getHomeDir()
Process.getTmpDir()
Process.getCurrentThreadId()
Process.isDebuggerAttached()
```

### 枚举

```javascript
Process.enumerateModules()
// [{ name, base, size, path }, ...]

Process.enumerateThreads()
// [{ id, name, state, context: { pc, sp, ... } }, ...]

Process.enumerateRanges('rw-')                     // 内存段过滤 protection
Process.enumerateRanges({ protection: 'r-x', coalesce: true })
Process.enumerateMallocRanges()                     // 仅 macOS/iOS

Process.findModuleByAddress(addr)                   // 返回 Module 或 null
Process.findRangeByAddress(addr)
```

### 观察者（17.x 新增）

监听运行时模块加载、线程创建：
```javascript
const obs = Process.attachModuleObserver({
  onAdded(m) { console.log('+ ' + m.path); },
  onRemoved(m) { console.log('- ' + m.path); }
});
// obs.detach() 取消

Process.attachThreadObserver({
  onAdded(t) { /* ... */ },
  onRemoved(t) { /* ... */ }
});
```
比反复轮询 `enumerateModules` 优雅。

### 异常处理

```javascript
Process.setExceptionHandler(details => {
  console.log('crash @ ' + details.address);
  console.log('  type: ' + details.type);  // access-violation, illegal-instruction, ...
  return false;  // false = 让原 handler 继续（一般崩了）
                 // true = 已处理，恢复执行
});
```

## Module

每个加载的 SO/DLL/dylib。

```javascript
const m = Process.getModuleByName('libssl.so');     // 或 enumerateModules 找
m.name           // 'libssl.so'
m.base           // NativePointer
m.size           // bytes
m.path           // 绝对路径

m.ensureInitialized()                               // 等 ctor 跑完

m.enumerateImports()    // [{ type:'function', name, module, address, slot }, ...]
m.enumerateExports()    // [{ type, name, address }, ...]
m.enumerateSymbols()    // 含未导出符号（如果有调试信息）
m.enumerateRanges('r-x')
m.enumerateSections()   // ELF/Mach-O section
m.enumerateDependencies()

m.findExportByName('SSL_read')       // 找不到返回 null
m.getExportByName('SSL_read')        // 找不到抛异常
m.findSymbolByName('_ZN3foo3barEv')  // C++ mangled
m.getSymbolByName(...)
```

### Module 静态方法（17.x 重要变化）

```javascript
// 全局查找（不需要先拿到 Module 实例）— 17.x 推荐
Module.findGlobalExportByName('open')   // 任意 module
Module.getGlobalExportByName('open')    // 找不到抛

// 旧 API 仍然在，但要先指定 module
Module.findExportByName('libssl.so', 'SSL_read')

// 动态加载
Module.load('/path/to/lib.so')
```

⚠ 16.x 写法 `Module.findExportByName(null, 'open')` 用 `null` 表示全局，**17.x 应改用 `Module.findGlobalExportByName('open')`** 更清晰。

## ModuleMap

加速判断"某地址属于哪个模块"。比反复 `Process.findModuleByAddress` 快得多。

```javascript
const map = new ModuleMap();
map.has(addr)
map.find(addr)            // Module 或 null
map.findName(addr)        // string 或 null

// 加过滤器
const userMap = new ModuleMap(m => !m.path.startsWith('/system/'));
userMap.values()          // 当前 modules
userMap.update()          // 刷新（如有新模块加载）
```
典型用法：在 `Stalker.follow` 的事件回调里，只关心目标 App 的代码，过滤系统库。

## Memory

```javascript
// 分配
const buf = Memory.alloc(1024)                  // 返回 NativePointer，GC 时释放
const buf2 = Memory.alloc(1024, { near: ptr, maxDistance: 1024*1024 })
const s1 = Memory.allocUtf8String('hello')      // null-terminated
const s2 = Memory.allocUtf16String('hello')
const s3 = Memory.allocAnsiString('hello')      // Windows only

// 读写（一般用 NativePointer.read*/write* 更方便）
Memory.copy(dst, src, n)
Memory.dup(src, n)                              // 拷贝并分配新 buffer
Memory.protect(addr, size, 'rwx')

// 改可执行代码（自动处理 W^X、缓存失效）
Memory.patchCode(addr, size, code => {
  // code 是临时 RW 映射，写完自动 flush
  code.writeByteArray([0x90, 0x90]);            // 2 个 NOP
});

// 扫描
Memory.scan(addr, size, '13 37 ?? ?? 42', {
  onMatch(match, size) { /* match: NativePointer */ },
  onComplete() {}
});
Memory.scanSync(addr, size, pattern)            // [{ address, size }, ...]
```

### MemoryAccessMonitor

监视一组内存区域，被读/写时回调。

```javascript
MemoryAccessMonitor.enable(
  [{ base: addr, size: 1024 }],
  {
    onAccess(details) {
      // details.operation: 'read'|'write'|'execute'
      // details.from, details.address
    }
  }
);
```
适合追"谁动了这块内存"。

## NativePointer

所有地址在 JS 里都是 NativePointer。**它不是 number** —— 64 位地址超过 JS Number 安全范围。

```javascript
const p = ptr('0x1234')             // 全局函数 ptr() 创建
const p2 = ptr(0x1234)              // 也行
const p3 = NativePointer.from('0x1234')

p.add(8)                            // 地址 + 8
p.sub(p2)                           // 返回 NativePointer 差值
p.and(0xfff)
p.or(1)
p.xor(...)
p.shr(3) / p.shl(2)
p.not()

p.isNull()
p.equals(p2)
p.compare(p2)                       // -1 / 0 / 1
p.toInt32()
p.toString()                        // '0x...'
p.toString(10)                      // 十进制
p.toMatchPattern()                  // 'aa bb cc dd' 格式，给 Memory.scan

// ARM PAC 指针签名
p.sign('ia')                        // sign with key A, instruction
p.strip('ia')                       // 去除签名
p.blend(otherData)
```

### 读

```javascript
p.readPointer()                     // 返回 NativePointer
p.readS8() / readU8() / readS16() / readU16() / readS32() / readU32()
p.readS64() / readU64()             // 返回 Int64 / UInt64（见下）
p.readFloat() / readDouble()
p.readByteArray(16)                 // ArrayBuffer

p.readUtf8String()                  // 自动到 \0
p.readUtf8String(maxLen)
p.readUtf16String()
p.readAnsiString()
p.readCString()                     // 同 readUtf8String 但更宽松

p.readVolatile(8)                   // 跨 page fault 安全读，返回 ArrayBuffer 或 null
```

### 写

```javascript
p.writePointer(otherPtr)
p.writeU32(0x1337)
p.writeByteArray([0x90, 0x90])
p.writeByteArray(new Uint8Array([...]).buffer)
p.writeUtf8String('hi')             // ⚠ 不分配，写到 p 指向的现有 buffer
p.writeVolatile(buf)                // 跨 page fault 安全
```

## Int64 / UInt64

64 位整数不能用 JS Number 精确表示，Frida 给了专门类型：

```javascript
const big = int64('0x7fff_ffff_ffff_ffff')
const big2 = uint64(123456789)

big.add(1)
big.sub(big2)
big.and(0xff)
big.toNumber()                      // 可能丢精度
big.toString()
big.toString(16)
big.compare(big2)
```

`readS64()` / `readU64()` 返回这个类型，不要直接当 number 用。

## Thread

```javascript
Thread.sleep(0.5)                   // 秒
Thread.backtrace()                  // 返回 NativePointer[]，当前调用栈
Thread.backtrace(this.context, Backtracer.ACCURATE)
                                    // 用 onEnter 的 this.context 拿被 hook 函数的栈
Thread.backtrace(ctx, Backtracer.FUZZY)  // 适合优化过的代码
```

每个线程枚举出来后能拿 context：
```javascript
const t = Process.enumerateThreads()[0]
t.context.pc   // PC
t.context.sp
t.context.x0   // arm64
t.context.eax  // x86
```

### 硬件断点/观察点

```javascript
t.setHardwareBreakpoint(0, addr)    // slot 0-3 通常
t.unsetHardwareBreakpoint(0)
t.setHardwareWatchpoint(0, addr, 4, 'rw')
                                    // 4 字节，读写都触发
t.unsetHardwareWatchpoint(0)
```

要拿到触发回调，配合 `Process.setExceptionHandler`：
```javascript
Process.setExceptionHandler(d => {
  if (d.type === 'single-step') {
    console.log('hw break @ ' + d.address);
    return true;
  }
  return false;
});
```

## Kernel（仅 iOS/macOS 部分功能）

```javascript
Kernel.available                    // 是否能用
Kernel.base
Kernel.pageSize
Kernel.enumerateModules()           // kext
Kernel.alloc(size)
Kernel.protect(addr, size, 'rwx')
Kernel.readByteArray(addr, size)
Kernel.writeByteArray(addr, bytes)
Kernel.scan(addr, size, pattern, callbacks)
```
权限要求高，一般场景用不到。

## ApiResolver

按 pattern 模糊搜符号，**特别适合 ObjC/Java/swift 这种全平台符号**。

```javascript
const r = new ApiResolver('module')       // C 符号
const matches = r.enumerateMatches('exports:libssl.so!SSL_*')
// [{ name: '...', address: ptr }, ...]

const r2 = new ApiResolver('objc')        // iOS ObjC
r2.enumerateMatches('-[NSURL *path*]')

const r3 = new ApiResolver('swift')
r3.enumerateMatches('*.MyClass.*')
```
比手动遍历 `enumerateExports` 高效。

## DebugSymbol

利用系统符号信息（dSYM、symbol table、`/proc/<pid>/maps`）做名字↔地址转换。

```javascript
DebugSymbol.fromAddress(addr)
// { address, name, moduleName, fileName, lineNumber }

DebugSymbol.fromName('SSL_read')
DebugSymbol.getFunctionByName('SSL_read')   // 找不到抛
DebugSymbol.findFunctionsNamed('SSL_read')  // 多个匹配
DebugSymbol.findFunctionsMatching('SSL_*')  // glob
DebugSymbol.load('/path/to/symbols')        // 额外加载符号
```

## CModule / RustModule

把 C / Rust 源码现编现注入。性能远高于 JS callback，适合热点。

```javascript
const cm = new CModule(`
  #include <gum/guminterceptor.h>
  void on_enter(GumInvocationContext * ic) {
    // ...
  }
`);
Interceptor.attach(target, cm);
```

详见官方 `CModule` 文档。Rust 类似。

## 常见用法集锦

```javascript
// 找函数（推荐顺序）
let addr = Module.findGlobalExportByName('SSL_read');
if (!addr) addr = DebugSymbol.fromName('SSL_read').address;
if (!addr) {
  const r = new ApiResolver('module');
  const m = r.enumerateMatches('exports:*!SSL_read*')[0];
  if (m) addr = m.address;
}

// dump 内存
const data = ptr('0x12345').readByteArray(64);
console.log(hexdump(data, { length: 64, ansi: true }));

// 替换字符串参数
Interceptor.attach(addr, {
  onEnter(args) {
    const newStr = Memory.allocUtf8String('hijacked');
    this.newStr = newStr;        // ★ 挂在 this 上，防止 GC
    args[0] = newStr;
  }
});

// 读 struct（手动 layout）
function readSockaddrIn(p) {
  return {
    family: p.readU16(),
    port:   p.add(2).readU16(),
    addr:   p.add(4).readU32()
  };
}
```
