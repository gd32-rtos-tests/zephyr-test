# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0

*** Settings ***
Documentation
...    GD32 Zephyr 片上自动化测试套件（由 boards.yaml 驱动）
...
...    架构：
...      boards.yaml 为唯一数据源。本文件按测试类（usart / gpio / spi / flash /
...      i2c / kernel）显式列出模板用例；`GenerateTests.py` 会把每个启用项
...      按优化等级展开为实际执行用例，顺序为：先在同一个优化等级下跑完所有
...      启用测试项，再切换到下一个优化等级。
...        west twister 编译+烧录+串口验证（每个生成用例只跑一个优化等级）
...        → 基线校验（复用 run_all.py 的 ResultValidator.BASELINE）
...
...      “是否参与”由 GenerateTests.py（pre-run modifier）在执行前判定：
...      boards.yaml 中禁用/不存在的测试类不会被展开，不进入报告，因此
...      其“未参与”不会与参与用例内部的 skip 混在一起统计。参与用例内部的
...      allowed-skip 仍计入该用例的 PASS 结果。每次运行的 log/report/output
...      只保存在 zephyr_test/testout/reports/<timestamp>/；报告中的 tag 统计
...      只显示 opt:* 优化等级，不显示外设/测试项 tag。
...
...    双 venv：本套件运行在 zephyr_test/.venv（robotframework + pyyaml）；
...      west/twister/pyocd 由库以子进程方式调用 Zephyr venv，无需在此激活。
...
...    运行示例（在 zephyr_test 目录执行）：
...      # 全量（run_robot.sh 会自动生成 testout/reports/20260610_145148 这类时间戳目录）
...      ./run_robot.sh
...
...      # 直调 Robot（需要自行指定时间戳目录，并限制 tag 统计只显示优化等级）
...      robot --prerunmodifier robot/GenerateTests.py --tagstatinclude opt:* --outputdir testout/reports/20260610_145148 robot/gd32_tests.robot
...
...      # 只跑某测试类（按 tag 过滤）
...      robot --prerunmodifier robot/GenerateTests.py --tagstatinclude opt:* --include spi --outputdir testout/reports/20260610_145148 robot/gd32_tests.robot
...      robot --prerunmodifier robot/GenerateTests.py --tagstatinclude opt:* --include kernel --outputdir testout/reports/20260610_145148 robot/gd32_tests.robot
...
...      # 跑单个展开后的用例
...      robot --prerunmodifier robot/GenerateTests.py --tagstatinclude opt:* --test "SPI Loopback @ -default" --outputdir testout/reports/20260610_145148 robot/gd32_tests.robot
...
...      # 使用自定义配置文件（同时传给库与 modifier）
...      robot --prerunmodifier robot/GenerateTests.py:my_boards.yaml --tagstatinclude opt:* --variable CONFIG_FILE:my_boards.yaml --outputdir testout/reports/20260610_145148 robot/gd32_tests.robot

Library           TwisterLibrary.py    ${CONFIG_FILE}
Library           OperatingSystem
Library           Collections

Suite Setup       Global Suite Setup
Suite Teardown    Global Suite Teardown

*** Variables ***
# ── 配置文件路径（启用判断与基线均以此为准）─────────────────────────
${CONFIG_FILE}    ${CURDIR}/../boards/boards.yaml

*** Keywords ***
Global Suite Setup
    [Documentation]    验证 GDLink/pyocd 探针与串口控制台已就绪，否则整套提前失败。
    Connect And Verify Hardware
    Log    Suite ready — probe and serial verified.    console=True

Global Suite Teardown
    [Documentation]    套件结束清理与收尾。
    Log    Suite finished.    console=True

*** Test Cases ***
# ══════════════════════════════════════════════════════════════════
#  USART / UART 测试类
# ══════════════════════════════════════════════════════════════════
USART Async API
    [Documentation]    UART 异步 API（drivers.uart.async_api）。
    [Tags]    usart    usart.usart1
    Run Peripheral Test    usart.usart1

USART Async RX
    [Documentation]    UART 异步接收（drivers.uart.async_rx）。
    [Tags]    usart    usart.async_rx
    Run Peripheral Test    usart.async_rx

# ══════════════════════════════════════════════════════════════════
#  GPIO 测试类
# ══════════════════════════════════════════════════════════════════
GPIO 1-Pin
    [Documentation]    GPIO 单引脚 API（drivers.gpio.1pin）。
    [Tags]    gpio    gpio.gpio_1pin
    Run Peripheral Test    gpio.gpio_1pin

GPIO Get Direction
    [Documentation]    GPIO 方向查询（drivers.gpio.get_direction）。
    [Tags]    gpio    gpio.gpio_get_direction
    Run Peripheral Test    gpio.gpio_get_direction

GPIO 2-Pin
    [Documentation]    GPIO 双引脚回环（drivers.gpio.2pin）。
    [Tags]    gpio    gpio.gpio_2pin
    Run Peripheral Test    gpio.gpio_2pin

# ══════════════════════════════════════════════════════════════════
#  SPI 测试类
# ══════════════════════════════════════════════════════════════════
SPI Loopback
    [Documentation]    SPI 回环（drivers.spi.loopback）。
    [Tags]    spi    spi.spi_loopback
    Run Peripheral Test    spi.spi_loopback

# ══════════════════════════════════════════════════════════════════
#  Flash 测试类
# ══════════════════════════════════════════════════════════════════
Flash Common Default
    [Documentation]    Flash 通用读写（drivers.flash.common.default）。
    [Tags]    flash    flash.flash_common_default
    Run Peripheral Test    flash.flash_common_default

Flash Common Internal
    [Documentation]    片上 Flash 通用读写（板级 internal 场景）。
    [Tags]    flash    flash.flash_common_internal
    Run Peripheral Test    flash.flash_common_internal

# ══════════════════════════════════════════════════════════════════
#  I2C 测试类
# ══════════════════════════════════════════════════════════════════
I2C AT24
    [Documentation]    I2C AT24 EEPROM（drivers.i2c.at24）。
    [Tags]    i2c    i2c.i2c_at24
    Run Peripheral Test    i2c.i2c_at24

I2C AT24 RTIO
    [Documentation]    I2C AT24 RTIO（drivers.i2c.at24.rtio）。
    [Tags]    i2c    i2c.i2c_at24_rtio
    Run Peripheral Test    i2c.i2c_at24_rtio

# ══════════════════════════════════════════════════════════════════
#  Kernel 测试类
# ══════════════════════════════════════════════════════════════════
Kernel Context
    [Documentation]    内核上下文切换（kernel.context）。
    [Tags]    kernel    kernel.context
    Run Peripheral Test    kernel.context

Kernel Context Minimal Libc
    [Documentation]    内核上下文（minimal libc，kernel.context.minimallibc）。
    [Tags]    kernel    kernel.context_minimallibc
    Run Peripheral Test    kernel.context_minimallibc

Kernel Semaphore
    [Documentation]    内核信号量（kernel.semaphore）。
    [Tags]    kernel    kernel.semaphore
    Run Peripheral Test    kernel.semaphore

Kernel Threads APIs
    [Documentation]    内核线程 API（kernel.threads.apis）。
    [Tags]    kernel    kernel.threads_apis
    Run Peripheral Test    kernel.threads_apis

Kernel Timer
    [Documentation]    内核定时器（kernel.timer）。
    [Tags]    kernel    kernel.timer
    Run Peripheral Test    kernel.timer

Kernel Mutex
    [Documentation]    内核互斥量（kernel.mutex）。
    [Tags]    kernel    kernel.mutex
    Run Peripheral Test    kernel.mutex

Kernel Common Timing
    [Documentation]    内核通用计时（kernel.common.timing）。
    [Tags]    kernel    kernel.common_timing
    Run Peripheral Test    kernel.common_timing

Kernel Common Timing Minimal Libc
    [Documentation]    内核通用计时（minimal libc，kernel.common.timing.minimallibc）。
    [Tags]    kernel    kernel.common_timing_minimallibc
    Run Peripheral Test    kernel.common_timing_minimallibc
