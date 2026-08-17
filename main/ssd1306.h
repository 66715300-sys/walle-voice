#pragma once
#include <stdint.h>

void oled_init(void);
void oled_clear(void);
void oled_text(int x, int y, const char *s); /* 5x7字符, x:0-25列(每字符6px), y:0-8行(每字符8px) */
void oled_flush(void);
