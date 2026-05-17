# JavaScript API: ObjC bridge (iOS) & Java bridge (Android)

把 Frida 的 native hook 能力提升到**语言运行时层**：在 iOS 上直接操作 ObjC 类/方法，在 Android 上直接操作 Java 类。这两个 bridge 都是纯 JS 实现，靠 hook 各自 runtime 的 ABI。

---

## ⚠ Frida 17.x 重大变化：bridge 不再 auto-load

从 Frida 17.0 开始，**Java 和 ObjC bridge 不再自动注入到每个脚本**，必须显式从 npm package 引入：

- `frida-java-bridge` — `import Java from 'frida-java-bridge'`（ES module 默认导出）
- `frida-objc-bridge` — `import ObjC from 'frida-objc-bridge'`

且 GumJS 本身**不解析 `import` / `require`**，你必须先用 **`frida-compile`** 把脚本和 bridge bundle 成单文件 JS，再 `session.create_script(open(_agent.js).read())` 加载。

**对哪些场景生效**：
| 用法 | 是否需要 bridge bundle |
|---|---|
| `frida -U -f app -l script.js`（CLI 模式） | ❌ 不需要 — frida-tools CLI 自动注入 bridge（向后兼容） |
| Python `session.create_script(JS_TEXT)` | ✅ **必须** frida-compile |
| Node.js `frida.attach(...).createScript(...)` | ✅ **必须** frida-compile |
| 任何 production 集成 / CI / batch 自动化 | ✅ **必须** frida-compile |

**症状（没 bundle 时）**：脚本一开始就抛 `ReferenceError: 'Java' is not defined` 或 `'ObjC' is not defined`，hook 一个都装不上。

### 标准 bundle 工作流（一次设置，反复用）

在你的脚本目录里：

```bash
# 0. 已激活 uv venv（详见 installation.md），并且装好 frida-tools。也需要 Node.js + npm。
node --version       # 验证 Node 装着
npm --version

# 1. 在脚本目录里初始化 npm 项目
npm init -y

# 2. 装 bridge（Android 用 java，iOS 用 objc，可以都装）
npm install frida-java-bridge
npm install frida-objc-bridge        # iOS 项目再装

# 3. 写源码 agent.js（用 ES import）
cat > agent.js << 'EOF'
import Java from 'frida-java-bridge';

Java.performNow(() => {
  const Activity = Java.use('android.app.Activity');
  Activity.onCreate.overload('android.os.Bundle').implementation = function (b) {
    send({ event: 'onCreate', cls: this.$className });
    return this.onCreate(b);
  };
});
EOF

# 4. 编译（frida-compile 是 frida-tools 带的）
frida-compile agent.js -o _agent.js
# 产物约 700 KB+（含整个 frida-java-bridge），是预期的

# 5. Python 加载编译后的 bundle
python << 'EOF'
import frida
with open('_agent.js', 'r', encoding='utf-8') as f:
    source = f.read()
device = frida.get_usb_device()
pid = device.spawn(['com.target.app'])
session = device.attach(pid)
script = session.create_script(source)
script.on('message', lambda m, d: print(m))
script.load()
device.resume(pid)
import sys; sys.stdin.read()
EOF
```

**开发循环**：改 `agent.js` → `frida-compile agent.js -o _agent.js -w`（watch 模式自动重编）→ 重启 Python 控制脚本即可。

### 旧版（16.x 及之前）迁移

若你看到老博客 / GitHub 示例里直接 `Java.perform` 不 import：那是 16.x 写法。17.x 上：
- CLI 模式（`frida -l ...`）仍能跑（CLI 注入兜底）
- Python session 模式必须改成 frida-compile bundle

---

## Java bridge (Android)

仓库：`github.com/frida/frida-java-bridge`。

### Java.perform vs Java.performNow（关键选用规则）

```javascript
Java.perform(fn);     // 排队到 _pendingVmOps，等 ClassLoader ready 后执行
Java.performNow(fn);  // 直接在 VM 上执行；若 loader=null 自己用 ActivityThread.currentApplication() 初始化
```

**何时用哪个**：

| 场景 | 用 |
|---|---|
| **spawn 模式 + 早期 hook** (我们注入时 App 刚起，ClassLoader 还没 ready) | **`Java.performNow`** ✅ |
| attach 已运行 App（ClassLoader 早就 ready） | `Java.perform` 或 `performNow` 都行 |
| Application 已经 `onCreate` 跑过 | `Java.perform` |
| Frida agent 早注入到 zygote 之类 | `Java.performNow` + 重试 |

**实测发现**（Frida 17.9.x + Android 16）：spawn 模式下 `Java.perform` 的 `_pendingVmOps` drain 信号在某些 ROM 上不可靠，cb 会永远不执行（哪怕 sleep 10s+）。**生产代码默认用 `performNow`**。

```javascript
// ❌ 在 spawn 模式下 cb 可能永远不触发：
Java.perform(() => {
  Java.use('com.x.Foo').bar.implementation = function () { ... };
});

// ✅ 推荐写法（spawn 安全）：
Java.performNow(() => {
  Java.use('com.x.Foo').bar.implementation = function () { ... };
});
```

`Java.use`、`Java.choose`、`Java.cast`、`Java.registerClass` 等都必须在 perform/performNow 内调用。

### Java.perform 经典写法（attach 模式 OK）

**所有 Java 操作必须在 `Java.perform(fn)` 里**。它 attach 当前线程到 ART/Dalvik runtime（拿 JNIEnv）。

```javascript
Java.perform(() => {
  const String = Java.use('java.lang.String');
  console.log(String.$className);
});
```

### Java.available

```javascript
if (Java.available) {
  Java.perform(() => { /* ... */ });
} else {
  console.log('not a JVM/ART process');
}
```

### Java.use — 拿 class

```javascript
const Activity = Java.use('android.app.Activity');
const URL = Java.use('java.net.URL');
const Arrays = Java.use('java.util.Arrays');
const MyClass = Java.use('com.example.MyClass');
```
`Java.use` 返回一个**Class wrapper**，可以：
- 访问静态字段：`Activity.RESULT_OK.value`
- 访问静态方法：`Arrays.asList(...)`
- 创建实例：`const url = URL.$new('https://x.com')`
- hook 方法（见下）

### hook 实例方法

```javascript
const SslPinning = Java.use('com.x.security.SslPinning');

SslPinning.checkServerTrusted.implementation = function (chain, authType) {
  console.log('checkServerTrusted called, bypassing');
  // 不调原方法 = bypass
};

// 调用原方法
SslPinning.verify.implementation = function (host, cert) {
  console.log('verify(' + host + ')');
  const ret = this.verify(host, cert);   // ← 原方法
  console.log('  -> ' + ret);
  return ret;
};
```

`this` 在 `implementation` 里就是该 instance（this.field、this.method() 都行）。

### hook 重载方法

Java 允许同名不同签名。直接赋值会报 `has more than one overload`，需要选签名：

```javascript
const X = Java.use('com.x.X');

X.foo.overload('java.lang.String').implementation = function (s) {
  console.log('foo(String) ' + s);
  return this.foo(s);
};

X.foo.overload('int', 'int').implementation = function (a, b) {
  return this.foo(a, b);
};

X.foo.overloads     // 数组，列所有重载
```

### hook 构造函数

```javascript
const URL = Java.use('java.net.URL');
URL.$init.overload('java.lang.String').implementation = function (spec) {
  console.log('new URL(' + spec + ')');
  return this.$init(spec);
};
```

### 创建实例 / 调用方法

```javascript
const URL = Java.use('java.net.URL');
const url = URL.$new('https://example.com');
console.log(url.getHost());

const String = Java.use('java.lang.String');
const s = String.$new('hello');             // String 实例
```

### 类型 / 参数

类型字符串（用在 overload 里）：
- 原生：`int`、`long`、`boolean`、`byte`、`short`、`float`、`double`、`char`、`void`
- 对象：完整类名 `java.lang.String`、`java.util.List`、`com.x.Foo`
- 数组：`[B`（byte[]）、`[Ljava.lang.String;`（String[]）
- 别名：`String`（看 bridge 是否识别，最好用完整名）

### Java.choose — 枚举堆上实例

找运行时所有该 class 的存活实例：

```javascript
Java.perform(() => {
  Java.choose('com.x.App', {
    onMatch(instance) {
      console.log(instance.$className, instance.someField.value);
      // return 'stop' 终止
    },
    onComplete() {
      console.log('done');
    }
  });
});
```
慢，但调试时无价。`Java.choose` 必须在 `Java.perform` 内。

### Java.cast

`Java.choose` 给你的或 `args[]` 拿到的对象有时是基类，需要 cast 才能调子类方法：

```javascript
const Object = Java.use('java.lang.Object');
SomeMethod.implementation = function (obj) {
  const MyClass = Java.use('com.x.MyClass');
  const cast = Java.cast(obj, MyClass);
  console.log(cast.specialField.value);
};
```

### 枚举类 / 加载的类

```javascript
Java.enumerateLoadedClasses({
  onMatch(name, handle) { console.log(name); },
  onComplete() {}
});

Java.enumerateLoadedClassesSync();   // 返回数组（更慢，但简单）

// 多个 classloader 时
Java.enumerateClassLoaders({
  onMatch(loader) {
    Java.enumerateClassLoaderClasses(loader, {
      onMatch(name) { /* ... */ },
      onComplete() {}
    });
  },
  onComplete() {}
});
```

### Java.registerClass — 动态创建 Java 类

```javascript
const Runnable = Java.use('java.lang.Runnable');
const MyRunnable = Java.registerClass({
  name: 'com.frida.MyRunnable',
  implements: [Runnable],
  methods: {
    run() {
      console.log('MyRunnable.run()');
    }
  }
});
new Thread(MyRunnable.$new()).start();
```

罕用，做 PoC、callback 注入用。

### Java.deoptimizeEverything / deoptimizeBootImage

ART 上 AOT/JIT 编译过的方法 hook 不到，要先 deoptimize：

```javascript
Java.perform(() => {
  Java.deoptimizeEverything();             // 全部
  // 或: Java.deoptimizeBootImage();
  // ... 然后 hook
});
```
`deoptimizeEverything` 慢，启动早期或 hook 启动路径用。一般 `Java.use(...).method.implementation = ...` 会自动 deopt 该方法，不需要全局。

### 线程模型

每个 Java thread 都要先 `Java.perform` attach。但 `Java.perform` 里的代码本身在 Frida JS 主线程串行跑（不抢占 Java thread）。

---

## ObjC bridge (iOS)

仓库：`github.com/frida/frida-objc-bridge`。

### ObjC.available

```javascript
if (ObjC.available) {
  /* iOS / macOS 用户态 */
}
```

### ObjC.classes

所有已加载的 ObjC 类，作为属性访问：

```javascript
const NSString = ObjC.classes.NSString;
const NSURL = ObjC.classes.NSURL;
const MyVC = ObjC.classes.MyViewController;

// 类方法（带 + 前缀的）
const s = NSString.stringWithUTF8String_('hello');  // 下划线 = 冒号

// 实例方法
console.log(s.length());                            // 5
console.log(s.UTF8String().readUtf8String());

// 枚举所有类
for (const name in ObjC.classes) {
  if (name.startsWith('My')) console.log(name);
}
```

### 方法命名规则

ObjC 方法名 `stringWithFormat:arguments:` → JS 上叫 `stringWithFormat_arguments_`（冒号变下划线）。

```javascript
const fmt = ObjC.classes.NSString.stringWithFormat_('x = %d', 42);
```

### 枚举一个类的方法

```javascript
const NSURL = ObjC.classes.NSURL;
NSURL.$methods                    // 数组（实例 + 类）
NSURL.$ivars                      // 实例变量
NSURL.$superClass                 // NSObject

const m = NSURL['+ URLWithString:'];   // 选指定方法
m.implementation                  // NativePointer（IMP）
```

### Hook ObjC 方法

```javascript
const NSURL = ObjC.classes.NSURL;
const orig = NSURL['+ URLWithString:'].implementation;

NSURL['+ URLWithString:'].implementation = ObjC.implement(
  NSURL['+ URLWithString:'],
  function (handle, selector, str) {
    // handle: self (class)
    // selector: SEL
    // str: id (NSString*)
    const s = new ObjC.Object(str);   // 转 JS 友好对象
    console.log('URLWithString:' + s.toString());
    return orig.apply(null, arguments);
  }
);
```

或者更直接的方式（推荐）：用 Interceptor.attach 到方法 IMP：

```javascript
Interceptor.attach(NSURL['+ URLWithString:'].implementation, {
  onEnter(args) {
    // args[0] = self, args[1] = SEL, args[2..] = method args
    const url = new ObjC.Object(args[2]);
    console.log('URLWithString: ' + url.toString());
  }
});
```

### ObjC.Object — 包装 raw id

```javascript
const obj = new ObjC.Object(args[0]);
obj.$className               // 'NSString'
obj.$class                   // 类 wrapper
obj.$kind                    // 'instance' | 'class' | 'meta-class'
obj.$ivars.someIvar          // 访问实例变量
obj.toString()
obj.description().toString()
```

### ApiResolver('objc')

按模糊匹配找方法：

```javascript
const r = new ApiResolver('objc');
const matches = r.enumerateMatches('-[NSURL *path*]');
// [{ name: '-[NSURL path]', address: ptr }, ...]
```

### 创建 ObjC block / 调用

```javascript
const block = new ObjC.Block({
  retType: 'void',
  argTypes: ['object', 'int'],
  implementation: (self, arg) => { console.log('block called', arg); }
});

someObject.someMethodWithBlock_(block);
```

### 类创建

```javascript
const MyClass = ObjC.registerClass({
  name: 'MyClass',
  super: ObjC.classes.NSObject,
  methods: {
    '+ create': {
      retType: 'pointer',
      argTypes: [],
      implementation: function () { return this.alloc().init(); }
    },
    '- greet:': {
      retType: 'void',
      argTypes: ['object'],
      implementation: function (name) {
        console.log('hi ' + new ObjC.Object(name).toString());
      }
    }
  }
});
```

### Swift API（17.x）

Frida 17 把 Swift 提到一等：`SwiftApi`（如果可用）。文档相对薄，常见做法仍是把 Swift demangle 后用 `Module.findExportByName` 找符号 + Interceptor.attach。

```javascript
// demangled 名：MyApp.LoginViewController.validate() -> Bool
const r = new ApiResolver('swift');
r.enumerateMatches('*MyApp.LoginViewController.*');
```

---

## 共同模式

### Bridge + Interceptor 组合

Java/ObjC bridge 内部本来就用 Interceptor。需要拿原生 args、更细控制时直接走 Interceptor：

```javascript
// Android: hook Java 方法的 native trampoline
const fn = Java.vm.tryGetEnv().findClass('com/x/Foo').handle;
// ... 一般用 Java.use().method.implementation 就够，深入做时再走 native
```

```javascript
// iOS: 直接 hook IMP
const imp = ObjC.classes.MyClass['- doStuff:'].implementation;
Interceptor.attach(imp, { onEnter(args) { /* ... */ } });
```

### 启动早期 hook

抓 SSL pinning、root/JB 检测必须 spawn 模式：

**Python**:
```python
device = frida.get_usb_device()
pid = device.spawn(['com.target.app'])
session = device.attach(pid)
script = session.create_script(open('script.js').read())
script.load()
device.resume(pid)
```

**JS 端**就能在 `Java.perform` 里 hook 到 Application onCreate 之前的代码。
