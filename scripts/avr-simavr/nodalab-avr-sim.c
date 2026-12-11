/* SPDX-License-Identifier: GPL-3.0-or-later
 * Local process bridge to simavr, no use of host GPIO or external services.
 * Protocol: I <port> <bit> <level>; A <channel> <millivolts>; S <cycles>; T (single instruction with cycle stamp); Q.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <inttypes.h>
#include <sim_avr.h>
#include <avr_adc.h>
#include <avr_ioport.h>

static void dont_sleep(avr_t *avr, avr_cycle_count_t length) {
    (void)avr; (void)length;
}

int main(int argc, char **argv) {
    unsigned char flash[256 * 1024];
    if (argc != 4) return 2;
    const char *chip = argv[1];
    if (strcmp(chip,"atmega328p") && strcmp(chip,"atmega2560")
            && strcmp(chip,"atmega32u4")) return 2;
    FILE *file = fopen(argv[3], "rb");
    if (!file) return 2;
    size_t n = fread(flash, 1, sizeof flash, file);
    int invalid = ferror(file) || fgetc(file) != EOF;
    fclose(file);
    if (invalid || !n) return 2;
    avr_t *avr = avr_make_mcu_by_name(chip);
    if (!avr || avr_init(avr) < 0) return 2;
    if (n > (size_t)avr->flashend + 1) return 2;
    avr->frequency = (uint32_t)strtoul(argv[2], NULL, 10);
    if (avr->frequency < 1000000 || avr->frequency > 25000000) return 2;
    avr->vcc = avr->avcc = avr->aref = 5000;
    avr->log = 0;
    avr->sleep = dont_sleep;
    avr_loadcode(avr, flash, (uint32_t)n, 0);
    setvbuf(stdout, NULL, _IOLBF, 0);
    printf("READY\n");
    char line[64], port, op;
    unsigned bit, value, cycles;
    int status = 0;
    while (fgets(line, sizeof line, stdin)) {
        if (line[0] == 'Q') break;
        const int single_instruction = strcmp(line, "T\n") == 0;
        if (sscanf(line, "%c %c %u %u", &op, &port, &bit, &value) == 4
            && op == 'I' && port >= 'A' && port <= 'L' && bit < 8 && value < 2) {
            avr_irq_t *irq = avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ(port), (int)bit);
            if (irq) avr_raise_irq(irq, value);
        } else if (sscanf(line, "%c %u %u", &op, &bit, &value) == 3
                   && op == 'A' && bit < 16 && value <= 5000) {
            avr_irq_t *irq = avr_io_getirq(avr, AVR_IOCTL_ADC_GETIRQ, (int)bit + ADC_IRQ_ADC0);
            if (irq) avr_raise_irq(irq, value);
        } else if (single_instruction || (sscanf(line, "%c %u", &op, &cycles) == 2 && op == 'S'
                   && cycles > 0 && cycles <= 250000)) {
            if (single_instruction) {
                cycles = 1;
                avr->run_cycle_limit = avr->run_cycle_count = 1;
            }
            avr_cycle_count_t end = avr->cycle + cycles;
            unsigned budget = cycles + 100;
            while (avr->cycle < end && budget--) {
                int state = avr_run(avr);
                if (state == cpu_Crashed || state == cpu_Done) {
                    printf("HALT %d\n", state);
                    status = state == cpu_Crashed;
                    goto finished;
                }
                if (single_instruction) break;
            }
            if (avr->cycle < end) {
                printf("HALT stalled\n");
                status = 1;
                goto finished;
            }
            for (port = 'A'; port <= 'L'; port++) {
                avr_ioport_state_t state = {0};
                if (!avr_ioctl(avr, AVR_IOCTL_IOPORT_GETSTATE(port), &state))
                    printf("P %c %u %u\n", port, (unsigned)state.ddr, (unsigned)state.pin);
            }
            if (single_instruction) printf("C %" PRIu64 "\n", (uint64_t)avr->cycle);
            printf("DONE\n");
        } else {
            printf("ERROR command\n");
            status = 1;
            break;
        }
    }
finished:
    avr_terminate(avr);
    return status;
}
