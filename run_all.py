#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0

"""Zephyr twister batch test runner with optimization level matrix."""

import configparser
import subprocess
import sys
import os
import json
import yaml
import re
import shutil
import time
from pathlib import Path
from datetime import datetime

import check_connection


# Machine-readable exit codes (see --json). Consumers can rely on these.
EXIT_OK = 0
EXIT_TEST_FAIL = 1
EXIT_CONFIG_ERROR = 2
EXIT_ENV_ERROR = 3


# Optimization level to Kconfig mapping
OPT_KCONFIG = {
    "default": [],
    "O0": ["CONFIG_NO_OPTIMIZATIONS=y", "CONFIG_KOBJECT_TEXT_AREA=768"],
    "O1": ["CONFIG_SPEED_OPTIMIZATIONS=y"],
    "O2": ['CONFIG_COMPILER_OPT="-O2"'],
    "O3": ['CONFIG_COMPILER_OPT="-O3"'],
    "Os": [],  # Zephyr default is -Os
    "Ofast": ['CONFIG_COMPILER_OPT="-Ofast"'],
    "Og": ["CONFIG_DEBUG_OPTIMIZATIONS=y"],
}


# Serial PTY bridge toggle. When a board sets `serial_pty: true` in boards.yaml,
# twister communicates with serial_pty_bridge.py over a PTY instead of opening
# the real serial device directly. This avoids DTR/RTS ioctl failures on legacy
# RS232 adapters (e.g. PL2303). Default False keeps the original
# --device-serial behaviour untouched.
SERIAL_PTY_ENABLED = False
SERIAL_PTY_BRIDGE = str(Path(__file__).with_name("serial_pty_bridge.py"))

# Board-level Kconfig fragments (yaml `extra_kconfig`) passed as -x to every twister run.
EXTRA_KCONFIG = []



class UsartTests:
    """USART/UART test suite; add new tests by implementing methods in this class."""

    def __init__(self, platform, serial, baud, opt_level, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.opt_level = opt_level
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def _run_usart_twister(self, test_path, fixture="", scenario="", serial_pty=""):
        cmd = [
            "west", "twister",
            "-T", test_path,
            "-p", self.platform,
            "--device-testing",
            "-O", "twister-out",
            "--clobber-output",
        ]
        if serial_pty:
            cmd += ["--device-serial-pty", serial_pty]
        else:
            cmd += ["--device-serial", self.serial, "--device-serial-baud", str(self.baud)]
        if fixture:
            cmd += ["--fixture", fixture]
        if self.west_flash:
            cmd += [f"--west-flash={self.west_flash}"]
        if scenario:
            cmd += ["-s", scenario]
        for kopt in OPT_KCONFIG.get(self.opt_level, []):
            cmd += ["-x", kopt]
        return _exec_twister(cmd, self.zephyr_base)

    def test_async_api(self):
        return self._run_usart_twister(
            "tests/drivers/uart/uart_async_api",
            fixture="gpio_loopback",
            scenario="drivers.uart.async_api",
        )

    def test_async_rx(self):
        return self._run_usart_twister(
            "tests/drivers/uart/uart_async_rx",
            scenario="drivers.uart.async_rx",
        )

    def test_basic_api(self):
        return self._run_usart_twister(
            "tests/drivers/uart/uart_basic_api",
            scenario="drivers.uart.basic_api",
        )

    def test_basic_api_poll(self):
        proxy = (
            f"python3 {Path(__file__).with_name('serial_keyboard_pty.py')} "
            f"--serial {self.serial} --baud {self.baud}"
        )
        return self._run_usart_twister(
            "tests/drivers/uart/uart_basic_api",
            scenario="drivers.uart.basic_api.poll",
            serial_pty=proxy,
        )

    def run(self, scenario="", fallback_path="", fallback_fixture=""):
        dispatch = {
            "drivers.uart.async_api": self.test_async_api,
            "drivers.uart.async_rx": self.test_async_rx,
            "drivers.uart.basic_api": self.test_basic_api,
            "drivers.uart.basic_api.poll": self.test_basic_api_poll,
        }
        method = dispatch.get(scenario)
        # basic_api.poll needs a special serial-pty keyboard proxy that cannot
        # be expressed in boards.yaml, so always use its dedicated method.
        if scenario == "drivers.uart.basic_api.poll" and method is not None:
            return method()
        # boards.yaml is the single source of truth: when a test_path is given,
        # run exactly that path/fixture/scenario; the hardcoded method is only a
        # fallback for scenarios declared without a test_path.
        if fallback_path:
            return self._run_usart_twister(fallback_path, fixture=fallback_fixture, scenario=scenario)
        if method is not None:
            return method()
        return {"status": "SKIP", "duration": 0, "details": f"Unknown usart scenario: {scenario}"}


class SpiTests:
    """SPI test suite; add new tests by implementing methods in this class."""

    def __init__(self, platform, serial, baud, opt_level, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.opt_level = opt_level
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def _run_spi_twister(self, test_path, fixture="", scenario=""):
        cmd = [
            "west", "twister",
            "-T", test_path,
            "-p", self.platform,
            "--device-testing",
            "--device-serial", self.serial,
            "--device-serial-baud", str(self.baud),
            "-O", "twister-out",
            "--clobber-output",
        ]
        if fixture:
            cmd += ["--fixture", fixture]
        if self.west_flash:
            cmd += [f"--west-flash={self.west_flash}"]
        if scenario:
            cmd += ["-s", scenario]
        for kopt in OPT_KCONFIG.get(self.opt_level, []):
            cmd += ["-x", kopt]
        return _exec_twister(cmd, self.zephyr_base)

    def test_loopback(self):
        return self._run_spi_twister(
            "tests/drivers/spi/spi_loopback",
            fixture="spi_loopback",
            scenario="drivers.spi.loopback",
        )

    def run(self, scenario="", fallback_path="", fallback_fixture=""):
        dispatch = {
            "drivers.spi.loopback": self.test_loopback,
        }
        method = dispatch.get(scenario)
        if method is not None:
            return method()
        if fallback_path:
            return self._run_spi_twister(fallback_path, fixture=fallback_fixture, scenario=scenario)
        return {"status": "SKIP", "duration": 0, "details": f"Unknown spi scenario: {scenario}"}


class FlashTests:
    """Flash test suite; add new tests by implementing methods in this class."""

    def __init__(self, platform, serial, baud, opt_level, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.opt_level = opt_level
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def _run_flash_twister(self, test_path, fixture="", scenario=""):
        cmd = [
            "west", "twister",
            "-T", test_path,
            "-p", self.platform,
            "--device-testing",
            "--device-serial", self.serial,
            "--device-serial-baud", str(self.baud),
            "-O", "twister-out",
            "--clobber-output",
        ]
        if fixture:
            cmd += ["--fixture", fixture]
        if self.west_flash:
            cmd += [f"--west-flash={self.west_flash}"]
        if scenario:
            cmd += ["-s", scenario]
        for kopt in OPT_KCONFIG.get(self.opt_level, []):
            cmd += ["-x", kopt]
        return _exec_twister(cmd, self.zephyr_base)

    def test_common_default(self):
        return self._run_flash_twister(
            "tests/drivers/flash/common",
            scenario="drivers.flash.common.default",
        )

    def test_common_internal(self):
        # On-chip flash0 (internal FMC). Forces CONFIG_SPI_NOR=n via
        # gd32f5hcr_eval_internal.conf (EXTRA_CONF_FILE, wired in
        # testcase.yaml) so main.c targets storage_partition on flash0
        # instead of the external SPI NOR chip.
        return self._run_flash_twister(
            "tests/drivers/flash/common",
            scenario="drivers.flash.common.gd32_internal",
        )

    def test_common_nor(self):
        # External SPI NOR (nor_flash). Uses the board's auto-applied
        # default conf (CONFIG_SPI_NOR=y) so main.c targets nor_flash.
        return self._run_flash_twister(
            "tests/drivers/flash/common",
            scenario="drivers.flash.common.gd32_nor",
        )

    def run(self, scenario="", fallback_path="", fallback_fixture=""):
        dispatch = {
            "drivers.flash.common.default": self.test_common_default,
            "drivers.flash.common.gd32_internal": self.test_common_internal,
            "drivers.flash.common.gd32_nor": self.test_common_nor,
        }
        method = dispatch.get(scenario)
        if method is not None:
            return method()
        if fallback_path:
            return self._run_flash_twister(fallback_path, fixture=fallback_fixture, scenario=scenario)
        return {"status": "SKIP", "duration": 0, "details": f"Unknown flash scenario: {scenario}"}


class I2CTests:
    """I2C test suite; add new tests by implementing methods in this class."""

    def __init__(self, platform, serial, baud, opt_level, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.opt_level = opt_level
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def _run_i2c_twister(self, test_path, fixture="", scenario=""):
        cmd = [
            "west", "twister",
            "-T", test_path,
            "-p", self.platform,
            "--device-testing",
            "--device-serial", self.serial,
            "--device-serial-baud", str(self.baud),
            "-O", "twister-out",
            "--clobber-output",
        ]
        if fixture:
            cmd += ["--fixture", fixture]
        if self.west_flash:
            cmd += [f"--west-flash={self.west_flash}"]
        if scenario:
            cmd += ["-s", scenario]
        for kopt in OPT_KCONFIG.get(self.opt_level, []):
            cmd += ["-x", kopt]
        return _exec_twister(cmd, self.zephyr_base)

    def test_at24(self):
        return self._run_i2c_twister(
            "tests/drivers/i2c/i2c_at24",
            fixture="i2c_at24",
            scenario="drivers.i2c.at24",
        )

    def test_at24_rtio(self):
        return self._run_i2c_twister(
            "tests/drivers/i2c/i2c_at24",
            fixture="i2c_at24",
            scenario="drivers.i2c.at24.rtio",
        )

    def test_at24_pm(self):
        return self._run_i2c_twister(
            "tests/drivers/i2c/i2c_at24",
            fixture="i2c_at24",
            scenario="drivers.i2c.at24.pm",
        )

    def test_at24_pm_rtio(self):
        return self._run_i2c_twister(
            "tests/drivers/i2c/i2c_at24",
            fixture="i2c_at24",
            scenario="drivers.i2c.at24.pm.rtio",
        )

    def run(self, scenario="", fallback_path="", fallback_fixture=""):
        dispatch = {
            "drivers.i2c.at24": self.test_at24,
            "drivers.i2c.at24.rtio": self.test_at24_rtio,
            "drivers.i2c.at24.pm": self.test_at24_pm,
            "drivers.i2c.at24.pm.rtio": self.test_at24_pm_rtio,
        }
        method = dispatch.get(scenario)
        if method is not None:
            return method()
        if fallback_path:
            return self._run_i2c_twister(fallback_path, fixture=fallback_fixture, scenario=scenario)
        return {"status": "SKIP", "duration": 0, "details": f"Unknown i2c scenario: {scenario}"}

class GpioTests:
    """GPIO test suite; add new tests by implementing methods in this class."""

    def __init__(self, platform, serial, baud, opt_level, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.opt_level = opt_level
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def _run_gpio_twister(self, test_path, fixture="", scenario=""):
        cmd = [
            "west", "twister",
            "-T", test_path,
            "-p", self.platform,
            "--device-testing",
            "--device-serial", self.serial,
            "--device-serial-baud", str(self.baud),
            "-O", "twister-out",
            "--clobber-output",
        ]
        if fixture:
            cmd += ["--fixture", fixture]
        if self.west_flash:
            cmd += [f"--west-flash={self.west_flash}"]
        if scenario:
            cmd += ["-s", scenario]
        for kopt in OPT_KCONFIG.get(self.opt_level, []):
            cmd += ["-x", kopt]
        return _exec_twister(cmd, self.zephyr_base)

    def test_1pin(self):
        return self._run_gpio_twister(
            "tests/drivers/gpio/gpio_api_1pin",
            scenario="drivers.gpio.1pin",
        )

    def test_get_direction(self):
        return self._run_gpio_twister(
            "tests/drivers/gpio/gpio_get_direction",
            scenario="drivers.gpio.get_direction",
        )

    def test_2pin(self):
        return self._run_gpio_twister(
            "tests/drivers/gpio/gpio_basic_api",
            fixture="gpio_loopback",
            scenario="drivers.gpio.2pin",
        )

    def run(self, scenario="", fallback_path="", fallback_fixture=""):
        dispatch = {
            "drivers.gpio.1pin": self.test_1pin,
            "drivers.gpio.get_direction": self.test_get_direction,
            "drivers.gpio.2pin": self.test_2pin,
        }
        method = dispatch.get(scenario)
        # boards.yaml is the single source of truth: when a test_path is given,
        # run exactly that path/fixture/scenario; the hardcoded method is only a
        # fallback for scenarios declared without a test_path.
        if fallback_path:
            return self._run_gpio_twister(fallback_path, fixture=fallback_fixture, scenario=scenario)
        if method is not None:
            return method()
        return {"status": "SKIP", "duration": 0, "details": f"Unknown gpio scenario: {scenario}"}


class KernelTests:
    """Kernel test suite runner; each test ID maps to a dedicated method."""

    def __init__(self, platform, serial, baud, opt_level, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.opt_level = opt_level
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def _run_kernel_twister(self, test_path, scenario):
        cmd = [
            "west", "twister",
            "-T", test_path,
            "-p", self.platform,
            "--device-testing",
            "--device-serial", self.serial,
            "--device-serial-baud", str(self.baud),
            "-O", "twister-out",
            "--clobber-output",
            "-s", scenario,
        ]
        if self.west_flash:
            cmd += [f"--west-flash={self.west_flash}"]
        for kopt in OPT_KCONFIG.get(self.opt_level, []):
            cmd += ["-x", kopt]
        return _exec_twister(cmd, self.zephyr_base)

    def test_context(self):
        return self._run_kernel_twister("tests/kernel/context", "kernel.context")

    def test_context_minimallibc(self):
        return self._run_kernel_twister("tests/kernel/context", "kernel.context.minimallibc")

    def test_semaphore(self):
        return self._run_kernel_twister("tests/kernel/semaphore/semaphore", "kernel.semaphore")

    def test_threads_apis(self):
        return self._run_kernel_twister("tests/kernel/threads/thread_apis", "kernel.threads.apis")

    def test_timer(self):
        return self._run_kernel_twister("tests/kernel/timer/timer_api", "kernel.timer")

    def test_mutex(self):
        return self._run_kernel_twister("tests/kernel/mutex/mutex_api", "kernel.mutex")

    def test_common_timing(self):
        return self._run_kernel_twister("tests/kernel/sleep", "kernel.common.timing")

    def test_common_timing_minimallibc(self):
        return self._run_kernel_twister("tests/kernel/sleep", "kernel.common.timing.minimallibc")

    def run(self, scenario, fallback_path=""):
        dispatch = {
            "kernel.context": self.test_context,
            "kernel.context.minimallibc": self.test_context_minimallibc,
            "kernel.semaphore": self.test_semaphore,
            "kernel.threads.apis": self.test_threads_apis,
            "kernel.timer": self.test_timer,
            "kernel.mutex": self.test_mutex,
            "kernel.common.timing": self.test_common_timing,
            "kernel.common.timing.minimallibc": self.test_common_timing_minimallibc,
        }
        method = dispatch.get(scenario)
        if method is not None:
            return method()
        if fallback_path and scenario:
            return self._run_kernel_twister(fallback_path, scenario)
        return {"status": "SKIP", "duration": 0, "details": f"Unknown kernel scenario: {scenario}"}



class BoardTests:
    """Board-level test dispatcher wrapping peripheral/kernel test suites."""

    def __init__(self, platform, serial, baud, zephyr_base, west_flash=""):
        self.platform = platform
        self.serial = serial
        self.baud = baud
        self.zephyr_base = zephyr_base
        self.west_flash = west_flash

    def run_usart_test(self, test_path, fixture, opt_level, scenario=""):
        suite = UsartTests(self.platform, self.serial, self.baud, opt_level, self.zephyr_base, self.west_flash)
        return suite.run(scenario=scenario, fallback_path=test_path, fallback_fixture=fixture)

    def run_gpio_test(self, test_path, fixture, opt_level, scenario=""):
        suite = GpioTests(self.platform, self.serial, self.baud, opt_level, self.zephyr_base, self.west_flash)
        return suite.run(scenario=scenario, fallback_path=test_path, fallback_fixture=fixture)

    def run_i2c_test(self, test_path, fixture, opt_level, scenario=""):
        suite = I2CTests(self.platform, self.serial, self.baud, opt_level, self.zephyr_base, self.west_flash)
        return suite.run(scenario=scenario, fallback_path=test_path, fallback_fixture=fixture)

    def run_spi_test(self, test_path, fixture, opt_level, scenario=""):
        suite = SpiTests(self.platform, self.serial, self.baud, opt_level, self.zephyr_base, self.west_flash)
        return suite.run(scenario=scenario, fallback_path=test_path, fallback_fixture=fixture)

    def run_flash_test(self, test_path, fixture, opt_level, scenario=""):
        suite = FlashTests(self.platform, self.serial, self.baud, opt_level, self.zephyr_base, self.west_flash)
        return suite.run(scenario=scenario, fallback_path=test_path, fallback_fixture=fixture)

    def run_kernel_test(self, test_path, fixture, opt_level, scenario=""):
        suite = KernelTests(self.platform, self.serial, self.baud, opt_level, self.zephyr_base, self.west_flash)
        return suite.run(scenario, fallback_path=test_path)

    def get_runner(self, periph_type):
        dispatch = {
            "usart": self.run_usart_test,
            "gpio": self.run_gpio_test,
            "i2c": self.run_i2c_test,
            "spi": self.run_spi_test,
            "flash": self.run_flash_test,
            "kernel": self.run_kernel_test,
        }
        return dispatch.get(periph_type)


def _find_zephyr_venv_bin():
    """Locate the Zephyr virtualenv 'bin' directory in a portable way.

    Resolution order:
      1. $ZEPHYR_VENV (explicit override pointing at the venv root).
      2. An already-active $VIRTUAL_ENV, if it provides 'west'.
      3. Auto-discovery of any <workspace>/.venvs/* that contains 'west'.
    Returns the Path to the venv 'bin' directory, or None if none is found.
    """
    def _bin_has_west(venv_root):
        bin_dir = Path(venv_root) / "bin"
        return bin_dir if (bin_dir / "west").exists() else None

    explicit = os.environ.get("ZEPHYR_VENV")
    if explicit:
        found = _bin_has_west(explicit)
        if found is not None:
            return found

    active = os.environ.get("VIRTUAL_ENV")
    if active:
        found = _bin_has_west(active)
        if found is not None:
            return found

    workspace = Path(__file__).resolve().parent.parent
    venvs_dir = workspace / ".venvs"
    if venvs_dir.is_dir():
        for child in sorted(venvs_dir.iterdir()):
            if child.is_dir():
                found = _bin_has_west(child)
                if found is not None:
                    return found
    return None


def _get_venv_env():
    """Build an env dict with the Zephyr venv activated, or None.

    Auto-discovers the venv via _find_zephyr_venv_bin() so the harness is
    portable across machines (no hardcoded venv name).
    """
    venv_bin = _find_zephyr_venv_bin()
    if venv_bin is not None:
        env = os.environ.copy()
        env["PATH"] = str(venv_bin) + os.pathsep + env.get("PATH", "")
        env["VIRTUAL_ENV"] = str(venv_bin.parent)
        return env
    return None


def _is_serial_open_race(output):
    """Return True when twister fails to open the serial device transiently."""
    lower = output.lower()
    if "serial device error" not in lower or "could not open port" not in lower:
        return False
    return (
        "input/output error" in lower
        or "no such file" in lower
        or "device or resource busy" in lower
    )


def _is_flash_timeout(output):
    """Return True when twister aborts a stalled flash operation."""
    lower = output.lower()
    return (
        "flash operation timed out" in lower
        or "timeout during flashing" in lower
    )


def _serial_open_probe(port):
    """Open the port only to check availability: no tcgetattr/tcsetattr.

    When the CH34x chip is wedged, every open() must still be attempted (that
    is how readiness is observed), but the termios re-configuration that the
    regular check_serial() performs is dropped during retries: two extra vendor
    control transfers each poll are useless against a dead chip and they only
    prolong the wedge window.
    Returns (ok, message).
    """
    import termios  # stdlib on the Linux host running the tests

    if not port:
        return False, "no serial port configured"
    if not Path(port).exists():
        return False, f"serial device {port} does not exist"
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError as exc:
        return False, f"cannot open {port}: {exc}"
    try:
        # Read current attributes only (harmless), never write them.
        termios.tcgetattr(fd)
    except OSError as exc:
        return False, f"cannot query {port}: {exc}"
    finally:
        os.close(fd)
    return True, f"serial {port} open OK"


def _usb_iface_of_tty(port):
    """Resolve the ch341 USB interface sysfs path owning a ttyUSBx port.

    /sys/class/tty/ttyUSB0/device -> .../usb1/1-2/1-2.1/1-2.1:1.0/ttyUSB0
    The USB interface directory is two levels up from the tty node.
    Returns the interface sysfs path (e.g. .../1-2.1:1.0) or None.
    """
    try:
        tty_sys = Path(f"/sys/class/tty/{Path(port).name}/device").resolve()
    except OSError:
        return None
    # ttyUSB0/device -> <iface>/ttyUSB0: the interface dir is the parent.
    iface = tty_sys.parent
    if not iface.is_dir():
        # Not backed by a USB interface (plain tty / PTY bridge path).
        return None
    # A USB interface sysfs dir carries bInterfaceNumber; anything else is
    # not one (e.g. the tty node of a platform device).
    if (iface / "bInterfaceNumber").exists():
        return iface
    return None


def _run_sudo_write(path, content):
    """Write a sysfs node via sudo -n (never interactive, never prompts).

    Returns True when the write succeeded.
    """
    proc = subprocess.run(
        ["sudo", "-n", "tee", str(path)],
        input=content,
        capture_output=True, text=True, timeout=15,
    )
    return proc.returncode == 0


def _reset_serial_usb(port):
    """Force USB re-enumeration of a wedged CH34x serial adapter.

    A wedged CH34x still enumerates on USB but ignores all vendor control
    requests (kernel logs 'failed to read modem status: -110', userspace open()
    gets EIO). The only reliable recovery is a bus-level reset done via the
    sysfs 'authorized' flag of the USB device (0 -> 1) which re-enumerates the
    port and hard-resets the chip, recovering it in ~1 s instead of minutes.

    Requires root to write sysfs; uses sudo -n so it silently degrades to a
    no-op (logged) when passwordless sudo is not configured. Never blocks on
    a password prompt. Returns (attempted, ok, message).
    """
    iface = _usb_iface_of_tty(port)
    if iface is None:
        return False, False, f"no USB sysfs node for {port} (reset skipped)"

    dev = iface.parent  # e.g. .../usb1/1-2/1-2.1 (the USB device)
    authorized = dev / "authorized"
    if not authorized.exists():
        # Fallback: usb-serial driver unbind/bind (reprobes one interface).
        unbinder = Path("/sys/bus/usb-serial/drivers/ch341-uart/unbind")
        binder = Path("/sys/bus/usb-serial/drivers/ch341-uart/bind")
        if not unbinder.exists() or not binder.exists():
            return False, False, "sysfs reset nodes not found (reset skipped)"
        if not _run_sudo_write(unbinder, f"{iface.name}\n"):
            return False, False, "sudo -n unavailable (reset skipped)"
        time.sleep(0.5)
        if not _run_sudo_write(binder, f"{iface.name}\n"):
            return True, False, f"unbind OK but re-bind of {iface.name} failed"
        return True, True, f"USB driver rebind {iface.name} OK"

    if not _run_sudo_write(authorized, "0"):
        return False, False, "sudo -n unavailable or denied (reset skipped)"
    time.sleep(1.0)
    if not _run_sudo_write(authorized, "1"):
        return True, False, "USB de-authorize OK but re-authorize failed"
    return True, True, f"USB reset of {dev.name} OK (re-enumerated)"
def _wait_for_probe_ready():
    """Poll pyOCD until the debug probe is visible again."""
    timeout = max(
        0.0,
        float(os.environ.get("TWISTER_PROBE_READY_TIMEOUT_SEC", "30")),
    )
    poll_interval = max(
        0.1,
        float(os.environ.get("TWISTER_PROBE_READY_POLL_SEC", "1")),
    )
    deadline = time.time() + timeout
    last_msg = ""

    while True:
        ok, msg, _ = check_connection.check_pyocd_probe()
        if ok:
            return True, msg

        last_msg = msg
        if time.time() >= deadline:
            return False, last_msg or "pyOCD probe did not become ready"

        time.sleep(poll_interval)


def _sanitize_twister_token(value):
    """Map scenario/platform tokens to filesystem-safe output-dir names."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._") or "run"


def _extract_serial_settings(cmd):
    """Return the --device-serial and --device-serial-baud arguments, if any."""
    port = None
    baud = None

    if "--device-serial" in cmd:
        port_idx = cmd.index("--device-serial") + 1
        if port_idx < len(cmd):
            port = cmd[port_idx]

    if "--device-serial-baud" in cmd:
        baud_idx = cmd.index("--device-serial-baud") + 1
        if baud_idx < len(cmd):
            baud = cmd[baud_idx]

    return port, baud


def _wait_for_serial_ready(cmd):
    """Poll the configured serial device until it can be reopened.

    Probing uses _serial_open_probe() (open + tcgetattr only, never
    tcsetattr): re-configuring termios on every poll hammers a wedged CH34x
    with useless vendor control transfers and can prolong the wedge. When the
    port finally opens, one regular check_serial() pass re-applies the baud
    rate once so the port is left configured for twister.
    """
    port, baud = _extract_serial_settings(cmd)
    if not port or not baud:
        return True, "serial readiness probe skipped"

    timeout = max(
        0.0,
        float(os.environ.get("TWISTER_SERIAL_READY_TIMEOUT_SEC", "20")),
    )
    poll_interval = max(
        0.1,
        float(os.environ.get("TWISTER_SERIAL_READY_POLL_SEC", "0.5")),
    )
    deadline = time.time() + timeout
    last_msg = ""

    while True:
        ok, msg = _serial_open_probe(port)
        if ok:
            # Port reopened: re-apply the baud configuration exactly once.
            final_ok, final_msg = check_connection.check_serial(port, baud)
            return (final_ok, final_msg) if final_ok else (True, msg)
        last_msg = msg
        if time.time() >= deadline:
            return False, last_msg or f"serial {port} did not become ready"
        time.sleep(poll_interval)


def _apply_serial_pty(cmd):
    """Rewrite a real --device-serial invocation to use the PTY bridge.

    Only active when SERIAL_PTY_ENABLED is set (board opted in via boards.yaml).
    Commands that already use --device-serial-pty (e.g. the poll test) or that
    have no --device-serial are returned unchanged.
    """
    if not SERIAL_PTY_ENABLED:
        return cmd
    if "--device-serial-pty" in cmd or "--device-serial" not in cmd:
        return cmd

    port, baud = _extract_serial_settings(cmd)
    if not port:
        return cmd
    baud = baud or "115200"

    new = []
    skip = 0
    for tok in cmd:
        if skip:
            skip -= 1
            continue
        if tok in ("--device-serial", "--device-serial-baud"):
            skip = 1
            continue
        new.append(tok)

    proxy = f"{sys.executable} {SERIAL_PTY_BRIDGE} --serial {port} --baud {baud}"
    new += ["--device-serial-pty", proxy]
    return new


def _exec_twister(cmd, cwd):
    cmd = _apply_serial_pty(list(cmd))
    for kopt in EXTRA_KCONFIG:
        cmd += ["-x", kopt]
    if "--device-testing" in cmd and "--device-flash-timeout" not in cmd:
        flash_timeout = max(
            1,
            int(os.environ.get("TWISTER_FLASH_TIMEOUT_SEC", "120")),
        )
        cmd += ["--device-flash-timeout", str(flash_timeout)]
    env = _get_venv_env()
    output_dir = Path(cwd) / "twister-out"
    if "-O" in cmd:
        out_idx = cmd.index("-O") + 1
        out_base = Path(cmd[out_idx])
        if not out_base.is_absolute():
            out_base = Path(cwd) / out_base

        scenario = "run"
        if "-s" in cmd:
            scenario_idx = cmd.index("-s") + 1
            if scenario_idx < len(cmd):
                scenario = _sanitize_twister_token(cmd[scenario_idx])

        platform = "platform"
        if "-p" in cmd:
            platform_idx = cmd.index("-p") + 1
            if platform_idx < len(cmd):
                platform = _sanitize_twister_token(cmd[platform_idx])

        output_dir = out_base / f"{platform}_{scenario}_{int(time.time() * 1000)}"
        cmd[out_idx] = str(output_dir)

    cmd_str = " ".join(cmd)
    serial_max_attempts = max(
        1,
        int(os.environ.get("TWISTER_SERIAL_MAX_ATTEMPTS", "3")),
    )
    flash_max_attempts = max(
        1,
        int(os.environ.get("TWISTER_FLASH_MAX_ATTEMPTS", "2")),
    )
    max_attempts = max(serial_max_attempts, flash_max_attempts)
    retry_delay = max(
        0.0,
        float(os.environ.get("TWISTER_SERIAL_RETRY_DELAY_SEC", "2")),
    )
    run_start = time.time()
    result = None
    output = ""
    retry_notes = []

    for attempt in range(1, max_attempts + 1):
        result = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=600,
            env=env,
        )
        output = result.stdout + result.stderr
        serial_retry = (
            attempt < serial_max_attempts and _is_serial_open_race(output)
        )
        flash_retry = (
            attempt < flash_max_attempts and _is_flash_timeout(output)
        )
        if serial_retry or flash_retry:
            backoff = retry_delay * attempt
            failure = "serial open failure" if serial_retry else "flash timeout"
            if serial_retry:
                # CH34x wedge: attempt an immediate USB-level re-enumeration
                # to revive the chip in ~1 s instead of waiting for the
                # (minutes-long) self-recovery. Degrades gracefully to the
                # plain wait loop when sudo -n is unavailable.
                port, _baud = _extract_serial_settings(cmd)
                reset_now = _to_bool(os.environ.get("TWISTER_USB_RESET", "1"), True)
                if reset_now and port:
                    attempted, ok, reset_msg = True, False, ""
                    try:
                        attempted, ok, reset_msg = _reset_serial_usb(port)
                    except Exception as exc:  # noqa: BLE001
                        attempted, ok, reset_msg = False, False, f"reset error: {exc}"
                    retry_notes.append(
                        f"INFO    - Serial USB reset: {reset_msg}"
                        + ("" if ok else " (recovery falls back to waiting)")
                    )
            if backoff > 0:
                retry_notes.append(
                    f"INFO    - Detected transient {failure}; "
                    f"waiting {backoff:.1f}s before retry {attempt + 1}/{max_attempts}."
                )
                time.sleep(backoff)

            if serial_retry:
                ready_ok, ready_msg = _wait_for_serial_ready(cmd)
                readiness = "Serial"
            else:
                ready_ok, ready_msg = _wait_for_probe_ready()
                readiness = "Probe"
            retry_notes.append(
                f"INFO    - {readiness} readiness check before retry: {ready_msg}"
            )
            if not ready_ok:
                retry_notes.append(
                    f"INFO    - {readiness} did not become ready before the retry timeout; "
                    "retrying twister anyway."
                )
            continue
        break

    if retry_notes:
        output = "\n".join(retry_notes + [output])


    duration = int(time.time() - run_start)

    status = "FAIL"
    if result.returncode == 0:
        if re.search(r"executed test configurations passed \(100", output):
            status = "PASS"
        elif "built (not run)" in output and "0 failed" in output:
            status = "PASS"

    details = ""
    if status == "FAIL":
        details = _extract_failure_details(output, cwd)

    suites_info = _parse_twister_json(output_dir)
    return {"status": status, "duration": duration, "details": details, "output": output, "cmd": cmd_str, "suites": suites_info, "out_dir": str(output_dir)}


def _parse_twister_json(output_dir):
    """Parse twister.json to get per-suite and per-testcase results."""
    json_path = Path(output_dir) / "twister.json"
    if not json_path.exists():
        return []
    try:
        data = json.loads(json_path.read_text())
    except (json.JSONDecodeError, OSError):
        return []
    suites = []
    for suite in data.get("testsuites", []):
        testcases = suite.get("testcases", [])
        passed = sum(1 for tc in testcases if tc.get("status") == "passed")
        failed = sum(1 for tc in testcases if tc.get("status") == "failed")
        skipped = sum(1 for tc in testcases if tc.get("status") == "skipped")
        total = len(testcases)
        suite_status = suite.get("status", "unknown")
        pct = (passed / total * 100) if total else 0
        suite_info = {
            "name": suite.get("name", ""),
            "status": suite_status,
            "pct": pct,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "total": total,
            "execution_time": suite.get("execution_time", 0),
            "testcases": testcases,
        }
        suites.append(suite_info)
    return suites


def _extract_failure_details(output, cwd):
    details_lines = []
    log_match = re.search(r"see: (.+?device\.log)", output)
    if log_match:
        device_log = Path(log_match.group(1))
        if device_log.exists():
            content = device_log.read_text()
            for line in content.splitlines():
                if "FAIL" in line or "Assertion" in line or "FATAL" in line:
                    details_lines.append(line.strip())
                    if len(details_lines) >= 10:
                        break
    if not details_lines:
        for line in output.splitlines():
            if "FAIL" in line or "Error" in line or "FATAL" in line:
                details_lines.append(line.strip())
                if len(details_lines) >= 5:
                    break
    return "\n".join(details_lines) if details_lines else "Unknown error (check twister-out)"


ANSI_RED = "\033[31m"
ANSI_RESET = "\033[0m"
MISMATCH_MARK = "  <<< MISMATCH"


class Logger:
    def __init__(self, log_path, raw_path):
        self.log_file = None
        self.raw_file = None
        self.color = sys.stdout.isatty()
        self.switch(log_path, raw_path)

    def switch(self, log_path, raw_path):
        """Close the current files and continue logging into new ones."""
        self.close()
        os.makedirs(os.path.dirname(str(log_path)), exist_ok=True)
        self.log_file = open(log_path, "w", encoding="utf-8")
        self.raw_file = open(raw_path, "w", encoding="utf-8")

    def _emit(self, line, mark):
        print(f"{ANSI_RED}{line}{ANSI_RESET}" if mark and self.color else line)
        self.log_file.write(line + (MISMATCH_MARK if mark else "") + "\n")
        self.log_file.flush()

    def log(self, msg="", mark=False):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._emit(f"[{timestamp}] {msg}", mark)

    def raw(self, msg="", mark=False):
        self._emit(msg, mark)

    def raw_output(self, msg):
        """Write raw twister output to the full output file."""
        self.raw_file.write(msg)
        self.raw_file.flush()

    def close(self):
        for f in (self.log_file, self.raw_file):
            if f is not None:
                f.close()
        self.log_file = None
        self.raw_file = None


def _tc_counts(r):
    suites = r.get("suites") or []
    return (sum(s["passed"] for s in suites), sum(s["failed"] for s in suites),
            sum(s["skipped"] for s in suites), sum(s["total"] for s in suites))


def _is_mismatch(validator, test, r):
    """True when a result is FAIL or does not match its expected baseline."""
    st = r.get("status")
    if st == "FAIL":
        return True
    if st != "PASS" or validator is None:
        return False
    return bool(validator.check_one(test, "", r))


def print_matrix(logger, results, opt_levels, test_names, validator=None):
    # Compute the Test column width from the longest test name (min 20).
    name_w = max(20, max((len(t) for t in test_names), default=20), len("TOTAL"))
    # Total table width = name column + the fixed columns and separators.
    table_w = name_w + len(" | ") + 6 + len(" | ") + 4 + len(" | ") + 4 \
        + len(" | ") + 4 + len(" | ") + 5 + len(" | ") + 8
    banner_w = max(90, table_w)
    sep = ("-" * name_w + "-+" + "-" * 8 + "+" + "-" * 6 + "+" + "-" * 6
           + "+" + "-" * 6 + "+" + "-" * 7 + "+" + "-" * 10)
    logger.raw("")
    logger.raw("=" * banner_w)
    logger.raw(" Test Cases Summary (per test case results)")
    logger.raw("=" * banner_w)
    logger.raw(f"{'Test':<{name_w}} | {'Status':<6} | {'Pass':>4} | {'Fail':>4} | {'Skip':>4} | {'Total':>5} | {'Duration':>8}")
    logger.raw(sep)
    all_pass = 0
    all_fail = 0
    all_skip = 0
    all_total = 0
    for test in test_names:
        for opt in opt_levels:
            r = results.get((test, opt), {})
            st = r.get("status", "N/A")
            dur = r.get("duration", 0)
            suites = r.get("suites", [])
            tc_pass = sum(s["passed"] for s in suites)
            tc_fail = sum(s["failed"] for s in suites)
            tc_skip = sum(s["skipped"] for s in suites)
            tc_total = sum(s["total"] for s in suites)
            all_pass += tc_pass
            all_fail += tc_fail
            all_skip += tc_skip
            all_total += tc_total
            if r.get("retry_pass"):
                st = f"{st}*"
            bad = bool(r) and _is_mismatch(validator, test, r)
            if tc_total:
                logger.raw(f"{test:<{name_w}} | {st:<6} | {tc_pass:>4} | {tc_fail:>4} | {tc_skip:>4} | {tc_total:>5} | {dur:>6}s", mark=bad)
            else:
                logger.raw(f"{test:<{name_w}} | {st:<6} | {'':>4} | {'':>4} | {'':>4} | {'':>5} | {dur:>6}s", mark=bad)
    logger.raw(sep)
    total_tests = len(test_names)
    passed_tests = sum(1 for t in test_names for o in opt_levels if results.get((t, o), {}).get("status") == "PASS")
    failed_tests = sum(1 for t in test_names for o in opt_levels if results.get((t, o), {}).get("status") == "FAIL")
    skipped_tests = sum(1 for t in test_names for o in opt_levels if results.get((t, o), {}).get("status") == "SKIP")
    logger.raw(f"{'TOTAL':<{name_w}} | {'':6} | {all_pass:>4} | {all_fail:>4} | {all_skip:>4} | {all_total:>5} |")
    if any(r.get("retry_pass") for r in results.values()):
        logger.raw("* = failed on the first run, passed on retry")
    logger.raw("=" * banner_w)
    logger.raw("")
    logger.raw("=" * banner_w)
    logger.raw(" Test Configurations Summary (per test section)")
    logger.raw("=" * banner_w)
    logger.raw(f"Configurations: {total_tests} | Passed: {passed_tests} | Failed: {failed_tests} | Skipped: {skipped_tests}")
    failures = [(k, v) for k, v in results.items() if v["status"] == "FAIL"]
    if failures:
        logger.raw("")
        logger.raw("Failed:")
        for (test, opt), r in failures:
            logger.raw(f"  - {test} @ -{opt}")
            if r.get("details"):
                for line in r["details"].splitlines()[:3]:
                    logger.raw(f"    {line}")
    logger.raw("=" * 90)


def _to_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _normalize_opt_levels(opt_levels):
    if isinstance(opt_levels, list):
        return [str(x).strip() for x in opt_levels if str(x).strip()] or ["default"]
    if isinstance(opt_levels, str):
        return [x.strip() for x in opt_levels.split(",") if x.strip()] or ["default"]
    return ["default"]


def _parse_expected(test_cfg):
    """Per-test expected-result override from the board yaml.

    Shape: `expected: {pass: N, skip: N, allowed_skips: [suite.case, ...]}`.
    Any field omitted here falls back to ResultValidator.BASELINE.
    """
    exp = test_cfg.get("expected")
    if not isinstance(exp, dict):
        return None
    out = {}
    if exp.get("pass") is not None:
        out["pass"] = int(exp["pass"])
    if exp.get("skip") is not None:
        out["skip"] = int(exp["skip"])
    if exp.get("allowed_skips") is not None:
        out["allowed_skips"] = set(exp["allowed_skips"])
    return out or None


def _load_from_yaml(config_path, board_override=None, overrides=None):
    with open(config_path, "r", encoding="utf-8") as fp:
        raw = yaml.safe_load(fp) or {}

    boards = raw.get("boards", {})
    if not isinstance(boards, dict) or not boards:
        raise ValueError("No boards found in YAML config")

    board_name = None
    board_cfg = None
    if board_override:
        if board_override not in boards:
            raise ValueError(
                f"board '{board_override}' not found in config "
                f"(available: {', '.join(boards)})")
        board_name = board_override
        board_cfg = boards[board_override] or {}
    else:
        for name, cfg in boards.items():
            if _to_bool((cfg or {}).get("enabled"), False):
                board_name = name
                board_cfg = cfg or {}
                break

    if not board_name or board_cfg is None:
        raise ValueError("No enabled board found in YAML config")

    overrides = overrides or {}
    platform = overrides.get("platform") or board_cfg.get("platform", "")
    serial = overrides.get("serial") or board_cfg.get("device_serial", "")
    baud = str(overrides.get("baud") or board_cfg.get("device_serial_baud", ""))
    opt_levels = _normalize_opt_levels(
        overrides.get("opt_levels") or board_cfg.get("opt_levels", ["default"]))
    if overrides.get("west_flash") is not None:
        west_flash = overrides["west_flash"]
    else:
        west_flash = board_cfg.get("west_flash", "")
    if overrides.get("serial_pty") is not None:
        serial_pty = _to_bool(overrides["serial_pty"], False)
    else:
        serial_pty = _to_bool(board_cfg.get("serial_pty"), False)

    test_sections = []
    expected_map = {}
    peripherals = board_cfg.get("peripherals", {}) or {}

    for periph_type, periph_cfg in peripherals.items():
        periph_cfg = periph_cfg or {}
        periph_enabled = _to_bool(periph_cfg.get("enabled"), True)

        if periph_type == "kernel" and isinstance(periph_cfg.get("groups"), dict):
            groups = periph_cfg.get("groups", {})
            for group_name, group_cfg in groups.items():
                group_cfg = group_cfg or {}
                group_enabled = periph_enabled and _to_bool(group_cfg.get("enabled"), True)
                test_path = group_cfg.get("test_path", "")
                fixture = group_cfg.get("fixture", "")
                tests = group_cfg.get("tests", {}) or {}
                for test_id, test_cfg in tests.items():
                    test_cfg = test_cfg or {}
                    test_enabled = group_enabled and _to_bool(test_cfg.get("enabled"), True)
                    scenario = test_cfg.get("scenario", "")
                    t_path = test_cfg.get("test_path") or test_path
                    t_fixture = test_cfg.get("fixture", fixture)
                    test_name = f"kernel.{test_id}"
                    test_sections.append(("kernel", test_name, t_path, t_fixture, scenario, test_enabled))
                    exp = _parse_expected(test_cfg)
                    if exp:
                        expected_map[test_name] = exp
        else:
            test_path = periph_cfg.get("test_path", "")
            fixture = periph_cfg.get("fixture", "")
            tests = periph_cfg.get("tests", {}) or {}
            for test_id, test_cfg in tests.items():
                test_cfg = test_cfg or {}
                test_enabled = periph_enabled and _to_bool(test_cfg.get("enabled"), True)
                scenario = test_cfg.get("scenario", "")
                t_path = test_cfg.get("test_path") or test_path
                t_fixture = test_cfg.get("fixture", fixture)
                test_name = f"{periph_type}.{test_id}"
                test_sections.append((periph_type, test_name, t_path, t_fixture, scenario, test_enabled))
                exp = _parse_expected(test_cfg)
                if exp:
                    expected_map[test_name] = exp

    return board_name, platform, serial, baud, opt_levels, west_flash, serial_pty, test_sections, expected_map


def find_zephyr_base():
    env = os.environ.get("ZEPHYR_BASE")
    if env:
        return Path(env)
    script_dir = Path(__file__).resolve().parent
    candidate = script_dir.parent / "zephyr"
    if (candidate / "west.yml").exists():
        return candidate
    return None


class ResultValidator:
    """Validate a full run against the expected baseline.

    Only the skips recorded in BASELINE are tolerated. Any new skip, any
    failed test case, a non-PASS status (covers build/compile errors), a
    suspiciously short run (a 1-2 s result means the firmware did not really
    run), a missing result, or a pass/skip count mismatch marks the whole run
    as FAIL. When everything matches the baseline the run is ALL PASS.
    """

    # Minimum wall-clock seconds a real device test (build + flash + run)
    # should take. A 1-2 s result means the test did not actually run, e.g. a
    # build/flash error or twister bailing out before executing on hardware.
    MIN_DURATION_S = 5

    # Per-test expected results derived from the known-good baseline run.
    #   pass          : expected number of passed test cases
    #   skip          : expected number of skipped test cases
    #   allowed_skips : the only test-case skips that may legitimately occur,
    #                   matched against the last two dotted segments of the
    #                   test-case identifier (suite.case).
    BASELINE = {
        "usart.usart1": {"pass": 10, "skip": 0, "allowed_skips": set()},
        "usart.async_rx": {"pass": 4, "skip": 0, "allowed_skips": set()},
        "gpio.gpio_1pin": {"pass": 22, "skip": 6, "allowed_skips": {
            "gpio_api_1pin_int.gpio_int_level_inactive",
            "gpio_api_1pin_int.gpio_int_level_active",
            "gpio_api_1pin_int.gpio_int_level_low_interrupt_count_5",
            "gpio_api_1pin_int.gpio_int_level_low_interrupt_count_1",
            "gpio_api_1pin_int.gpio_int_level_high_interrupt_count_5",
            "gpio_api_1pin_int.gpio_int_level_high_interrupt_count_1",
        }},
        "gpio.gpio_get_direction": {"pass": 4, "skip": 0, "allowed_skips": set()},
        "gpio.gpio_2pin": {"pass": 7, "skip": 0, "allowed_skips": set()},
        "spi.spi_loopback": {"pass": 25, "skip": 4, "allowed_skips": {
            "spi_loopback.spi_word_size_32",
            "spi_loopback.spi_word_size_24",
            "spi_loopback.spi_word_size_9",
            "spi_loopback.spi_word_size_7",
        }},
        "flash.flash_common_default": {"pass": 7, "skip": 2, "allowed_skips": {
            "flash_driver.supply_gpios_control",
            "flash_driver.flash_write_read_over_the_packet_limit",
        }},
        "flash.flash_common_internal": {"pass": 7, "skip": 2, "allowed_skips": {
            "flash_driver.supply_gpios_control",
            "flash_driver.flash_write_read_over_the_packet_limit",
        }},
        "flash.flash_common_nor": {"pass": 7, "skip": 2, "allowed_skips": {
            "flash_driver.supply_gpios_control",
            "flash_driver.flash_write_read_over_the_packet_limit",
        }},
        "i2c.i2c_at24": {"pass": 10, "skip": 0, "allowed_skips": set()},
        "i2c.i2c_at24_rtio": {"pass": 14, "skip": 0, "allowed_skips": set()},
        "kernel.context": {"pass": 7, "skip": 3, "allowed_skips": {
            "context_one_cpu.timer_interrupts",
            "context.interrupts",
            "context_cpu_idle.cpu_idle_atomic",
        }},
        "kernel.context_minimallibc": {"pass": 7, "skip": 3, "allowed_skips": {
            "context_one_cpu.timer_interrupts",
            "context.interrupts",
            "context_cpu_idle.cpu_idle_atomic",
        }},
        "kernel.semaphore": {"pass": 29, "skip": 0, "allowed_skips": set()},
        "kernel.threads_apis": {"pass": 42, "skip": 1, "allowed_skips": {
            "threads_lifecycle_1cpu.threads_cpu_mask",
        }},
        "kernel.timer": {"pass": 15, "skip": 0, "allowed_skips": set()},
        "kernel.mutex": {"pass": 9, "skip": 0, "allowed_skips": set()},
        "kernel.common_timing": {"pass": 3, "skip": 0, "allowed_skips": set()},
        "kernel.common_timing_minimallibc": {"pass": 3, "skip": 0, "allowed_skips": set()},
    }

    def __init__(self, results, opt_levels, expected_overrides=None):
        self.results = results
        self.opt_levels = opt_levels
        # Per-test yaml overrides win field-by-field over BASELINE.
        self.overrides = expected_overrides or {}
        self.errors = []
        self.checked = 0

    @staticmethod
    def _skip_suffix(identifier):
        # Reduce a full identifier to its last two dotted segments, e.g.
        # "drivers.gpio.1pin.external_pull_down.gpio_api_1pin_int.gpio_int_level_active"
        # -> "gpio_api_1pin_int.gpio_int_level_active".
        parts = identifier.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else identifier

    def _effective(self, test):
        """Expected pass/skip/allowed_skips: yaml override merged over BASELINE.

        The board yaml `expected` block wins per field; omitted fields fall
        back to BASELINE. Returns None only when neither source defines the
        test (or pass/skip are still missing).
        """
        base = self.BASELINE.get(test)
        override = self.overrides.get(test)
        if base is None and override is None:
            return None
        eff = dict(base) if base else {}
        if override:
            eff.update(override)
        if "pass" not in eff or "skip" not in eff:
            return None
        eff.setdefault("allowed_skips", set())
        return eff

    def expected_for(self, test):
        return self._effective(test)

    def check_one(self, test, opt, r):
        """Return the list of issues for a single result (no side effects)."""
        prefix = f"{test} @ -{opt}"
        baseline = self._effective(test)

        if baseline is None:
            return [f"{prefix}: not in expected baseline or yaml (unknown test)"]

        status = r.get("status", "N/A")
        if status != "PASS":
            detail = (r.get("details") or "").splitlines()
            first = detail[0] if detail else "see log (possible build/compile/flash error)"
            return [f"{prefix}: status={status} (expected PASS) - {first}"]

        duration = r.get("duration", 0)
        if duration < self.MIN_DURATION_S:
            return [
                f"{prefix}: suspicious duration {duration}s (< {self.MIN_DURATION_S}s; "
                f"test likely did not run - build/flash error or early bail-out)"]

        suites = r.get("suites", [])
        if not suites:
            return [f"{prefix}: no suite data (test did not execute or twister.json missing)"]

        errors = []
        tc_pass = sum(s["passed"] for s in suites)
        tc_fail = sum(s["failed"] for s in suites)
        tc_skip = sum(s["skipped"] for s in suites)

        if tc_fail:
            errors.append(f"{prefix}: {tc_fail} failed test case(s)")

        actual_skips = set()
        for s in suites:
            for tc in s.get("testcases", []):
                if tc.get("status") == "skipped":
                    actual_skips.add(self._skip_suffix(tc.get("identifier", "")))

        new_skips = sorted(actual_skips - baseline["allowed_skips"])
        if new_skips:
            errors.append(f"{prefix}: unexpected new skip(s): {', '.join(new_skips)}")

        if tc_pass != baseline["pass"]:
            errors.append(f"{prefix}: pass count {tc_pass} != expected {baseline['pass']}")
        if tc_skip != baseline["skip"]:
            errors.append(f"{prefix}: skip count {tc_skip} != expected {baseline['skip']}")
        return errors

    def _validate_one(self, test, opt, r):
        self.errors.extend(self.check_one(test, opt, r))

    def validate(self):
        # Validate only the tests that were actually run, so a partial run
        # (a subset of the test items) is still checked correctly. Tests in
        # the baseline that were not run are simply skipped, never flagged.
        self.checked = 0
        for (test, opt), r in self.results.items():
            # A SKIP status means the item was disabled in config or never
            # built/run (it is not an actual test failure). Treat it like a
            # test that was not part of this run and ignore it.
            if r.get("status") == "SKIP":
                continue
            self.checked += 1
            self._validate_one(test, opt, r)
        if self.checked == 0:
            self.errors.append("no test results to validate (nothing ran)")
        return not self.errors

    def report(self, logger):
        logger.raw("")
        logger.raw("=" * 90)
        logger.raw(" Expected-Result Validation")
        logger.raw("=" * 90)
        if not self.errors:
            logger.raw(f"RESULT: ALL PASS - {self.checked} test item(s) match the "
                       "expected baseline (all skips known/allowed, no new "
                       "skip/fail, no short/aborted run).")
        else:
            logger.raw(f"RESULT: FAIL - {len(self.errors)} issue(s) found:", mark=True)
            for e in self.errors:
                logger.raw(f"  - {e}", mark=True)
        logger.raw("=" * 90)
        return not self.errors


def env_board_override():
    """Board name selected via the GD32_BOARD env var (used by the Robot flow)."""
    return os.environ.get("GD32_BOARD") or None


def env_overrides():
    """Collect CLI-equivalent overrides passed through env vars by run_robot.sh."""
    ov = {}
    mapping = {
        "GD32_SERIAL": "serial",
        "GD32_BAUD": "baud",
        "GD32_OPT": "opt_levels",
        "GD32_WEST_FLASH": "west_flash",
    }
    for env_name, key in mapping.items():
        val = os.environ.get(env_name)
        if val:
            ov[key] = val
    spty = os.environ.get("GD32_SERIAL_PTY")
    if spty:
        ov["serial_pty"] = spty.strip().lower() in ("1", "true", "yes", "on")
    return ov


def _build_arg_parser():
    import argparse
    p = argparse.ArgumentParser(
        description="Run GD32 Zephyr twister tests defined in boards.yaml.")
    p.add_argument("--config", default=None,
                   help="path to boards.yaml (default: boards/boards.yaml next to this script)")
    p.add_argument("--board", default=None,
                   help="board name from the config to run (overrides enabled)")
    p.add_argument("--serial", default=None,
                   help="override device_serial (e.g. /dev/ttyUSB1)")
    p.add_argument("--baud", default=None, help="override device_serial_baud")
    p.add_argument("--opt", default=None,
                   help="override opt_levels, comma separated (e.g. default,O2)")
    p.add_argument("--west-flash", dest="west_flash", default=None,
                   help="override the twister --west-flash argument")
    p.add_argument("--openocd", default=None,
                   help="shortcut: use --west-flash=--openocd=<path>")
    p.add_argument("--serial-pty", dest="serial_pty",
                   choices=("on", "off"), default=None,
                   help="force the low-level serial PTY bridge on/off")
    p.add_argument("--test", action="append", default=None, metavar="SELECTOR",
                   help="run only the test(s) matching SELECTOR: a test name "
                        "(e.g. usart.async_rx), a scenario (e.g. "
                        "drivers.uart.async_rx), or a test_path. Repeatable. "
                        "Forces the test to run even if disabled in config.")
    p.add_argument("--json", nargs="?", const="testout/summary.json",
                   default=None, metavar="PATH",
                   help="write a machine-readable JSON summary (default path "
                        "testout/summary.json) and echo it to stdout")
    # Offline info sub-actions (do not touch hardware):
    p.add_argument("--check-config", action="store_true",
                   help="validate the config and exit")
    p.add_argument("--hw-guide", action="store_true",
                   help="print required hardware wiring for the board and exit")
    p.add_argument("--pin-guide", action="store_true",
                   help="print which pins must be jumpered/shorted per test, "
                        "auto-parsed from each test's board overlay, and exit")
    p.add_argument("--scan-tests", action="store_true",
                   help="snapshot available twister scenarios and exit")
    p.add_argument("--diff-tests", action="store_true",
                   help="diff available scenarios against the stored snapshot")
    p.add_argument("--coverage", action="store_true",
                   help="report configured vs. available scenarios and exit")
    p.add_argument("--list-negative", action="store_true",
                   help="list negative/expect-fail tests and exit")
    p.add_argument("--list-tests", action="store_true",
                   help="list the tests configured for the board and exit")
    return p


def _cli_overrides(args):
    ov = {}
    if args.serial:
        ov["serial"] = args.serial
    if args.baud:
        ov["baud"] = args.baud
    if args.opt:
        ov["opt_levels"] = args.opt
    if args.west_flash is not None:
        ov["west_flash"] = args.west_flash
    elif args.openocd:
        ov["west_flash"] = f"--openocd={args.openocd}"
    if args.serial_pty is not None:
        ov["serial_pty"] = (args.serial_pty == "on")
    return ov


def _write_json_summary(json_path, script_dir, board_name, platform, opt_levels,
                        results, validator, rc):
    """Write a machine-readable summary file and echo the JSON to stdout."""
    items = []
    for (test, opt), r in results.items():
        suites = r.get("suites", []) or []
        items.append({
            "test": test,
            "opt": opt,
            "status": r.get("status"),
            "duration": r.get("duration", 0),
            "passed": sum(s.get("passed", 0) for s in suites),
            "failed": sum(s.get("failed", 0) for s in suites),
            "skipped": sum(s.get("skipped", 0) for s in suites),
            "details": r.get("details", ""),
            "retry_pass": bool(r.get("retry_pass")),
            "first_status": (r.get("retry") or {}).get("first_status"),
            "first_details": (r.get("retry") or {}).get("first_details"),
        })
    summary = {
        "board": board_name,
        "platform": platform,
        "opt_levels": opt_levels,
        "totals": {
            "total": len(results),
            "passed": sum(1 for r in results.values() if r["status"] == "PASS"),
            "failed": sum(1 for r in results.values() if r["status"] == "FAIL"),
            "skipped": sum(1 for r in results.values() if r["status"] == "SKIP"),
        },
        "validation": {"ok": not validator.errors,
                       "errors": list(validator.errors)},
        "results": items,
        "exit_code": rc,
    }
    path = Path(json_path)
    if not path.is_absolute():
        path = Path(script_dir) / path
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(summary, fp, indent=2)
        fp.write("\n")
    print(f"JSON summary: {path}")
    print(json.dumps(summary))


def _run_info_action(args, config_path, script_dir):
    """Handle the offline info actions. Return an exit code, or None if no info
    action was requested (meaning: proceed with a normal test run)."""
    import catalog
    zephyr_base = find_zephyr_base()

    if args.list_tests:
        try:
            (board, platform, _serial, _baud, _opts, _wf, _spty,
             secs, _exp) = _load_from_yaml(config_path, args.board, _cli_overrides(args))
        except ValueError as e:
            print(f"ERROR: {e}")
            return EXIT_CONFIG_ERROR
        print(f"Tests configured for board '{board}' ({platform}):")
        for periph, name, path, _fix, scen, en in secs:
            mark = "on " if en else "off"
            print(f"  [{mark}] {name:28s} scenario={scen:30s} path={path}")
        return EXIT_OK

    if args.check_config:
        issues, warnings = catalog.check_config(config_path, zephyr_base)
        for w in warnings:
            print(f"WARN: {w}")
        for i in issues:
            print(f"ERROR: {i}")
        print(f"check-config: {len(issues)} error(s), {len(warnings)} warning(s)")
        return EXIT_OK if not issues else EXIT_CONFIG_ERROR

    if args.hw_guide:
        try:
            for line in catalog.hw_guide(config_path, args.board):
                print(line)
        except ValueError as e:
            print(f"ERROR: {e}")
            return EXIT_CONFIG_ERROR
        return EXIT_OK

    if args.pin_guide:
        if not zephyr_base:
            print("Error: cannot find Zephyr base. Set ZEPHYR_BASE.")
            return EXIT_ENV_ERROR
        try:
            for line in catalog.pin_guide(config_path, args.board, zephyr_base):
                print(line)
        except ValueError as e:
            print(f"ERROR: {e}")
            return EXIT_CONFIG_ERROR
        return EXIT_OK

    if not (args.scan_tests or args.diff_tests or args.coverage
            or args.list_negative):
        return None

    if not zephyr_base:
        print("Error: cannot find Zephyr base. Set ZEPHYR_BASE.")
        return EXIT_ENV_ERROR

    try:
        _name, cfg = catalog.select_board(catalog.load_raw(config_path),
                                          args.board)
    except ValueError as e:
        print(f"ERROR: {e}")
        return EXIT_CONFIG_ERROR

    if args.scan_tests:
        snap = catalog.scan_snapshot(zephyr_base, config_path, args.board)
        # Snapshots always live under this script's testout/, independent of
        # where --config points (e.g. zephyr_test/boards/<board>.yaml).
        path = catalog.snapshot_file(script_dir, cfg.get("platform", ""))
        catalog.save_snapshot(path, snap)
        total = sum(len(v) for v in snap.values())
        print(f"scan-tests: {total} scenario(s) across {len(snap)} test root(s)")
        print(f"snapshot saved: {path}")
        return EXIT_OK

    if args.diff_tests:
        path = catalog.snapshot_file(script_dir, cfg.get("platform", ""))
        old = catalog.load_snapshot(path)
        if old is None:
            print(f"diff-tests: no snapshot at {path}; run --scan-tests first")
            return EXIT_CONFIG_ERROR
        new = catalog.scan_snapshot(zephyr_base, config_path, args.board)
        diff = catalog.diff_snapshots(old, new)
        if not diff:
            print("diff-tests: no scenario changes vs snapshot")
        for test_path, ch in diff.items():
            print(f"[{test_path}]")
            for s in ch["added"]:
                print(f"  + {s}")
            for s in ch["removed"]:
                print(f"  - {s}")
        return EXIT_OK

    if args.coverage:
        report = catalog.coverage(zephyr_base, config_path, args.board)
        gaps = 0
        for b in report:
            print(f"=== {b['board']} ({b['platform']}) ===")
            for e in b["entries"]:
                print(f"  [{e['periph']}] {e['test_path']}: "
                      f"{len(e['configured'])}/{e['available']} configured")
                for s in e["missing"]:
                    gaps += 1
                    print(f"      MISSING: {s}")
                for s in e["stale"]:
                    print(f"      NOT under this test_path (moved/renamed?): {s}")
        print(f"coverage: {gaps} unconfigured scenario(s)")
        return EXIT_OK

    if args.list_negative:
        info = catalog.negative_scan(zephyr_base, config_path, args.board)
        for n in info["negative_found"]:
            state = "configured" if n["configured"] else "NOT configured"
            ef = "expect_fail=yes" if n["config_expect_fail"] else "expect_fail=no"
            print(f"  {n['scenario']} [{n['reason']}, "
                  f"macro={'yes' if n['expect_fail_macro'] else 'no'}] "
                  f"-> {state} ({ef})")
        print(f"list-negative: {len(info['negative_found'])} negative-looking "
              f"scenario(s); {len(info['configured_expect_fail'])} configured "
              "with expect_fail")
        return EXIT_OK

    return None


def _ensure_robot(script_dir):
    """Make the robotframework package importable.

    A direct `python run_all.py` may run under the Zephyr venv, which does not
    ship robotframework. Fall back to the sibling zephyr_test/.venv created by
    run_robot.sh (robot is pure Python, so cross-minor-version import is fine).
    Probing real submodules avoids a false positive from an unrelated ``robot``
    namespace package that has no ``robot.result``/``robot.reporting``.
    """
    def _have_robot():
        try:
            from robot.reporting import ResultWriter  # noqa: F401
            from robot.result import Result  # noqa: F401
            return True
        except Exception:
            return False

    if _have_robot():
        return True

    import glob
    import importlib
    venv = Path(script_dir) / ".venv"
    added = False
    for sp in glob.glob(str(venv / "lib" / "python*" / "site-packages")):
        if (Path(sp) / "robot").is_dir() and sp not in sys.path:
            sys.path.insert(0, sp)
            added = True
    if added:
        for mod in [m for m in sys.modules
                    if m == "robot" or m.startswith("robot.")]:
            del sys.modules[mod]
        importlib.invalidate_caches()
    return _have_robot()


def _write_robot_report(script_dir, board_name, results, opt_levels,
                        test_sections, start_dt):
    """Generate Robot-style report.html/log.html/output.xml for a direct run.

    Mirrors run_robot.sh so that `python run_all.py` also archives a timestamped
    report under testout/reports/<timestamp>/. Best-effort: any failure here is
    reported but never changes the test exit code.
    """
    if not _ensure_robot(script_dir):
        print("Robot report skipped: robotframework not available "
              "(install it, or run under zephyr_test/.venv).")
        return None

    from datetime import timedelta
    from robot.result import TestSuite, Result
    from robot.reporting import ResultWriter

    run_id = start_dt.strftime("%Y%m%d_%H%M%S")
    reports_root = Path(script_dir) / "testout" / "reports"
    out_dir = reports_root / run_id
    suffix = 1
    while out_dir.exists():
        out_dir = reports_root / f"{run_id}_{suffix}"
        suffix += 1
    out_dir.mkdir(parents=True, exist_ok=True)

    title = f"Gd32 Tests - {board_name}"
    suite = TestSuite(name=title)
    suite.doc = "GD32 Zephyr on-chip automation report (generated by run_all.py)."
    suite.start_time = start_dt

    status_map = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP"}
    cursor = start_dt
    for opt in opt_levels:
        for periph_type, test_name, _tp, _fx, _sc, enabled in test_sections:
            if not enabled:
                continue
            r = results.get((test_name, opt))
            if r is None:
                continue
            status = status_map.get(r.get("status", "SKIP"), "SKIP")
            dur = float(r.get("duration", 0) or 0)
            tc = suite.tests.create(name=f"{test_name} @ -{opt}")
            tc.tags.add([f"opt:{opt}", periph_type])
            tc.start_time = cursor
            tc.end_time = cursor + timedelta(seconds=dur)
            kw = tc.body.create_keyword(name="Run Twister And Verify Baseline")
            kw.start_time = cursor
            kw.end_time = cursor + timedelta(seconds=dur)
            if r.get("cmd"):
                kw.body.create_message(message=f"CMD: {r['cmd']}", level="INFO")
            retry = r.get("retry")
            if retry:
                first = (retry.get("first_details") or "").splitlines()
                kw.body.create_message(
                    message=(f"Retried after first run {retry.get('first_status')}; "
                             f"retry {r.get('status')}. First failure: "
                             f"{first[0] if first else 'n/a'}"),
                    level="INFO")
                if r.get("retry_pass"):
                    tc.tags.add("retry-pass")
            suites = r.get("suites", []) or []
            for si in suites:
                s_status = "PASS" if si.get("status") == "passed" else "FAIL"
                kw.body.create_message(
                    message=(f"SUITE {s_status} [{si.get('name', '')}]: "
                             f"pass={si.get('passed', 0)} "
                             f"fail={si.get('failed', 0)} "
                             f"skip={si.get('skipped', 0)} "
                             f"total={si.get('total', 0)}"),
                    level="INFO")
                # Mirror TwisterLibrary._log_detail: one line per testcase so
                # the standalone report carries the same detail as the Robot
                # flow instead of only the suite-level aggregate.
                for case in si.get("testcases", []):
                    tc_status = case.get("status", "unknown").upper()
                    tc_id = case.get("identifier", "")
                    tc_time = float(case.get("execution_time", 0))
                    kw.body.create_message(
                        message=f"  {tc_status:7s} - [{tc_id}] "
                                f"duration = {tc_time:.3f} seconds",
                        level="INFO")
            if suites:
                total_pass = sum(s["passed"] for s in suites)
                total_fail = sum(s["failed"] for s in suites)
                total_skip = sum(s["skipped"] for s in suites)
                total_all = sum(s["total"] for s in suites)
                kw.body.create_message(
                    message=(f"SUMMARY: pass = {total_pass}, "
                             f"fail = {total_fail}, skip = {total_skip}, "
                             f"total = {total_all}"),
                    level="INFO")
            details = r.get("details") or ""
            if status == "FAIL" and details:
                kw.body.create_message(message=details, level="FAIL")
                tc.message = details.splitlines()[0]
            kw.status = status
            tc.status = status
            cursor = cursor + timedelta(seconds=dur)
    suite.end_time = cursor

    try:
        ResultWriter(Result(suite=suite)).write_results(
            outputdir=str(out_dir),
            output="output.xml", log="log.html", report="report.html")
    except Exception as e:  # noqa: BLE001
        print(f"Robot report generation failed: {e}")
        return None

    # RF 7.x leaves <title></title> empty; inject the board name (as run_robot.sh).
    for html in ("report.html", "log.html"):
        p = out_dir / html
        try:
            txt = p.read_text(encoding="utf-8")
            p.write_text(
                txt.replace("<title></title>", f"<title>{title}</title>", 1),
                encoding="utf-8")
        except OSError:
            pass
    return out_dir


def _log_header(logger, title, now, config_path, opt_levels, test_names):
    logger.raw("=" * 80)
    logger.raw(f" {title} - {now.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.raw(f" Config: {config_path.name}")
    logger.raw(f" Opt levels: {opt_levels}")
    logger.raw(f" Tests: {test_names}")
    if EXTRA_KCONFIG:
        logger.raw(f" Extra Kconfig: {EXTRA_KCONFIG}")
    logger.raw("=" * 80)
    logger.raw("")


def _log_expected(logger, validator, test_name, opt, r):
    """Print pass/skip vs. expected right after a test, marking any mismatch."""
    if r.get("status") == "SKIP":
        return
    exp = validator.expected_for(test_name)
    tc_pass, _f, tc_skip, _t = _tc_counts(r)
    if exp is None:
        logger.raw("  EXPECTED: N/A (no baseline or yaml expected for this test)")
    else:
        logger.raw(f"  EXPECTED: pass = {tc_pass} / {exp['pass']}, "
                   f"skip = {tc_skip} / {exp['skip']}  (actual / expected)",
                   mark=tc_pass != exp["pass"] or tc_skip != exp["skip"])
    for issue in validator.check_one(test_name, opt, r):
        logger.raw(f"  ! {issue}", mark=True)


def _run_and_log_one(logger, board_tests, validator, periph_type, test_name,
                     test_path, fixture, opt, scenario):
    logger.log(f"{test_name} - START")

    runner = board_tests.get_runner(periph_type)
    if runner is None:
        r = {"status": "SKIP", "duration": 0, "details": f"No runner for {periph_type}"}
    else:
        try:
            r = runner(test_path, fixture, opt, scenario)
        except subprocess.TimeoutExpired:
            r = {"status": "FAIL", "duration": 600, "details": "Timeout (600s)"}
        except Exception as e:
            r = {"status": "FAIL", "duration": 0, "details": str(e)}

    if r.get("cmd"):
        logger.raw(f"  CMD: {r['cmd']}")
    if r.get("output"):
        sep = "=" * 80
        logger.raw_output(sep + "\n")
        logger.raw_output(f"[{test_name}] opt=-{opt} | {r['status']}\n")
        logger.raw_output(f"CMD: {r.get('cmd','')}\n")
        logger.raw_output(sep + "\n")
        logger.raw_output(r["output"])
        logger.raw_output("\n")
    logger.log(f"{test_name} - {r['status']} ({r['duration']}s)", mark=r["status"] == "FAIL")
    if r.get("suites"):
        for si in r["suites"]:
            status_str = "PASS" if si["status"] == "passed" else "FAIL"
            logger.raw(f"  SUITE {status_str} - {si['pct']:.2f}% [{si['name']}]: "
                       f"pass = {si['passed']}, fail = {si['failed']}, "
                       f"skip = {si['skipped']}, total = {si['total']} "
                       f"duration = {float(si['execution_time']):.3f} seconds")
            for tc in si["testcases"]:
                tc_status = tc.get("status", "unknown").upper()
                tc_id = tc.get("identifier", "")
                tc_time = float(tc.get("execution_time", 0))
                logger.raw(f"   - {tc_status:7s} - [{tc_id}] duration = {tc_time:.3f} seconds",
                           mark=tc_status == "FAILED")
            logger.raw("")
        total_pass, total_fail, total_skip, total_all = _tc_counts(r)
        logger.raw(f"  ------ {test_name} SUMMARY: pass = {total_pass}, fail = {total_fail}, skip = {total_skip}, total = {total_all} ------")
    _log_expected(logger, validator, test_name, opt, r)

    if r["status"] == "FAIL" and r.get("details"):
        for line in r["details"].splitlines()[:5]:
            logger.raw(f"  | {line}")

    logger.raw("")
    return r


ARTIFACT_EXTS = ("bin", "hex", "elf")


def _save_artifacts(logger, r, opt_dir, test_name, suffix=""):
    """Copy zephyr.bin/hex/elf of a twister run into <opt_dir>/{bin,hex,elf}/."""
    out_dir = r.get("out_dir")
    elf = next(Path(out_dir).rglob("zephyr/zephyr.elf"), None) if out_dir else None
    if elf is None:
        logger.raw("  ARTIFACTS: none (build output not found)")
        return
    saved = []
    for ext in ARTIFACT_EXTS:
        src = elf.with_suffix(f".{ext}")
        if not src.exists():
            continue
        dst = Path(opt_dir) / ext / f"{test_name}{suffix}.{ext}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        saved.append(f"{ext}/{dst.name}")
    logger.raw(f"  ARTIFACTS: {', '.join(saved) if saved else 'none'}")


def _write_summary_html(run_dir, platform, now, results, opt_levels, test_names,
                        validator, opt_logs, retry_log):
    """Write summary.html with relative links to the per-opt and retry logs."""
    import html
    esc = html.escape
    out = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>{esc(platform)} Test Summary</title>",
        "<style>body{font-family:sans-serif}table{border-collapse:collapse}"
        "td,th{border:1px solid #999;padding:4px 8px;text-align:center}"
        "td.name{text-align:left}.ok{background:#e6ffe6}.bad{background:#ffe0e0;"
        "color:#c00;font-weight:bold}.retry{background:#fff6cc}.skip{color:#888}"
        "li.bad{background:none}</style></head><body>",
        f"<h2>{esc(platform)} Test Summary - {esc(now.strftime('%Y-%m-%d %H:%M:%S'))}</h2>",
        "<h3>Logs</h3><ul>",
    ]
    for opt, name in opt_logs:
        fails = sum(1 for t in test_names
                    if _is_mismatch(validator, t, results.get((t, opt), {})))
        cls = "bad" if fails else "ok"
        out.append(f"<li class='{cls}'><a href='{esc(name)}'>-{esc(opt)}: {esc(name)}</a>"
                   f" ({fails} issue(s))</li>")
    if retry_log:
        out.append(f"<li><a href='{esc(retry_log)}'>retry: {esc(retry_log)}</a></li>")
    out.append("<li><a href='summary.log'>summary.log</a></li></ul>")

    out.append("<h3>Results (pass / expected, skip / expected)</h3><table><tr><th>Test</th>")
    for opt, name in opt_logs:
        out.append(f"<th><a href='{esc(name)}'>-{esc(opt)}</a></th>")
    out.append("</tr>")
    for test in test_names:
        out.append(f"<tr><td class='name'>{esc(test)}</td>")
        exp = validator.expected_for(test)
        for opt in opt_levels:
            r = results.get((test, opt))
            if r is None:
                out.append("<td></td>")
                continue
            st = r.get("status", "N/A")
            text = esc(st + ("*" if r.get("retry_pass") else ""))
            if r.get("suites"):
                tc_pass, _f, tc_skip, _t = _tc_counts(r)
                ep = exp["pass"] if exp else "?"
                es = exp["skip"] if exp else "?"
                text += f"<br>pass {tc_pass}/{ep}<br>skip {tc_skip}/{es}"
            if _is_mismatch(validator, test, r):
                cls = "bad"
            elif r.get("retry_pass"):
                cls = "retry"
            elif st == "SKIP":
                cls = "skip"
            else:
                cls = "ok"
            href = retry_log if (r.get("retry") and retry_log) else f"{opt}/opt_{opt}.log"
            out.append(f"<td class='{cls}'><a href='{esc(href)}'>{text}</a></td>")
        out.append("</tr>")
    out.append("</table><p>* = failed on the first run, passed on retry</p>")

    retried = [(k, r) for k, r in results.items() if r.get("retry")]
    if retried:
        out.append("<h3>Retry summary</h3><ul>")
        for (test, opt), r in retried:
            first = (r["retry"].get("first_details") or "").splitlines()
            first = first[0] if first else "n/a"
            if r.get("retry_pass"):
                out.append(f"<li class='retry'>{esc(test)} @ -{esc(opt)}: retry-pass "
                           f"(first failure: {esc(first)})</li>")
            else:
                out.append(f"<li class='bad'>{esc(test)} @ -{esc(opt)}: still FAIL "
                           f"(first failure: {esc(first)})</li>")
        out.append("</ul>")

    out.append("<h3>Expected-Result Validation</h3>")
    if validator.errors:
        out.append(f"<p class='bad'>FAIL - {len(validator.errors)} issue(s)</p><ul>")
        out.extend(f"<li class='bad'>{esc(e)}</li>" for e in validator.errors)
        out.append("</ul>")
    else:
        out.append(f"<p class='ok'>ALL PASS - {validator.checked} test item(s) match "
                   "the expected baseline</p>")
    out.append("</body></html>")
    path = Path(run_dir) / "summary.html"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def main():
    global SERIAL_PTY_ENABLED
    args = _build_arg_parser().parse_args()
    script_dir = Path(__file__).resolve().parent
    config_path = Path(args.config) if args.config else script_dir / "boards" / "boards.yaml"

    if not config_path.exists():
        print(f"Error: config not found: {config_path}")
        sys.exit(EXIT_CONFIG_ERROR)

    info_rc = _run_info_action(args, config_path, script_dir)
    if info_rc is not None:
        sys.exit(info_rc)

    overrides = _cli_overrides(args)
    try:
        board_name, platform, serial, baud, opt_levels, west_flash, serial_pty, test_sections, expected_map = _load_from_yaml(config_path, args.board, overrides)
    except ValueError as e:
        if "No enabled board found" in str(e):
            print(f"Info: no enabled board in {config_path}, all boards skipped")
            sys.exit(0)
        print(f"Error: failed to parse YAML config {config_path}: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"Error: failed to parse YAML config {config_path}: {e}")
        sys.exit(1)

    if not test_sections:
        print(f"Info: enabled board '{board_name}' has no test cases, all skipped")
        sys.exit(0)

    if args.test:
        selectors = list(args.test)
        matched = []
        for sec in test_sections:
            _periph, test_name, test_path, _fixture, scenario, _enabled = sec
            if any(sel in (test_name, scenario, test_path) for sel in selectors):
                # Force-run the explicitly selected test even if disabled.
                matched.append((sec[0], test_name, test_path, sec[3], scenario, True))
        if not matched:
            print(f"Error: no configured test matched --test {selectors}")
            print("Available tests (name | scenario | path):")
            for sec in test_sections:
                print(f"  {sec[1]} | {sec[4]} | {sec[2]}")
            sys.exit(EXIT_CONFIG_ERROR)
        test_sections = matched
        print(f"Selected {len(matched)} test(s) via --test: "
              f"{', '.join(m[1] for m in matched)}")

    SERIAL_PTY_ENABLED = serial_pty

    with open(config_path, "r", encoding="utf-8") as fp:
        board_raw = ((yaml.safe_load(fp) or {}).get("boards", {}) or {}).get(board_name) or {}
    EXTRA_KCONFIG[:] = [str(k).strip() for k in (board_raw.get("extra_kconfig") or []) if str(k).strip()]
    if EXTRA_KCONFIG:
        print(f"Extra Kconfig for every test: {EXTRA_KCONFIG}")

    zephyr_base = find_zephyr_base()
    if not zephyr_base:
        print("Error: cannot find Zephyr base. Set ZEPHYR_BASE or run from workspace.")
        sys.exit(1)

    now = datetime.now()
    timestamp = now.strftime('%Y-%m-%d_%H%M%S')
    run_dir = script_dir / "logs" / platform.replace("/", "_") / timestamp

    results = {}
    test_names = [t[1] for t in test_sections]
    board_tests = BoardTests(platform, serial, baud, zephyr_base, west_flash)
    validator = ResultValidator(results, opt_levels, expected_map)
    logger = None
    opt_logs = []

    for opt in opt_levels:
        opt_dir = run_dir / opt
        log_name = f"{opt}/opt_{opt}.log"
        log_path = run_dir / log_name
        raw_path = opt_dir / f"opt_{opt}_full.log"
        if logger is None:
            logger = Logger(str(log_path), str(raw_path))
        else:
            logger.switch(str(log_path), str(raw_path))
        opt_logs.append((opt, log_name))
        _log_header(logger, f"{platform} Test Report (opt -{opt})", now,
                    config_path, [opt], test_names)

        logger.log(f"=== Optimization: -{opt} ===")
        for periph_type, test_name, test_path, fixture, scenario, enabled in test_sections:
            if not enabled:
                r = {"status": "SKIP", "duration": 0, "details": "Disabled in config"}
                results[(test_name, opt)] = r
                logger.log(f"{test_name} - SKIP (disabled)")
                logger.raw("")
                continue
            results[(test_name, opt)] = _run_and_log_one(
                logger, board_tests, validator, periph_type, test_name,
                test_path, fixture, opt, scenario)
            _save_artifacts(logger, results[(test_name, opt)], opt_dir, test_name)
            logger.raw("")

        opt_results = {k: v for k, v in results.items() if k[1] == opt}
        print_matrix(logger, opt_results, [opt], test_names, validator)
        opt_validator = ResultValidator(opt_results, [opt], expected_map)
        opt_validator.validate()
        opt_validator.report(logger)

    # Re-run FAIL items once at the end to filter out transient serial/flash errors.
    retry_items = [(sec, opt) for opt in opt_levels for sec in test_sections
                   if sec[5] and results.get((sec[1], opt), {}).get("status") == "FAIL"]
    retry_log = None
    if retry_items:
        retry_log = "retry.log"
        logger.switch(str(run_dir / retry_log), str(run_dir / "retry_full.log"))
        _log_header(logger, f"{platform} Retry Report", now, config_path,
                    sorted({opt for _s, opt in retry_items}, key=opt_levels.index),
                    [f"{sec[1]} @ -{opt}" for sec, opt in retry_items])
        for (periph_type, test_name, test_path, fixture, scenario, _en), opt in retry_items:
            first = results[(test_name, opt)]
            logger.log(f"=== Retry: {test_name} @ -{opt} ===")
            r = _run_and_log_one(logger, board_tests, validator, periph_type,
                                 test_name, test_path, fixture, opt, scenario)
            _save_artifacts(logger, r, run_dir / opt, test_name, suffix=".retry")
            logger.raw("")
            r["retry"] = {
                "first_status": first.get("status"),
                "first_details": first.get("details", ""),
                "first_duration": first.get("duration", 0),
                "first_log": f"{opt}/opt_{opt}.log",
            }
            r["retry_pass"] = r["status"] == "PASS"
            results[(test_name, opt)] = r

    summary_log = run_dir / "summary.log"
    logger.switch(str(summary_log), os.devnull)
    _log_header(logger, f"{platform} Test Report", now, config_path, opt_levels, test_names)
    logger.raw("Per-optimization logs (relative to this file):")
    for opt, name in opt_logs:
        issues = sum(1 for t in test_names
                     if _is_mismatch(validator, t, results.get((t, opt), {})))
        logger.raw(f"  -{opt:<6} {name:<24} {issues} issue(s)", mark=issues > 0)
    if retry_log:
        logger.raw(f"  retry   {retry_log}")
    logger.raw(f"  html    summary.html")
    if retry_items:
        logger.raw("")
        logger.raw("Retry summary:")
        for sec, opt in retry_items:
            r = results[(sec[1], opt)]
            first = (r["retry"].get("first_details") or "").splitlines()
            first = first[0] if first else "n/a"
            if r.get("retry_pass"):
                logger.raw(f"  {sec[1]} @ -{opt}: retry-pass (first failure: {first})")
            else:
                logger.raw(f"  {sec[1]} @ -{opt}: still FAIL (first failure: {first})",
                           mark=True)

    print_matrix(logger, results, opt_levels, test_names, validator)
    expected_ok = validator.validate()
    validator.report(logger)
    html_path = _write_summary_html(run_dir, platform, now, results, opt_levels,
                                    test_names, validator, opt_logs, retry_log)
    logger.raw(f"\nLog dir: {run_dir}")
    logger.raw(f"Summary: {summary_log}")
    logger.raw(f"HTML:    {html_path}")
    logger.close()

    report_dir = _write_robot_report(script_dir, board_name, results,
                                      opt_levels, test_sections, now)
    if report_dir:
        print(f"Robot report saved to: {report_dir}")

    has_fail = any(r["status"] == "FAIL" for r in results.values())
    rc = EXIT_OK if (expected_ok and not has_fail) else EXIT_TEST_FAIL

    if args.json is not None:
        _write_json_summary(args.json, script_dir, board_name, platform,
                            opt_levels, results, validator, rc)

    sys.exit(rc)


if __name__ == "__main__":
    main()
