# Godspeed Gate 规范

## 1. 目的与总原则

- 交付物为 PS3 Android 模拟器 APK；验收范围仅限 MW2（2009，PS3）与 BO1（2010，PS3）的多人模式。
- MW2 与 BO1 必须分别 PASS，且必须使用同一精确 APK（同一 `apk_sha256`）。
- 每个固定 rung 必须独立报告、绝不合并；缺失 artifact 或哈希不符 = FAIL/BLOCKED，绝不 PASS。
- 只有全部强制 rung 均为 PASS，gate 才通过；任何非 PASS 状态下 release guard 必须拒绝 release 与 remote。
- 当前全部 gate 为 OPEN/BLOCKED（无实体 ARM64 设备、无游戏/固件/账号证据），不得声称已通过。

## 2. 固定 Rung 列表与 R26 映射

### 2.1 G1 / L0-L1 基础设施（仅合法固件/自制程序）

| Rung ID | R26 | 说明 |
| --- | --- | --- |
| `installed_launch` | L0 | APK 安装并冷启动到应用界面；精确 APK SHA-256 校验 |
| `legal_fixture` | L1 / G1.1-G1.8 | 合法固件与自制程序 fixture 检查；仅合法内容，不含专有游戏/密钥 |

### 2.2 G2 多人模式（按标题独立：`mw2`、`bo1`）

以下 9 个 rung 对 `mw2` 与 `bo1` 各自独立报告，禁止合并：

| Rung ID | R26 | 说明 |
| --- | --- | --- |
| `menu` | M0 | 进入对应标题的主菜单 |
| `login` | M0 | 登录流程；**login 不等于多人可玩** |
| `lobby` | M1 | 进入多人模式大厅 |
| `two_peers` | M1 | 两个对等客户端同时在线 |
| `matchmaking` | M2 | 匹配流程成功 |
| `synchronized_multiplayer` | M3 | 双端同步完成一场商业多人对战 |
| `sustained` | M6 | 持续运行与性能采样（物理阈值见第 6 节） |
| `reconnect` | M7 | 断线后重连并恢复多人会话 |
| `save_pause_exit` | M8 | 暂停、存档/配置保持、退出与重进 |

强制 rung 合计 20 项：G1 2 项 + G2 2 标题 × 9 项。Verdict JSON 中每项必须有独立状态，不得以汇总字段替代逐项报告。

## 3. Evidence Bundle 布局

```text
evidence/<run_id>/
  manifest.json
  hashes.sha256
  logs/
  g1/<rung>/...
  g2/<title>/<rung>/clientA/...
  g2/<title>/<rung>/clientB/...
```

- `<title>` 取值：`mw2`、`bo1`。
- `hashes.sha256` 列出 bundle 内全部 artifact 的 SHA-256；任何缺失、截断或哈希不符的 artifact 必须判为 FAIL/BLOCKED。
- `manifest.json` 必须声明：
  - `run_id`、`apk_sha256`（精确 APK SHA-256）、`source_commit`；
  - `firmware`：`version` 与 `sha256`（合法固件）；
  - `titles`：每个标题（`mw2`、`bo1`）的 `title_id`、`media`、`app_ver`、`update_sha256`、`eboot_sha256`；
  - `device`：`hardware_class: physical|avd`、设备型号与系统构建；
  - 各 rung 的 artifact 路径、状态与对应 `gate_events.jsonl`。
- 缺失 artifact 时 runner 输出 FAIL/BLOCKED 状态并拒绝 PASS；不得以默认值或推断补齐。

## 4. `gate_events.jsonl` Schema

每行一个 JSON 对象：

```json
{"t_mono_ns": 1234567890, "session_id": "s-...", "client_id": "clientA", "event": "boot", "fields": {}}
```

- `t_mono_ns`：单调时钟纳秒整数。
- `session_id`：脱敏会话标识。
- `client_id`：`clientA` 或 `clientB`。
- `event`：固定枚举 `session_start`、`boot`、`fixture_state`、`input`、`frame`、`audio`、`net`、`save`、`pause`、`resume`、`exit`。
- `fields`：事件特定字段对象；`net` 事件必须使用 `match_id_hash` 等哈希，禁止原始 IP、账号、PSN/RPCN ID、序列号或主机路径。
- 性能指标从 `frame` 与 `input` 事件推导，采样窗口与原始事件一并归档到 `logs/`。

## 5. 身份与脱敏要求

- 精确 APK SHA-256、source commit、固件 version + sha256、每标题 `title_id` / `media` / `app_ver` / `update_sha256` / `eboot_sha256` 均为必填。
- 设备字段 `hardware_class` 仅允许 `physical` 或 `avd`。AVD/模拟器仅可用于 `PREFLIGHT_ONLY`，不能 PASS 性能或验收 rung。
- 所有证据必须脱敏验证：不得包含原始账号、原始 PSN/RPCN ID、原始 IP、序列号、主机路径。
- 网络事件使用 `match_id_hash` 等哈希标识；日志与截图同样执行脱敏。

## 6. 物理阈值（仅真实硬件 `hardware_class=physical`）

| 指标 | 阈值 |
| --- | --- |
| 平均帧率 | mean >= 58 fps |
| 帧时间 p99 | <= 20 ms |
| 超过 33.3 ms 的帧占比 | <= 0.5% |
| 30 分钟热漂移 | <= 10% |
| input-to-photon p95 | <= 100 ms |

- 无实体硬件（仅 AVD/模拟器或设备缺失）= BLOCKED，不得 PASS 性能或验收 rung。

## 7. 硬规则

1. `login` 不等于多人可玩；登录成功不能替代 `lobby`、`two_peers`、`matchmaking`、`synchronized_multiplayer`、`sustained`、`reconnect`、`save_pause_exit`。
2. campaign、Zombies、Spec Ops、本地模式（本地分屏/本地联机等）不能作为商业多人证据。
3. RPCN != PSN；不得声称与真实 PS3 主机互通。
4. MW2 与 BO1 必须分别 PASS，且必须同一精确 APK（同一 `apk_sha256`）。
5. release guard 在 gate 未全 PASS 时拒绝一切 release/remote；绝不网络上传、不调用 push/gh/curl。
6. 当前全部 gate 为 OPEN/BLOCKED（无实体 ARM64 设备、无游戏/固件/账号证据），不得声称已通过。

## 8. CLI 契约

### 8.1 Gate runner

```bash
python3 tools/gate/run_gate.py --evidence evidence/<run_id> --apk <apk> --json
```

- 读取 evidence bundle 的 `manifest.json` 与 artifacts，输出 verdict JSON。
- 只有全部强制 rung PASS 才退出 0；任何 rung 非 PASS（含缺失 artifact、哈希不符、AVD 设备）退出非 0。

### 8.2 Release guard

```bash
python3 scripts/release/guard.py --verdict <verdict.json> --action remote|release
```

- 任何 gate 未 PASS 时拒绝并退出非 0。
- 绝不网络上传、不调用 `push`/`gh`/`curl`。

### 8.3 其他检查命令

```bash
# 合法固件/自制程序 fixture 检查
python3 fixtures/check_fixtures.py --manifest fixtures/legal/psl1ght_fc534dab.json

# 禁止内容审计（0 干净 / 1 findings / 2 用法错误）
python3 tools/audit/scan_forbidden.py --root .

# 审计窄测试
TMPDIR=/fast/scratch/ps3-android-tower/gate-w2/tmp python3 -m unittest tools/audit/test_scan_forbidden.py -v
```

## 9. 当前状态

| Gate | 标题 | Rung | 状态 | 阻塞原因 |
| --- | --- | --- | --- | --- |
| G1 | - | `installed_launch` | OPEN/BLOCKED | 无实体 ARM64 设备 |
| G1 | - | `legal_fixture` | OPEN/BLOCKED | 无合法固件/自制程序证据 |
| G2 | mw2 | `menu` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `login` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `lobby` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `two_peers` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `matchmaking` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `synchronized_multiplayer` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `sustained` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `reconnect` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | mw2 | `save_pause_exit` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `menu` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `login` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `lobby` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `two_peers` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `matchmaking` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `synchronized_multiplayer` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `sustained` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `reconnect` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |
| G2 | bo1 | `save_pause_exit` | OPEN/BLOCKED | 无实体 ARM64 设备、无游戏/固件/账号证据 |

当前无 verdict；release guard 必须拒绝所有 release/remote 请求。
