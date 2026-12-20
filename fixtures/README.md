# Legal MIT-clean PSL1GHT fixtures

本目录只保存**可审计清单、校验器与说明**，不提交任何二进制（`.elf`/`.self`/`.pkg` 等）。
`fixtures/legal/psl1ght_fc534dab.json` 是经校验的清单，`fixtures/check_fixtures.py`
是纯标准库校验器：它确认清单未被篡改、仓库 `fixtures/` 树内无二进制，并可核验外部
artifacts 的大小与 SHA-256。

## Provenance

- 上游：`https://github.com/ps3dev/PSL1GHT`，pinned commit
  `fc534dabc8dcf907fccb694385f6e7933bd2873c`（根 `LICENSE` 为 MIT）。
- 来源 CI：GitHub Actions run `50565579364`，artifact `psl1ght-samples_fc534dab`
  （id `17341405951`，27,038,562 bytes，**ephemeral，会过期**）。
- Active fixtures（均 `license: MIT`、`license_headers_clean: true`、
  `network_required: false`、`commercial_game: false`）：
  - `rsxtimestamp` — `samples/graphics/rsxtimestamp`，主要 RSX 时间戳自检固件；
    预期输出标记 `rsxtimestamp done:` 与 `PASS`。
  - `threadtest` — `samples/sys/threadtest`，纯 PPU 控制固件。
  - 每个 fixture 记录 `elf`、`self`（CEX SELF）与 `fake_self`（debug SELF，
    `se_flags=0x8000`）三种容器，均 pin 住相对路径、`size_bytes` 与 `sha256`。
- 校验器内置同一张预期表（pinned commit、两个 active id 的 size/sha256、三个
  excluded 哈希）；清单与内置表任何不一致都会失败。

## License 与 `videoTest` 排除

- PSL1GHT 仓库根 `LICENSE` 为 MIT；`rsxtimestamp` 与 `threadtest` 的源码没有冲突
  许可证头。
- `samples/graphics/videoTest` **不纳入** MIT-clean 集合：其 `include/rsxutil.h` 与
  `source/rsxutil.c` 带 GPLv3 头（Youness Alaoui / KaKaRoTo），组合后的二进制保守
  视为 GPLv3。清单 `excluded` 字段记录该目录及三个已知产物的 sha256，校验器拒绝任何
  excluded 哈希出现在 active fixtures 中。

## 仓库不存二进制

`fixtures/**` 中禁止出现二进制/受限文件：扩展名
`.elf/.self/.pkg/.pup/.rap/.edat/.sdat/.sprx/.sbi/.iso/.dec/.pk8/.keystore/.jks/.p12/.pem`，
或文件头 magic 为 ELF（`\x7fELF`）/ SCE（`SCE\x00`）。获取或重建的文件必须放在仓库外
目录（例如 `/fast/scratch/...`），再用校验器核验。

## 获取或重建

- 获取上游 CI artifact（ephemeral；若已过期请重建）：

```sh
gh api repos/ps3dev/PSL1GHT/actions/artifacts/17341405951/zip > psl1ght-samples_fc534dab.zip
unzip psl1ght-samples_fc534dab.zip -d "$ARTIFACTS"
# 确保 $ARTIFACTS/samples/... 与清单中的相对路径一致（zip 顶层若有额外目录需调整）
```

- 重建：checkout pinned commit，按上游 `.github/workflows/build.yml` 使用
  `ps3dev/ps3dev` 工具链并设置 `PSL1GHT` 环境变量构建（`make -C samples`，或分别
  `make -C samples/graphics/rsxtimestamp`、`make -C samples/sys/threadtest`）。产物
  必须与清单中的 size 与 sha256 完全一致。

## 校验命令

```sh
# 清单 + fixtures 目录卫生（不访问外部 artifacts）
python3 fixtures/check_fixtures.py --manifest fixtures/legal/psl1ght_fc534dab.json --repo-root .

# 额外校验外部 artifacts（缺失或不匹配退出 1）
python3 fixtures/check_fixtures.py --manifest fixtures/legal/psl1ght_fc534dab.json --artifacts "$ARTIFACTS"

# 机器可读输出
python3 fixtures/check_fixtures.py --manifest fixtures/legal/psl1ght_fc534dab.json --json

# 单元测试（纯标准库、离线；TMPDIR 指向 scratch）
TMPDIR=/fast/scratch/ps3-android-tower/gate-w1/tmp python3 -m unittest discover -s fixtures -p 'test_*.py' -v
```

退出码：`0` 通过，`1` 校验失败，`2` 用法错误。
