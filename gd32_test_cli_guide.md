<!--
Copyright (c) 2026 GigaDevice Semiconductor Inc.
SPDX-License-Identifier: Apache-2.0
-->

# GD32 自动化测试脚本 - 使用与文件总览

本文件汇总 `zephyr_test` 目录下测试脚本的**文件构成、命令行用法、配置说明**，
以及本轮针对 8 项需求（a–h）新增能力的实现要点。

推荐入口：`./run_robot.sh`（Robot 报告流程）；调试/CI 可直接用 `python run_all.py`。

---

## 1. 关键背景

- 真实代码架构为 **YAML + Robot**：`boards.yaml` 为唯一配置中心，
  `run_robot.sh -> GenerateTests.py -> TwisterLibrary.py -> run_all.py -> west twister`。
- 已淘汰 `.ini` 流程（无 `run_twister.py` / `*.ini`）。
- 本轮新增：命令行选板/串口/openocd、配置校验、硬件接线查询、
  测试项快照对比、覆盖缺口、负向测试识别、机器可读 JSON 与退出码。

---

## 2. 文件构成

| 文件 | 作用 |
| --- | --- |
| `run_robot.sh` | 推荐主入口。创建/复用 `.venv`，解析选板/串口等参数（翻译为 `GD32_*` 环境变量），调用 Robot 生成报告到 `testout/reports/<run_id>/`。 |
| `boards/boards.yaml` | 默认配置中心（多板目录）。板卡、平台、串口、波特率、优化等级、烧录参数、外设/内核测试项、`hardware`/`hw_setup`/`expect_fail`/`expected`。也可以用 `--config <path>` 指向任意同 schema 的独立 yaml（例如放在 `zephyr_test/boards/` 下、按板维护的 `boards/gd32<board>.yaml`），不必写进默认 `boards/boards.yaml`。 |
| `run_all.py` | Twister 执行核心 + 命令行入口。构造 `west twister`，处理优化等级、串口等待/重试、JSON 解析、baseline 校验（含 yaml 逐测试 `expected` 覆盖）、命令行覆盖、JSON 摘要、退出码，以及离线子命令分发。 |
| `run_multi_board.sh` | 多板顺序运行：循环调用 `run_robot.sh --board <name>`，不修改 `run_all.py`/`run_robot.sh`；每板报告落在 `testout/reports/<run_id>/<board>/`。 |
| `catalog.py` | **新增**。离线辅助：`check-config`、`hw-guide`、`scan/diff`、`coverage`、`negative`（只解析 `testcase.yaml`，不碰硬件）。 |
| `check_connection.py` | 硬件预检：pyOCD/GDLink 探针 + 串口可打开性。支持 `--board/--serial/--baud`。 |
| `serial_pty_bridge.py` | 低层串口 PTY 桥（RS232/PL2303 适配，避免 twister 触发 DTR/RTS）。 |
| `robot/gd32_tests.robot` | Robot suite 模板（测试项顺序与 tag）。 |
| `robot/GenerateTests.py` | Robot pre-run modifier：按 `boards.yaml` 展开“测试项 x 优化等级”用例；读取 `GD32_*` 环境变量覆盖。 |
| `robot/TwisterLibrary.py` | Robot 关键字库：硬件预检 + 调用 `run_all.BoardTests` + baseline 校验。 |
| `robot/check_west.py` | 运行前检查 `west` 是否可用。 |
| `robot/PruneDisabled.py` | 手动/可选 pre-run modifier，移除未启用测试；`run_robot.sh` 默认不调用（`GenerateTests.py` 生成阶段已只建启用项）。 |
| `robot/postprocess_robot_log.py` | 手动/可选：向已生成的 `log.html` 注入优化等级汇总表；`run_robot.sh` 默认不自动调用。 |
| `testout/reports/<run_id>/` | Robot 报告（`output.xml`/`log.html`/`report.html`）。 |
| `testout/snapshots/` | `--scan-tests` 生成的 scenario 快照（建议纳入 git）。 |
| `testout/summary.json` | `--json` 生成的机器可读摘要。 |
| `logs/<platform>/` | 直接运行 `run_all.py` 的调试日志。 |

---

## 3. run_all.py 命令行参数

```text
python run_all.py [选择/覆盖] [离线子命令] [输出]
```

### 3.1 选择与覆盖（不需要改 yaml）

| 参数 | 说明 |
| --- | --- |
| `--config PATH` | 指定配置文件（默认 `boards/boards.yaml`）。 |
| `--board NAME` | 选择要运行的板（覆盖 `enabled`，可强制运行 `enabled:false` 的板）。 |
| `--serial DEV` | 覆盖 `device_serial`，例如 `/dev/ttyUSB1`。 |
| `--baud N` | 覆盖 `device_serial_baud`。 |
| `--opt LIST` | 覆盖优化等级，逗号分隔，例如 `default,O2`。 |
| `--openocd PATH` | 快捷方式，等价 `--west-flash=--openocd=PATH`。 |
| `--west-flash ARG` | 覆盖 twister `--west-flash` 参数。 |
| `--serial-pty on\|off` | 强制串口 PTY 桥开/关。 |
| `--test SELECTOR` | 可重复。只跑匹配的测试：测试名（如 `usart.async_rx`）、scenario（如 `drivers.uart.async_rx`）或 test_path。即使配置里 `enabled: false` 也会强制运行。 |

### 3.2 离线子命令（不碰硬件，执行后退出）

| 参数 | 说明 |
| --- | --- |
| `--check-config` | 校验配置：平台/波特率/优化等级/scenario/test_path/重复项。 |
| `--hw-guide` | 打印该板已启用外设的硬件接线要求。 |
| `--pin-guide` | 打印每个测试需要短接的具体引脚，直接从对应测试的板级 overlay 注释中解析（免维护，跟 overlay 保持同步）。 |
| `--scan-tests` | 快照当前可用 twister scenario 到 `testout/snapshots/`。 |
| `--diff-tests` | 与已存快照对比，列出新增/删除的 scenario。 |
| `--coverage` | 报告“已配置 vs 可用”scenario，列出缺口。 |
| `--list-negative` | 列出负向/expect-fail 测试及是否已纳入配置。 |
| `--list-tests` | 列出该板已配置的测试（名称/scenario/test_path）并退出。 |

### 3.3 输出

| 参数 | 说明 |
| --- | --- |
| `--json [PATH]` | 写机器可读摘要（默认 `testout/summary.json`）并回显 JSON。 |

### 3.4 退出码约定（可被其他脚本识别）

| 码 | 含义 |
| --- | --- |
| `0` | 全部通过 / 子命令成功 |
| `1` | 测试失败或 baseline 校验不通过 |
| `2` | 配置错误（yaml 无效、找不到板、schema 失败） |
| `3` | 环境错误（找不到 Zephyr base 等） |

### 3.5 每测试 `expected` 覆盖（yaml 优先，缺省回落 BASELINE）

`run_all.py` 的 `ResultValidator.BASELINE` 是跨板共享的一份预期 pass/skip 表。当某
块板子因为硬件能力差异（例如没有 MPU -> 没有 `CONFIG_USERSPACE`）导致 pass/skip 数
量和 BASELINE 不一致，但每个测试其实都正确 PASS/SKIP 时，不要去改共享的 BASELINE，
而是在该板的配置 yaml 里给对应测试加 `expected:` 块：

```yaml
tests:
  semaphore:
    enabled: true
    scenario: kernel.semaphore
    expected:
      pass: 24
      skip: 0
  threads_apis:
    enabled: true
    scenario: kernel.threads.apis
    expected:
      pass: 41
      skip: 2
      allowed_skips:            # 完整列表，替换（不是合并）BASELINE 的集合
        - threads_lifecycle_1cpu.threads_cpu_mask
        - threads_lifecycle.thread_name_user_get_set
```

合并规则（`ResultValidator._effective(test)`）：

- `pass`/`skip`/`allowed_skips` 逐字段生效：yaml 里写了就用 yaml 的值，没写的字段
  仍取 `BASELINE` 里的默认值。
- `allowed_skips` 一旦在 yaml 里出现，是整份替换 BASELINE 的集合，不是合并追加。
- 测试名要能在 BASELINE 或 yaml 里至少匹配到一处，否则报
  `not in expected baseline or yaml (unknown test)`。
- `--check-config` 不会校验 `expected` 字段的合法性（schema 宽松，未知字段不报错），
  写错字段名只会导致该覆盖静默不生效，请用真机跑一次确认。

---

## 4. 常用命令示例

### 4.1 Robot 推荐流程

```bash
cd zephyr_test
./run_robot.sh                                   # 跑当前 enabled 板
./run_robot.sh --board gd32f5hcr_eval            # 命令行选板
./run_robot.sh --board gd32f5hcr_eval --serial /dev/ttyUSB1 --opt default,O2 --include spi
./run_robot.sh --config my_boards.yaml --board X # 指定配置
```

`run_robot.sh` 会把 `--board/--serial/--baud/--opt/--openocd/--west-flash/--serial-pty/--config`
翻译为 `GD32_*` 环境变量传给 Python 层；`--include/--test/--dryrun` 等 Robot 原生参数透传。

### 4.2 直接运行 run_all.py

```bash
cd zephyr_test
source ../.venvs/zephyr-3.12/bin/activate        # 需要 west/twister/pyocd 的 Zephyr venv

python run_all.py --check-config                 # 配置校验
python run_all.py --board gd32f5hcr_eval --hw-guide
python run_all.py --board gd32f5hcr_eval --pin-guide
python run_all.py --board gd32f5hcr_eval --scan-tests
python run_all.py --board gd32f5hcr_eval --diff-tests
python run_all.py --board gd32f5hcr_eval --coverage
python run_all.py --list-negative
python run_all.py --board gd32f5hcr_eval --list-tests
python run_all.py --board gd32f5hcr_eval --test drivers.spi.loopback   # 只跑这一个 scenario
python run_all.py --config boards/gd32c113v.yaml --test kernel.semaphore   # 用独立 yaml，不碰 boards.yaml
python run_all.py --board gd32f5hcr_eval --serial /dev/ttyUSB1 --json && echo "rc=$?"
```

### 4.3 硬件预检

```bash
python check_connection.py --board gd32f5hcr_eval --serial /dev/ttyUSB1
```

---

## 5. boards.yaml 配置说明

```yaml
boards:
  <board_name>:
    enabled: true                 # 默认选板依据（命令行 --board 可覆盖）
    platform: gd32XXX/soc         # Zephyr twister platform
    device_serial: /dev/ttyUSB0
    device_serial_baud: 115200
    serial_pty: false             # 可选：RS232/PL2303 用低层 PTY 桥
    west_flash: --runner=pyocd
    hardware:                     # 可选：--hw-guide 显示的接线说明
      spi: "SPI loopback: short MOSI<->MISO ..."
    peripherals:
      spi:
        enabled: true
        test_path: tests/drivers/spi/spi_loopback
        fixture: spi_loopback
        hw_setup: "..."           # 可选：覆盖 board.hardware 的外设级说明
        tests:
          spi_loopback:
            enabled: true
            scenario: drivers.spi.loopback
            expect_fail: false    # 可选：负向/注入错误测试置 true
      kernel:                     # kernel 用 groups 分组（每组独立 test_path）
        enabled: true
        groups:
          timer:
            enabled: true
            test_path: tests/kernel/timer/timer_api
            tests:
              timer:
                enabled: true
                scenario: kernel.timer
```

字段要点：
- **scenario == testcase.yaml 中 `tests:` 下的键**，所以离线枚举/对比是准确的。
- `opt_levels` 支持 `default/O0/O1/O2/O3/Os/Ofast/Og`。
- `enabled` 从三层生效：board -> peripheral -> test；任一层 false 则该项不生成用例。

---

## 6. 数据流（命令行如何贯通到执行）

```text
run_robot.sh (--board/--serial/...)
  -> 导出 GD32_BOARD / GD32_SERIAL / GD32_BAUD / GD32_OPT / GD32_WEST_FLASH / GD32_SERIAL_PTY / GD32_CONFIG
  -> GenerateTests.py / TwisterLibrary.py
       调用 run_all._load_from_yaml(config, env_board_override(), env_overrides())
  -> BoardTests.get_runner(periph) -> west twister
  -> ResultValidator baseline 校验
  -> Robot 报告 + （直接运行时）--json summary.json + 退出码
```

所有入口共用同一个 `_load_from_yaml(config, board_override, overrides)`，行为一致。

---

## 7. 8 项需求（a–h）实现对照

| 项 | 需求 | 实现 | 命令 |
| --- | --- | --- | --- |
| a | 配置文件要有注释 | schema 头补充 `hardware/hw_setup/expect_fail`；新增 `--check-config` 校验 | `python run_all.py --check-config` |
| b | 命令行选板，不改 yaml | `--board` 覆盖 `enabled`，命令行/Robot 双入口 | `./run_robot.sh --board X` |
| c | 对比新版 Zephyr 测试项变动 | scenario 快照 + diff（离线解析 testcase.yaml） | `--scan-tests` 后 `--diff-tests` |
| d | 应测尽测 | 覆盖对比“已配置 vs 可用”，标注缺口与 platform_allow/filter | `--coverage` |
| e | 负向/注入错误测试识别 | 分词匹配负向词 + 扫描 C 源 expect-fail 宏，交叉核对 `expect_fail` | `--list-negative` |
| f | 串口/openocd 走命令行 | `--serial/--baud/--openocd/--west-flash/--serial-pty` 覆盖 | `./run_robot.sh --serial /dev/ttyUSB1 --openocd /path` |
| g | 硬件接线查询 | `--hw-guide` 读 `hardware/hw_setup` + 内置 fixture 默认说明；`--pin-guide` 直接解析测试 overlay 中的 "Short Pxx to Pyy" 注释，给出精确到引脚的短接说明（gpio 2pin / spi loopback / uart loopback 三类回环测试目前都已覆盖），无需在 yaml 里手工维护 | `python run_all.py --board X --hw-guide`；`python run_all.py --board X --pin-guide` |
| h | 返回可被脚本识别 | `--json` + 统一退出码 0/1/2/3 | `python run_all.py --json` |
| i | 板间硬件能力差异导致的 pass/skip 计数不符 | yaml 逐测试 `expected` 覆盖，字段级合并到共享 BASELINE 之上 | 见 3.5 节 |

---

## 8. 注意事项

1. `gpio`/`usart` 外设级 `test_path` 和具体测试的实际 Zephyr 目录可能不一致
   （例如 `drivers.gpio.1pin` 实际在 `tests/drivers/gpio/gpio_api_1pin/`，不是外设级
   默认的 `gpio_basic_api/`）——当前 `boards.yaml` 已经用测试级 `test_path` 覆盖解决
   （见 5.2 字段要点）。新增测试项时如果 scenario 不在外设默认 `test_path` 下，记得
   同样在该测试条目加 `test_path` 覆盖，`--coverage` 可以帮忙发现这类缺口。
2. `testout/snapshots/` 建议纳入 git，才能跨 Zephyr 版本对比。
3. `--list-negative` 当前返回 0：说明配置里暂无负向/注入错误测试。
4. `--json` 输出通道为文件（`testout/summary.json`）+ stdout，供 CI/其他脚本消费。
5. Robot 报告不要反复用 `rebot`/后处理覆盖历史；需要重生成就重跑并指定新的 `ROBOT_RUN_ID`。

---

## 9. 相关文档

- `gd32_script_usage.md`：脚本整体结构与 Robot 流程细节。
- `gd32-openocd-flash-guide.md`：GD32 OpenOCD/GDLink 烧录配置。
- `linux-ch341-brltty-fix.md`：CH341 串口被 brltty 占用的修复。
