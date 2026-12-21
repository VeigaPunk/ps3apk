# QA Gate 文档索引

本目录定义 PS3 Android 模拟器项目的 QA gate 规范、证据包格式、物理阈值与发布前守卫契约。验收范围仅限《Call of Duty: Modern Warfare 2》（2009，PS3）与《Call of Duty: Black Ops》（2010，PS3）的多人模式。

## 文档

- [godspeed-gate.md](godspeed-gate.md)：固定 rung 列表、R26 映射、证据包布局、`gate_events.jsonl` schema、身份与脱敏要求、物理阈值、硬规则、CLI 契约与命令示例。

## 工具

| 工具 | 路径 | 说明 |
| --- | --- | --- |
| 禁止内容审计 | `tools/audit/scan_forbidden.py` | 扫描专有容器文件、签名私钥、硬编码主机标识、串流/伴随功能与第三方 SDK 集成引用 |
| 合法 fixture 检查 | `fixtures/check_fixtures.py` | 校验合法固件/自制程序清单（`fixtures/legal/psl1ght_fc534dab.json`） |
| Gate runner | `tools/gate/run_gate.py` | 读取 `evidence/<run_id>/manifest.json` 与 artifacts，输出 verdict JSON；`--apk` 校验精确 APK SHA-256 |
| Release guard | `scripts/release/guard.py` | 在 gate 未全 PASS 时拒绝 release/remote；`remote` 永久拒绝；绝不发起网络上传 |

## 审计基线策略

- `tools/audit/baseline_allowlist.json` 仅允许继承自 base 5500d41 的合法上游资源，按 `rule + path + sha256` 精确匹配；文件哈希变化或新出现同类文件即报错。
- 项目自有路径（`android/`、`tools/`、`scripts/`、`fixtures/`、`docs/`、根构建/配置）中的禁止引用必须修复，不得加入 allowlist。
- 上游源码目录 `rpcs3/`、`3rdparty/`、`ios/`、`darwin/` 对项目范围规则豁免：`rpcs3/` 中模拟 PS3 系统接口的模块属于系统 API 模拟，不是串流功能；`3rdparty/` 为上游依赖。`proprietary_blob` 与 `signing_key` 全树生效。
- `remote_play_streaming` 与 `discord_or_proprietary_sdk` 只针对**集成**，不针对字面提及。以下匹配不算 finding，但会计入 `summary.not_integration`，不静默丢弃：Markdown 文档、整行注释、必须写出被检查名称的依赖清单工具（`FEATURE_INVENTORY_PATHS`）、由默认 `OFF` 的开关（`ARMSX3_ENABLE_ZEROFG`、`ARMSX3_ENABLE_REMOTE_PLAY`、`USE_DISCORD_RPC`）保护的代码、以及 `REVIEWED_LINES` 中逐行精确匹配的已审查行。开关默认值一旦改为 `ON`，其保护的代码立即重新报错。`proprietary_blob`、`signing_key`、`fixed_psid` 不受这些例外影响。
- 审计退出码：`0` 干净，`1` 有 findings，`2` 用法错误。`--json` 输出按 `(path, line, rule)` 确定性排序；`--scope all|project` 控制扫描范围；`--show-baseline` 查看基线条目与当前哈希状态。输出仅含规则 ID、路径、行号与脱敏短证据。

## 当前状态

G1 两项（`installed_launch`、`legal_fixture`）在 x86_64 AVD 上为 PREFLIGHT_ONLY：固定 MIT `rsxtimestamp` 实测 1800 帧 0 错误 PASS（`3b3eef9fa` 修复 ARM64 计数器校准），但 AVD 证据不可验收。G2 全部 rung 与 G1 验收仍为 OPEN/BLOCKED：无实体 ARM64 设备、无合法游戏/固件/账号证据。不得声称任何 rung 或 gate 已通过；release guard 必须拒绝 release 与 remote。

## 命令示例

```bash
# 合法固件/自制程序 fixture 检查
python3 fixtures/check_fixtures.py --manifest fixtures/legal/psl1ght_fc534dab.json

# 禁止内容审计（默认全树；--scope project 仅项目自有路径）
python3 tools/audit/scan_forbidden.py --root .
python3 tools/audit/scan_forbidden.py --root . --json
python3 tools/audit/scan_forbidden.py --root . --show-baseline

# Gate runner：全部强制 rung PASS 才退出 0
python3 tools/gate/run_gate.py --evidence evidence/<run_id> --apk <apk> --json

# Release guard：任何 gate 未 PASS 时拒绝并退出非 0
python3 scripts/release/guard.py --verdict <verdict.json> --action remote
python3 scripts/release/guard.py --verdict <verdict.json> --action release

# 审计窄测试
python3 -m unittest tools/audit/test_scan_forbidden.py -v
```
