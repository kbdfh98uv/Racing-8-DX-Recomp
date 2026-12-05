// SPDX-License-Identifier: GPL-3.0-or-later
#include <stdio.h>
#include <stdlib.h>
static void log_event(char c) { const char *p=getenv("KART_TEST_EVENTS"); if(p){FILE *f=fopen(p,"a");if(f){fputc(c,f);fclose(f);}} }
__attribute__((constructor)) static void onload(void){log_event('L');}
__attribute__((destructor)) static void onunload(void){log_event('U');}
unsigned recomp_image_abi(void){return 6;}
