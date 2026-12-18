/*
 * Clock tree check for GD32F5HC: prints bus/timer rates and drives PWM on PA6.
 */

#include <zephyr/kernel.h>
#include <zephyr/device.h>
#include <zephyr/drivers/clock_control.h>
#include <zephyr/drivers/clock_control/gd32.h>
#include <zephyr/dt-bindings/clock/gd32w51x_f5hc-clocks.h>
#include <zephyr/drivers/pwm.h>
#include <zephyr/sys/printk.h>

extern uint32_t SystemCoreClock;

static const struct device *const cctl = DEVICE_DT_GET(DT_NODELABEL(cctl));
static const struct device *const pwm = DEVICE_DT_GET(DT_CHILD(DT_NODELABEL(timer2), pwm));

struct clk_item {
	const char *name;
	uint16_t id;
	uint32_t expect;
};

/* Expected values for the board clock tree: HCLK 200M, APB1 /4, APB2 /2, TIMERSEL=0 */
static const struct clk_item items[] = {
	{"AHB1  (GPIOA)", GD32_CLOCK_GPIOA, 200000000U},
	{"APB1  (USART1)", GD32_CLOCK_USART1, 50000000U},
	{"APB2  (USART2)", GD32_CLOCK_USART2, 100000000U},
	{"TIMER1 (APB1)", GD32_CLOCK_TIMER1, 100000000U},
	{"TIMER0 (APB2)", GD32_CLOCK_TIMER0, 200000000U},
};

int main(void)
{
	int ret;

	if (!device_is_ready(cctl) || !device_is_ready(pwm)) {
		printk("device not ready\n");
		return 0;
	}

	printk("SystemCoreClock          = %u\n", SystemCoreClock);
	printk("sys_clock_hw_cycles/sec  = %u\n", sys_clock_hw_cycles_per_sec());

	for (size_t i = 0; i < ARRAY_SIZE(items); i++) {
		uint32_t rate = 0U;
		uint16_t id = items[i].id;

		ret = clock_control_get_rate(cctl, (clock_control_subsys_t)&id, &rate);
		printk("%-16s rate=%u expect=%u %s\n", items[i].name, rate, items[i].expect,
		       (ret == 0 && rate == items[i].expect) ? "OK" : "MISMATCH");
	}

	/* 1 kHz, 50 % duty on PA6 */
	ret = pwm_set(pwm, 0, PWM_MSEC(1), PWM_USEC(500), 0);
	printk("pwm_set ret=%d (expect 1 kHz on PA6)\n", ret);
	printk("CKOUT0 on PA8 expect 5 MHz (HXTAL 25 MHz / 5)\n");

	while (true) {
		k_sleep(K_SECONDS(1));
	}

	return 0;
}
