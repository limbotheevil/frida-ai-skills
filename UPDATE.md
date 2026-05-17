---
trigger: 用户说"更新 Frida skill"、"check frida updates"、"Frida skill 是不是过期了"，或 cron 触发
---

# Frida Skill 自更新 Playbook

Frida 迭代很快（17.x 系列约每月一个 patch），本文档是 skill 维护流程。**Claude 看到这个文档时按以下步骤走**；同样适用于人工维护。

## 当前对齐版本

见 [VERSION](VERSION) 文件，含对齐版本号 + 测试基线（host/device + 已验证的真机 case）。

## 触发条件

- **手动触发**：用户提及"更新 Frida skill"、"check frida updates"
- **定时触发**（可选）：用 Claude Code 的 `CronCreate` / `scheduled-tasks` MCP 每月 1 号跑

## 流程

### Step 1: 检查最新版本

```bash
# (in activated .venv) — 不依赖 frida-tools，纯 Python stdlib
python scripts/check_updates.py
```

输出（基于版本号 diff）：
- `[OK] up to date` → 退出（无事可做）
- `[UPDATE-AVAILABLE] PATCH` → 极简更新（仅改 VERSION + 跑回归）
- `[UPDATE-AVAILABLE] MINOR` → 中等更新（看 release notes，同步可能变的 references）
- `[UPDATE-AVAILABLE] MAJOR` → 重大更新（很可能有 breaking changes，需要全面 re-review）

并打印 release notes 前 2000 字（GitHub API 拿到的 `body`）。

### Step 2: 按 release 类型决定动作

#### PATCH 更新（如 17.9.10 → 17.9.11）

通常只是 bug fix，API 不变。
1. 在 VERSION 把 `frida_version` 改成新版本号，`aligned_at` 改成今天
2. 跑回归测试（Step 3）
3. 如全过，提交

#### MINOR 更新（如 17.9.x → 17.10.0）

可能加了新 API，废弃旧 API（但 17.x 内通常兼容）。
1. **抓 release notes 详细内容**（用 WebFetch 拿完整页面）：
   ```
   https://frida.re/news/{year}/{month}/{day}/frida-{version}-released/
   ```
   或直接 GitHub release body。
2. **逐条 release note 分析**，分类成：
   - 新 API → 决定是否加进 [references/](references/)（重要的 API 优先）
   - API 改名/签名变更 → 找 references 里所有 mention，更新
   - 废弃 API → 在 references 加 deprecation 警告
   - bug fix → 不动文档，但如果是 troubleshooting 提过的坑，加注"已在 N 修复"
3. **抓官方 docs 对应页面**对比（用 WebFetch 拉 https://frida.re/docs/{section}）：
   - javascript-api/、modes/、stalker/、functions/、messages/ 是高频变动区
   - C API / Swift / Go 变动较少
4. **生成 UPDATE-PROPOSAL-YYYY-MM-DD.md** 到 skill 根（同 SKILL.md 同级），含：
   - 版本对比
   - 每个 reference 文件的建议改动 diff 摘要
   - 影响的 playbook 列表
5. 跟用户 review 这份 PROPOSAL，确认 apply
6. apply 改动后更新 VERSION，跑回归（Step 3）

#### MAJOR 更新（如 17.x → 18.0.0）

大概率有 breaking changes（参考 17.0 时 Java/ObjC bridge 移到 npm package 的 breaking 变化）。
1. **整篇** Read `https://frida.re/news/{year}/.../frida-18-0-0-released/` 一类的 announcement
2. **重新跑** Step 1（其实 Step 1 已经拉了 notes）
3. **审查每个 reference**，列出潜在 break 点
4. 通常需要更新 [SKILL.md](SKILL.md)、[js-api-core.md](references/js-api-core.md)、[js-api-bridges.md](references/js-api-bridges.md)
5. 真机回归（Step 3）很可能出现失败 → 这些就是要修的 breaking changes
6. 生成 UPDATE-PROPOSAL-YYYY-MM-DD.md 详细到能直接 apply 的程度

### Step 3: 真机回归测试

```bash
# (in activated .venv)
cd D:\project\ai_doc\test_skill\real-device-tests

# 把 frida-tools 升到目标版本
uv pip install --upgrade frida-tools

# device 端也升级 frida-server（按 installation.md 流程）
# ...

# 跑全套 C0-C5（按顺序，不要并行，避免互相干扰）
python c3_native_hook.py    # 期望 pass:true
python c4_spawn_java.py      # 期望 pass:true（frida-compile 编译 c4_agent.js 后）
python c5_rpc_exports.py    # 期望 pass:true
```

每个脚本返回 0=pass / 非 0=fail。把每次回归的输出存到 `frida-workspace/iteration-N/regression/`，长期跟踪。

### Step 4: apply + 更新 VERSION

1. 应用 PROPOSAL 里同意的所有 patch
2. 修改 VERSION:
   ```json
   {
     "frida_version": "17.10.0",
     "aligned_at": "2026-06-XX",
     ...
   }
   ```
3. 同步到 `test_skill/.claude/skills/frida/`（如果在测试副本里用）
4. 如有重要 breaking 修复，给 [memory](C:\Users\limbo\.claude\projects\D--project-ai-doc\memory\) 加一条 `feedback` 类型笔记（适用于跨 skill 的通用偏好）

### Step 5: （可选）设置 cron 自动检查

```bash
# 用 Claude Code 的 scheduled-tasks MCP
# 每月 1 号 9:00 自动跑一次 check
```

或人工每月初手动跑一次。

## 检测点清单（手动审查时对照）

如果你不信任脚本，下面是 Frida 17.x 应当重点关注的"易变区"：

| 子系统 | 在哪监控 | 上次变化 |
|---|---|---|
| Module API | frida.re/docs/javascript-api/ → Module | 17.0 加 getGlobalExportByName |
| Java/ObjC bridge | github.com/frida/frida-java-bridge & frida-objc-bridge releases | 17.0 移到 npm package |
| Stalker | frida.re/docs/stalker/ | trustThreshold 默认值 / queueDrainInterval 偶尔调整 |
| frida-tools CLI | github.com/frida/frida-tools releases | 14.x 内 minor 变动 |
| frida-compile | 同上 | bundle 算法偶尔升级 |
| Python API | frida-python releases | breaking 较少，但 detach reasons / event 形式可能加新值 |

## 不要做的事

- **不要** 在没人审阅的情况下自动 commit references/ 改动
- **不要** 跳过真机回归——文档 diff 看起来没问题不代表行为不变
- **不要** 同时跨 major（17 → 18 → 19），每次一个 major，逐步验证
- **不要** 信任 release notes 100% 完整——有时候 breaking change 没写在 notes 里，靠回归测试发现
