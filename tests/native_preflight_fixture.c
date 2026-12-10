// SPDX-License-Identifier: GPL-3.0-or-later
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif
#ifndef ABI
#define ABI 6
#endif
#ifndef FEATURES
#define FEATURES 1u
#endif
#ifndef FM_RESULT
#define FM_RESULT 1u
#endif
static void block(void *ctx) { (void)ctx; }
API unsigned recomp_image_abi(void) { return ABI; }
API void (*recomp_image_lookup(uint64_t pc))(void*) { (void)pc; return block; }
#ifndef OMIT_BASE
API void recomp_image_set_base(uint64_t b) { (void)b; }
#endif
API void recomp_image_run_slice(void *ctx) { block(ctx); }
API uint64_t recomp_image_entry(void) { return 0; }
#ifndef OMIT_FEATURES
API unsigned recomp_image_features(void) { return FEATURES; }
#endif
API unsigned recomp_image_fastmem_v1(uint32_t p,uint32_t s,uint64_t mask,uint32_t t,uint32_t l) {
    (void)p; (void)s; (void)mask; (void)t; (void)l; return FM_RESULT;
}
API unsigned recomp_image_guard_v2(unsigned version) { return version == 0 || version == 2 ? 2 : 0; }
#ifndef _WIN32
static void record(char c) { const char *p=getenv("KART_PREFLIGHT_EVENTS"); if(p) { FILE *f=fopen(p,"a"); if(f){ fputc(c,f); fclose(f); } } }
__attribute__((constructor)) static void load(void) { record('L'); }
__attribute__((destructor)) static void unload(void) { record('U'); }
#endif

#ifdef EXPORT_COUNTER
API unsigned recomp_image_cntpct_v1(uint32_t version,uint32_t off,uint32_t bytes) {
#ifndef _WIN32
    record('C');
#endif
    return EXPORT_COUNTER==1 && version==1 && off==48 && bytes==56;
}
#endif

#ifdef EXPORT_CACHE_GEOMETRY
API unsigned recomp_image_guest_ctr_v1(uint32_t version,uint64_t value) {
#ifndef _WIN32
    record('G');
#endif
    return EXPORT_CACHE_GEOMETRY==1 && version==1 && value==UINT64_C(0x8444c004);
}
#endif

#ifdef EXPORT_SYSTEM_EVENTS
typedef unsigned (*EventCallback)(void*,unsigned,uint64_t,uint32_t,uint64_t);
API unsigned recomp_image_system_events_v1(unsigned version,EventCallback callback) {
#ifndef _WIN32
    record('E');
#endif
    return EXPORT_SYSTEM_EVENTS==1 && version==1 && callback!=0;
}
#endif
