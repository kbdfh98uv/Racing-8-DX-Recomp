// SPDX-License-Identifier: GPL-3.0-or-later
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static volatile uint32_t seed = 0x12345678;
__attribute__((noinline)) uint32_t mix(const uint32_t *a, unsigned n) {
    uint32_t s = 0;
    for (unsigned i = 0; i < n; ++i) s += (a[i] ^ 0x9e3779b9u) * 17u;
    return s;
}
__attribute__((noinline)) void fp(float *out, const float *a, const float *b, unsigned n) {
    for (unsigned i = 0; i < n; ++i) out[i] = a[i] * b[i] + a[i];
}
int main(void) {
    uint32_t v[1024], s = seed;
    float a[1024], b[1024], out[1024];
    for (unsigned i = 0; i < 1024; ++i) {
        s = s * 1664525u + 1013904223u;
        v[i] = s;
        a[i] = (float)(s & 65535u) / 37.0f;
        b[i] = (float)(s >> 16) / 61.0f;
    }
    uint32_t h = mix(v, 1024);
    fp(out, a, b, 1024);
    for (unsigned i = 0; i < 1024; ++i) {
        uint32_t bits;
        memcpy(&bits, out + i, 4);
        h = (h ^ bits) * 16777619u;
    }
    printf("%08x\n", h);
    return 0;
}
