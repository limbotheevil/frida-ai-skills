# 安装 & 部署

## Host 端（开发机）

### Python — 用 uv 建虚拟环境，激活后再装

Frida 是 C extension，对 Python ABI 敏感，**必须装在显式激活的虚拟环境里**。本项目的标准流程是：`uv venv` 建目录 → **显式激活** → `uv pip install`。不要裸 `pip install` 到系统 / conda base，也不用 `uv tool install` / `uv run` 这种隐式隔离方式 —— 显式激活让"当前在哪个环境"始终肉眼可见。

#### 0. 先装 uv（一次性）

```bash
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# 验证
uv --version
```

#### 1. 在项目目录里建虚拟环境

```bash
cd D:\project\your-frida-project       # 切到你的工作目录

uv venv                                # 推荐：用 uv 默认 Python 版本，创建 .venv/
uv venv my-env                         # 也可指定目录名（默认就是 .venv）
uv venv --python 3.12                  # 仅当出错（如 ABI 不兼容）时才显式指定版本
```

#### 2. 激活虚拟环境（必须）

```bash
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Windows cmd
.venv\Scripts\activate.bat

# macOS / Linux (bash / zsh)
source .venv/bin/activate
```

激活后 shell prompt 前应出现 `(.venv)` 之类的标记。**后续所有 uv pip / python 操作都在这个激活态下进行**。验证当前确实在 venv：

```bash
where python        # Windows，应指向 .venv\Scripts\python.exe
which python        # macOS / Linux，应指向 .venv/bin/python
```

#### 3. 在激活态下安装 frida-tools

```bash
# 看到 (.venv) prompt 后
uv pip install frida-tools
```

`frida-tools` 会带：`frida`、`frida-ps`、`frida-trace`、`frida-discover`、`frida-ls-devices`、`frida-kill`、`frida-create`、`frida-compile`。

#### 4. 验证

```bash
# 仍在激活态
frida --version                                  # 应显示 17.9.10 或更新
frida-ps                                         # 列出本机进程
python -c "import frida; print(frida.__version__)"
```

#### 退出虚拟环境

```bash
deactivate
```

#### 升级 / 卸载（都在激活态下）

```bash
uv pip install --upgrade frida-tools
uv pip uninstall frida-tools
```

#### Python 版本切换 / 环境损坏后重建

C extension 跟 Python ABI 绑死，3.11 建的 .venv 切 3.12 必坏。重建步骤：

```bash
deactivate                                       # 如果激活着先退出
rm -rf .venv                                     # Windows: rmdir /s /q .venv
uv venv                                          # 用 uv 默认 Python 重建；如需切版本再加 --python 3.12
.\.venv\Scripts\Activate.ps1                     # 或对应平台的激活命令
uv pip install frida-tools
```

#### ⚠ 绝对不要做的事

- ❌ 跳过激活就 `uv pip install` —— uv pip 在未激活时会报错或装错位置
- ❌ `pip install frida` 到系统 Python —— Python 升级即废
- ❌ 在 conda base 装 —— 跟其他依赖冲突时极难排查
- ❌ 混用 `pip install` 和 `uv pip install` 到同一个 env —— 元数据可能错乱
- ❌ 用 `uv tool install` 或 `uv run python ...` —— 本项目偏好显式激活的经典 venv 流程，环境状态肉眼可见，避免"以为在 venv 实际在 base"的事故

### Node.js

```bash
npm install frida            # bindings
npm install frida-tools      # CLI（可选）
```

### Swift / Go / .NET / Qt

参考 `github.com/frida/frida-{swift,go,clr,qml}` 各自 README。Swift 通过 SPM、Go 通过 module、.NET 通过 NuGet。

### 平台前置

**Linux host**: 要 hook 非子进程需要放宽 ptrace：
```bash
sudo sysctl kernel.yama.ptrace_scope=0
# 永久生效写到 /etc/sysctl.d/10-ptrace.conf
```

**macOS host**:
- SIP 限制系统二进制的 task_for_pid。要插桩 `/usr/bin/*` 这类，先复制到可写位置：`cp /usr/bin/cat /tmp/cat`
- 出现 `task_for_pid returned '(os/kern) failure'` 可以临时：
  ```bash
  sudo security authorizationdb write system.privilege.taskport allow
  ```
  ⚠ 安全风险，调试完恢复。

**Windows host**: 通常无前置。注入到 elevated 进程要管理员 shell。

## Android target

### 方式 A: rooted 设备 + frida-server（推荐）

```bash
# 1. 查 ABI
adb shell getprop ro.product.cpu.abilist
# 常见: arm64-v8a / armeabi-v7a / x86_64 / x86

# 2. 下载匹配的 frida-server
# 从 https://github.com/frida/frida/releases 找
# frida-server-17.9.10-android-arm64.xz

# 3. 解压 push
xz -d frida-server-17.9.10-android-arm64.xz
adb push frida-server-17.9.10-android-arm64 /data/local/tmp/frida-server
adb shell chmod 755 /data/local/tmp/frida-server

# 4. root 起服务（后台）
adb shell "su -c '/data/local/tmp/frida-server &'"

# 或者交互模式（Termux / adb root）
adb shell
su
/data/local/tmp/frida-server &

# 5. host 验证（确保在激活的 .venv 里）
frida-ps -U                  # -U 走 USB
frida-ps -U -a               # 只列应用
```

**反检测改名**：很多 App 检测进程名为 `frida-server`、监听端口 27042：
```bash
mv frida-server pseudo-system-service
./pseudo-system-service -l 0.0.0.0:31337
# host 端
frida-ps -H 127.0.0.1:31337
```

参考 [anti-detection.md](anti-detection.md) 更系统的对抗。

### 方式 B: 非 root 设备 + Gadget

不能跑 frida-server，把 gadget 嵌进 APK。

```bash
# 1. 反编译 APK
apktool d target.apk -o target_decoded

# 2. 放 gadget so（按 ABI）
mkdir -p target_decoded/lib/arm64-v8a
cp libfrida-gadget.so target_decoded/lib/arm64-v8a/

# 3. 让 App 加载 gadget。两种办法：
# (a) 改 smali，在 Application onCreate 或某 native lib 加载前插入：
#     const-string v0, "frida-gadget"
#     invoke-static {v0}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V
# (b) 替换某个已有的 native 库为软链 / 重命名 gadget 为已有库名

# 4. 可选配置：lib/arm64-v8a/libfrida-gadget.config.so（实际是 JSON）
cat > target_decoded/lib/arm64-v8a/libfrida-gadget.config.so <<EOF
{
  "interaction": {
    "type": "listen",
    "address": "127.0.0.1",
    "port": 27042,
    "on_load": "wait"
  }
}
EOF

# 5. 重新打包 + 签名
apktool b target_decoded -o target_patched.apk
apksigner sign --ks my.keystore target_patched.apk

# 6. 安装
adb install -r target_patched.apk

# 7. 启动 App 后连接（host 端在激活的 .venv 里）
frida -U Gadget
# 或
frida-ps -U -a
```

## iOS target

### 方式 A: 越狱设备 + frida-server

通过 Cydia 添加源：
```
https://build.frida.re
```
安装 "Frida" 包。安装后自动启动 `frida-server`。

USB 连接后（host 端在激活的 .venv 里）：
```bash
frida-ps -U
frida-trace -U -i "CCCryptorCreate*" Twitter
```

### 方式 B: 非越狱设备 + Gadget

Frida 12.7.12+ 支持非越狱 iOS 自动注入 Gadget，但要求：
1. iOS 13+
2. Mac 上已挂载 Developer Disk Image（用 Xcode 连一次设备会自动挂）
3. `~/.cache/frida/gadget-ios.dylib` 已有缓存（首次运行会自动下）
4. **目标 App 必须是 debuggable**（用 Xcode 重签名后 install 即满足）

工具链：
- `frida-trace -U -W "appname"` 通过 Developer Disk Image 注入
- 或者用 `ios-deploy` + 重签名后的 `.app` bundle

**手工嵌入 Gadget（自己重签）**：
```bash
# 1. 解压 .ipa
unzip target.ipa
cd Payload/Target.app

# 2. 拷贝 gadget
cp ~/.cache/frida/gadget-ios.dylib Frameworks/FridaGadget.dylib

# 3. 用 install_name_tool / optool 让主二进制加载 gadget
optool install -c load -p "@executable_path/Frameworks/FridaGadget.dylib" -t Target

# 4. 重签
codesign -f -s "iPhone Developer: ..." Frameworks/FridaGadget.dylib
codesign -f -s "iPhone Developer: ..." Target

# 5. 打包 ipa, ios-deploy 安装
```

## Linux / macOS / Windows target

桌面平台默认 `frida-server` 走 local（host 端在激活的 .venv 里）：
```bash
# Linux/macOS/Windows，激活 .venv 后
frida -n target_process
frida -p 12345
frida ./target_binary             # spawn
```

注入到其他用户的进程或 elevated 进程要相应权限（sudo / 管理员）。

## 版本一致性 ⚠

**host 端 Python frida 包 与 target 端 frida-server 主版本号必须一致**。混用 17.x ↔ 16.x 会报 protocol mismatch。升级 host（在激活的 .venv 里）：
```bash
uv pip install --upgrade frida-tools
```
然后同步把设备上的 frida-server 也升级。

## 验证清单

```bash
# 都在激活的 .venv 里
frida --version              # host 版本
frida-ps -U                  # USB 设备进程（应有输出）
frida-ps -U -a               # 只看 App
frida-ls-devices             # 列所有设备 (local/usb/remote)
frida -U -F                  # 连前台 App（最快验证）
```

如果 `frida-ps -U` 报 `unable to connect to remote frida-server`：
1. 检查 `adb devices` 看设备状态
2. 检查 frida-server 是否在跑：`adb shell ps -A | grep frida`
3. 检查 host/target 版本是否一致
4. 端口被改了？用 `frida-ps -H 127.0.0.1:PORT`
