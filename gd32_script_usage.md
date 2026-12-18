# GD32 自动化测试脚本说明

本文档介绍 `zephyr_test` 目录下当前自动化测试脚本的整体结构、各文件作用、运行环境、
配置方法、使用方法和常见问题。这是面向人的整体说明文档；如果你要写代码/脚本去调用
`run_all.py`（解析退出码、拼装命令行、消费 JSON 输出等），请看
[gd32_test_cli_guide.md](gd32_test_cli_guide.md)（面向 AI/自动化的精确 CLI 参考）。

## 1. 脚本整体介绍

当前脚本用于对 GD32 Zephyr 工程执行自动化测试。脚本从 `boards/boards.yaml`（或任意一个
`--config` 指定的同 schema yaml，例如按板子单独维护、放在 `zephyr_test/boards/` 下的 `gd32<board>.yaml`）读取目标板、
串口、优化等级、测试路径、测试场景和 fixture 配置，然后通过 Robot Framework 动态生成
测试用例，再由 Python 关键字库调用 `west twister` 完成编译、烧录、串口输出采集和结果
判断。

推荐入口是：

```bash
cd zephyr_test
./run_robot.sh
```

整体链路如下：

```
run_robot.sh
  -> robot/check_west.py
  -> robot/gd32_tests.robot
  -> robot/GenerateTests.py
  -> robot/TwisterLibrary.py
  -> run_all.py
  -> west twister
  -> testout/reports/<timestamp>/
```

当前测试顺序是"优化等级优先"：先在一个优化等级下跑完所有启用测试项，再切换到下一个
优化等级。例如 `opt_levels` 为 `default, O1, O2` 时，执行顺序是：

```
default: usart -> gpio -> spi -> flash -> i2c -> kernel
O1     : usart -> gpio -> spi -> flash -> i2c -> kernel
O2     : usart -> gpio -> spi -> flash -> i2c -> kernel
```

Robot 报告只保存在 `zephyr_test/testout/reports/<timestamp>/`。正常入口不会再写
`robot/results` 或 `robot/reports`，也不会在运行结束后自动调用旧的日志后处理脚本
（`robot/postprocess_robot_log.py`，见下文，属于手动/可选工具）。

同一份 `run_all.py`/`boards.yaml` 也支持一次跑多块板子：`run_multi_board.sh` 循环
调用 `run_robot.sh --board <name>`，每块板子各自独立生成报告到
`testout/reports/<run_id>/<board>/`（不修改 `run_all.py`/`run_robot.sh` 本身）。

## 2. 文件作用

### 2.1 顶层文件

| 文件 | 作用 |
| --- | --- |
| `run_robot.sh` | 推荐主入口。创建/复用 `.venv`，解析 `--board/--serial/--baud/--opt/--config` 等参数（翻译为 `GD32_*` 环境变量），调用 Robot 生成报告到 `testout/reports/<run_id>/`。 |
| `run_multi_board.sh` | 多板顺序运行的外层循环脚本：`./run_multi_board.sh board1,board2 [run_robot.sh 参数...]`，逐块调用 `run_robot.sh --board <name>`，任一板失败则整体退出码非 0；不改动 `run_robot.sh`/`run_all.py`。 |
| `boards/boards.yaml` | 默认配置中心。板卡、平台、串口、波特率、优化等级、烧录参数、外设/内核测试项、`hardware`/`hw_setup`/`expect_fail`/`expected` 等。也可以复制一份改名，放到 `zephyr_test/boards/`（如 `boards/gd32c113v.yaml`），通过 `--config boards/gd32c113v.yaml` 单独维护某块板子，不影响默认 `boards/boards.yaml`。 |
| `run_all.py` | Twister 执行核心 + 命令行入口。构造 `west twister` 命令、处理优化等级、串口等待/重试、解析 twister JSON 结果、按 `ResultValidator` 做预期结果校验（支持 yaml 里逐测试 `expected` 覆盖，见 CLI 指南）、命令行覆盖、`--json` 摘要、统一退出码，以及各离线子命令的分发。 |
| `catalog.py` | 离线辅助库：`check-config`/`hw-guide`/`pin-guide`/`scan-tests`/`diff-tests`/`coverage`/`list-negative` 背后的实现，只解析 yaml 和 Zephyr 的 `testcase.yaml`/板级 overlay 注释，不碰硬件。 |
| `check_connection.py` | 硬件预检：pyOCD/GDLink 探针可达性 + 串口可打开性，支持 `--config/--board/--serial/--baud`。 |
| `serial_pty_bridge.py` | 低层串口 PTY 桥（RS232/PL2303 适配，避免 twister 触发 DTR/RTS 导致老式适配器复位）。 |
| `gd32_test_cli_guide.md` | 面向 AI/自动化的 CLI 精确参考（参数、退出码、数据流、yaml schema）。 |
| `gd32_script_usage.md` | 本文档：面向人的整体结构与 Robot 流程说明。 |

### 2.2 Robot 目录文件

| 文件 | 作用 |
| --- | --- |
| `robot/gd32_tests.robot` | 模板 suite，手工列出每类测试的名称/文档/tag，不会按原样执行。 |
| `robot/GenerateTests.py` | Robot pre-run modifier：按配置 yaml 展开"测试项 x 优化等级"为真正执行的用例；这是**默认接入 `run_robot.sh` 的 prerun modifier**。 |
| `robot/TwisterLibrary.py` | Robot 关键字库：suite setup 里做硬件预检，然后对每个生成用例调用 `run_all.BoardTests` 对应 runner 执行 twister，并用 `run_all.ResultValidator` 做 baseline 校验。 |
| `robot/check_west.py` | 运行前检查 `west` 是否可用（复用 `run_all.py` 的 venv 自动发现逻辑）。 |
| `robot/PruneDisabled.py` | **手动/可选**的 Robot pre-run modifier：按配置 yaml 移除未启用的模板用例。当前 `run_robot.sh` 默认只传 `GenerateTests.py` 一个 prerun modifier（`GenerateTests.py` 生成阶段本身已经只为启用项建用例），不会自动叠加这个脚本；需要单独按 `robot --prerunmodifier PruneDisabled.py[:config.yaml] ...` 手动调用。 |
| `robot/postprocess_robot_log.py` | **手动/可选**的日志后处理脚本：向已生成的 `log.html` 注入按优化等级汇总的表格。`run_robot.sh` 默认不会自动调用它；需要时手动执行 `python robot/postprocess_robot_log.py <report_dir>`。 |
| `robot/requirements.txt` | Robot Framework 相关 Python 依赖，`run_robot.sh` 首次运行时安装进 `zephyr_test/.venv`。 |

## 3. 运行环境

### 3.1 基础目录要求

脚本默认位于 Zephyr workspace 下：

```
zephyrproject/
  zephyr/
  modules/
  zephyr_test/
    run_robot.sh
    run_all.py
    check_connection.py
    boards/
      boards.yaml
      gd32c113v.yaml
    robot/
```

`run_all.py` 会自动寻找 Zephyr base（沿工作区向上找 `zephyr/` 目录）。正常情况下，
`zephyr_test` 与 `zephyr` 目录同级即可；如果自动查找失败，可设置 `ZEPHYR_BASE`
环境变量显式指定。

### 3.2 Python 环境

脚本实际用到两个相互独立的 Python 环境：

- **Zephyr venv**（跑 `west`/`twister`/`pyocd` 那个）：`run_all.py`/`check_connection.py`
  实际执行 `west twister` 时需要这个环境已激活，或能被自动发现。
- **Robot venv**（`zephyr_test/.venv`）：只用于跑 Robot Framework 本身
  （`robot`、`robotframework-*` 等，来自 `robot/requirements.txt`），由 `run_robot.sh`
  首次运行时自动创建/复用，和 Zephyr venv 是两回事。

Zephyr venv 的发现顺序（`run_all.py` 内 `find_zephyr_venv()`）：

1. `$ZEPHYR_VENV` 显式指定的虚拟环境根目录。
2. 当前已激活的 `$VIRTUAL_ENV`，前提是其中能找到 `west`。
3. 工作区下 `.venvs/*` 中第一个包含 `west` 的目录（自动发现）。

如果运行 `./run_robot.sh` 或直接跑 `python run_all.py` 时提示找不到 `west`，可以先
激活 Zephyr venv，或显式指定：

```bash
export ZEPHYR_VENV=/path/to/zephyr-venv
cd zephyr_test
./run_robot.sh
```

### 3.3 硬件环境

执行真机测试需要：

- 一个可被 pyOCD/OpenOCD/J-Link 识别的调试探针（GDLink 或等价），对应
  `boards.yaml` 里的 `west_flash: --runner=pyocd`（或 `--runner=openocd`/`jlink`）。
- 一个可用的串口（USB 转串口或板载 CDC-ACM），对应 `device_serial`/`device_serial_baud`；
  老式 RS232/PL2303 适配器可能需要 `serial_pty: true` 走低层 PTY 桥（`serial_pty_bridge.py`），
  避免 twister 打开串口时触发 DTR/RTS 导致适配器复位。
- 部分测试需要物理跳线短接（SPI/GPIO/UART 回环等）。具体接哪几根线不用记文档，
  直接问脚本：`python run_all.py --board <board> --hw-guide`（外设级说明）或
  `python run_all.py --board <board> --pin-guide`（精确到引脚，自动从各测试的板级
  overlay 注释解析，随 overlay 改动自动更新）。

可以先单独执行硬件预检（不跑测试，只检查探针和串口）：

```bash
cd zephyr_test
python3 check_connection.py -c boards/boards.yaml
```

## 4. 使用方法

### 4.1 全量运行

```bash
cd zephyr_test
./run_robot.sh
```

该命令会自动完成：

1. 创建 `zephyr_test/.venv`。
2. 安装 `robot/requirements.txt` 中的 Robot 依赖。
3. 检查 `west` 是否可用。
4. 通过 `GenerateTests.py` 生成实际 Robot 用例。
5. 调用 `west twister` 逐项编译、烧录、运行测试。
6. 生成 Robot 报告。

报告目录示例：

```
zephyr_test/testout/reports/20260618_143432/
  output.xml
  log.html
  report.html
```

### 4.2 Dry run 检查

如果只想确认 Robot 用例是否能正确生成，不执行实际 Twister 测试，可以使用：

```bash
cd zephyr_test
ROBOT_RUN_ID=dryrun_check ./run_robot.sh --dryrun
```

该命令适合在修改 `boards.yaml`（或自定义 `--config`）/`gd32_tests.robot` 后做快速
检查。

### 4.3 指定报告目录名

默认报告目录名是当前时间戳。可以通过 `ROBOT_RUN_ID` 指定：

```bash
cd zephyr_test
ROBOT_RUN_ID=f527_spi_check ./run_robot.sh --include spi
```

输出目录为：

```
zephyr_test/testout/reports/f527_spi_check/
```

如果没有指定 `ROBOT_RUN_ID`，且时间戳目录已存在，`run_robot.sh` 会自动追加后缀，
避免覆盖已有报告。

### 4.4 按 tag 过滤测试

Robot 支持使用 `--include` 过滤 tag。常用示例：

```bash
cd zephyr_test
./run_robot.sh --include spi
./run_robot.sh --include gpio
./run_robot.sh --include kernel
./run_robot.sh --include opt:O1
./run_robot.sh --include spi --include opt:default
```

说明：

- 外设/测试类 tag 来自 `gd32_tests.robot`，例如 `spi`、`gpio`、`kernel`。
- 优化等级 tag 由 `GenerateTests.py` 动态添加，格式为 `opt:<level>`，例如
  `opt:default`、`opt:O1`、`opt:O2`。
- 报告中的 tag 统计通过 `--tagstatinclude opt:*` 限制，只显示优化等级统计，不显示
  具体测试项 tag 统计。

### 4.5 运行单个展开后的用例

生成后的用例名称格式是：

```
<模板用例名> @ -<优化等级>
```

示例：

```bash
cd zephyr_test
./run_robot.sh --test "SPI Loopback @ -default"
./run_robot.sh --test "GPIO 1-Pin @ -O2"
```

### 4.6 单独跑一块板子 / 多块板子

```bash
cd zephyr_test
./run_robot.sh --board gd32f5hcr_eval
./run_multi_board.sh gd32f527i_eval,gd32f5hcr_eval --include spi
```

`--board` 覆盖 `enabled`，可以强制运行某块 `enabled: false` 的板；`run_multi_board.sh`
逐块调用 `run_robot.sh --board <name>`，每块板子的报告写到
`testout/reports/<run_id>/<board>/`。

### 4.7 直接运行 `run_all.py`

`run_all.py` 可以直接运行，但它主要适合调试 Twister 执行核心，不是推荐的日常入口：

```bash
cd zephyr_test
python3 run_all.py
```

直接运行时会读取 `--config` 指定的 yaml（默认 `boards/boards.yaml`），按优化等级
优先顺序执行所有启用测试，并把自身日志写到：

```
zephyr_test/logs/<platform>/
```

日常生成 Robot 报告时仍应使用 `./run_robot.sh`，报告只看
`testout/reports/<run_id>/`。`run_all.py` 完整参数列表、退出码约定、`--json` 输出
结构、每测试 `expected` 覆盖机制等细节见
[gd32_test_cli_guide.md](gd32_test_cli_guide.md)。

## 5. boards.yaml 配置说明

`boards.yaml`（或任意一个用 `--config` 指定的同 schema yaml）是当前脚本的配置中心。
基本结构是：

```yaml
boards:
  gd32f527i_eval:
    enabled: true
    platform: gd32f527i_eval/gd32f527
    device_serial: /dev/ttyUSB0
    device_serial_baud: 115200
    opt_levels:
    - default
    - O1
    - O2
    west_flash: --runner=pyocd
    peripherals:
      spi:
        enabled: true
        test_path: tests/drivers/spi/spi_loopback
        fixture: spi_loopback
        tests:
          spi_loopback:
            enabled: true
            scenario: drivers.spi.loopback
```

### 5.1 board 字段

| 字段 | 说明 |
| --- | --- |
| `enabled` | 默认选板依据；`run_robot.sh`/`run_all.py` 不带 `--board` 时选第一个 `enabled: true` 的板。命令行 `--board NAME` 可以强制选任意一块（不管 `enabled` 值）。 |
| `platform` | Zephyr twister 平台标识，形如 `<board>/<soc>`。 |
| `device_serial` / `device_serial_baud` | 串口设备路径和波特率。 |
| `serial_pty` | 可选，`true` 时所有 `--device-serial` 调用改走 `serial_pty_bridge.py`（老式 RS232/PL2303 适配器场景）。 |
| `opt_levels` | 支持 `default/O0/O1/O2/O3/Os/Ofast/Og`，逗号字符串或列表均可。 |
| `west_flash` | 传给 twister 的 `--west-flash` 参数，例如 `--runner=pyocd`。 |
| `hardware` | 可选，`--hw-guide` 显示的按外设分类的接线说明（自由文本）。 |
| `peripherals` | 各外设测试组，见 5.2。 |

### 5.2 普通外设配置

普通外设包括 `usart`、`gpio`、`spi`、`flash`、`i2c` 等。结构如下：

```yaml
peripherals:
  gpio:
    enabled: true
    test_path: tests/drivers/gpio/gpio_basic_api
    fixture: ""
    hw_setup: "可选：覆盖 board.hardware 的外设级接线说明"
    tests:
      gpio_1pin:
        enabled: true
        scenario: drivers.gpio.1pin
        test_path: tests/drivers/gpio/gpio_api_1pin   # 可选，覆盖外设级 test_path
        expect_fail: false   # 可选，负向/注入错误测试置 true
        expected:            # 可选，逐测试覆盖 ResultValidator 的预期 pass/skip
          pass: 22
          skip: 6
          allowed_skips:
            - gpio_api_1pin_conf.some_case
```

字段要点：

- `enabled` 从三层生效：board -> peripheral -> test；任一层 `false` 则该项不生成用例。
- `scenario` 必须等于 Zephyr `testcase.yaml` 里 `tests:` 下的键，这样离线枚举/对比
  （`--scan-tests`/`--diff-tests`/`--coverage`）才是准确的。
- 单个测试可以覆盖外设级的 `test_path`/`fixture`（因为同一外设分类下不同 scenario
  有时其实位于不同的 Zephyr 测试目录）。
- `expected` 是可选的逐测试预期结果覆盖，字段级合并到 `ResultValidator.BASELINE`
  之上（缺省字段仍取 BASELINE 默认值）；典型用途是某块板子因为硬件能力差异
  （比如没有 MPU）导致 pass/skip 数量和参考板不同，不想为了这块板去改
  `run_all.py` 里全局共享的 BASELINE时使用。详见 CLI 指南。

### 5.3 kernel 配置

`kernel` 的结构和普通外设不同，它在 `groups` 下按 Zephyr kernel 测试目录分组：

```yaml
peripherals:
  kernel:
    enabled: true
    groups:
      context:
        enabled: true
        test_path: tests/kernel/context
        fixture: ""
        tests:
          context:
            enabled: true
            scenario: kernel.context
```

这样做是因为 kernel 测试分布在多个 Zephyr 测试目录下，每个 group 可以拥有自己的
`test_path` 和 `fixture`。

## 6. 执行流程详解

### 6.1 run_robot.sh

`run_robot.sh` 做入口准备工作：

1. 定位 `zephyr_test` 和 `robot` 目录。
2. 生成运行 ID。默认是时间戳，也可以由 `ROBOT_RUN_ID` 指定。
3. 创建报告目录 `testout/reports/<run_id>/`。
4. 创建或复用 `zephyr_test/.venv`。
5. 安装 `robot/requirements.txt`。
6. 调用 `robot/check_west.py` 检查 west。
7. 调用 Robot，并传入：
   - `--prerunmodifier robot/GenerateTests.py:<config>`
   - `--tagstatinclude opt:*`
   - `--outputdir testout/reports/<run_id>`

### 6.2 check_west.py

`check_west.py` 不安装 Zephyr 工具，只检查工具是否已经可用。它会复用 `run_all.py`
中的 venv 自动发现逻辑，优先寻找 Zephyr venv 中的 west，找不到再看系统 PATH。

### 6.3 gd32_tests.robot

`gd32_tests.robot` 是模板 suite。文件中手工列出测试项名称、文档、tag 和旧的模板
关键字调用，例如：

```robot
SPI Loopback
    [Documentation]    SPI 回环（drivers.spi.loopback）。
    [Tags]    spi    spi.spi_loopback
    Run Peripheral Test    spi.spi_loopback
```

这些模板用例不会按原样执行。Robot 启动时，`GenerateTests.py` 会先读取它们，再生成
真正执行的用例。

### 6.4 GenerateTests.py

`GenerateTests.py` 会读取配置 yaml（默认 `boards/boards.yaml`，或 `GD32_CONFIG` 指向的文件），
筛选启用的测试项，然后按以下规则生成 Robot 用例：

1. 遍历 `opt_levels`。
2. 对当前优化等级，按 `gd32_tests.robot` 中模板顺序遍历测试项。
3. 如果测试项在配置 yaml 中启用，则生成一个用例。
4. 用例名追加 `@ -<opt>`，例如 `SPI Loopback @ -O2`。
5. 保留模板 tag，并额外添加 `opt:<opt>`。
6. 将用例主体替换为 `Run Twister And Verify Baseline`。

因此，配置 yaml 中禁用或不存在的测试不会出现在报告中，也不会被统计为 skip。
（`robot/PruneDisabled.py` 提供了同样效果的独立 pre-run modifier，用于
`GenerateTests.py` 之外的场景，但不是默认流程的一部分。）

### 6.5 TwisterLibrary.py

`TwisterLibrary.py` 是 Robot 和 Twister 执行核心之间的桥。主要职责是：

1. 在 suite setup 中执行 `Connect And Verify Hardware`。
2. 调用 `check_connection.check_pyocd_probe()` 检查 GDLink/pyOCD。
3. 调用 `check_connection.check_serial()` 检查串口。
4. 对每个生成用例执行 `Run Twister And Verify Baseline`。
5. 根据外设类型选择 `run_all.BoardTests` 中的 runner。
6. 把 Twister suite/testcase 统计写入 Robot log。
7. 调用 `run_all.ResultValidator` 做 baseline 校验（含 yaml `expected` 覆盖）。

如果某个测试出现新的 skip，Robot log 中会给出 WARN。若测试状态不是 PASS、出现未
允许的 skip、出现 fail 或 blocked，则该 Robot 用例会失败。

### 6.6 run_all.py

`run_all.py` 是最底层的执行核心，直接构造 `west twister` 命令。普通外设 runner
生成的命令包含类似参数：

```
west twister
  -T <test_path>
  -p <platform>
  --device-testing
  --device-serial <device_serial>
  --device-serial-baud <baud>
  -O twister-out
  --clobber-output
  --fixture <fixture>
  --west-flash=<west_flash>
  -s <scenario>
  -x <optimization kconfig>
```

优化等级会转换为对应 Kconfig。`default` 不额外加优化配置，其它等级通过 `-x` 传给
Twister。

每次执行 Twister 时，`run_all.py` 会在 Zephyr 目录下使用 `twister-out` 作为基础
输出目录，并为当前 platform/scenario 生成唯一子目录，避免多次运行互相覆盖。

`run_all.py` 还负责：

- 等待串口释放。
- 检测串口 Errno 5（CH34x 芯片 wedge）并自动做 USB 层复位恢复（见 9.4）；
  等待期间使用静默探测，不对卡死芯片做 termios 重配置。
- 对串口打开竞争进行有限重试。
- 解析 Twister 生成的 JSON 结果。
- 提取失败时的关键输出。
- 根据 `ResultValidator.BASELINE`（叠加 yaml 里逐测试的 `expected` 覆盖）判断哪些
  skip 是允许的，哪些是新增问题。

## 7. 报告和输出

### 7.1 Robot 报告目录

正常入口的报告目录是：

```
zephyr_test/testout/reports/<run_id>/
```

常见文件：

| 文件 | 说明 |
| --- | --- |
| `output.xml` | Robot 原始结果数据（供 `rebot`/CI 二次处理）。 |
| `log.html` | 逐用例详细日志，含每个测试的 twister 输出摘要。 |
| `report.html` | 汇总报告（通过率、tag 统计等），tag 统计只显示 `opt:*`。 |

多板运行（`run_multi_board.sh`）时，每块板子各自独立生成一份，路径变为
`testout/reports/<run_id>/<board>/{output.xml,log.html,report.html}`。

当前报告中的 tag 统计只显示 `opt:*` 优化等级统计。测试项 tag 仍存在于用例上，可用于
过滤，但不会显示在 tag 统计表中。

### 7.2 Twister 输出目录

Twister 的实际构建和测试输出位于 Zephyr 目录下的 `twister-out` 相关目录。脚本会为
每次 scenario 运行生成唯一子目录，用于解析 JSON 和失败详情。

日常查看结果优先看 Robot 报告；只有需要定位编译、烧录或 Twister 解析问题时，再进入
Zephyr `twister-out` 查看细节。

### 7.3 run_all.py 直接运行日志

直接执行 `python3 run_all.py` 时，每次运行会建一个目录：

```
zephyr_test/logs/<platform>/<timestamp>/
  <opt>/opt_<opt>.log / opt_<opt>_full.log   # 每个优化等级跑完即生成
  <opt>/bin/<test>.bin                       # 该等级下每个测试的固件
  <opt>/hex/<test>.hex
  <opt>/elf/<test>.elf                       # 带调试信息，可直接用于调试器加载符号
  <opt>/{bin,hex,elf}/<test>.retry.*         # 重测时的固件（与首次的并存）
  retry.log / retry_full.log                 # 有 FAIL 项时，全部跑完后自动重测一次
  summary.log                                # 总结：各等级日志相对路径、重测结果、汇总表、期望校验
  summary.html                               # 同上，带超链接，不一致项红色、重测通过项黄色
```

`<test>` 为 yaml 中的测试名（如 `usart.usart1`）。编译失败没有产物时，日志中记
`ARTIFACTS: none`。

每个测试项跑完会打印 `EXPECTED: pass = 实际 / 期望, skip = 实际 / 期望`；与期望不一致时
终端显示红色，日志文件行尾标 `<<< MISMATCH`。重测通过的项按 PASS 计（汇总表中显示
`PASS*`），并保留首次失败原因。

这属于调试路径，不是当前推荐报告入口。若加了 `--json`，还会另外写一份机器可读的
`testout/summary.json`（或 `--json PATH` 指定的路径）。

## 8. 常用环境变量

| 变量 | 说明 |
| --- | --- |
| `GD32_BOARD` | `run_robot.sh --board` 的落地形式，Robot 流程读取它选板（等价 `run_all.py --board`）。 |
| `GD32_SERIAL` / `GD32_BAUD` | 覆盖串口设备/波特率。 |
| `GD32_OPT` | 覆盖优化等级，逗号分隔。 |
| `GD32_WEST_FLASH` | 覆盖 twister `--west-flash` 参数。 |
| `GD32_SERIAL_PTY` | 强制串口 PTY 桥开（`1/true/yes/on`）。 |
| `GD32_CONFIG` | 覆盖配置 yaml 路径（`run_robot.sh --config` 的落地形式），`GenerateTests.py`/`PruneDisabled.py` 都读取它。 |
| `ZEPHYR_VENV` | 显式指定 Zephyr venv 根目录（west/twister/pyocd 所在环境）。 |
| `ZEPHYR_BASE` | 显式指定 Zephyr 源码根目录，自动查找失败时使用。 |
| `TWISTER_SERIAL_MAX_ATTEMPTS` / `TWISTER_SERIAL_RETRY_DELAY_SEC` / `TWISTER_SERIAL_READY_TIMEOUT_SEC` | 串口打开竞争重试相关参数。 |
| `TWISTER_FLASH_MAX_ATTEMPTS` / `TWISTER_FLASH_TIMEOUT_SEC` | 烧录重试与超时。 |
| `TWISTER_USB_RESET` | 串口 Errno 5（CH34x 卡死）时是否自动做 USB 层复位（默认 `1` 开启）；详见 9.4。 |

示例：

```bash
cd zephyr_test
TWISTER_SERIAL_MAX_ATTEMPTS=5 \
TWISTER_SERIAL_RETRY_DELAY_SEC=3 \
ROBOT_RUN_ID=serial_retry_check \
./run_robot.sh --include usart
```

## 9. 常见问题

### 9.1 运行前提示 west not found

原因通常是 Zephyr venv 未激活，或 `ZEPHYR_VENV` 未设置。处理方式：

```bash
export ZEPHYR_VENV=/path/to/zephyr-venv
cd zephyr_test
./run_robot.sh --dryrun
```

也可以先确认：

```bash
which west
west --version
```

### 9.2 pyOCD 找不到 probe

先确认 GDLink 已连接，并且 Zephyr venv 中能执行：

```bash
pyocd list
```

如果 `check_connection.py` 提示 `pyocd not found in PATH`，说明当前环境没有使用
Zephyr 工具环境。

### 9.3 串口设备不存在或无法打开

检查配置 yaml 中的 `device_serial` 是否正确，例如：

```yaml
device_serial: /dev/ttyUSB0
device_serial_baud: 115200
```

再确认系统中存在该设备：

```bash
ls -l /dev/ttyUSB*
```

如果串口被其它程序占用，关闭串口终端、调试工具或其它正在访问该设备的进程后再运行。

### 9.4 多个优化等级时第一个串口测试偶发失败（CH341 芯片 wedge）

**根因**：常见 USB 转串口线（CH340/CH341，`lsusb` 显示 `1a86:7523`）的芯片在
twister 高频"每测试开/关一次串口"的模式下会偶发内部卡死（wedge）：

- 每个 twister 测试先 `open()` 串口、flash、收结果、再 `close()`；一次开/关对
  芯片意味着 8~15 次 USB vendor 控制传输。
- 一轮全量测试（十几个测试 × 多个优化等级）累计开关上百次，芯片偶尔状态机卡死。
- 卡死的表现：USB 枚举还在（`lsusb` 仍可见），但 open() 返回
  `[Errno 5] Input/output error`，内核日志（`journalctl -k`）出现
  `ch341-uart ttyUSB0: failed to read modem status: -110`。
- 注意这是 EIO 不是 EBUSY：不是被其它进程占用，而是芯片不应答。它会在几分钟内
  自行恢复，这也是历史上"等一会儿重试就过了"的原因。

**当前 `run_all.py` 的恢复机制**（自动生效，无需配置）：

1. 检测到串口 Errno 5 时，先尝试 **USB 层复位**：对串口对应的 USB 设备做
   `authorized 0 -> 1`（强制重新枚举），约 1 秒拉活芯片；回退路径为
   ch341-uart 驱动 unbind/bind。复位通过 `sudo -n` 执行，无免密 sudo 时自动
   降级为纯等待（日志显示 `reset skipped`），不会卡在密码提示。
2. 等待串口恢复期间使用**静默探测**（只 open 查询、不做 termios 重配置），
   避免高频 tcsetattr 继续冲击已卡死的芯片。
3. 恢复后完整重跑该次 twister。

USB 复位需要 root 写 sysfs。如果要启用秒级恢复（推荐），配置一次 sudoers 白名单
（只放行这三个 sysfs 节点的 tee 写入，无其它权限）：

```bash
sudo sh -c 'printf "jpw ALL=(root) NOPASSWD: /usr/bin/tee /sys/devices/*/authorized, /usr/bin/tee /sys/bus/usb-serial/drivers/ch341-uart/unbind, /usr/bin/tee /sys/bus/usb-serial/drivers/ch341-uart/bind\n" > /etc/sudoers.d/ch34x-reset && chmod 0440 /etc/sudoers.d/ch34x-reset'
sudo -n -l   # 验证规则生效
```

相关环境变量：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `TWISTER_USB_RESET` | `1` | 检测到 wedge 后是否尝试 USB 复位；置 `0` 关闭。 |
| `TWISTER_SERIAL_MAX_ATTEMPTS` / `TWISTER_SERIAL_RETRY_DELAY_SEC` / `TWISTER_SERIAL_READY_TIMEOUT_SEC` | `3` / `2` / `20` | 串口故障重试次数/退避/等待时长。 |

硬件侧的根治建议：换 CP210x/FTDI 芯片的串口线，稳定性显著优于 CH34x。

### 9.5 测试没有出现在报告中

如果某个测试项没有出现在报告里，优先检查：

1. 配置 yaml 中 board 是否 `enabled: true`。
2. 外设组是否 `enabled: true`。
3. 具体测试项是否 `enabled: true`。
4. `gd32_tests.robot` 中是否存在对应模板用例和 dotted tag，例如 `spi.spi_loopback`。
5. 配置 yaml 中测试项名称是否和 Robot dotted tag 后半部分匹配。

注意：被配置 yaml 禁用的测试不会生成 Robot 用例，也不会显示为 skip。

### 9.6 Twister scenario 找不到

检查配置 yaml 中的 `test_path` 和 `scenario` 是否匹配 Zephyr 测试目录。例如：

```yaml
test_path: tests/drivers/spi/spi_loopback
scenario: drivers.spi.loopback
```

可以在 Zephyr 目录下手动验证：

```bash
cd ../zephyr
west twister -T tests/drivers/spi/spi_loopback -p gd32f527i_eval/gd32f527 -s drivers.spi.loopback --dry-run
```

### 9.7 报告显示的 tag 太多或不符合预期

当前主入口已经固定传入：

```
--tagstatinclude opt:*
```

因此 tag 统计表只显示优化等级。如果直接调用 Robot，必须手动加上该参数，否则 Robot
会显示所有外设和测试项 tag。

### 9.8 不要覆盖历史报告

正常运行会生成新的 `testout/reports/<run_id>/`。不要为了修改显示效果而直接对历史
`log.html`、`report.html` 反复执行 `rebot` 或 `postprocess_robot_log.py`，否则容易
造成报告内容与本次实际执行不一致。需要重新生成报告时，建议重新运行
`./run_robot.sh`，或明确使用新的 `ROBOT_RUN_ID`。

### 9.9 校验器报"计数不符"，但每个用例其实都 PASS/SKIP 得很正常

大概率是这块板子的硬件能力和 `run_all.py` 里共享的 `ResultValidator.BASELINE`
（在别的参考板上采集）不一致（例如没有 MPU 导致 USERSPACE 相关用例不跑）。不要为了
凑数改动共享 BASELINE，也不要强行在没有 MPU 的 SoC 上打开
`CONFIG_ARM_MPU`/`CONFIG_USERSPACE`。在该板专属的配置 yaml 里给受影响的测试加
`expected:` 覆盖真实的 pass/skip 数即可（见第 5.2 节与 CLI 指南）。

## 10. 添加或调整测试项的基本流程

如果只是把已有 Zephyr 测试纳入脚本，不涉及驱动层修改，通常需要：

1. 在配置 yaml 中添加或启用对应外设组、测试项、`test_path`、`scenario` 和
   `fixture`。
2. 在 `robot/gd32_tests.robot` 中添加模板用例，并设置两个 tag：测试类 tag 和
   dotted test tag。
3. 如果是新的外设类型，需要在 `run_all.BoardTests.get_runner()` 中有对应 runner。
4. 如果是已有外设类型的新 scenario，优先确认现有 runner 是否能通过 fallback
   path/scenario 执行。
5. 执行 dry run 检查用例是否生成：

```bash
cd zephyr_test
ROBOT_RUN_ID=case_gen_check ./run_robot.sh --dryrun
```

如果 dry run 中已经能看到 `<模板用例名> @ -<优化等级>`，说明 Robot 动态生成链路
正确；后续再进行真机运行。

如果是给一块新板子从零适配 DTS/overlay/测试文件，参考
`.github/skills/gd32-board-test-adaptation/SKILL.md`（覆盖片上 flash/外部 NOR、
spi/gpio/uart/i2c 回环、以及 HAL `timer_init` 冲突、管脚/按键/外设占用冲突等常见坑）。
