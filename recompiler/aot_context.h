/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef KART_AOT_CONTEXT_H
#define KART_AOT_CONTEXT_H
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
typedef struct {
    uint64_t x[32], pc;
    uint8_t n,z,c,v;
    uint8_t *mem;
    uint64_t mem_size,mem_base_vaddr;
    int halted;
    uint64_t pending_svc,vreg[32][2],tpidr_el0;
    const void *host_mem;
    uint64_t tpidrro_el0,fpcr,fpsr;
    int chain_budget;
    uint32_t fm_reserved;
    const uint8_t *fm_table;
    uint64_t fm_limit;
} GuestContext;
typedef struct {
    void *user;
    uint64_t (*load)(void*,uint64_t,uint32_t);
    void (*store)(void*,uint64_t,uint32_t,uint64_t);
} HostMemoryPrefix;
_Static_assert(sizeof(GuestContext)==888,"ABI6 context size");
_Static_assert(offsetof(GuestContext,pc)==256,"ABI6 PC");
_Static_assert(offsetof(GuestContext,host_mem)==832,"ABI6 host memory");
_Static_assert(offsetof(GuestContext,chain_budget)==864,"ABI6 budget");
typedef void (*Block)(void*);
static inline uint64_t aot_read(GuestContext*c,unsigned r,unsigned width,int sp) {
    uint64_t x=(r==31&&!sp)?0:c->x[r];
    return width==32?(uint32_t)x:x;
}
static inline void aot_write(GuestContext*c,unsigned r,unsigned width,int sp,uint64_t x) {
    if(r!=31||sp)c->x[r]=width==32?(uint32_t)x:x;
}
static inline uint64_t aot_arithmetic(GuestContext*c,uint64_t a,uint64_t b,unsigned width,int sub,int flags) {
    const uint64_t mask=width==32?UINT32_MAX:UINT64_MAX,sign=UINT64_C(1)<<(width-1);
    a&=mask;b&=mask;
    uint64_t result=(sub?a-b:a+b)&mask;
    if(flags){
        c->n=(result&sign)!=0;c->z=result==0;
        c->c=sub?a>=b:result<a;
        c->v=(((sub?(a^b):~(a^b))&(a^result))&sign)!=0;
    }
    return result;
}
/* Shift amounts are validated by the offline decoder. All intermediates
 * are unsigned; no signed shift, signed overflow or shift by word width. */
static inline uint64_t aot_shift(uint64_t x,unsigned width,unsigned kind,unsigned amount) {
    uint64_t mask=width==32?UINT32_MAX:UINT64_MAX;
    x&=mask;
    if(!amount)return x;
    switch(kind){
    case 0:return (x<<amount)&mask;
    case 1:return x>>amount;
    case 2:return (x>>amount)|((x&(UINT64_C(1)<<(width-1)))?(mask^(mask>>amount)):0);
    case 3:return ((x>>amount)|(x<<(width-amount)))&mask;
    default:abort();
    }
}
static inline uint64_t aot_logical(GuestContext*c,uint64_t result,unsigned width,int flags) {
    result&=width==32?UINT32_MAX:UINT64_MAX;
    if(flags){c->n=(result>>(width-1))!=0;c->z=result==0;c->c=0;c->v=0;}
    return result;
}
static inline uint64_t aot_div(uint64_t a,uint64_t b,unsigned width,int is_signed) {
    const uint64_t mask=width==32?UINT32_MAX:UINT64_MAX,sign=UINT64_C(1)<<(width-1);
    a&=mask;b&=mask;
    if(!b)return 0;
    if(!is_signed)return a/b;
    const int na=(a&sign)!=0,nb=(b&sign)!=0;
    const uint64_t q=(na?(-a&mask):a)/(nb?(-b&mask):b);
    return ((na!=nb)?-q:q)&mask;
}
static inline int aot_cond(const GuestContext*c,unsigned cond) {
    int yes;
    switch(cond>>1){
    case 0:yes=c->z;break;case 1:yes=c->c;break;
    case 2:yes=c->n;break;case 3:yes=c->v;break;
    case 4:yes=c->c&&!c->z;break;case 5:yes=c->n==c->v;break;
    case 6:yes=!c->z&&c->n==c->v;break;default:return 1;
    }
    return (cond&1)?!yes:yes;
}
static inline uint64_t aot_load(GuestContext*c,uint64_t addr,unsigned size) {
    if(c->host_mem){
        const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
        if(!h->load)abort();
        return h->load(h->user,addr,size);
    }
    if(!c->mem||addr<c->mem_base_vaddr||size>c->mem_size||addr-c->mem_base_vaddr>c->mem_size-size){c->halted=2;return 0;}
    uint64_t value=0;
    memcpy(&value,c->mem+(addr-c->mem_base_vaddr),size);
    return value;
}
static inline void aot_store(GuestContext*c,uint64_t addr,unsigned size,uint64_t value) {
    if(c->host_mem){
        const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
        if(!h->store)abort();
        h->store(h->user,addr,size,value);return;
    }
    if(!c->mem||addr<c->mem_base_vaddr||size>c->mem_size||addr-c->mem_base_vaddr>c->mem_size-size){c->halted=2;return;}
    memcpy(c->mem+(addr-c->mem_base_vaddr),&value,size);
}
#endif
