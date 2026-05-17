# 实战 Playbook

常见逆向 / 安全分析任务的开箱即用脚本。每个 playbook 含：场景说明、最小 JS、必要的 Python 调度。

---

## ⚙ 运行环境前置（所有 playbook 通用）

**本文档中所有 `frida`、`frida-trace`、`frida-ps`、`python xxx.py` 等 host 端命令，都默认在已激活的 uv venv 里执行**。如果你还没建虚拟环境：

```bash
# 在你的工作目录里（一次性）
uv venv                                     # 用 uv 默认 Python 创建 .venv/
.\.venv\Scripts\Activate.ps1                # Windows PowerShell（cmd 用 activate.bat；Unix 用 source .venv/bin/activate）
uv pip install frida-tools                  # 在激活态下装
```

激活后 prompt 前会有 `(.venv)` 标记，`where python`（Windows）/ `which python`（Unix）应指向 `.venv\Scripts\python.exe` / `.venv/bin/python`。后续所有命令在此激活态下跑。**禁止裸 `pip install frida`、`uv tool install frida-tools`、`uv run python ...` 这些隐式 / 非隔离方式**。完整说明见 [installation.md](installation.md)。

⚠ 后续 playbook 在示例命令前会标注 `# (in activated .venv)`，提示你**必须在激活的 venv 里**执行。

---

## ⚙ Java / ObjC bridge 必读：必须 frida-compile（Frida 17.x）

**所有用到 `Java.*` 或 `ObjC.*` 的 playbook（P1/P2/P4/P5/P7/P8/P11/P12 等绝大多数）**：

- Frida 17.x 起 Java / ObjC bridge 不再 auto-load
- `frida -U -f app -l script.js` CLI 模式可直接跑（frida-tools 自动注入）
- **但 Python `session.create_script(JS_TEXT)` 不行**，必须先 `frida-compile` 把 agent 跟 bridge bundle 成单文件 JS

如果你打算用 Python 控制脚本（即所有 playbook 里的 `host.py` 写法），按以下流程：

```bash
# (in activated .venv) — 一次性
npm init -y && npm install frida-java-bridge          # Android
# npm install frida-objc-bridge                       # iOS 再装这个

# 每次改 agent.js 后：
frida-compile agent.js -o _agent.js                   # 或 -w watch 模式持续编译
```

agent.js 顶部用 ES import：

```javascript
import Java from 'frida-java-bridge';                 // Android
// import ObjC from 'frida-objc-bridge';              // iOS

Java.performNow(() => {                               // ⚠ spawn 模式优先用 performNow，不是 perform
  // ... 实际 hook 代码
});
```

Python 控制脚本里把 `script.js` 改成 `_agent.js`：

```python
with open('_agent.js', 'r', encoding='utf-8') as f:   # ← 注意是 _agent.js（compiled bundle）
    script = session.create_script(f.read())
```

完整最小骨架见 [js-api-bridges.md](js-api-bridges.md#标准-bundle-工作流一次设置反复用)。

---

## P1. Android SSL Pinning Bypass

### 何时用
- 抓 HTTPS 包发现握手过但响应失败
- 进程内出现 `SSLPeerUnverifiedException`、`CertPathValidatorException`
- 用 OkHttp、Conscrypt、自实现 X509TrustManager

### 综合脚本

```javascript
// pin-bypass.js
Java.perform(() => {
  // 1) TrustManager - 接受所有证书
  const X509TrustManager = Java.use('javax.net.ssl.X509TrustManager');
  const SSLContext = Java.use('javax.net.ssl.SSLContext');
  const TrustManager = Java.registerClass({
    name: 'com.frida.TM',
    implements: [X509TrustManager],
    methods: {
      checkClientTrusted(chain, authType) {},
      checkServerTrusted(chain, authType) {},
      getAcceptedIssuers() { return []; }
    }
  });
  const TrustManagers = [TrustManager.$new()];

  const origInit = SSLContext.init.overload(
    '[Ljavax.net.ssl.KeyManager;',
    '[Ljavax.net.ssl.TrustManager;',
    'java.security.SecureRandom');
  origInit.implementation = function (km, tm, sr) {
    console.log('[+] SSLContext.init bypass');
    origInit.call(this, km, TrustManagers, sr);
  };

  // 2) OkHttp v3 CertificatePinner
  try {
    const CP = Java.use('okhttp3.CertificatePinner');
    CP.check.overload('java.lang.String', 'java.util.List').implementation = function (h, l) {
      console.log('[+] OkHttp3 check bypass: ' + h);
    };
    CP['check$okhttp']?.overload('java.lang.String', 'kotlin.jvm.functions.Function0').implementation = function (h, f) {
      console.log('[+] OkHttp3 check$okhttp bypass: ' + h);
    };
  } catch (e) {}

  // 3) OkHttp v4 (kotlin)
  try {
    const CP4 = Java.use('okhttp3.CertificatePinner');
    CP4['check$okhttp'].implementation = function () {
      console.log('[+] OkHttp4 check bypass');
    };
  } catch (e) {}

  // 4) Conscrypt
  try {
    const TMI = Java.use('com.android.org.conscrypt.TrustManagerImpl');
    TMI.checkTrustedRecursive.implementation = function () { 
      console.log('[+] Conscrypt bypass');
      return Java.use('java.util.ArrayList').$new();
    };
  } catch (e) {}

  // 5) WebViewClient onReceivedSslError
  try {
    const WVC = Java.use('android.webkit.WebViewClient');
    WVC.onReceivedSslError.overload(
      'android.webkit.WebView', 'android.webkit.SslErrorHandler', 'android.net.http.SslError')
      .implementation = function (v, h, e) {
        console.log('[+] WebView ssl error bypass');
        h.proceed();
      };
  } catch (e) {}

  console.log('[*] pin-bypass loaded');
});
```

```bash
# (in activated .venv)
frida -U -f com.target.app -l pin-bypass.js              # 17.x 默认 spawn 后立即 resume
# 或 spawn 模式
frida -U -f com.target.app -l pin-bypass.js
# 然后在 prompt 里 %resume
```

### 还失败？

- 用 [Universal Android SSL Pinning Bypass](https://codeshare.frida.re/@pcipolloni/universal-android-ssl-pinning-bypass-with-frida/) 这套更全。
- 自实现 pinning（自己 hash 证书比对）：用 `frida-trace -j '*!*check*'` 或 `frida-trace -j '*!*verify*'` 找入口，再针对性 hook。
- Native 层 pin（OpenSSL）：见 P3。

---

## P2. iOS SSL Pinning Bypass

```javascript
// ios-pin-bypass.js
// 1) NSURLSession trust evaluator
const URLSession = ObjC.classes.NSURLSession;
const URLSessionDelegate = ObjC.protocols.NSURLSessionDelegate;

// 2) SecTrustEvaluate / SecTrustEvaluateWithError 强制返回成功
const SecTrustEvaluate = new NativeFunction(
  Module.getGlobalExportByName('SecTrustEvaluate'),
  'int', ['pointer', 'pointer']
);
Interceptor.replace(
  Module.getGlobalExportByName('SecTrustEvaluate'),
  new NativeCallback((trust, resultPtr) => {
    console.log('[+] SecTrustEvaluate bypass');
    resultPtr.writeU32(1);   // kSecTrustResultProceed
    return 0;                // errSecSuccess
  }, 'int', ['pointer', 'pointer'])
);

const STEWE = Module.findGlobalExportByName('SecTrustEvaluateWithError');
if (STEWE) {
  Interceptor.replace(STEWE, new NativeCallback((trust, errPtr) => {
    console.log('[+] SecTrustEvaluateWithError bypass');
    if (!errPtr.isNull()) errPtr.writePointer(NULL);
    return 1;
  }, 'int', ['pointer', 'pointer']));
}

// 3) AFNetworking
try {
  const AFSecPolicy = ObjC.classes.AFSecurityPolicy;
  AFSecPolicy['+ defaultPolicy'].implementation = ObjC.implement(
    AFSecPolicy['+ defaultPolicy'],
    function () {
      const p = AFSecPolicy.alloc().init();
      p.setAllowInvalidCertificates_(true);
      p.setValidatesDomainName_(false);
      return p;
    }
  );
} catch (e) {}

// 4) TrustKit
try {
  ObjC.classes.TSKPinningValidator['- evaluateTrust:forHostname:'].implementation = 
    () => 0;
} catch (e) {}
```

---

## P3. OpenSSL / BoringSSL native cert check bypass

App 自带 OpenSSL 实现 pinning（典型 Reactnative、Flutter、自研 SDK）：

```javascript
// 各种 OpenSSL 版本都有 SSL_CTX_set_custom_verify / SSL_set_verify
// 强行让 verify callback 永远返回 OK

const setVerify = Module.findGlobalExportByName('SSL_CTX_set_verify');
if (setVerify) {
  Interceptor.attach(setVerify, {
    onEnter(args) {
      args[2] = NULL;   // verify_callback 设 NULL
    }
  });
}

// X509_verify_cert（更底层）
const verify = Module.findGlobalExportByName('X509_verify_cert');
if (verify) {
  Interceptor.replace(verify, new NativeCallback(() => 1, 'int', ['pointer']));
}

// Flutter (BoringSSL ssl_crypto_x509_session_verify_cert_chain)
const flutter = Process.findModuleByName('libflutter.so');
if (flutter) {
  // 找 ssl_verify_cert 类似名字
  flutter.enumerateSymbols()
    .filter(s => s.name.includes('verify') && s.name.includes('cert'))
    .forEach(s => console.log(s.name, s.address));
}
```

Flutter App SSL pinning bypass 是大坑，参考 [@disable_flutter_tls](https://github.com/NVISOsecurity/disable-flutter-tls-verification)。

---

## P4. Android Root Detection Bypass

```javascript
Java.perform(() => {
  // 1) File.exists 对 /su /xbin/su /system/app/Superuser.apk
  const F = Java.use('java.io.File');
  F.exists.implementation = function () {
    const p = this.getAbsolutePath();
    if (/(\/su|magisk|supersu|busybox)/i.test(p)) {
      console.log('[+] File.exists hide: ' + p);
      return false;
    }
    return this.exists();
  };

  // 2) Runtime.exec("su") / which su
  const Runtime = Java.use('java.lang.Runtime');
  Runtime.exec.overload('java.lang.String').implementation = function (cmd) {
    if (/(^|\/)(su|which|magisk)\b/.test(cmd)) {
      console.log('[+] Runtime.exec hide: ' + cmd);
      throw Java.use('java.io.IOException').$new('hidden');
    }
    return this.exec(cmd);
  };
  Runtime.exec.overload('[Ljava.lang.String;').implementation = function (cmd) {
    const j = cmd.join(' ');
    if (/(^|\/)(su|which|magisk)\b/.test(j)) {
      console.log('[+] Runtime.exec[] hide: ' + j);
      throw Java.use('java.io.IOException').$new('hidden');
    }
    return this.exec(cmd);
  };

  // 3) Build.TAGS = "release-keys" 防止 test-keys 检测
  const Build = Java.use('android.os.Build');
  Build.TAGS.value = 'release-keys';
  Build.FINGERPRINT.value = 'google/raven/raven:13/TQ3A.230805.001/10316531:user/release-keys';

  // 4) PackageManager.getInstalledPackages 隐藏 Magisk Manager 等
  const PM = Java.use('android.app.ApplicationPackageManager');
  PM.getInstalledPackages.overload('int').implementation = function (flags) {
    const list = this.getInstalledPackages(flags);
    const it = list.iterator();
    while (it.hasNext()) {
      const pkg = it.next();
      const n = pkg.packageName.value;
      if (/magisk|superuser|busybox|xposed/i.test(n)) {
        console.log('[+] hide pkg: ' + n);
        it.remove();
      }
    }
    return list;
  };

  // 5) Native: stat / access / fopen on /system/xbin/su 等
  ['stat', 'access', 'fopen', 'open'].forEach(name => {
    const a = Module.findGlobalExportByName(name);
    if (!a) return;
    Interceptor.attach(a, {
      onEnter(args) {
        try {
          const p = args[0].readUtf8String();
          if (/(\bsu\b|magisk|supersu|busybox)/i.test(p)) {
            this.fake = Memory.allocUtf8String('/nonexistent_path_xyz123');
            args[0] = this.fake;
          }
        } catch (e) {}
      }
    });
  });
});
```

---

## P5. iOS Jailbreak Detection Bypass

```javascript
// 1) stat / fopen / access on /Applications/Cydia.app 等
const blocklist = [
  '/Applications/Cydia.app', '/Applications/Sileo.app',
  '/usr/sbin/sshd', '/etc/apt', '/private/var/lib/apt/',
  '/bin/bash', '/usr/bin/ssh', '/var/lib/dpkg',
  '/usr/libexec/cydia/', '/var/cache/apt',
  '/private/var/tmp/cydia.log', '/private/var/lib/cydia'
];

['stat', 'lstat', 'fopen', 'access', 'open'].forEach(name => {
  const a = Module.findGlobalExportByName(name);
  if (!a) return;
  Interceptor.attach(a, {
    onEnter(args) {
      try {
        const p = args[0].readUtf8String();
        if (blocklist.some(b => p.startsWith(b))) {
          this.fake = Memory.allocUtf8String('/dev/null/nope');
          args[0] = this.fake;
        }
      } catch (e) {}
    }
  });
});

// 2) NSFileManager fileExistsAtPath:
const FM = ObjC.classes.NSFileManager;
const orig = FM['- fileExistsAtPath:'].implementation;
FM['- fileExistsAtPath:'].implementation = ObjC.implement(
  FM['- fileExistsAtPath:'],
  function (self, sel, path) {
    const p = new ObjC.Object(path).toString();
    if (blocklist.some(b => p.startsWith(b))) {
      return 0;
    }
    return orig(self, sel, path);
  }
);

// 3) canOpenURL: ("cydia://", "sileo://")
const App = ObjC.classes.UIApplication;
const co = App['- canOpenURL:'].implementation;
App['- canOpenURL:'].implementation = ObjC.implement(
  App['- canOpenURL:'],
  function (self, sel, url) {
    const u = new ObjC.Object(url).absoluteString().toString();
    if (/(cydia|sileo|filza|undecimus|checkra1n):/i.test(u)) {
      return 0;
    }
    return co(self, sel, url);
  }
);

// 4) fork() 检查（JB 后 fork 不返回错误，原 sandbox 应 deny）
const fork = Module.findGlobalExportByName('fork');
if (fork) {
  Interceptor.replace(fork, new NativeCallback(() => -1, 'int', []));
}

// 5) sysctl - kp_proc.p_flag 的 P_TRACED 检查
// 略，参考 https://github.com/sensepost/objection 实现
```

---

## P6. Dump 内存（找解密结果、key、buffer）

```javascript
rpc.exports = {
  dump(addrStr, size) {
    return ptr(addrStr).readByteArray(size);
  },
  scan(pattern) {
    // pattern: 'aa bb ?? cc'
    const results = [];
    Process.enumerateRanges('r--').forEach(r => {
      Memory.scanSync(r.base, r.size, pattern).forEach(m => {
        results.push({ addr: m.address.toString(), size: m.size });
      });
    });
    return results;
  }
};
```
```python
api = script.exports_sync
for hit in api.scan('AE A4 ?? ?? 7B'):  # AES schedule pattern 示例
    data = api.dump(hit['addr'], 256)
    print(hit['addr'], data.hex())
```

---

## P7. Trace Java 类所有方法

```javascript
function traceClass(targetClass) {
  Java.perform(() => {
    const C = Java.use(targetClass);
    const methods = C.class.getDeclaredMethods();
    methods.forEach(m => {
      const name = m.getName();
      C[name].overloads.forEach(o => {
        o.implementation = function (...args) {
          console.log(`${targetClass}.${name}(${args.join(', ')})`);
          const r = o.apply(this, args);
          console.log(`  -> ${r}`);
          return r;
        };
      });
    });
  });
}

traceClass('com.x.crypto.AESHelper');
```

---

## P8. Hook 启动早期代码 (Application.onCreate 之前)

要 spawn，不能 attach：

```python
device = frida.get_usb_device()
pid = device.spawn(['com.target.app'])
session = device.attach(pid)
script = session.create_script(open('script.js').read())
script.load()
device.resume(pid)
```

JS 端利用 `Java.performNow`（同步立刻）或 `Java.perform`：

```javascript
Java.perform(() => {
  // Application 还没创建时，Java runtime 已经 ready
  const App = Java.use('android.app.Application');
  App.onCreate.implementation = function () {
    console.log('[+] Application.onCreate');
    this.onCreate();
  };
});
```

JNI_OnLoad 拦截（更早）：
```javascript
const linker_dlopen = Module.findGlobalExportByName('android_dlopen_ext') 
                  || Module.findGlobalExportByName('dlopen');
Interceptor.attach(linker_dlopen, {
  onEnter(args) { this.path = args[0].readCString(); },
  onLeave(retval) {
    if (this.path && this.path.includes('libtarget.so')) {
      console.log('[+] libtarget.so loaded, hooking JNI_OnLoad');
      const onLoad = Module.findExportByName('libtarget.so', 'JNI_OnLoad');
      if (onLoad) Interceptor.attach(onLoad, { ... });
    }
  }
});
```

---

## P9. 自动 dump 解密后的 dex / .so

App 加固后 dex 在运行时解密。Hook `DexFile` / `dvmDexFileOpenFromBuf` / Android 9+ 的 `art::DexFile::OpenCommon`：

```javascript
const DexFile = Java.use('dalvik.system.DexFile');
DexFile.$init.overload('java.nio.ByteBuffer').implementation = function (buf) {
  console.log('[+] DexFile from ByteBuffer');
  const bytes = Java.array('byte', buf.array());
  send({ kind: 'dex' }, new Uint8Array(bytes).buffer);
  return this.$init(buf);
};
```

---

## P10. Frida-trace 一键侦察

不写脚本能干很多事：

```bash
# (all commands below: in activated .venv)
# Android: trace 所有 Crypto 类
frida-trace -U -j '*Crypto*!*' -F

# 找加密函数
frida-trace -U -j '*!*encrypt*' -j '*!*decrypt*' -F

# 找网络
frida-trace -U -j 'okhttp3.*!*' -F

# iOS: trace 所有 SSL 函数
frida-trace -U -i 'SSL_*' -i 'SecTrust*' -F

# 找密钥派生
frida-trace -U -i 'PKCS5_PBKDF2*' -i 'CCKeyDerivationPBKDF*' -F
```

---

## P11. 修改 App 行为（注入数据）

例：永远把"VIP=false"改成"VIP=true"。

```javascript
Java.perform(() => {
  const User = Java.use('com.x.User');
  User.isVip.implementation = function () {
    console.log('[+] isVip -> true');
    return true;
  };
});
```

服务端校验签名时：
```javascript
const HMAC = Java.use('javax.crypto.Mac');
HMAC.doFinal.overload('[B').implementation = function (data) {
  const str = Java.use('java.lang.String').$new(data, 'UTF-8');
  console.log('[+] HMAC input: ' + str.value);
  const out = this.doFinal(data);
  console.log('  -> ' + Array.from(out).map(b => (b & 0xff).toString(16).padStart(2,'0')).join(''));
  return out;
};
```

---

## P12. 调用 App 内部函数（不 hook，主动调）

```javascript
Java.perform(() => {
  // 找到一个 static helper
  const Helper = Java.use('com.x.Helper');
  const result = Helper.encrypt('plaintext');
  console.log(result);

  // 实例方法：先拿到实例，或自己 new
  const User = Java.use('com.x.User');
  Java.choose('com.x.User', {
    onMatch(u) {
      console.log(u.getToken());
    },
    onComplete() {}
  });
});
```

iOS:
```javascript
const helper = ObjC.classes.Helper;
const result = helper.encrypt_('plaintext');
console.log(new ObjC.Object(result).toString());
```

---

## 速查：常用模块名

| 平台 | 模块 |
|---|---|
| Android SSL | `libssl.so`, `libcrypto.so` (boringssl/openssl), `libconscrypt_jni.so` |
| Android JNI | `libart.so`（Android 6+ 的 JNI/dex 处理） |
| iOS SSL | Security.framework (`SecTrust*`), libcorecrypto.dylib |
| iOS network | CFNetwork (`CFHTTPMessage*`, `CFReadStream*`), Foundation |
| Universal | `libc.so` / libsystem (open/read/connect 等 syscalls) |
