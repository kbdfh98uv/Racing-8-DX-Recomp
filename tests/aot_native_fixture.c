// SPDX-License-Identifier: GPL-3.0-or-later
#include <stdint.h>
#include <stddef.h>
#if defined(_WIN32)
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif
typedef void (*Block)(void*);
typedef Block (*Lookup)(uint64_t);
typedef struct { uint64_t x[32], pc; } ContextPrefix;
static uint64_t base;
static Lookup cross;
static Block index_table[2];
static void target(void* raw) {
    ContextPrefix* c = raw;
#if MODULE_ID == 1
    c->x[0] += 1;
    c->pc = c->x[1];
    if (cross) {
        Block b = cross(c->pc);
        if (b) b(raw);
    }
#else
    c->x[0] += 10;
    c->pc = c->x[30];
#endif
}
API unsigned recomp_image_abi(void) { return 6; }
API uint64_t recomp_image_entry(void) { return 0; }
API void recomp_image_set_base(uint64_t b) { base=b; index_table[0]=target; index_table[1]=NULL; }
API Block recomp_image_lookup(uint64_t pc) { return pc == base ? target : NULL; }
API void recomp_image_run_slice(void* raw) { target(raw); }
API unsigned recomp_image_index(uint64_t* lo, uint64_t* hi, const Block** table) {
    *lo=base; *hi=base+4; *table=index_table; return 1;
}
API void recomp_image_extern_v1(Lookup lookup, uint64_t lo, uint64_t hi) {
    (void)lo; (void)hi; cross=lookup;
}
