/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef KART_AOT_CONTEXT_H
#define KART_AOT_CONTEXT_H
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include <xmmintrin.h>
#include <emmintrin.h>
#include <wmmintrin.h>
#include <nmmintrin.h>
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
    uint64_t (*excl_load)(void*,uint64_t,uint32_t);
    uint32_t (*excl_store)(void*,uint64_t,uint32_t,uint64_t);
    void (*clear_excl)(void*);
} HostMemoryPrefix;
_Static_assert(offsetof(HostMemoryPrefix,excl_load)==24,"ABI6 exclusive load");
_Static_assert(offsetof(HostMemoryPrefix,clear_excl)==40,"ABI6 exclusive clear");
_Static_assert(sizeof(GuestContext)==888,"ABI6 context size");
_Static_assert(offsetof(GuestContext,pc)==256,"ABI6 PC");
_Static_assert(offsetof(GuestContext,host_mem)==832,"ABI6 host memory");
_Static_assert(offsetof(GuestContext,chain_budget)==864,"ABI6 budget");
typedef void (*Block)(void*);
typedef uint64_t (*AotCntpctCallback)(void*);
/* Experimental coherent ordinary RAM model only. No production ABI change. */
typedef unsigned (*AotSystemCallback)(void*,unsigned,uint64_t);
static inline int aot_hosted_system(GuestContext*c,AotSystemCallback callback,unsigned op,uint64_t addr){
    if(!callback||!c->host_mem){c->halted=2;return 0;}
    void* user;memcpy(&user,c->host_mem,sizeof user);
    if(!callback(user,op,addr)||c->halted){if(!c->halted)c->halted=2;return 0;}
    return 1;
}
/* SE1: candidate-only negotiated native system/exception event ABI.
 * The host owns address translation, device ordering, cache invalidation
 * and exception queuing. It must not mutate the executing context or
 * revoke bindings while a native entry is active. No tail ABI access.
 * Return 1 only after retiring a system operation, 2 after accepting a
 * precise synchronous exception event, 0 on rejection. Undefined never
 * retires. Halt 5 is deliberately distinct from the legacy breakpoint (3).
 * Old engines must reject the feature bit, not call a candidate anyway. */
typedef unsigned (*AotSystemEventCallback)(void*,unsigned,uint64_t,uint32_t,uint64_t);
static inline int aot_candidate_event(GuestContext*c,AotSystemEventCallback callback,
                                     unsigned op,uint32_t word,uint64_t addr){
    if(!callback||!c->host_mem){c->halted=2;return 0;}
    void* user;memcpy(&user,c->host_mem,sizeof user);
    const unsigned result=callback(user,op,c->pc,word,addr);
    if(c->halted)return 0;
    if(result==2){c->halted=5;return 0;}
    if(result!=1||op==7){c->halted=2;return 0;}
    return 1;
}
/* SE1 alignment events must never retire, even if a host erroneously
 * returns success. Older hosts reject these additional operations safely. */
static inline void aot_alignment_event(GuestContext*c,AotSystemEventCallback callback,
                                       unsigned op,uint32_t word,uint64_t addr){
    if(aot_candidate_event(c,callback,op,word,addr))c->halted=2;
}
static inline int aot_read_cntpct(GuestContext*c,AotCntpctCallback read,uint64_t*out) {
    if(!read||!c->host_mem){c->halted=2;return 0;}
    // Only the existing prefix is read. The separately negotiated function
    // replaces any assumption about the presence of a trailing field.
    void* user;
    memcpy(&user,c->host_mem,sizeof user);
    *out=read(user);
    return !c->halted;
}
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
static inline uint64_t aot_extend(uint64_t x,unsigned bits,int sign) {
    if(bits==64)return x;
    const uint64_t mask=(UINT64_C(1)<<bits)-1,top=UINT64_C(1)<<(bits-1);
    x&=mask;return sign&& (x&top)?x|~mask:x;
}
/* Native high-half multiplication; signed correction uses only unsigned
 * arithmetic. GCC/Clang x86-64 lower the wide multiply to hardware MUL. */
static inline uint64_t aot_mulhi(uint64_t a,uint64_t b,int sign) {
#if defined(__SIZEOF_INT128__)
    uint64_t hi=(uint64_t)(((__uint128_t)a*b)>>64);
#else
    uint64_t a0=(uint32_t)a,a1=a>>32,b0=(uint32_t)b,b1=b>>32;
    uint64_t p=a0*b0,t=a1*b0+(p>>32),u=a0*b1+(uint32_t)t;
    uint64_t hi=a1*b1+(t>>32)+(u>>32);
#endif
    if(sign){if(a>>63)hi-=b;if(b>>63)hi-=a;}
    return hi;
}
static inline uint64_t aot_extreg(uint64_t x,unsigned option,unsigned shift) {
    return aot_extend(x,8u<<(option&3),option>=4)<<shift;
}
static inline uint64_t aot_carry(GuestContext*c,uint64_t a,uint64_t b,unsigned width,int sub,int flags) {
    const uint64_t mask=width==32?UINT32_MAX:UINT64_MAX,sign=UINT64_C(1)<<(width-1);
    a&=mask;b&=mask;if(sub)b^=mask;
    const uint64_t cin=c->c!=0,first=(a+b)&mask,result=(first+cin)&mask;
    if(flags){c->n=(result&sign)!=0;c->z=result==0;c->c=first<a||result<first;
              c->v=((~(a^b)&(a^result)&sign)!=0);}
    return result;
}
static inline uint64_t aot_unary(uint64_t x,unsigned width,unsigned kind) {
    uint64_t mask=width==32?UINT32_MAX:UINT64_MAX; x&=mask;
    if(kind==0){uint64_t y=0;for(unsigned i=0;i<width;++i)y|=((x>>i)&1)<<(width-1-i);return y;}
    if(kind>=1&&kind<=3){
        unsigned group=1u<<kind;uint64_t y=0;
        for(unsigned i=0;i<width/8;++i)y|=((x>>(8*i))&255)<<(8*((i/group)*group+group-1-i%group));
        return y&mask;
    }
    if(kind==5&&x&(UINT64_C(1)<<(width-1)))x=(~x)&mask;
    unsigned n=0;for(unsigned i=width;i>0&&!(x&(UINT64_C(1)<<(i-1)));--i)++n;
    return kind==5?n-1:n;
}
/* Integer-only SIMD operations use explicit byte lanes. The supported
 * host targets are little-endian x86-64; no FP state is approximated. */
static inline uint64_t aot_lane(const uint64_t v[2],unsigned bytes,unsigned index) {
    uint64_t x=0;memcpy(&x,(const uint8_t*)v+bytes*index,bytes);return x;
}
static inline void aot_set_lane(uint64_t v[2],unsigned bytes,unsigned index,uint64_t value) {
    memcpy((uint8_t*)v+bytes*index,&value,bytes);
}
/* Portable x86-64 SSE2 fast paths. The scalar implementations remain
 * available for differential A/B builds; no guest ISA decoding at runtime.
 * memcpy transfers avoid alias/alignment assumptions about GuestContext. */
#ifndef KART_AOT_SCALAR_VECTOR
static inline __m128i aot_vload(const uint64_t v[2]){
    __m128i x;memcpy(&x,v,16);return x;
}
static inline void aot_vwrite(uint64_t v[2],__m128i x,unsigned total){
    if(total==8)x=_mm_unpacklo_epi64(x,_mm_setzero_si128());
    memcpy(v,&x,16);
}
static inline __m128i aot_vadd(__m128i a,__m128i b,unsigned bytes){
    switch(bytes){case 1:return _mm_add_epi8(a,b);case 2:return _mm_add_epi16(a,b);
    case 4:return _mm_add_epi32(a,b);default:return _mm_add_epi64(a,b);}
}
static inline __m128i aot_vsub(__m128i a,__m128i b,unsigned bytes){
    switch(bytes){case 1:return _mm_sub_epi8(a,b);case 2:return _mm_sub_epi16(a,b);
    case 4:return _mm_sub_epi32(a,b);default:return _mm_sub_epi64(a,b);}
}
static inline __m128i aot_vmul(__m128i a,__m128i b,unsigned bytes){
    if(bytes==1){
        const __m128i mask=_mm_set1_epi16(255);
        const __m128i lo=_mm_and_si128(_mm_mullo_epi16(a,b),mask);
        const __m128i hi=_mm_slli_epi16(_mm_mullo_epi16(_mm_srli_epi16(a,8),_mm_srli_epi16(b,8)),8);
        return _mm_or_si128(lo,hi);
    }
    if(bytes==2)return _mm_mullo_epi16(a,b);
    const __m128i even=_mm_mul_epu32(a,b);
    const __m128i odd=_mm_mul_epu32(_mm_srli_epi64(a,32),_mm_srli_epi64(b,32));
    return _mm_unpacklo_epi32(_mm_shuffle_epi32(even,_MM_SHUFFLE(2,0,2,0)),
                             _mm_shuffle_epi32(odd,_MM_SHUFFLE(2,0,2,0)));
}
static inline __m128i aot_veq(__m128i a,__m128i b,unsigned bytes){
    return bytes==1?_mm_cmpeq_epi8(a,b):bytes==2?_mm_cmpeq_epi16(a,b):_mm_cmpeq_epi32(a,b);
}
static inline __m128i aot_vgt(__m128i a,__m128i b,unsigned bytes,int uns){
    if(uns){
        __m128i sign=bytes==1?_mm_set1_epi8(-128):bytes==2?_mm_set1_epi16(-32768):_mm_set1_epi32(INT32_MIN);
        a=_mm_xor_si128(a,sign);b=_mm_xor_si128(b,sign);
    }
    return bytes==1?_mm_cmpgt_epi8(a,b):bytes==2?_mm_cmpgt_epi16(a,b):_mm_cmpgt_epi32(a,b);
}
#endif
static inline void aot_vec_int(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,unsigned op) {
#ifndef KART_AOT_SCALAR_VECTOR
    if(op<2||bytes<8){
        __m128i a=aot_vload(c->vreg[rn]),b=aot_vload(c->vreg[rm]);
        aot_vwrite(c->vreg[rd],op==0?aot_vadd(a,b,bytes):op==1?aot_vsub(a,b,bytes):aot_vmul(a,b,bytes),total);return;
    }
#endif
    uint64_t result[2]={0,0};
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i),b=aot_lane(c->vreg[rm],bytes,i);
        aot_set_lane(result,bytes,i,op==0?a+b:op==1?a-b:a*b);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
#ifndef KART_AOT_SCALAR_SHIFT
/* SSE2 shifts with one vector count; n and lane width are AOT constants.
 * Rounded shifts add the discarded bit, not a possibly overflowing bias.
 * For 64-bit signed right shifts retain the portable scalar reference. */
static inline __m128i aot_shift_mask(unsigned bytes,uint64_t bits){
    if(bytes==2)return _mm_set1_epi16((short)bits);
    if(bytes==4)return _mm_set1_epi32((int)bits);
    return _mm_set_epi64x((long long)bits,(long long)bits);
}
static inline __m128i aot_shift_left(__m128i a,unsigned bytes,unsigned n){
    __m128i k=_mm_cvtsi32_si128((int)n);
    return bytes==2?_mm_sll_epi16(a,k):bytes==4?_mm_sll_epi32(a,k):_mm_sll_epi64(a,k);
}
static inline __m128i aot_shift_right(__m128i a,unsigned bytes,unsigned n,int sign){
    __m128i k=_mm_cvtsi32_si128((int)n);
    if(sign)return bytes==2?_mm_sra_epi16(a,k):_mm_sra_epi32(a,k);
    return bytes==2?_mm_srl_epi16(a,k):bytes==4?_mm_srl_epi32(a,k):_mm_srl_epi64(a,k);
}
static inline int aot_vec_shift_fast(GuestContext*c,unsigned rd,unsigned rn,unsigned total,unsigned bytes,unsigned n,unsigned op){
    const int sign=op==1||op==3||op==5||op==7;
    if(bytes==1||(sign&&bytes==8))return 0;
    __m128i a,d,v;memcpy(&a,c->vreg[rn],16);memcpy(&d,c->vreg[rd],16);
    const unsigned bits=bytes*8;
    const uint64_t mask=UINT64_MAX>>(64-bits);
    if(op==0||op==9){
        v=aot_shift_left(a,bytes,n);
        if(op==9)v=_mm_or_si128(v,_mm_and_si128(d,aot_shift_mask(bytes,(UINT64_C(1)<<n)-1)));
    }else if(op==10){
        const uint64_t low=n==bits?0:mask>>n;
        v=_mm_or_si128(aot_shift_right(a,bytes,n,0),_mm_and_si128(d,aot_shift_mask(bytes,mask^low)));
    }else{
        v=aot_shift_right(a,bytes,n,sign);
        if(op==3||op==4||op==7||op==8){
            __m128i bit=_mm_and_si128(aot_shift_right(a,bytes,n-1,0),aot_shift_mask(bytes,1));
            v=bytes==2?_mm_add_epi16(v,bit):bytes==4?_mm_add_epi32(v,bit):_mm_add_epi64(v,bit);
        }
        if(op>=5)v=bytes==2?_mm_add_epi16(v,d):bytes==4?_mm_add_epi32(v,d):_mm_add_epi64(v,d);
    }
    if(total==8)v=_mm_unpacklo_epi64(v,_mm_setzero_si128());
    memcpy(c->vreg[rd],&v,16);return 1;
}
#endif
/* Immediate vector shifts. Rounded right shift uses the discarded top
 * bit instead of adding a rounding bias that might overflow a 64-bit lane.
 * Arithmetic shifts use explicit sign fill; shifts by the full width
 * never evaluate a C shift with count >= 64. */
static inline void aot_vec_shift_imm(GuestContext*c,unsigned rd,unsigned rn,unsigned total,unsigned bytes,unsigned n,unsigned op) {
#ifndef KART_AOT_SCALAR_SHIFT
    if(aot_vec_shift_fast(c,rd,rn,total,bytes,n,op))return;
#endif
    uint64_t result[2]={0,0};
    const unsigned bits=bytes*8;
    const uint64_t mask=UINT64_MAX>>(64-bits),sign=UINT64_C(1)<<(bits-1);
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i),d=aot_lane(c->vreg[rd],bytes,i),v=0;
        if(op==0||op==9){
            v=(a<<n)&mask;
            if(op==9)v|=d&((UINT64_C(1)<<n)-1);
        }else if(op==10){
            uint64_t low=n==bits?0:mask>>n;
            v=(d&(mask^low))|(n==bits?0:a>>n);
        }else{
            const int signed_shift=(op==1||op==3||op==5||op==7);
            const int rounded=(op==3||op==4||op==7||op==8);
            const int accumulate=op>=5;
            const int negative=signed_shift&&(a&sign);
            if(n==bits)v=negative?mask:0;
            else {v=a>>n;if(negative)v|=mask^(mask>>n);}
            if(rounded)v+=(a>>(n-1))&1;
            if(accumulate)v+=d;
        }
        aot_set_lane(result,bytes,i,v&mask);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
/* Integer multiply-accumulate. Widening *2 reads the upper source halves,
 * while all widening forms accumulate into the full destination vector. */
static inline void aot_vec_mac(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned bytes,int upper,unsigned op) {
#ifndef KART_AOT_SCALAR_VECTOR
    if(op<2&&bytes<=4){
        __m128i a=aot_vload(c->vreg[rn]),b=aot_vload(c->vreg[rm]),d=aot_vload(c->vreg[rd]);
        __m128i product=aot_vmul(a,b,bytes);
        aot_vwrite(c->vreg[rd],op==0?aot_vadd(d,product,bytes):aot_vsub(d,product,bytes),upper?16:8);return;
    }
#endif
    uint64_t result[2]={0,0};
    const int wide=op>=2;
    const unsigned count=(wide?8:(upper?16:8))/bytes;
    const unsigned dest_bytes=wide?bytes*2:bytes;
    const uint64_t sign=UINT64_C(1)<<(bytes*8-1);
    for(unsigned i=0;i<count;++i){
        unsigned j=i+(wide&&upper?count:0);
        uint64_t a=aot_lane(c->vreg[rn],bytes,j),b=aot_lane(c->vreg[rm],bytes,j);
        uint64_t d=aot_lane(c->vreg[rd],dest_bytes,i);
        if(wide&&!(op&1)){a=(a^sign)-sign;b=(b^sign)-sign;}
        uint64_t product=a*b;
        aot_set_lane(result,dest_bytes,i,(op==1||op>=4)?d-product:d+product);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
/* The selected 32-bit lane is read before any write, including aliases.
 * MUL truncates modulo 2^32; SMLAL/2 accumulates signed products modulo 2^64. */
static inline void aot_vec_mul_element_s(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,
                                         unsigned index,int q,int accumulate) {
    const uint32_t b=(uint32_t)aot_lane(c->vreg[rm],4,index);
    uint64_t result[2]={0,0};
    if(accumulate){
        const uint64_t y=aot_extend(b,32,1);
        for(unsigned i=0;i<2;++i){
            const uint64_t x=aot_extend(aot_lane(c->vreg[rn],4,i+(q?2:0)),32,1);
            result[i]=c->vreg[rd][i]+x*y;
        }
    }else{
#ifndef KART_AOT_SCALAR_VECTOR
        const __m128i x=aot_vload(c->vreg[rn]),y=_mm_set1_epi32((int32_t)b);
        aot_vwrite(c->vreg[rd],aot_vmul(x,y,4),q?16:8);
        return;
#else
        for(unsigned i=0;i<(q?4u:2u);++i)
            aot_set_lane(result,4,i,aot_lane(c->vreg[rn],4,i)*b);
#endif
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
static inline uint64_t aot_pair_value(uint64_t a,uint64_t b,unsigned bytes,unsigned op) {
    if(!op)return a+b;
    const uint64_t sign=op<=2?UINT64_C(1)<<(bytes*8-1):0;
    const int less=(a^sign)<(b^sign);
    return (op==2||op==4)?(less?a:b):(less?b:a);
}
static inline void aot_vec_pair(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,unsigned op) {
    uint64_t result[2]={0,0};
    const unsigned half=total/(2*bytes);
    for(unsigned i=0;i<2*half;++i){
        unsigned r=i<half?rn:rm,j=(i%half)*2;
        aot_set_lane(result,bytes,i,aot_pair_value(aot_lane(c->vreg[r],bytes,j),
            aot_lane(c->vreg[r],bytes,j+1),bytes,op));
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
static inline void aot_vec_across(GuestContext*c,unsigned rd,unsigned rn,unsigned total,unsigned bytes,unsigned op) {
    uint64_t value=0,result[2]={0,0};
    const unsigned count=total/bytes;
    const uint64_t sign=UINT64_C(1)<<(bytes*8-1);
    for(unsigned i=0;i<count;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i);
        if(op>=5)value+=op==5?(a^sign)-sign:a;
        else if(!op)value+=a;
        else value=i?aot_pair_value(value,a,bytes,op):a;
    }
    aot_set_lane(result,op>=5?2*bytes:bytes,0,value);
    memcpy(c->vreg[rd],result,sizeof result);
}
/* Widen from either 64-bit half; narrowing *2 preserves the destination's
 * low 64 bits. Local result storage permits source/destination overlap. */
static inline void aot_vec_widen(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned bytes,int upper,unsigned op) {
    uint64_t result[2]={0,0};
    const unsigned count=8/bytes,bits=bytes*8;
    const uint64_t sign=UINT64_C(1)<<(bits-1);
    for(unsigned i=0;i<count;++i){
        unsigned j=i+(upper?count:0);
        uint64_t a=aot_lane(c->vreg[rn],bytes,j),b=aot_lane(c->vreg[rm],bytes,j);
        if(!(op&1)){a=(a^sign)-sign;b=(b^sign)-sign;}
        uint64_t v=op<2?a+b:op<4?a-b:a*b;
        aot_set_lane(result,bytes*2,i,v);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
/* Widen lanes before shifting; an upper-half source still writes all 128 bits. */
static inline void aot_vec_widen_shift(GuestContext*c,unsigned rd,unsigned rn,
                                       unsigned bytes,unsigned shift,int upper,int sign_extend) {
#ifndef KART_AOT_SCALAR_VECTOR
    const __m128i a=aot_vload(c->vreg[rn]),zero=_mm_setzero_si128();
    __m128i sign,v;
    if(bytes==1){
        sign=sign_extend?_mm_cmpgt_epi8(zero,a):zero;
        v=_mm_slli_epi16(upper?_mm_unpackhi_epi8(a,sign):_mm_unpacklo_epi8(a,sign),shift);
    }else if(bytes==2){
        sign=sign_extend?_mm_srai_epi16(a,15):zero;
        v=_mm_slli_epi32(upper?_mm_unpackhi_epi16(a,sign):_mm_unpacklo_epi16(a,sign),shift);
    }else{
        sign=sign_extend?_mm_srai_epi32(a,31):zero;
        v=_mm_slli_epi64(upper?_mm_unpackhi_epi32(a,sign):_mm_unpacklo_epi32(a,sign),shift);
    }
    aot_vwrite(c->vreg[rd],v,16);
#else
    uint64_t result[2]={0,0};
    const unsigned count=8/bytes;
    for(unsigned i=0;i<count;++i){
        const uint64_t a=aot_lane(c->vreg[rn],bytes,i+(upper?count:0));
        aot_set_lane(result,2*bytes,i,aot_extend(a,bytes*8,sign_extend)<<shift);
    }
    memcpy(c->vreg[rd],result,sizeof result);
#endif
}
/* SHRN truncates, never saturates. Range-limit before using SSE2 pack. */
static inline void aot_vec_narrow_shift(GuestContext*c,unsigned rd,unsigned rn,
                                        unsigned bytes,unsigned shift,int upper) {
#ifndef KART_AOT_SCALAR_VECTOR
    const __m128i a=aot_vload(c->vreg[rn]);
    __m128i v;
    if(bytes==1){
        const __m128i low=_mm_and_si128(_mm_srli_epi16(a,shift),_mm_set1_epi16(255));
        v=_mm_packus_epi16(low,low);
    }else if(bytes==2){
        const __m128i shifted=_mm_srli_epi32(a,shift);
        /* Sign-extend the truncated 16 bits so PACKSSDW changes no values. */
        const __m128i low=_mm_srai_epi32(_mm_slli_epi32(shifted,16),16);
        v=_mm_packs_epi32(low,low);
    }else{
        v=_mm_shuffle_epi32(_mm_srli_epi64(a,shift),_MM_SHUFFLE(2,0,2,0));
    }
    if(upper)v=_mm_unpacklo_epi64(aot_vload(c->vreg[rd]),v);
    aot_vwrite(c->vreg[rd],v,upper?16:8);
#else
    uint64_t result[2]={upper?c->vreg[rd][0]:0,0};
    const unsigned count=8/bytes;
    for(unsigned i=0;i<count;++i){
        const uint64_t a=aot_lane(c->vreg[rn],2*bytes,i);
        aot_set_lane(result,bytes,i+(upper?count:0),a>>shift);
    }
    memcpy(c->vreg[rd],result,sizeof result);
#endif
}
/* Signed rounded saturating shift and narrow. Compute the quotient and
 * rounding bit separately: x + (1 << (shift-1)) could overflow a 64-bit lane. */
static inline void aot_vec_sat_round_narrow(GuestContext*c,unsigned rd,unsigned rn,
                                            unsigned bytes,unsigned shift,int upper) {
#ifndef KART_AOT_SCALAR_VECTOR
    if(bytes<=2){
        const __m128i a=aot_vload(c->vreg[rn]);
        __m128i v,clipped;
        if(bytes==1){
            const __m128i bit=_mm_and_si128(_mm_srli_epi16(a,shift-1),_mm_set1_epi16(1));
            const __m128i q=_mm_add_epi16(_mm_srai_epi16(a,shift),bit);
            clipped=_mm_or_si128(_mm_cmpgt_epi16(q,_mm_set1_epi16(127)),
                                  _mm_cmpgt_epi16(_mm_set1_epi16(-128),q));
            v=_mm_packs_epi16(q,q);
        }else{
            const __m128i bit=_mm_and_si128(_mm_srli_epi32(a,shift-1),_mm_set1_epi32(1));
            const __m128i q=_mm_add_epi32(_mm_srai_epi32(a,shift),bit);
            clipped=_mm_or_si128(_mm_cmpgt_epi32(q,_mm_set1_epi32(32767)),
                                  _mm_cmpgt_epi32(_mm_set1_epi32(-32768),q));
            v=_mm_packs_epi32(q,q);
        }
        if(upper)v=_mm_unpacklo_epi64(aot_vload(c->vreg[rd]),v);
        aot_vwrite(c->vreg[rd],v,upper?16:8);
        if(_mm_movemask_epi8(clipped))c->fpsr|=UINT64_C(1)<<27;
        return;
    }
#endif
    uint64_t result[2]={upper?c->vreg[rd][0]:0,0};
    const unsigned count=8/bytes,bits=bytes*8;
    const uint64_t sign=UINT64_C(1)<<(bits-1),order=UINT64_C(1)<<63;
    int qc=0;
    for(unsigned i=0;i<count;++i){
        const uint64_t a=aot_lane(c->vreg[rn],2*bytes,i);
        uint64_t v=aot_shift(aot_extend(a,2*bits,1),64,2,shift)+((a>>(shift-1))&1);
        if((v^order)<((UINT64_C(0)-sign)^order)){v=sign;qc=1;}
        else if((v^order)>((sign-1)^order)){v=sign-1;qc=1;}
        aot_set_lane(result,bytes,i+(upper?count:0),v);
    }
    memcpy(c->vreg[rd],result,sizeof result);
    if(qc)c->fpsr|=UINT64_C(1)<<27;
}
static inline void aot_vec_narrow(GuestContext*c,unsigned rd,unsigned rn,unsigned bytes,int upper,unsigned op) {
    uint64_t result[2]={upper?c->vreg[rd][0]:0,0};
    const unsigned count=8/bytes,bits=bytes*8;
    const uint64_t mask=UINT64_MAX>>(64-bits),sign=UINT64_C(1)<<(bits-1);
    const uint64_t wide_mask=UINT64_MAX>>(64-2*bits),wide_sign=UINT64_C(1)<<(2*bits-1);
    int qc=0;
    for(unsigned i=0;i<count;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes*2,i),v=a;
        if(op==1){
            if(a&wide_sign){if(a<(wide_mask^(sign-1))){v=sign;qc=1;}}
            else if(a>sign-1){v=sign-1;qc=1;}
        }else if(op==2){if(a>mask){v=mask;qc=1;}}
        else if(op==3){
            if(a&wide_sign){v=0;qc=1;}
            else if(a>mask){v=mask;qc=1;}
        }
        aot_set_lane(result,bytes,i+(upper?count:0),v&mask);
    }
    memcpy(c->vreg[rd],result,sizeof result);
    if(qc)c->fpsr|=UINT64_C(1)<<27;
}
/* Saturating vector arithmetic: no signed overflow or wide integer
 * extension. QC (FPSR bit 27) is sticky if any active lane saturates. */
static inline void aot_vec_sat(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,unsigned op) {
#ifndef KART_AOT_SCALAR_VECTOR
    if(bytes<=2){
        __m128i a=aot_vload(c->vreg[rn]),b=aot_vload(c->vreg[rm]),v;
        if(bytes==1){
            v=op==0?_mm_adds_epi8(a,b):op==1?_mm_adds_epu8(a,b):op==2?_mm_subs_epi8(a,b):_mm_subs_epu8(a,b);
        }else{
            v=op==0?_mm_adds_epi16(a,b):op==1?_mm_adds_epu16(a,b):op==2?_mm_subs_epi16(a,b):_mm_subs_epu16(a,b);
        }
        __m128i wrap=op<2?aot_vadd(a,b,bytes):aot_vsub(a,b,bytes);
        const unsigned active=(1u<<total)-1;
        if(((unsigned)_mm_movemask_epi8(_mm_cmpeq_epi8(wrap,v))&active)!=active)c->fpsr|=UINT64_C(1)<<27;
        aot_vwrite(c->vreg[rd],v,total);return;
    }
#endif
    uint64_t result[2]={0,0};
    const unsigned bits=bytes*8;
    const uint64_t mask=UINT64_MAX>>(64-bits),sign=UINT64_C(1)<<(bits-1);
    int qc=0;
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i),b=aot_lane(c->vreg[rm],bytes,i);
        uint64_t v=(op>=2?a-b:a+b)&mask;
        if(op&1){
            if(op>=2?a<b:v<a){qc=1;v=op>=2?0:mask;}
        }else{
            uint64_t overflow=(op>=2?(a^b):~(a^b))&(a^v)&sign;
            if(overflow){qc=1;v=(a&sign)?sign:sign-1;}
        }
        aot_set_lane(result,bytes,i,v);
    }
    memcpy(c->vreg[rd],result,sizeof result);
    if(qc)c->fpsr|=UINT64_C(1)<<27;
}
/* SSHL/USHL use only the low byte of each shift-count lane, interpreted
 * as signed. Overshifts are defined explicitly, including -128 and 64. */
static inline void aot_vec_shift(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,int is_signed) {
    uint64_t result[2]={0,0};
    const unsigned bits=bytes*8;
    const uint64_t mask=UINT64_MAX>>(64-bits),sign=UINT64_C(1)<<(bits-1);
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i),b=aot_lane(c->vreg[rm],bytes,i);
        int shift=(int)(b&127)-(int)(b&128);
        uint64_t v=0;
        if(shift>=0){if((unsigned)shift<bits)v=(a<<(unsigned)shift)&mask;}
        else{
            const unsigned n=(unsigned)-shift;
            const int neg=is_signed&&(a&sign);
            if(n>=bits)v=neg?mask:0;
            else{v=a>>n;if(neg)v|=mask^(mask>>n);}
        }
        aot_set_lane(result,bytes,i,v);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
/* Lane operations use unsigned arithmetic to preserve wrapping ABS/NEG,
 * including the minimum signed value. All inputs are read before commit. */
static inline void aot_vec_minmax(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,unsigned op) {
#ifndef KART_AOT_SCALAR_VECTOR
    if(bytes<=4){
        __m128i a=aot_vload(c->vreg[rn]),b=aot_vload(c->vreg[rm]);
        __m128i gt=aot_vgt(a,b,bytes,op>=2);
        if(op&1)gt=_mm_xor_si128(gt,_mm_set1_epi32(-1));
        aot_vwrite(c->vreg[rd],_mm_or_si128(_mm_and_si128(gt,a),_mm_andnot_si128(gt,b)),total);return;
    }
#endif
    uint64_t result[2]={0,0};
    const uint64_t sign=op<2?UINT64_C(1)<<(bytes*8-1):0;
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i),b=aot_lane(c->vreg[rm],bytes,i);
        int less=(a^sign)<(b^sign);
        aot_set_lane(result,bytes,i,(op&1)?(less?a:b):(less?b:a));
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
static inline void aot_vec_unary(GuestContext*c,unsigned rd,unsigned rn,unsigned total,unsigned bytes,unsigned op) {
    uint64_t result[2]={0,0};
    const unsigned bits=bytes*8;
    const uint64_t sign=UINT64_C(1)<<(bits-1);
    const uint64_t mask=UINT64_MAX>>(64-bits);
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i),v;
        if(op==0)v=(a&sign)?UINT64_C(0)-a:a;
        else if(op==1)v=UINT64_C(0)-a;
        else if(op==2)v=(unsigned)__builtin_popcountll(a);
        else if(op==3)v=~a;
        else {
            if(op==5&&(a&sign))a^=mask;
            v=a?(unsigned)__builtin_clzll(a)-(64-bits):bits;
            if(op==5)--v;
        }
        aot_set_lane(result,bytes,i,v);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
static inline void aot_vec_compare_values(GuestContext*c,unsigned rd,const uint64_t *lhs,
                                          const uint64_t *rhs,unsigned total,unsigned bytes,unsigned op) {
#ifndef KART_AOT_SCALAR_VECTOR
    if(bytes<=4){
        __m128i a=aot_vload(lhs),b=aot_vload(rhs),v;
        if(op==0)v=aot_veq(a,b,bytes);
        else if(op==5)v=_mm_xor_si128(aot_veq(_mm_and_si128(a,b),_mm_setzero_si128(),bytes),_mm_set1_epi32(-1));
        else if(op==1||op==3)v=aot_vgt(a,b,bytes,op==3);
        else v=_mm_xor_si128(aot_vgt(b,a,bytes,op==4),_mm_set1_epi32(-1));
        aot_vwrite(c->vreg[rd],v,total);return;
    }
#endif
    uint64_t result[2]={0,0};
    const uint64_t sign=UINT64_C(1)<<(bytes*8-1);
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(lhs,bytes,i),b=aot_lane(rhs,bytes,i);
        /* Sign-bit bias orders two's complement values without signed casts. */
        int yes=op==0?a==b:op==1?(a^sign)>(b^sign):op==2?(a^sign)>=(b^sign):
                op==3?a>b:op==4?a>=b:(a&b)!=0;
        aot_set_lane(result,bytes,i,yes?UINT64_MAX:0);
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
static inline void aot_vec_compare(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,unsigned op) {
    aot_vec_compare_values(c,rd,c->vreg[rn],c->vreg[rm],total,bytes,op);
}
static inline void aot_vec_compare_zero(GuestContext*c,unsigned rd,unsigned rn,unsigned total,unsigned bytes,
                                        unsigned op,int reverse) {
    const uint64_t zero[2]={0,0};
    const uint64_t *src=c->vreg[rn];
    aot_vec_compare_values(c,rd,reverse?zero:src,reverse?src:zero,total,bytes,op);
}
/* TBL/TBX index bytes address 16-byte source registers, wrapping V31 to V0.
 * Snapshot all inputs before committing the destination. */
static inline void aot_vec_table(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned count,int extend){
    uint8_t table[64],indices[16],result[16]={0};
    for(unsigned j=0;j<count;++j)memcpy(table+16*j,c->vreg[(rn+j)&31],16);
    memcpy(indices,c->vreg[rm],16);
    if(extend)memcpy(result,c->vreg[rd],total);
    for(unsigned i=0;i<total;++i){
        unsigned k=indices[i];
        if(k<16*count)result[i]=table[k];
    }
    memcpy(c->vreg[rd],result,16);
}
static inline void aot_vec_extract(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned offset) {
#ifndef KART_AOT_SCALAR_PERMUTE
    /* Two contiguous copies replace the byte-at-a-time loop. At each AOT
     * instruction both sizes are constants; no dynamic shuffle decoding. */
    uint64_t result[2]={0,0};
    memcpy(result,(const uint8_t*)c->vreg[rn]+offset,total-offset);
    memcpy((uint8_t*)result+total-offset,c->vreg[rm],offset);
    memcpy(c->vreg[rd],result,16);return;
#else
    uint64_t result[2]={0,0};
    for(unsigned i=0;i<total;++i){
        unsigned j=i+offset;
        aot_set_lane(result,1,i,aot_lane(c->vreg[j<total?rn:rm],1,j%total));
    }
    memcpy(c->vreg[rd],result,sizeof result);
#endif
}
#ifndef KART_AOT_SCALAR_PERMUTE
static inline __m128i aot_perm_load(const uint64_t v[2]){
    __m128i a;memcpy(&a,v,16);return a;
}
static inline __m128i aot_perm_unpack(__m128i a,__m128i b,unsigned bytes,int high){
    switch(bytes){
    case 1:return high?_mm_unpackhi_epi8(a,b):_mm_unpacklo_epi8(a,b);
    case 2:return high?_mm_unpackhi_epi16(a,b):_mm_unpacklo_epi16(a,b);
    case 4:return high?_mm_unpackhi_epi32(a,b):_mm_unpacklo_epi32(a,b);
    default:return high?_mm_unpackhi_epi64(a,b):_mm_unpacklo_epi64(a,b);
    }
}
/* Gather alternating lanes from a and b. Byte/halfword packing is exact:
 * mask or shift first; for halfwords use sign bias around signed saturation.
 * D vectors have only four/eight active bytes before the final gather. */
static inline __m128i aot_perm_unzip(__m128i a,__m128i b,unsigned bytes,unsigned total,unsigned part){
    if(bytes==1){
        const __m128i mask=_mm_set1_epi16(255);
        a=part?_mm_srli_epi16(a,8):_mm_and_si128(a,mask);
        b=part?_mm_srli_epi16(b,8):_mm_and_si128(b,mask);
        if(total==8)a=_mm_unpacklo_epi64(a,b);
        return _mm_packus_epi16(a,b);
    }
    if(bytes==2){
        const __m128i mask=_mm_set1_epi32(65535),bias=_mm_set1_epi32(32768);
        a=part?_mm_srli_epi32(a,16):_mm_and_si128(a,mask);
        b=part?_mm_srli_epi32(b,16):_mm_and_si128(b,mask);
        if(total==8)a=_mm_unpacklo_epi64(a,b);
        return _mm_xor_si128(_mm_packs_epi32(_mm_sub_epi32(a,bias),_mm_sub_epi32(b,bias)),
                             _mm_set1_epi16(-32768));
    }
    if(bytes==4){
        a=part?_mm_shuffle_epi32(a,_MM_SHUFFLE(3,1,3,1)):_mm_shuffle_epi32(a,_MM_SHUFFLE(2,0,2,0));
        b=part?_mm_shuffle_epi32(b,_MM_SHUFFLE(3,1,3,1)):_mm_shuffle_epi32(b,_MM_SHUFFLE(2,0,2,0));
        return total==8?_mm_unpacklo_epi32(a,b):_mm_unpacklo_epi64(a,b);
    }
    return aot_perm_unpack(a,b,8,part);
}
#endif
static inline void aot_vec_permute(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned bytes,unsigned op) {
#ifndef KART_AOT_SCALAR_PERMUTE
    __m128i a=aot_perm_load(c->vreg[rn]),b=aot_perm_load(c->vreg[rm]),v;
    const unsigned part=op&1;
    if(op<2){
        if(total==8&&part){a=_mm_srli_si128(a,4);b=_mm_srli_si128(b,4);}
        v=aot_perm_unpack(a,b,bytes,total==16&&part);
    }else if(op<4){
        v=aot_perm_unzip(a,b,bytes,total,part);
    }else{
        /* TRN interleaves even or odd lanes without cross-group movement. */
        if(bytes==1){
            a=part?_mm_srli_epi16(a,8):a;
            b=part?_mm_slli_epi16(_mm_srli_epi16(b,8),8):_mm_slli_epi16(b,8);
            v=_mm_or_si128(_mm_and_si128(a,_mm_set1_epi16(255)),_mm_and_si128(b,_mm_set1_epi16(-256)));
        }else if(bytes==2){
            a=part?_mm_srli_epi32(a,16):a;
            b=part?_mm_slli_epi32(_mm_srli_epi32(b,16),16):_mm_slli_epi32(b,16);
            v=_mm_or_si128(_mm_and_si128(a,_mm_set1_epi32(65535)),_mm_and_si128(b,_mm_set1_epi32(-65536)));
        }else if(bytes==4){
            a=part?_mm_srli_epi64(a,32):a;
            b=part?_mm_slli_epi64(_mm_srli_epi64(b,32),32):_mm_slli_epi64(b,32);
            v=_mm_or_si128(_mm_and_si128(a,_mm_set_epi32(0,-1,0,-1)),_mm_and_si128(b,_mm_set_epi32(-1,0,-1,0)));
        }else v=aot_perm_unpack(a,b,8,part);
    }
    if(total==8)v=_mm_unpacklo_epi64(v,_mm_setzero_si128());
    memcpy(c->vreg[rd],&v,16);return;
#else
    uint64_t result[2]={0,0};
    const unsigned count=total/bytes,half=count/2,part=op&1;
    for(unsigned i=0;i<count;++i){
        unsigned reg,index;
        if(op<2){reg=(i&1)?rm:rn;index=i/2+part*half;}
        else if(op<4){reg=i<half?rn:rm;index=2*(i%half)+part;}
        else{reg=(i&1)?rm:rn;index=(i&~1u)+part;}
        aot_set_lane(result,bytes,i,aot_lane(c->vreg[reg],bytes,index));
    }
    memcpy(c->vreg[rd],result,sizeof result);
#endif
}
static inline void aot_vec_reverse(GuestContext*c,unsigned rd,unsigned rn,unsigned total,
                                   unsigned group,unsigned lane) {
    // Reverse element indices by flipping their group-relative bits.
    // All swaps stay inside a 64-bit half; the AOT constants eliminate
    // unused stages and allow native byte-swap/rotate/shuffle lowering.
    const unsigned perm=group-lane;
    for(unsigned i=0;i<total/8;++i){
        uint64_t x=c->vreg[rn][i];
        if(perm&1)x=((x&UINT64_C(0x00ff00ff00ff00ff))<<8)|((x>>8)&UINT64_C(0x00ff00ff00ff00ff));
        if(perm&2)x=((x&UINT64_C(0x0000ffff0000ffff))<<16)|((x>>16)&UINT64_C(0x0000ffff0000ffff));
        if(perm&4)x=(x<<32)|(x>>32);
        c->vreg[rd][i]=x;
    }
    if(total==8)c->vreg[rd][1]=0;
}
static inline void aot_vec_logical(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned total,unsigned op) {
    uint64_t result[2]={0,0};
    for(unsigned i=0;i<total/8;++i){
        uint64_t a=c->vreg[rn][i],b=c->vreg[rm][i];
        const uint64_t d=c->vreg[rd][i];
        // AOT supplies a constant operation. The select/insert forms read
        // the old destination before any commit, even when inputs alias it.
        result[i]=op==0?a&b:op==1?a|b:op==2?a^b:op==3?a&~b:
                  op==4?b^((a^b)&d):d^((a^d)&(op==5?b:~b));
    }
    memcpy(c->vreg[rd],result,sizeof result);
}
/* 64-bit polynomial multiplication over GF(2), without reduction. */
#if !defined(KART_AOT_DISABLE_PCLMUL)
__attribute__((target("pclmul")))
static inline __m128i aot_pmull_native(uint64_t a,uint64_t b) {
    __m128i x,y;
    const uint64_t xa[2]={a,0},ya[2]={b,0};
    memcpy(&x,xa,sizeof x);
    memcpy(&y,ya,sizeof y);
    return _mm_clmulepi64_si128(x,y,0);
}
#endif
static inline void aot_vec_pmull(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned lane) {
    uint64_t a=c->vreg[rn][lane],b=c->vreg[rm][lane];
#if !defined(KART_AOT_DISABLE_PCLMUL)
    if(__builtin_cpu_supports("pclmul")){
        const __m128i product=aot_pmull_native(a,b);
        memcpy(c->vreg[rd],&product,sizeof product);
        return;
    }
#endif
    uint64_t lo=0,hi=0,upper=0;
    for(unsigned i=0;i<64;++i){
        const uint64_t mask=UINT64_C(0)-(b&1);
        lo^=a&mask;
        hi^=upper&mask;
        upper=(upper<<1)|(a>>63);
        a<<=1;
        b>>=1;
    }
    c->vreg[rd][0]=lo;
    c->vreg[rd][1]=hi;
}

/* A64 CRC consumes the low bits first with no implicit seed/final XOR.
 * SSE4.2 implements only Castagnoli, never the IEEE polynomial. */
#if !defined(KART_AOT_DISABLE_SSE42_CRC)
__attribute__((target("sse4.2")))
static inline uint32_t aot_crc32c_native(uint32_t seed,uint64_t data,unsigned bytes) {
    switch(bytes){
        case 1:return _mm_crc32_u8(seed,(uint8_t)data);
        case 2:return _mm_crc32_u16(seed,(uint16_t)data);
        case 4:return _mm_crc32_u32(seed,(uint32_t)data);
        default:return (uint32_t)_mm_crc32_u64(seed,data);
    }
}
#endif
static inline uint32_t aot_crc32(uint32_t seed,uint64_t data,unsigned bytes,int castagnoli) {
#if !defined(KART_AOT_DISABLE_SSE42_CRC)
    if(castagnoli&&__builtin_cpu_supports("sse4.2"))
        return aot_crc32c_native(seed,data,bytes);
#endif
    const uint32_t poly=castagnoli?UINT32_C(0x82f63b78):UINT32_C(0xedb88320);
    for(unsigned i=0;i<8*bytes;++i){
        const uint32_t bit=(seed^(uint32_t)data)&1u;
        seed=(seed>>1)^(poly&(0u-bit));
        data>>=1;
    }
    return seed;
}

/* Advanced SIMD AES transforms. The baseline fallback has fixed loops
 * and no state- or key-indexed tables. The accelerated functions require
 * AES-NI but do not raise the generated module's x86-64 ISA baseline. */
static inline uint8_t aot_aes_xtime(uint8_t x) {
    return (uint8_t)(((unsigned)x<<1)^(0x1b&(0u-((unsigned)x>>7))));
}
static inline uint8_t aot_aes_mul(uint8_t x,uint8_t y) {
    uint8_t product=0;
    for(unsigned i=0;i<8;++i){
        product^=x&(uint8_t)(0u-(y&1u));
        x=aot_aes_xtime(x);
        y>>=1;
    }
    return product;
}
static inline uint8_t aot_aes_inverse(uint8_t x) {
    // Successive exponents 1,3,7,...,127, then square to get x^254.
    uint8_t t=x;
    for(unsigned i=0;i<6;++i)t=aot_aes_mul(aot_aes_mul(t,t),x);
    return aot_aes_mul(t,t);
}
static inline uint8_t aot_aes_rotl(uint8_t x,unsigned n) {
    return (uint8_t)(((unsigned)x<<n)|(x>>(8-n)));
}
static inline uint8_t aot_aes_sub(uint8_t x,int inverse) {
    if(inverse)return aot_aes_inverse(aot_aes_rotl(x,1)^aot_aes_rotl(x,3)^aot_aes_rotl(x,6)^0x05);
    x=aot_aes_inverse(x);
    return (uint8_t)(x^aot_aes_rotl(x,1)^aot_aes_rotl(x,2)^aot_aes_rotl(x,3)^aot_aes_rotl(x,4)^0x63);
}
static inline void aot_aes_mix(uint8_t out[16],const uint8_t src[16],int inverse) {
    for(unsigned i=0;i<16;i+=4){
        uint8_t a=src[i],b=src[i+1],c=src[i+2],d=src[i+3];
        if(inverse){
            const uint8_t u=aot_aes_xtime(aot_aes_xtime(a^c));
            const uint8_t v=aot_aes_xtime(aot_aes_xtime(b^d));
            a^=u;b^=v;c^=u;d^=v;
        }
        const uint8_t sum=a^b^c^d;
        out[i]=a^sum^aot_aes_xtime(a^b);
        out[i+1]=b^sum^aot_aes_xtime(b^c);
        out[i+2]=c^sum^aot_aes_xtime(c^d);
        out[i+3]=d^sum^aot_aes_xtime(d^a);
    }
}
#if !defined(KART_AOT_DISABLE_AESNI)
__attribute__((target("aes")))
static inline __m128i aot_aes_round_native(__m128i state,__m128i key,int inverse) {
    const __m128i x=_mm_xor_si128(state,key),z=_mm_setzero_si128();
    return inverse?_mm_aesdeclast_si128(x,z):_mm_aesenclast_si128(x,z);
}
__attribute__((target("aes")))
static inline __m128i aot_aes_mix_native(__m128i x,int inverse) {
    if(inverse)return _mm_aesimc_si128(x);
    const __m128i z=_mm_setzero_si128();
    // Undo the substitutions and row shifts before the full forward round.
    return _mm_aesenc_si128(_mm_aesdeclast_si128(x,z),z);
}
#endif
static inline void aot_vec_aes(GuestContext*c,unsigned rd,unsigned rn,unsigned op) {
#if !defined(KART_AOT_DISABLE_AESNI)
    if(__builtin_cpu_supports("aes")){
        __m128i src,out;
        memcpy(&src,c->vreg[rn],16);
        if(op<2){
            __m128i state;
            memcpy(&state,c->vreg[rd],16);
            out=aot_aes_round_native(state,src,op==1);
        }else out=aot_aes_mix_native(src,op==3);
        memcpy(c->vreg[rd],&out,16);
        return;
    }
#endif
    uint8_t src[16],out[16];
    memcpy(src,c->vreg[rn],16);
    if(op<2){
        uint8_t state[16];
        memcpy(state,c->vreg[rd],16);
        for(unsigned col=0;col<4;++col)for(unsigned row=0;row<4;++row){
            const unsigned from=4*((col+(op==0?row:4-row))&3)+row;
            out[4*col+row]=aot_aes_sub(state[from]^src[from],op==1);
        }
    }else aot_aes_mix(out,src,op==3);
    memcpy(c->vreg[rd],out,16);
}
/* SHA-1 round inputs use A,B,C,D in Vd and the low lane E in Vn.
 * Every source is sampled before committing Vd, including aliases. */
static inline uint32_t aot_sha_rotr32(uint32_t x,unsigned n) {
    return (x>>n)|(x<<(32-n));
}
static inline void aot_vec_sha1(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned op) {
    if(op==4){
        c->vreg[rd][0]=aot_sha_rotr32((uint32_t)c->vreg[rn][0],2);
        c->vreg[rd][1]=0;
        return;
    }
    if(op==3){
        const uint64_t lo=c->vreg[rd][0],hi=c->vreg[rd][1];
        const uint64_t x=lo^hi^c->vreg[rm][0],y=hi^c->vreg[rn][0]^c->vreg[rm][1];
        c->vreg[rd][0]=x;c->vreg[rd][1]=y;
        return;
    }
    uint32_t a=(uint32_t)c->vreg[rd][0],b=(uint32_t)(c->vreg[rd][0]>>32);
    uint32_t cc=(uint32_t)c->vreg[rd][1],d=(uint32_t)(c->vreg[rd][1]>>32);
    if(op==5){
        a=aot_sha_rotr32(a^(uint32_t)aot_lane(c->vreg[rn],4,1),31);
        b=aot_sha_rotr32(b^(uint32_t)aot_lane(c->vreg[rn],4,2),31);
        cc=aot_sha_rotr32(cc^(uint32_t)aot_lane(c->vreg[rn],4,3),31);
        // Only the last word depends on a word produced in this instruction.
        d=aot_sha_rotr32(d^a,31);
    }else{
        uint32_t e=(uint32_t)c->vreg[rn][0];
        for(unsigned i=0;i<4;++i){
            const uint32_t fn=op==0?((b&cc)|(~b&d)):op==1?(b^cc^d):((b&cc)|(d&(b|cc)));
            const uint32_t next=aot_sha_rotr32(a,27)+e+fn+(uint32_t)aot_lane(c->vreg[rm],4,i);
            e=d;d=cc;cc=aot_sha_rotr32(b,2);b=a;a=next;
        }
    }
    c->vreg[rd][0]=a|((uint64_t)b<<32);
    c->vreg[rd][1]=cc|((uint64_t)d<<32);
}
/* Arm SHA-256 instructions operate on four numeric 32-bit lanes, not on
 * serialized message bytes. Only write Vd after sampling every input. */
static inline uint32_t aot_sha256_small0(uint32_t x) {
    return aot_sha_rotr32(x,7)^aot_sha_rotr32(x,18)^(x>>3);
}
static inline uint32_t aot_sha256_small1(uint32_t x) {
    return aot_sha_rotr32(x,17)^aot_sha_rotr32(x,19)^(x>>10);
}
static inline void aot_vec_sha256(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned op) {
    uint32_t out[4];
    if(op<2){
        const unsigned abcd=op==0?rd:rn,efgh=op==0?rn:rd;
        uint32_t a=(uint32_t)aot_lane(c->vreg[abcd],4,0),b=(uint32_t)aot_lane(c->vreg[abcd],4,1);
        uint32_t cc=(uint32_t)aot_lane(c->vreg[abcd],4,2),d=(uint32_t)aot_lane(c->vreg[abcd],4,3);
        uint32_t e=(uint32_t)aot_lane(c->vreg[efgh],4,0),f=(uint32_t)aot_lane(c->vreg[efgh],4,1);
        uint32_t g=(uint32_t)aot_lane(c->vreg[efgh],4,2),h=(uint32_t)aot_lane(c->vreg[efgh],4,3);
        for(unsigned i=0;i<4;++i){
            const uint32_t sigma1=aot_sha_rotr32(e,6)^aot_sha_rotr32(e,11)^aot_sha_rotr32(e,25);
            const uint32_t t=h+sigma1+((e&f)^(~e&g))+(uint32_t)aot_lane(c->vreg[rm],4,i);
            h=g;g=f;f=e;e=d+t;
            /* The second half needs d,c,b,a from the original first half;
             * newly computed a cannot reach d within these four rounds. */
            const uint32_t next=op==0?t+(aot_sha_rotr32(a,2)^aot_sha_rotr32(a,13)^aot_sha_rotr32(a,22))
                +((a&b)^(a&cc)^(b&cc)):0;
            d=cc;cc=b;b=a;a=next;
        }
        out[0]=op==0?a:e;out[1]=op==0?b:f;out[2]=op==0?cc:g;out[3]=op==0?d:h;
    }else if(op==2){
        for(unsigned i=0;i<4;++i){
            const uint32_t x=(uint32_t)(i==3?aot_lane(c->vreg[rn],4,0):aot_lane(c->vreg[rd],4,i+1));
            out[i]=(uint32_t)aot_lane(c->vreg[rd],4,i)+aot_sha256_small0(x);
        }
    }else{
        for(unsigned i=0;i<4;++i){
            const uint32_t x=(uint32_t)(i==3?aot_lane(c->vreg[rm],4,0):aot_lane(c->vreg[rn],4,i+1));
            const uint32_t y=i<2?(uint32_t)aot_lane(c->vreg[rm],4,i+2):out[i-2];
            out[i]=(uint32_t)aot_lane(c->vreg[rd],4,i)+x+aot_sha256_small1(y);
        }
    }
    c->vreg[rd][0]=out[0]|((uint64_t)out[1]<<32);
    c->vreg[rd][1]=out[2]|((uint64_t)out[3]<<32);
}
/* Scalar FP arithmetic. SSE2 is part of x86-64 baseline.
 * Explicit asm prevents optimization from changing exception/rounding behavior.
 * MXCSR is saved/restored; ARM tininess is determined before rounding. */
static inline int aot_fp_nan(uint64_t x,uint64_t exp,uint64_t frac) {
    return (x&exp)==exp&&(x&frac)!=0;
}
static inline int aot_fp_denormal(uint64_t x,uint64_t exp,uint64_t frac) {
    return !(x&exp)&&(x&frac)!=0;
}
static inline void aot_fp_write(GuestContext*c,unsigned rd,unsigned width,uint64_t x) {
    c->vreg[rd][0]=width==32?(uint32_t)x:x;c->vreg[rd][1]=0;
}
/* Scalar FMIN/FMAX and number variants, with A57 FP controls. */
static inline int aot_fp_minmax(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,
                                unsigned width,int minimum,int number) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    const uint64_t mask=width==32?UINT32_MAX:UINT64_MAX;
    const uint64_t sign=UINT64_C(1)<<(width-1);
    const uint64_t frac=(UINT64_C(1)<<(width==32?23:52))-1;
    const uint64_t exp=mask&~(sign|frac),quiet=(frac+1)>>1;
    uint64_t a=c->vreg[rn][0]&mask,b=c->vreg[rm][0]&mask;
    if(c->fpcr&UINT64_C(0x01000000)){
        if(aot_fp_denormal(a,exp,frac)){a&=sign;c->fpsr|=0x80;}
        if(aot_fp_denormal(b,exp,frac)){b&=sign;c->fpsr|=0x80;}
    }
    const int an=aot_fp_nan(a,exp,frac),bn=aot_fp_nan(b,exp,frac);
    uint64_t value;
    if(an||bn){
        const int as=an&&!(a&quiet),bs=bn&&!(b&quiet);
        if(as||bs){
            c->fpsr|=1; /* IOC; signaling NaNs take precedence. */
            value=(as?a:b)|quiet;
        }else if(number&&an!=bn)value=an?b:a;
        else value=an?a:b;
    }else{
        // Keys increase with value, with negative zero before positive zero.
        const uint64_t ka=a^((a&sign)?mask:sign),kb=b^((b&sign)?mask:sign);
        value=(minimum?ka<kb:ka>kb)?a:b;
    }
    if((c->fpcr&UINT64_C(0x02000000))&&aot_fp_nan(value,exp,frac))value=exp|quiet;
    aot_fp_write(c,rd,width,value);
    return 1;
}
/* Integer to IEEE binary32/binary64, all four FPCR rounding modes.
 * Compute the exact rounded bits from integer magnitude: no double rounding,
 * signed overflow, host FP mode change, or host FP exception leakage. */
static inline uint64_t aot_int_to_fp_bits(uint64_t x,unsigned iw,unsigned fw,int is_signed,unsigned rm,uint64_t*fpsr) {
    uint64_t mask=iw==32?UINT32_MAX:UINT64_MAX;
    x&=mask;
    const int neg=is_signed&&((x>>(iw-1))&1);
    uint64_t magnitude=neg?((UINT64_C(0)-x)&mask):x;
    if(!magnitude)return 0;
    unsigned exponent=63u-(unsigned)__builtin_clzll(magnitude);
    const unsigned frac=fw==32?23:52;
    uint64_t significand;
    if(exponent<=frac)significand=magnitude<<(frac-exponent);
    else{
        const unsigned shift=exponent-frac;
        const uint64_t remainder=magnitude&((UINT64_C(1)<<shift)-1);
        const uint64_t halfway=UINT64_C(1)<<(shift-1);
        significand=magnitude>>shift;
        if(remainder)*fpsr|=UINT64_C(1)<<4; /* IXC */
        if(rm==0 ? (remainder>halfway||(remainder==halfway&&(significand&1))) :
           (remainder && ((rm==1&&!neg)||(rm==2&&neg))))++significand;
        if(significand==(UINT64_C(1)<<(frac+1))){significand>>=1;++exponent;}
    }
    return ((uint64_t)neg<<(fw-1))|
        ((uint64_t)(exponent+(fw==32?127:1023))<<frac)|
        (significand&((UINT64_C(1)<<frac)-1));
}
static inline int aot_int_to_fp(GuestContext*c,unsigned rd,uint64_t x,unsigned iw,unsigned fw,int is_signed) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    aot_fp_write(c,rd,fw,aot_int_to_fp_bits(x,iw,fw,is_signed,(unsigned)(c->fpcr>>22)&3,&c->fpsr));
    return 1;
}
static inline int aot_vec_scvtf(GuestContext*c,unsigned rd,unsigned rn,unsigned width,unsigned total) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    const unsigned rm=(unsigned)(c->fpcr>>22)&3;
    uint64_t result[2]={0,0},flags=c->fpsr;
    const unsigned bytes=width/8;
    for(unsigned i=0;i<total/bytes;++i){
        const uint64_t x=aot_lane(c->vreg[rn],bytes,i);
        aot_set_lane(result,bytes,i,aot_int_to_fp_bits(x,width,width,1,rm,&flags));
    }
    memcpy(c->vreg[rd],result,16);c->fpsr=flags;
    return 1;
}
/* Shared exact integer rounding helper, also used by portable FMA. */
static inline uint64_t aot_fp_round128(__uint128_t n,int scale,uint64_t sign,
                                       unsigned width,unsigned rm,int fz,uint64_t*flags);
/* FCVT S,D / D,S. ARM tininess is before rounding. */
static inline int aot_fp_cvt_sd(GuestContext*c,unsigned rd,unsigned rn,int widen) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    const unsigned sf=widen?23:52,df=widen?52:23;
    const unsigned sb=widen?127:1023,db=widen?1023:127,dw=widen?64:32;
    const uint64_t src=c->vreg[rn][0],sign=((src>>(sf+(widen?8:11)))&1)<<(dw-1);
    const uint64_t frac=src&((UINT64_C(1)<<sf)-1),exp=(src>>sf)&(2*sb+1);
    const uint64_t inf=(uint64_t)(2*db+1)<<df;
    const unsigned rm=(unsigned)(c->fpcr>>22)&3;
    const int fz=(c->fpcr&UINT64_C(0x01000000))!=0,dn=(c->fpcr&UINT64_C(0x02000000))!=0;
    uint64_t out=sign,flags=0;
    if(exp==2*sb+1){
        out|=inf;
        if(frac){
            if(!(frac&(UINT64_C(1)<<(sf-1))))flags=1;
            const uint64_t payload=widen?frac<<29:frac>>29;
            out=dn?inf|(UINT64_C(1)<<(df-1)):out|payload|(UINT64_C(1)<<(df-1));
        }
    }else if(!exp&&frac&&fz)flags=0x80;
    else if(exp||frac){
        const uint64_t sig=frac|(exp?UINT64_C(1)<<sf:0);
        const int scale=(int)(exp?exp:1)-(int)sb-(int)sf;
        out=aot_fp_round128(sig,scale,sign,dw,rm,fz,&flags);
    }
    c->fpsr|=flags;aot_fp_write(c,rd,dw,out);return 1;
}
/* FRINTN/A/P/M/Z/I/X. Round directly in IEEE representation:
 * preserves signed zero and large integers, never uses host FP state.
 * With FZ disabled, subnormals round like any
 * other nonzero magnitude below one half.
 * FRINTX alone signals IXC; signaling NaNs set IOC and become quiet. */
static inline int aot_fp_round(GuestContext*c,unsigned rd,unsigned rn,unsigned width,unsigned mode) {
    const unsigned frac=width==32?23:52,eb=width==32?8:11;
    const unsigned bias=width==32?127:1023;
    const uint64_t sign=UINT64_C(1)<<(width-1),mask=width==32?UINT32_MAX:UINT64_MAX;
    const uint64_t fmask=(UINT64_C(1)<<frac)-1,emask=(UINT64_C(1)<<eb)-1;
    const uint64_t x=c->vreg[rn][0]&mask,mag=x&~sign,m=mag&fmask,ef=mag>>frac;
    const int negative=(x&sign)!=0,exact=mode==6;
    if((c->fpcr&~UINT64_C(0x07c00000))||mode>6){c->halted=2;return 0;}
    if(ef==emask){
        uint64_t v=x;
        if(m&&!(m&(UINT64_C(1)<<(frac-1)))){v|=UINT64_C(1)<<(frac-1);c->fpsr|=1;}
        if(m&&(c->fpcr&UINT64_C(0x02000000)))v=(emask<<frac)|(UINT64_C(1)<<(frac-1));
        aot_fp_write(c,rd,width,v);return 1;
    }
    if(!ef&&m&&(c->fpcr&UINT64_C(0x01000000))){c->fpsr|=0x80;aot_fp_write(c,rd,width,x&sign);return 1;}
    if(!mag){aot_fp_write(c,rd,width,x);return 1;}
    if(mode>=5){const unsigned map[4]={0,2,3,4};mode=map[(c->fpcr>>22)&3];}
    const int exponent=(int)ef-(int)bias;
    if(exponent>=(int)frac){aot_fp_write(c,rd,width,x);return 1;}
    uint64_t base=0,step=(uint64_t)bias<<frac;
    int half_cmp=-1,odd=0,inexact=1;
    if(exponent<0){
        if(exponent==-1)half_cmp=m?1:0;
    }else{
        const unsigned shift=frac-(unsigned)exponent;
        const uint64_t low=(UINT64_C(1)<<shift)-1,rem=mag&low,half=UINT64_C(1)<<(shift-1);
        base=mag&~low;step=UINT64_C(1)<<shift;inexact=rem!=0;
        odd=((UINT64_C(1)<<frac|m)>>shift)&1;
        half_cmp=rem<half?-1:rem>half?1:0;
    }
    if(inexact){
        const int up=mode==0?(half_cmp>0||(half_cmp==0&&odd)):
            mode==1?half_cmp>=0:mode==2?!negative:mode==3?negative:0;
        if(up)base+=step;
        if(exact)c->fpsr|=UINT64_C(1)<<4;
    }
    aot_fp_write(c,rd,width,(x&sign)|base);return 1;
}
/* FCVT integer/fixed point without rounding through a host FP intermediate.
 * IOC for a lane takes precedence over IXC for that lane. */
static inline int aot_fp_to_int_impl(GuestContext*c,uint64_t x,unsigned iw,unsigned fw,
                                     int is_signed,unsigned rounding,unsigned fbits,
                                     uint64_t*out) {
    const unsigned frac=fw==32?23:52,ebits=fw==32?8:11;
    const uint64_t fmask=(UINT64_C(1)<<frac)-1,emask=(UINT64_C(1)<<ebits)-1;
    const uint64_t mant=x&fmask,ef=(x>>frac)&emask;
    const int neg=(x>>(fw-1))&1;
    /* FCVT rounding is encoded in the instruction, not FPCR.RMode.
     * With FZ disabled all subnormals remain below half even after 2^64 scaling. */
    if((c->fpcr&~UINT64_C(0x07c00000))||rounding>4||fbits>iw){
        c->halted=2;return 0;
    }
    if(!ef&&mant&&(c->fpcr&UINT64_C(0x01000000))){c->fpsr|=0x80;*out=0;return 1;}
    const uint64_t mask=iw==32?UINT32_MAX:UINT64_MAX;
    const uint64_t sign=UINT64_C(1)<<(iw-1);
    const uint64_t limit=is_signed?(neg?sign:sign-1):(neg?0:mask);
    uint64_t mag=0;int inexact=0,invalid=0,half_cmp=-1;
    if(ef==emask){
        c->fpsr|=1;
        *out=mant?0:((neg?UINT64_C(0)-limit:limit)&mask);return 1;
    }
    if(ef){
        const int exponent=(int)ef-(fw==32?127:1023)+(int)fbits;
        const uint64_t sig=(UINT64_C(1)<<frac)|mant;
        if(exponent<0){
            inexact=1;
            if(exponent==-1)half_cmp=mant?1:0;
        }else if(exponent>=64)invalid=1;
        else if((unsigned)exponent>=frac)mag=sig<<((unsigned)exponent-frac);
        else{
            const unsigned shift=frac-(unsigned)exponent;
            const uint64_t rem=sig&((UINT64_C(1)<<shift)-1),half=UINT64_C(1)<<(shift-1);
            mag=sig>>shift;inexact=rem!=0;
            half_cmp=rem<half?-1:rem>half?1:0;
        }
    }else if(mant)inexact=1; // Even with scaling by 2^64 the value remains below half.
    if(inexact&&!invalid){
        const int increment=rounding==0?(half_cmp>0||(half_cmp==0&&(mag&1))):
            rounding==1?half_cmp>=0:rounding==2?!neg:rounding==3?neg:0;
        if(increment){
            if(mag==UINT64_MAX)invalid=1;else ++mag;
        }
    }
    if(invalid||mag>limit){c->fpsr|=1;mag=limit;}
    else if(inexact)c->fpsr|=UINT64_C(1)<<4;
    *out=(neg?UINT64_C(0)-mag:mag)&mask;return 1;
}
static inline int aot_fp_to_int_scaled(GuestContext*c,uint64_t x,unsigned iw,unsigned fw,
                                       int is_signed,unsigned rounding,unsigned fbits,uint64_t*out) {
    return aot_fp_to_int_impl(c,x,iw,fw,is_signed,rounding,fbits,out);
}
static inline int aot_vec_fp_to_int_z(GuestContext*c,unsigned rd,unsigned rn,unsigned width,
                                      unsigned total,int is_signed) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    uint64_t result[2]={0,0};
    const unsigned bytes=width/8;
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t v;
        if(!aot_fp_to_int_impl(c,aot_lane(c->vreg[rn],bytes,i),width,width,is_signed,4,0,&v))
            return 0;
        aot_set_lane(result,bytes,i,v);
    }
    memcpy(c->vreg[rd],result,sizeof result);
    return 1;
}
static inline int aot_fp_to_int_round(GuestContext*c,uint64_t x,unsigned iw,unsigned fw,
                                      int is_signed,unsigned rounding,uint64_t*out) {
    return aot_fp_to_int_scaled(c,x,iw,fw,is_signed,rounding,0,out);
}
static inline int aot_fp_to_int(GuestContext*c,uint64_t x,unsigned iw,unsigned fw,int is_signed,uint64_t*out) {
    return aot_fp_to_int_round(c,x,iw,fw,is_signed,4,out);
}
static inline uint64_t aot_fp_sse(uint64_t a,uint64_t b,unsigned width,unsigned op) {
    uint64_t result=0;
    if(width==32){
        uint32_t aa=(uint32_t)a,bb=(uint32_t)b,rr;float x,y;
        memcpy(&x,&aa,4);memcpy(&y,&bb,4);
        switch(op){
        case 0:__asm__ volatile("addss %1,%0":"+x"(x):"x"(y):"memory");break;
        case 1:__asm__ volatile("subss %1,%0":"+x"(x):"x"(y):"memory");break;
        case 2:__asm__ volatile("mulss %1,%0":"+x"(x):"x"(y):"memory");break;
        case 3:__asm__ volatile("divss %1,%0":"+x"(x):"x"(y):"memory");break;
        case 4:__asm__ volatile("sqrtss %0,%0":"+x"(x)::"memory");break;
        default:abort();
        }
        memcpy(&rr,&x,4);result=rr;
    }else{
        double x,y;memcpy(&x,&a,8);memcpy(&y,&b,8);
        switch(op){
        case 0:__asm__ volatile("addsd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 1:__asm__ volatile("subsd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 2:__asm__ volatile("mulsd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 3:__asm__ volatile("divsd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 4:__asm__ volatile("sqrtsd %0,%0":"+x"(x)::"memory");break;
        default:abort();
        }
        memcpy(&result,&x,8);
    }
    return result;
}
static inline unsigned aot_fp_mxcsr(unsigned rm) {
    /* ARM +inf/-inf encodings are reversed relative to MXCSR. */
    return 0x1f80|((rm&1)<<14)|((rm&2)<<12);
}
static inline int aot_fp_bits(uint64_t a,uint64_t b,unsigned width,unsigned op,uint64_t fpcr,uint64_t* fpsr,uint64_t* output) {
    const uint64_t exp=width==32?UINT64_C(0x7f800000):UINT64_C(0x7ff0000000000000);
    const uint64_t frac=width==32?UINT64_C(0x007fffff):UINT64_C(0x000fffffffffffff);
    const uint64_t quiet=(frac+1)>>1,mask=width==32?UINT32_MAX:UINT64_MAX;
    const uint64_t sign=UINT64_C(1)<<(width-1),normal=frac+1;
    a&=mask;b=op==4?0:b&mask;
    if(fpcr&~UINT64_C(0x07c00000))return 0;
    const int fz=(fpcr&UINT64_C(0x01000000))!=0;
    if(fz){
        if(aot_fp_denormal(a,exp,frac)){a&=sign;*fpsr|=0x80;}
        if(aot_fp_denormal(b,exp,frac)){b&=sign;*fpsr|=0x80;}
    }
    int an=aot_fp_nan(a,exp,frac),bn=aot_fp_nan(b,exp,frac);
    if(an||bn){
        int as=an&&!(a&quiet),bs=bn&&!(b&quiet);
        if(as||bs)*fpsr|=1;
        *output=fpcr&UINT64_C(0x02000000)?exp|quiet:((as||(!bs&&an))?a:b)|quiet;
        return 1;
    }
    const unsigned saved=_mm_getcsr();
    const unsigned rm=(unsigned)(fpcr>>22)&3;
    _mm_setcsr(aot_fp_mxcsr(rm));
    uint64_t result=aot_fp_sse(a,b,width,op);
    const unsigned exceptions=_mm_getcsr()&63;
    const uint64_t magnitude=result&~sign;
    const int inexact=(exceptions&32)!=0;
    int tiny=magnitude<normal&&(magnitude!=0||inexact);
    /* If rounding reached min-normal, truncation distinguishes a genuinely
     * tiny exact value from a value on or above the boundary. Cold path only. */
    if(inexact&&magnitude==normal&&rm!=3){
        _mm_setcsr(aot_fp_mxcsr(3));
        tiny=(aot_fp_sse(a,b,width,op)&~sign)<normal;
    }
    _mm_setcsr(saved);
    if(tiny&&fz){
        *fpsr|=8; /* ARM flushes before rounding: UFC, not IXC. */
        *output=result&sign;return 1;
    }
    if(aot_fp_nan(result,exp,frac))result=exp|quiet;
    /* Host denormal-operand and underflow flags do not define ARM status. */
    *fpsr|=(exceptions&1)|((exceptions&44)>>1)|(tiny&&inexact?8:0);
    *output=result;return 1;
}
static inline int aot_fp_binary(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned width,unsigned op) {
    uint64_t value=0,flags=c->fpsr;
    const int negate=op==5;
    if(!aot_fp_bits(c->vreg[rn][0],c->vreg[rm][0],width,negate?2:op,c->fpcr,&flags,&value)){
        c->halted=2;return 0;
    }
    // FNMUL negates the rounded product, including its signed zero or NaN.
    if(negate)value^=UINT64_C(1)<<(width-1);
    c->fpsr=flags;aot_fp_write(c,rd,width,value);return 1;
}
/* FMA3 is available on Gracemont, but not on every x86-64 host.
 * Isolate AVX/FMA instructions in a target-specific function and check
 * the OS-enabled AVX feature before calling it. Do not globally raise ISA.
 * Finite normal/zero fast path; portable integer FMA handles other cases.
 * Sign changes implement the ARM addend/product signs before ONE rounding. */
static inline int aot_fma_available(void){
#ifdef KART_AOT_PORTABLE_FMA
    return 0;
#else
    return __builtin_cpu_supports("avx")&&__builtin_cpu_supports("fma");
#endif
}
__attribute__((target("avx,fma")))
static inline int aot_fma_native(uint64_t a,uint64_t b,uint64_t z,unsigned width,
                          unsigned rm,uint64_t* flags,uint64_t* output){
    const unsigned map[4]={0,2,1,3};
    const unsigned saved=_mm_getcsr();_mm_setcsr(0x1f80|(map[rm]<<13));
    uint64_t result;
    if(width==32){
        uint32_t aa=(uint32_t)a,bb=(uint32_t)b,zz=(uint32_t)z,rr;
        float x,y,v;memcpy(&x,&aa,4);memcpy(&y,&bb,4);memcpy(&v,&zz,4);
        __asm__ volatile("vfmadd231ss %2,%1,%0":"+x"(v):"x"(x),"x"(y):"memory");
        memcpy(&rr,&v,4);result=rr;
    }else{
        double x,y,v;memcpy(&x,&a,8);memcpy(&y,&b,8);memcpy(&v,&z,8);
        __asm__ volatile("vfmadd231sd %2,%1,%0":"+x"(v):"x"(x),"x"(y):"memory");
        memcpy(&result,&v,8);
    }
    const unsigned exceptions=_mm_getcsr()&63;_mm_setcsr(saved);
    const uint64_t exp=width==32?UINT64_C(0x7f800000):UINT64_C(0x7ff0000000000000);
    const uint64_t frac=width==32?UINT64_C(0x007fffff):UINT64_C(0x000fffffffffffff);
    if((exceptions&19)||aot_fp_denormal(result,exp,frac)||
       ((exceptions&32)&&(result&~(UINT64_C(1)<<(width-1)))<=frac+1))return 0;
    *flags|=(exceptions&60)>>1;*output=result;return 1;
}
/* Portable exact FMA fallback: align two integer terms to bit 126. A binary64
 * product has at most 106 significant bits, an addend 53. Cancellation that
 * can affect the high bits occurs only when both terms are exact in this
 * window. For distant terms, right-shift-jam retains rounding direction and
 * inexactness; the dominant term has ample trailing zeros. */
static inline unsigned aot_u128_top(__uint128_t n) {
    const uint64_t hi=(uint64_t)(n>>64);
    return hi?127u-(unsigned)__builtin_clzll(hi):63u-(unsigned)__builtin_clzll((uint64_t)n);
}
static inline __uint128_t aot_u128_align(__uint128_t n,int shift) {
    if(shift>=0)return n<<(unsigned)shift;
    unsigned r=(unsigned)-shift;
    if(r>=128)return n!=0;
    return (n>>r)|((n&(((__uint128_t)1<<r)-1))!=0);
}
static inline uint64_t aot_fp_round128(__uint128_t n,int scale,uint64_t sign,
                                       unsigned width,unsigned rm,int fz,uint64_t*flags) {
    const unsigned frac=width==32?23:52,bias=width==32?127:1023;
    const uint64_t inf=(uint64_t)(bias*2+1)<<frac;
    const unsigned top=aot_u128_top(n);
    int e=(int)top+scale;
    const int minimum=1-(int)bias,tiny=e<minimum;
    if(tiny&&fz){*flags|=8;return sign;}
    const int shift=(tiny?minimum:e)-(int)frac-scale;
    uint64_t q=0;int rem=0,half_cmp=-1;
    if(shift<=0)q=(uint64_t)n<<(unsigned)-shift;
    else if(shift<128){
        const __uint128_t half=(__uint128_t)1<<(shift-1),low=n&((half<<1)-1);
        q=(uint64_t)(n>>shift);rem=low!=0;half_cmp=low<half?-1:low>half?1:0;
    }else{
        rem=1;
        if(shift==128){const __uint128_t half=(__uint128_t)1<<127;half_cmp=n<half?-1:n>half?1:0;}
    }
    if(rem){
        if(rm==0?(half_cmp>0||(half_cmp==0&&(q&1))):((rm==1&&!sign)||(rm==2&&sign)))++q;
        *flags|=16|(tiny?8:0);
    }
    if(q==(UINT64_C(1)<<(frac+1))){q>>=1;++e;}
    if(e>(int)bias){
        *flags|=20;
        return sign|((rm==0||(rm==1&&!sign)||(rm==2&&sign))?inf:inf-1);
    }
    return sign|(tiny?q:(((uint64_t)(e+(int)bias)<<frac)|(q&((UINT64_C(1)<<frac)-1))));
}
static inline uint64_t aot_fma_portable(uint64_t a,uint64_t b,uint64_t z,unsigned width,
                                       uint64_t fpcr,uint64_t*flags) {
    const unsigned frac=width==32?23:52,bias=width==32?127:1023;
    const uint64_t sign=UINT64_C(1)<<(width-1),mask=(UINT64_C(1)<<frac)-1;
    const uint64_t inf=(uint64_t)(bias*2+1)<<frac,quiet=(mask+1)>>1;
    const unsigned rm=(unsigned)(fpcr>>22)&3;
    const int fz=(fpcr&UINT64_C(0x01000000))!=0,dn=(fpcr&UINT64_C(0x02000000))!=0;
    if(fz){
        if(aot_fp_denormal(a,inf,mask)){a&=sign;*flags|=0x80;}
        if(aot_fp_denormal(b,inf,mask)){b&=sign;*flags|=0x80;}
        if(aot_fp_denormal(z,inf,mask)){z&=sign;*flags|=0x80;}
    }
    const uint64_t am=a&~sign,bm=b&~sign,zm=z&~sign;
    const int invalid_product=(am==inf&&!bm)||(bm==inf&&!am);
    const uint64_t operands[3]={z,a,b};
    for(unsigned i=0;i<3;++i){
        const uint64_t v=operands[i];
        if((v&~sign)>inf&&!(v&quiet)){*flags|=1;return dn?inf|quiet:v|quiet;}
    }
    if(zm>inf&&invalid_product){*flags|=1;return inf|quiet;}
    for(unsigned i=0;i<3;++i){
        const uint64_t v=operands[i];
        if((v&~sign)>inf)return dn?inf|quiet:v;
    }
    const uint64_t ps=(a^b)&sign,zs=z&sign;
    const int pi=am==inf||bm==inf;
    if(invalid_product||(pi&&zm==inf&&ps!=zs)){*flags|=1;return inf|quiet;}
    if(pi)return ps|inf;
    if(zm==inf)return z;
    const int ea=(int)(am>>frac),eb=(int)(bm>>frac),ez=(int)(zm>>frac);
    const uint64_t ma=(am&mask)|(ea?mask+1:0),mb=(bm&mask)|(eb?mask+1:0),mz=(zm&mask)|(ez?mask+1:0);
    const int ep=(ea?ea:1)+(eb?eb:1)-2*((int)bias+(int)frac);
    const int sz=(ez?ez:1)-(int)bias-(int)frac;
    const __uint128_t p=(__uint128_t)ma*mb;
    if(!p&&!mz)return ps==zs?ps:rm==2?sign:0;
    if(!p)return aot_fp_round128(mz,sz,zs,width,rm,fz,flags);
    if(!mz)return aot_fp_round128(p,ep,ps,width,rm,fz,flags);
    const int pt=(int)aot_u128_top(p)+ep,zt=(int)aot_u128_top(mz)+sz;
    const int scale=(pt>zt?pt:zt)-126;
    const __uint128_t x=aot_u128_align(p,ep-scale),y=aot_u128_align(mz,sz-scale);
    if(ps==zs)return aot_fp_round128(x+y,scale,ps,width,rm,fz,flags);
    if(x==y)return rm==2?sign:0;
    return x>y?aot_fp_round128(x-y,scale,ps,width,rm,fz,flags):aot_fp_round128(y-x,scale,zs,width,rm,fz,flags);
}
static inline int aot_fma_bits(uint64_t a,uint64_t b,uint64_t z,unsigned width,
                               uint64_t fpcr,uint64_t*flags,uint64_t*out){
    if(fpcr&~UINT64_C(0x07c00000))return 0;
    const uint64_t exp=width==32?UINT64_C(0x7f800000):UINT64_C(0x7ff0000000000000);
    const uint64_t frac=width==32?UINT64_C(0x007fffff):UINT64_C(0x000fffffffffffff);
    if(aot_fma_available()&&(a&exp)!=exp&&(b&exp)!=exp&&(z&exp)!=exp&&
       !aot_fp_denormal(a,exp,frac)&&!aot_fp_denormal(b,exp,frac)&&!aot_fp_denormal(z,exp,frac)&&
       aot_fma_native(a,b,z,width,(unsigned)(fpcr>>22)&3,flags,out))return 1;
    *out=aot_fma_portable(a,b,z,width,fpcr,flags);return 1;
}
static inline int aot_fp_fused(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned ra,unsigned width,unsigned op){
    const uint64_t mask=width==32?UINT32_MAX:UINT64_MAX,sign=UINT64_C(1)<<(width-1);
    uint64_t a=c->vreg[rn][0]&mask,b=c->vreg[rm][0]&mask,z=c->vreg[ra][0]&mask;
    if(((op&1)!=0)!=((op&2)!=0))a^=sign;
    if(op&2)z^=sign;
    uint64_t flags=c->fpsr,value=0;
    if(!aot_fma_bits(a,b,z,width,c->fpcr,&flags,&value)){c->halted=2;return 0;}
    c->fpsr=flags;aot_fp_write(c,rd,width,value);return 1;
}
/* Preserve all inputs until every lane succeeds, including register aliases. */
static inline int aot_vec_fused(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,
                                unsigned width,unsigned total,int index,int subtract){
    const unsigned bytes=width/8;
    const uint64_t sign=UINT64_C(1)<<(width-1);
    uint64_t result[2]={0,0},flags=c->fpsr;
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t a=aot_lane(c->vreg[rn],bytes,i);
        uint64_t b=aot_lane(c->vreg[rm],bytes,index<0?i:(unsigned)index);
        uint64_t z=aot_lane(c->vreg[rd],bytes,i),v=0;
        if(!aot_fma_bits(subtract?a^sign:a,b,z,width,c->fpcr,&flags,&v)){c->halted=2;return 0;}
        aot_set_lane(result,bytes,i,v);
    }
    memcpy(c->vreg[rd],result,sizeof result);c->fpsr=flags;return 1;
}
/* Packed FP fast path, with exactly one MXCSR save/restore for all active
 * lanes. NaNs/infinities/subnormals and invalid/underflow results fall back
 * to the existing precise per-lane implementation; no partial state commit.
 * Inactive Q=0 lanes are neutralized, including the divisor for FDIV. */
#ifndef KART_AOT_SCALAR_FP
/* Classify four FP32 lanes in parallel using integer SSE2 comparisons.
 * All magnitudes fit in signed int32, so no floating-point exceptions are
 * generated by classification. Zero is legal; subnormal is not. */
static inline int aot_fp_bad32(__m128i x,int finite){
    const __m128i abs=_mm_and_si128(x,_mm_set1_epi32(INT32_MAX));
    __m128i bad=_mm_andnot_si128(_mm_cmpeq_epi32(abs,_mm_setzero_si128()),
                                _mm_cmpgt_epi32(_mm_set1_epi32(0x00800000),abs));
    if(finite)bad=_mm_or_si128(bad,_mm_cmpgt_epi32(abs,_mm_set1_epi32(0x7f7fffff)));
    return _mm_movemask_ps(_mm_castsi128_ps(bad));
}
static inline int aot_vec_fp_packed(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned width,unsigned total,unsigned op){
    if(c->fpcr&~UINT64_C(0x06c00000))return 0;
    const unsigned bytes=width/8;
    const uint64_t exp=width==32?UINT64_C(0x7f800000):UINT64_C(0x7ff0000000000000);
    const uint64_t frac=width==32?UINT64_C(0x007fffff):UINT64_C(0x000fffffffffffff);
    __m128i a,b=_mm_setzero_si128(),v;
    memcpy(&a,c->vreg[rn],16);if(op!=4)memcpy(&b,c->vreg[rm],16);
    if(total==8){
        a=_mm_unpacklo_epi64(a,_mm_setzero_si128());
        b=_mm_unpacklo_epi64(b,op==3?_mm_set1_epi32(0x3f800000):_mm_setzero_si128());
    }
    if(width==32){
        if(aot_fp_bad32(a,1)||aot_fp_bad32(b,1))return 0;
    }else{
        for(unsigned i=0;i<total/bytes;++i){
            const uint64_t x=aot_lane(c->vreg[rn],bytes,i),y=op==4?0:aot_lane(c->vreg[rm],bytes,i);
            if((x&exp)==exp||(y&exp)==exp||aot_fp_denormal(x,exp,frac)||aot_fp_denormal(y,exp,frac))return 0;
        }
    }
    const unsigned saved=_mm_getcsr();_mm_setcsr(aot_fp_mxcsr((unsigned)(c->fpcr>>22)&3));
    if(width==32){
        __m128 x=_mm_castsi128_ps(a),y=_mm_castsi128_ps(b);
        switch(op){
        case 0:__asm__ volatile("addps %1,%0":"+x"(x):"x"(y):"memory");break;
        case 1:__asm__ volatile("subps %1,%0":"+x"(x):"x"(y):"memory");break;
        case 2:__asm__ volatile("mulps %1,%0":"+x"(x):"x"(y):"memory");break;
        case 3:__asm__ volatile("divps %1,%0":"+x"(x):"x"(y):"memory");break;
        case 4:__asm__ volatile("sqrtps %0,%0":"+x"(x)::"memory");break;
        default:abort();
        }
        v=_mm_castps_si128(x);
    }else{
        __m128d x=_mm_castsi128_pd(a),y=_mm_castsi128_pd(b);
        switch(op){
        case 0:__asm__ volatile("addpd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 1:__asm__ volatile("subpd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 2:__asm__ volatile("mulpd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 3:__asm__ volatile("divpd %1,%0":"+x"(x):"x"(y):"memory");break;
        case 4:__asm__ volatile("sqrtpd %0,%0":"+x"(x)::"memory");break;
        default:abort();
        }
        v=_mm_castpd_si128(x);
    }
    const unsigned exceptions=_mm_getcsr()&63;_mm_setcsr(saved);
    if(exceptions&19)return 0;
    uint64_t result[2];memcpy(result,&v,16);
    if(width==32){
        if(aot_fp_bad32(v,0))return 0;
    }else{
        for(unsigned i=0;i<total/bytes;++i)
            if(aot_fp_denormal(aot_lane(result,bytes,i),exp,frac))return 0;
    }
    if(exceptions&32){
        for(unsigned i=0;i<total/bytes;++i){
            const uint64_t mag=aot_lane(result,bytes,i)&~(UINT64_C(1)<<(width-1));
            if(mag<=frac+1)return 0;
        }
    }
    if(total==8)result[1]=0;
    memcpy(c->vreg[rd],result,16);c->fpsr|=(exceptions&1)|((exceptions&60)>>1);return 1;
}
#endif
/* Keep the complete instruction atomic on a restricted FP rejection.
 * Selecting one element reads the full source register even for Q=0. */
static inline int aot_vec_fp_lanes(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,
                                   unsigned width,unsigned total,unsigned op,int index) {
    uint64_t result[2]={0,0},flags=c->fpsr;
    const unsigned bytes=width/8;
    const uint64_t selected=index<0?0:aot_lane(c->vreg[rm],bytes,(unsigned)index);
    for(unsigned i=0;i<total/bytes;++i){
        uint64_t value=0,a=aot_lane(c->vreg[rn],bytes,i);
        const uint64_t b=index>=0?selected:op==4?0:aot_lane(c->vreg[rm],bytes,i);
        if(!aot_fp_bits(a,b,width,op,c->fpcr,&flags,&value)){c->halted=2;return 0;}
        aot_set_lane(result,bytes,i,value);
    }
    memcpy(c->vreg[rd],result,sizeof result);c->fpsr=flags;return 1;
}
/* Arm's reduced-precision (default FPCR) estimates use eight fraction
 * output bits. The 512 bytes below avoid per-lane division or square root.
 * REC index i: round (2^18 / (513+2*i)) to nearest, then subtract 256.
 * RSQ index i: d = 257+2*i for odd exponent (i < 128), otherwise
 * d = 514+4*(i-128); result = (isqrt((2^28-1)/d)+1)/2 - 256.
 * All divisions in the latter expression truncate. */
static const uint8_t aot_recpe_frac[256]={
    0xff,0xfd,0xfb,0xf9,0xf7,0xf5,0xf3,0xf1,0xf0,0xee,0xec,0xea,0xe8,0xe6,0xe5,0xe3,
    0xe1,0xdf,0xdd,0xdc,0xda,0xd8,0xd7,0xd5,0xd3,0xd2,0xd0,0xce,0xcd,0xcb,0xc9,0xc8,
    0xc6,0xc5,0xc3,0xc2,0xc0,0xbf,0xbd,0xbc,0xba,0xb9,0xb7,0xb6,0xb4,0xb3,0xb1,0xb0,
    0xae,0xad,0xac,0xaa,0xa9,0xa7,0xa6,0xa5,0xa3,0xa2,0xa1,0x9f,0x9e,0x9d,0x9c,0x9a,
    0x99,0x98,0x96,0x95,0x94,0x93,0x91,0x90,0x8f,0x8e,0x8d,0x8b,0x8a,0x89,0x88,0x87,
    0x86,0x84,0x83,0x82,0x81,0x80,0x7f,0x7e,0x7c,0x7b,0x7a,0x79,0x78,0x77,0x76,0x75,
    0x74,0x73,0x72,0x71,0x70,0x6f,0x6e,0x6d,0x6c,0x6b,0x6a,0x69,0x68,0x67,0x66,0x65,
    0x64,0x63,0x62,0x61,0x60,0x5f,0x5e,0x5d,0x5c,0x5b,0x5a,0x59,0x58,0x58,0x57,0x56,
    0x55,0x54,0x53,0x52,0x51,0x51,0x50,0x4f,0x4e,0x4d,0x4c,0x4b,0x4b,0x4a,0x49,0x48,
    0x47,0x46,0x46,0x45,0x44,0x43,0x42,0x42,0x41,0x40,0x3f,0x3f,0x3e,0x3d,0x3c,0x3b,
    0x3b,0x3a,0x39,0x38,0x38,0x37,0x36,0x35,0x35,0x34,0x33,0x33,0x32,0x31,0x30,0x30,
    0x2f,0x2e,0x2e,0x2d,0x2c,0x2c,0x2b,0x2a,0x2a,0x29,0x28,0x28,0x27,0x26,0x26,0x25,
    0x24,0x24,0x23,0x22,0x22,0x21,0x20,0x20,0x1f,0x1e,0x1e,0x1d,0x1d,0x1c,0x1b,0x1b,
    0x1a,0x1a,0x19,0x18,0x18,0x17,0x17,0x16,0x15,0x15,0x14,0x14,0x13,0x12,0x12,0x11,
    0x11,0x10,0x10,0x0f,0x0f,0x0e,0x0d,0x0d,0x0c,0x0c,0x0b,0x0b,0x0a,0x0a,0x09,0x09,
    0x08,0x07,0x07,0x06,0x06,0x05,0x05,0x04,0x04,0x03,0x03,0x02,0x02,0x01,0x01,0x00,
};
static const uint8_t aot_rsqrte_frac[256]={
    0xff,0xfd,0xfb,0xf9,0xf7,0xf5,0xf3,0xf2,0xf0,0xee,0xec,0xea,0xe9,0xe7,0xe5,0xe4,
    0xe2,0xe0,0xdf,0xdd,0xdb,0xda,0xd8,0xd7,0xd5,0xd4,0xd2,0xd1,0xcf,0xce,0xcc,0xcb,
    0xc9,0xc8,0xc6,0xc5,0xc4,0xc2,0xc1,0xc0,0xbe,0xbd,0xbc,0xba,0xb9,0xb8,0xb7,0xb5,
    0xb4,0xb3,0xb2,0xb0,0xaf,0xae,0xad,0xac,0xaa,0xa9,0xa8,0xa7,0xa6,0xa5,0xa4,0xa3,
    0xa2,0xa0,0x9f,0x9e,0x9d,0x9c,0x9b,0x9a,0x99,0x98,0x97,0x96,0x95,0x94,0x93,0x92,
    0x91,0x90,0x8f,0x8e,0x8d,0x8c,0x8c,0x8b,0x8a,0x89,0x88,0x87,0x86,0x85,0x84,0x83,
    0x83,0x82,0x81,0x80,0x7f,0x7e,0x7e,0x7d,0x7c,0x7b,0x7a,0x79,0x79,0x78,0x77,0x76,
    0x76,0x75,0x74,0x73,0x72,0x72,0x71,0x70,0x6f,0x6f,0x6e,0x6d,0x6d,0x6c,0x6b,0x6a,
    0x69,0x68,0x67,0x65,0x64,0x63,0x61,0x60,0x5f,0x5d,0x5c,0x5b,0x5a,0x58,0x57,0x56,
    0x55,0x54,0x52,0x51,0x50,0x4f,0x4e,0x4d,0x4c,0x4b,0x4a,0x48,0x47,0x46,0x45,0x44,
    0x43,0x42,0x41,0x40,0x3f,0x3e,0x3d,0x3c,0x3c,0x3b,0x3a,0x39,0x38,0x37,0x36,0x35,
    0x34,0x33,0x33,0x32,0x31,0x30,0x2f,0x2e,0x2e,0x2d,0x2c,0x2b,0x2a,0x2a,0x29,0x28,
    0x27,0x26,0x26,0x25,0x24,0x23,0x23,0x22,0x21,0x21,0x20,0x1f,0x1e,0x1e,0x1d,0x1c,
    0x1c,0x1b,0x1a,0x1a,0x19,0x18,0x18,0x17,0x16,0x16,0x15,0x14,0x14,0x13,0x13,0x12,
    0x11,0x11,0x10,0x10,0x0f,0x0e,0x0e,0x0d,0x0d,0x0c,0x0b,0x0b,0x0a,0x0a,0x09,0x09,
    0x08,0x08,0x07,0x06,0x06,0x05,0x05,0x04,0x04,0x03,0x03,0x02,0x02,0x01,0x01,0x00,
};
static inline uint32_t aot_fp32_recip_est(uint32_t x,int sqrt,uint64_t fpcr,uint64_t*fpsr) {
    const uint32_t sign=x&UINT32_C(0x80000000);
    uint32_t mag=x&UINT32_C(0x7fffffff);
    const uint32_t inf=UINT32_C(0x7f800000),quiet=UINT32_C(0x00400000);
    const unsigned rm=(unsigned)(fpcr>>22)&3;
    if((fpcr&UINT64_C(0x01000000))&&mag&&mag<UINT32_C(0x00800000)){mag=0;*fpsr|=0x80;}
    if(mag>inf){
        if(!(mag&quiet))*fpsr|=1;
        return fpcr&UINT64_C(0x02000000)?inf|quiet:x|quiet;
    }
    if(!mag){*fpsr|=2;return sign|inf;} /* DZC */
    if(sqrt&&sign){*fpsr|=1;return inf|quiet;}
    if(mag==inf)return sign;
    if(!sqrt&&mag<UINT32_C(0x00200000)){
        *fpsr|=0x14; /* OFC | IXC */
        return sign|((rm==0||(rm==1&&!sign)||(rm==2&&sign))?inf:inf-1);
    }
    if(!sqrt&&(fpcr&UINT64_C(0x01000000))&&mag>=UINT32_C(0x7e800000)){*fpsr|=8;return sign;}
    unsigned frac=mag&UINT32_C(0x007fffff);
    int exp=(int)(mag>>23);
    if(!exp){
        const unsigned shift=(unsigned)__builtin_clz(frac)-8;
        frac=(frac<<shift)&UINT32_C(0x007fffff);
        exp=1-(int)shift;
    }
    if(sqrt){
        const unsigned index=(exp%2?0:128)+(frac>>16);
        return ((uint32_t)((380-exp)/2)<<23)|((uint32_t)aot_rsqrte_frac[index]<<15);
    }
    const int out_exp=253-exp;
    const uint32_t out_frac=(uint32_t)aot_recpe_frac[frac>>15]<<15;
    if(out_exp<=0)return sign|((UINT32_C(0x00800000)|out_frac)>>(1-out_exp));
    return sign|((uint32_t)out_exp<<23)|out_frac;
}
static inline int aot_vec_fp32_recip_est(GuestContext*c,unsigned rd,unsigned rn,int sqrt) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    uint64_t out[2]={0,0},flags=c->fpsr;
    for(unsigned i=0;i<4;++i){
        const uint32_t word=(uint32_t)aot_lane(c->vreg[rn],4,i);
        aot_set_lane(out,4,i,aot_fp32_recip_est(word,sqrt,c->fpcr,&flags));
    }
    memcpy(c->vreg[rd],out,16);c->fpsr=flags;
    return 1;
}
/* Round n * 2^scale to nearest-even. A nonzero reciprocal-step result
 * cannot be subnormal: cancellation requires a product near 2 or 3,
 * where a binary32 product's 48-bit significand has spacing >= 2^-47. */
static inline uint32_t aot_fp32_step_round(__uint128_t n,int scale,uint32_t sign,uint64_t*fpsr) {
    if(!n)return 0;
    const uint64_t hi=(uint64_t)(n>>64);
    const int top=hi?127-__builtin_clzll(hi):63-__builtin_clzll((uint64_t)n);
    int exp=top+scale;
    uint32_t sig;
    if(top<=23)sig=(uint32_t)n<<(23-top);
    else{
        const unsigned shift=(unsigned)(top-23);
        const __uint128_t half=(__uint128_t)1<<(shift-1);
        const __uint128_t discarded=n&((half<<1)-1);
        sig=(uint32_t)(n>>shift);
        if(discarded)*fpsr|=0x10; /* IXC */
        if(discarded>half||(discarded==half&&(sig&1)))++sig;
        if(sig==0x01000000){sig>>=1;++exp;}
    }
    if(exp>127){*fpsr|=0x14;return sign|UINT32_C(0x7f800000);}
    return sign|((uint32_t)(exp+127)<<23)|(sig&UINT32_C(0x007fffff));
}
/* FRECPS and FRSQRTS are fused, not approximate reciprocal estimates.
 * Work in an integer lattice to round once, without relying on host FMA. */
static inline uint32_t aot_fp32_recip_step(uint32_t a,uint32_t b,int sqrt,uint64_t*fpsr) {
    const uint32_t signbit=UINT32_C(0x80000000),inf=UINT32_C(0x7f800000),q=UINT32_C(0x00400000);
    const uint32_t bias_bits=sqrt?UINT32_C(0x3fc00000):UINT32_C(0x40000000);
    a^=signbit; /* Arm negates the first operand before NaN processing. */
    const uint32_t ax=a&~signbit,bx=b&~signbit,term_sign=(a^b)&signbit;
    if(ax>inf||bx>inf){
        if(ax>inf&&!(a&q)){*fpsr|=1;return a|q;}
        if(bx>inf&&!(b&q)){*fpsr|=1;return b|q;}
        return ax>inf?a:b;
    }
    if(!ax||!bx)return bias_bits; /* includes 0 times infinity */
    if(ax==inf||bx==inf)return term_sign|inf;
    const int ae=(int)(ax>>23),be=(int)(bx>>23);
    const uint32_t ma=(ax&0x007fffff)|(ae?0x00800000:0),mb=(bx&0x007fffff)|(be?0x00800000:0);
    const uint64_t p=(uint64_t)ma*mb;
    const int e=(ae?ae:1)+(be?be:1)-300;
    if(e< -75){
        // Below either midpoint adjacent to the bias, but nonzero.
        *fpsr|=0x10;
        return bias_bits;
    }
    if(e>79){
        /* Both inputs are normal here. The constant is less than a
         * quarter of a product unit; only its direction at a tie matters. */
        const uint64_t sticky=(p<<2)+(term_sign?UINT64_MAX:UINT64_C(1));
        return aot_fp32_step_round(sticky,e-2-sqrt,term_sign,fpsr);
    }
    const int scale=e<0?e:0;
    const __uint128_t prod=(__uint128_t)p<<(e-scale),bias=(__uint128_t)(sqrt?3:2)<<-scale;
    if(!term_sign)return aot_fp32_step_round(bias+prod,scale-sqrt,0,fpsr);
    if(prod>bias)return aot_fp32_step_round(prod-bias,scale-sqrt,signbit,fpsr);
    return aot_fp32_step_round(bias-prod,scale-sqrt,0,fpsr);
}
/* Nondefault control path: exact aligned integer product and bias, rounded
 * once after scaling. Keep the original nearest-even fast path. */
static inline uint32_t aot_fp32_recip_step_control(uint32_t a,uint32_t b,int sqrt,
                                                   uint64_t fpcr,uint64_t*fpsr){
    const uint32_t sign=UINT32_C(0x80000000),inf=UINT32_C(0x7f800000),q=UINT32_C(0x00400000);
    const unsigned rm=(unsigned)(fpcr>>22)&3;
    const int dn=(fpcr&UINT64_C(0x02000000))!=0;
    if(fpcr&UINT64_C(0x01000000)){
        if((a&~sign)&&((a&~sign)<UINT32_C(0x00800000))){a&=sign;*fpsr|=0x80;}
        if((b&~sign)&&((b&~sign)<UINT32_C(0x00800000))){b&=sign;*fpsr|=0x80;}
    }
    a^=sign;
    const uint32_t ax=a&~sign,bx=b&~sign,ps=(a^b)&sign;
    if(ax>inf||bx>inf){
        uint32_t v=ax>inf?a:b;
        if(ax>inf&&!(a&q)){*fpsr|=1;v=a|q;}
        else if(bx>inf&&!(b&q)){*fpsr|=1;v=b|q;}
        return dn?inf|q:v;
    }
    if(!ax||!bx)return sqrt?UINT32_C(0x3fc00000):UINT32_C(0x40000000);
    if(ax==inf||bx==inf)return ps|inf;
    const int ae=(int)(ax>>23),be=(int)(bx>>23);
    const uint32_t ma=(ax&0x007fffff)|(ae?0x00800000:0),mb=(bx&0x007fffff)|(be?0x00800000:0);
    const uint64_t p=(uint64_t)ma*mb;
    const int e=(ae?ae:1)+(be?be:1)-300;
    const int top=(int)aot_u128_top(p)+e,scale=(top>1?top:1)-126;
    const __uint128_t prod=aot_u128_align(p,e-scale),bias=aot_u128_align(sqrt?3:2,-scale);
    if(!ps)return (uint32_t)aot_fp_round128(bias+prod,scale-sqrt,0,32,rm,0,fpsr);
    if(prod==bias)return rm==2?sign:0;
    return prod>bias?(uint32_t)aot_fp_round128(prod-bias,scale-sqrt,sign,32,rm,0,fpsr):
        (uint32_t)aot_fp_round128(bias-prod,scale-sqrt,0,32,rm,0,fpsr);
}
static inline int aot_vec_fp32_recip_step(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,int sqrt) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    uint64_t result[2]={0,0},flags=c->fpsr;
    for(unsigned i=0;i<4;++i){
        const uint32_t a=(uint32_t)aot_lane(c->vreg[rn],4,i),b=(uint32_t)aot_lane(c->vreg[rm],4,i);
        aot_set_lane(result,4,i,c->fpcr?aot_fp32_recip_step_control(a,b,sqrt,c->fpcr,&flags):aot_fp32_recip_step(a,b,sqrt,&flags));
    }
    memcpy(c->vreg[rd],result,16);c->fpsr=flags;
    return 1;
}
/* Baseline SSE2 integer comparisons preserve exact FP32 ordering, even
 * for subnormals, without touching the host FP controls. */
static inline __m128i aot_fp32_order(__m128i bits,__m128i magnitude) {
    const __m128i zero=_mm_setzero_si128();
    // Normalize signed zeros, then map negative floats to signed keys.
    const __m128i x=_mm_andnot_si128(_mm_cmpeq_epi32(magnitude,zero),bits);
    return _mm_xor_si128(x,_mm_srli_epi32(_mm_srai_epi32(x,31),1));
}
static inline int aot_vec_fp32_compare(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,
                                       unsigned total,unsigned op,int zero) {
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    const __m128i z=_mm_setzero_si128(),all=_mm_set1_epi32(-1);
    const __m128i mag=_mm_set1_epi32(0x7fffffff),inf=_mm_set1_epi32(0x7f800000);
    __m128i a,b=z;
    memcpy(&a,c->vreg[rn],16);if(!zero)memcpy(&b,c->vreg[rm],16);
    __m128i am=_mm_and_si128(a,mag),bm=_mm_and_si128(b,mag);
    if(c->fpcr&UINT64_C(0x01000000)){
        const __m128i normal=_mm_set1_epi32(0x00800000);
        const __m128i ad=_mm_andnot_si128(_mm_cmpeq_epi32(am,z),_mm_cmpgt_epi32(normal,am));
        const __m128i bd=_mm_andnot_si128(_mm_cmpeq_epi32(bm,z),_mm_cmpgt_epi32(normal,bm));
        if(_mm_movemask_ps(_mm_castsi128_ps(_mm_or_si128(ad,bd)))&(total==8?3:15))c->fpsr|=0x80;
        a=_mm_andnot_si128(_mm_and_si128(ad,mag),a);
        b=_mm_andnot_si128(_mm_and_si128(bd,mag),b);
        am=_mm_andnot_si128(ad,am);bm=_mm_andnot_si128(bd,bm);
    }
    const __m128i an=_mm_cmpgt_epi32(am,inf),bn=_mm_cmpgt_epi32(bm,inf);
    const __m128i unordered=_mm_or_si128(an,bn);
    __m128i invalid=unordered;
    if(op==0){
        const __m128i qbit=_mm_set1_epi32(0x00400000);
        invalid=_mm_or_si128(_mm_and_si128(an,_mm_cmpeq_epi32(_mm_and_si128(a,qbit),z)),
                             _mm_and_si128(bn,_mm_cmpeq_epi32(_mm_and_si128(b,qbit),z)));
    }
    const __m128i ka=aot_fp32_order(a,am),kb=aot_fp32_order(b,bm);
    __m128i mask=op==0?_mm_cmpeq_epi32(ka,kb):op==1?_mm_cmpgt_epi32(ka,kb):
                 op==2?_mm_xor_si128(_mm_cmpgt_epi32(kb,ka),all):_mm_cmpgt_epi32(kb,ka);
    mask=_mm_andnot_si128(unordered,mask);
    // Only active lanes can signal. The inactive high half of a 2S result is zero.
    if(total==8)mask=_mm_unpacklo_epi64(mask,z);
    if(_mm_movemask_ps(_mm_castsi128_ps(invalid))&(total==8?3:15))c->fpsr|=1;
    memcpy(c->vreg[rd],&mask,16);
    return 1;
}
/* Pairwise add reads adjacent lanes before making any destination or FPSR
 * changes. An unsupported later lane leaves the original state intact. */
static inline int aot_vec_fp_pair_add(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,
                                      unsigned width,unsigned total,int scalar) {
    uint64_t result[2]={0,0},flags=c->fpsr;
    const unsigned bytes=width/8,lanes=total/bytes,half=lanes/2;
    for(unsigned i=0;i<lanes;++i){
        const unsigned r=scalar||i<half?rn:rm;
        const unsigned lane=scalar||i<half?i*2:(i-half)*2;
        const uint64_t a=aot_lane(c->vreg[r],bytes,lane),b=aot_lane(c->vreg[r],bytes,lane+1);
        uint64_t value;
        if(!aot_fp_bits(a,b,width,0,c->fpcr,&flags,&value)){c->halted=2;return 0;}
        aot_set_lane(result,bytes,i,value);
    }
    memcpy(c->vreg[rd],result,16);c->fpsr=flags;
    return 1;
}
/* Cortex-A57 FABS/FNEG are bit operations independent of defined FPCR
 * controls, including trap enables; they do not quiet signaling NaNs. */
static inline int aot_vec_fp_sign(GuestContext*c,unsigned rd,unsigned rn,unsigned width,
                                  unsigned total,int negate) {
    if(c->fpcr&~UINT64_C(0x07c09f00)){c->halted=2;return 0;}
    const uint64_t sign=width==32?UINT64_C(0x8000000080000000):UINT64_C(0x8000000000000000);
    const uint64_t lo=c->vreg[rn][0],hi=c->vreg[rn][1];
    c->vreg[rd][0]=negate?lo^sign:lo&~sign;
    c->vreg[rd][1]=total==8?0:negate?hi^sign:hi&~sign;
    return 1;
}
static inline int aot_vec_fp(GuestContext*c,unsigned rd,unsigned rn,unsigned rm,unsigned width,unsigned total,unsigned op) {
#ifndef KART_AOT_SCALAR_FP
    /* FP32 packed remains opt-in until its revised implementation wins a
     * measured A/B gate. The measured FP64 improvement stays enabled. */
#ifdef KART_AOT_PACKED_FP32
    if(aot_vec_fp_packed(c,rd,rn,rm,width,total,op))return 1;
#else
    if(width==64&&aot_vec_fp_packed(c,rd,rn,rm,width,total,op))return 1;
#endif
#endif
    return aot_vec_fp_lanes(c,rd,rn,rm,width,total,op,-1);
}
static inline int aot_fp_compare(GuestContext*c,unsigned rn,unsigned rm,unsigned width,int zero,int signal) {
    const uint64_t sign=UINT64_C(1)<<(width-1),mask=width==32?UINT32_MAX:UINT64_MAX;
    const uint64_t exp=width==32?UINT64_C(0x7f800000):UINT64_C(0x7ff0000000000000);
    const uint64_t frac=width==32?UINT64_C(0x007fffff):UINT64_C(0x000fffffffffffff),quiet=(frac+1)>>1;
    uint64_t a=c->vreg[rn][0]&mask,b=zero?0:c->vreg[rm][0]&mask;
    /* RMode, DN and AHP do not change FP32/64 comparison results.
     * FZ flushes signed subnormal inputs and records IDC; reject traps. */
    if(c->fpcr&~UINT64_C(0x07c00000)){c->halted=2;return 0;}
    if(c->fpcr&UINT64_C(0x01000000)){
        if(aot_fp_denormal(a,exp,frac)){a&=sign;c->fpsr|=0x80;}
        if(aot_fp_denormal(b,exp,frac)){b&=sign;c->fpsr|=0x80;}
    }
    const int an=aot_fp_nan(a,exp,frac),bn=aot_fp_nan(b,exp,frac);
    if(an||bn){
        c->n=0;c->z=0;c->c=1;c->v=1;
        if(signal||(an&&!(a&quiet))||(bn&&!(b&quiet)))c->fpsr|=1;
        return 1;
    }
    const int equal=a==b||((a&~sign)==0&&(b&~sign)==0);
    const int less=!equal&&((a^b)&sign?(a&sign)!=0:(a&sign)?a>b:a<b);
    c->n=less;c->z=equal;c->c=!less;c->v=0;return 1;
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
/* FM1: pinned 4 KiB pages, 32-byte entries, two attribute bits.
 * The host owns the mapping and enables it only while its table/backing
 * lifetime is valid. The pointer part is a biased host address, not a
 * page-start pointer. Only ordinary mapped memory is eligible. */
enum { AOT_FM_PAGE_BITS=12, AOT_FM_STRIDE_LOG2=5 };
#define AOT_FM_PTR_MASK (UINT64_MAX-UINT64_C(3))
#define AOT_FM_LIMIT (UINT64_C(1)<<39)
_Static_assert(sizeof(uintptr_t)==8,"FM1 host pointer size");
_Static_assert(offsetof(GuestContext,fm_table)==872,"FM1 table offset");
_Static_assert(offsetof(GuestContext,fm_limit)==880,"FM1 limit offset");
_Static_assert(__atomic_always_lock_free(8,0),"FM1 atomic entry load");
static inline unsigned aot_fm_layout(uint32_t bits,uint32_t stride,uint64_t mask,uint32_t table,uint32_t limit) {
    return bits==AOT_FM_PAGE_BITS&&stride==AOT_FM_STRIDE_LOG2&&mask==AOT_FM_PTR_MASK&&
           table==offsetof(GuestContext,fm_table)&&limit==offsetof(GuestContext,fm_limit);
}
static inline const uint8_t* aot_fm_read_span(const GuestContext*c,uint64_t va,unsigned size) {
    if(!c->host_mem||!c->fm_table||!c->fm_limit||c->fm_limit>AOT_FM_LIMIT||
       (c->fm_limit&4095)||((uintptr_t)c->fm_table&7)||va>=c->fm_limit)return NULL;
    if(!(size==1||size==2||size==4||size==8||size==16||size==32)||(va&4095)>4096u-size)return NULL;
    const uint64_t offset=(va>>AOT_FM_PAGE_BITS)<<AOT_FM_STRIDE_LOG2;
    const uint64_t raw=__atomic_load_n((const uint64_t*)(c->fm_table+offset),__ATOMIC_RELAXED);
    const uintptr_t bias=(uintptr_t)(raw&AOT_FM_PTR_MASK);
    if((raw&3)!=1||!bias)return NULL;
    return (const uint8_t*)(bias+(uintptr_t)va);
}
static inline const uint8_t* aot_fm_read_ptr(const GuestContext*c,uint64_t va,unsigned size) {
    if(size>8)return NULL;
    return aot_fm_read_span(c,va,size);
}
/* GG1 v2: configuration/rebase is a quiescent host operation. A cached
 * generation is valid only under the host's non-reuse, mapping-lifetime,
 * watch and invalidation contract. Standalone memory is never cached.
 * The hosted guard-v2 read uses reserved size zero and bit 32 validity.
 * Do not use ordinary data fastmem for a code verification miss. */
_Static_assert(__atomic_always_lock_free(4,0),"GG1 atomic generation word");
/* Keep code verification's cold path out of the emitted hot blocks.
 * No change to generation acquisition, cache eligibility or fault ordering.
 * The inline reference is retained for reproducible A/B measurements. */
#ifdef KART_AOT_INLINE_GUARD
static inline int aot_guard_word(GuestContext*c,uint64_t base,uint64_t offset,uint32_t expected,
                                 const uint32_t* generation,uint32_t* seen,unsigned host_v2) {
    if(offset>UINT64_MAX-base){c->halted=2;return 0;}
    const uint64_t pc=base+offset;
    if(c->pc!=pc){c->halted=2;return 0;}
    const uint32_t g=__atomic_load_n(generation,__ATOMIC_ACQUIRE);
    const int cache=c->host_mem&&host_v2&&g!=0&&g!=UINT32_MAX;
    if(cache&&__atomic_load_n(seen,__ATOMIC_ACQUIRE)==g)return 1;
    uint64_t actual=0;
    if(c->host_mem){
        const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
        if(!host_v2||!h->load){c->halted=2;return 0;}
        actual=h->load(h->user,pc,0);
        if(c->halted||!(actual&(UINT64_C(1)<<32))){c->halted=2;return 0;}
    }else{
        if(!c->mem||pc<c->mem_base_vaddr||c->mem_size<4||
           pc-c->mem_base_vaddr>c->mem_size-4){c->halted=2;return 0;}
        memcpy(&actual,c->mem+(pc-c->mem_base_vaddr),4);
    }
    if((uint32_t)actual!=expected||__atomic_load_n(generation,__ATOMIC_ACQUIRE)!=g){
        c->halted=2;return 0;
    }
    if(cache)__atomic_store_n(seen,g,__ATOMIC_RELEASE);
    return 1;
}
#else
__attribute__((noinline,cold,unused))
static int aot_guard_miss(GuestContext*c,uint64_t pc,uint32_t expected,
                          const uint32_t* generation,uint32_t* seen,
                          unsigned host_v2,uint32_t g,int cache) {
    uint64_t actual=0;
    if(c->host_mem){
        const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
        if(!host_v2||!h->load){c->halted=2;return 0;}
        actual=h->load(h->user,pc,0);
        if(c->halted||!(actual&(UINT64_C(1)<<32))){c->halted=2;return 0;}
    }else{
        if(!c->mem||pc<c->mem_base_vaddr||c->mem_size<4||
           pc-c->mem_base_vaddr>c->mem_size-4){c->halted=2;return 0;}
        memcpy(&actual,c->mem+(pc-c->mem_base_vaddr),4);
    }
    if((uint32_t)actual!=expected||__atomic_load_n(generation,__ATOMIC_ACQUIRE)!=g){
        c->halted=2;return 0;
    }
    if(cache)__atomic_store_n(seen,g,__ATOMIC_RELEASE);
    return 1;
}
static inline int aot_guard_word(GuestContext*c,uint64_t base,uint64_t offset,uint32_t expected,
                                 const uint32_t* generation,uint32_t* seen,unsigned host_v2) {
    if(offset>UINT64_MAX-base){c->halted=2;return 0;}
    const uint64_t pc=base+offset;
    if(c->pc!=pc){c->halted=2;return 0;}
    const uint32_t g=__atomic_load_n(generation,__ATOMIC_ACQUIRE);
    const int cache=c->host_mem&&host_v2&&g!=0&&g!=UINT32_MAX;
    if(cache&&__atomic_load_n(seen,__ATOMIC_ACQUIRE)==g)return 1;
    return aot_guard_miss(c,pc,expected,generation,seen,host_v2,g,cache);
}
#endif
/* A57 naturally aligned ordinary 8/16/32/64-bit accesses are single-copy
 * atomic. A runtime-sized memcpy can be lowered into tearing byte loads,
 * even for a naturally aligned guest address. Keep aligned loads relaxed:
 * ordering is provided separately by the guest's barriers/acquire/release.
 * Unaligned normal-memory accesses may tear at byte boundaries. */
static inline uint64_t aot_scalar_read(const uint8_t*p,unsigned size) {
    if(!((uintptr_t)p&(size-1))){
        switch(size){
        case 1:return __atomic_load_n(p,__ATOMIC_RELAXED);
        case 2:return __atomic_load_n((const uint16_t*)p,__ATOMIC_RELAXED);
        case 4:return __atomic_load_n((const uint32_t*)p,__ATOMIC_RELAXED);
        case 8:return __atomic_load_n((const uint64_t*)p,__ATOMIC_RELAXED);
        }
    }
    uint64_t value=0;
    for(unsigned i=0;i<size;++i)value|=(uint64_t)__atomic_load_n(p+i,__ATOMIC_RELAXED)<<(8*i);
    return value;
}
static inline void aot_scalar_write(uint8_t*p,unsigned size,uint64_t value) {
    if(!((uintptr_t)p&(size-1))){
        switch(size){
        case 1:__atomic_store_n(p,(uint8_t)value,__ATOMIC_RELAXED);return;
        case 2:__atomic_store_n((uint16_t*)p,(uint16_t)value,__ATOMIC_RELAXED);return;
        case 4:__atomic_store_n((uint32_t*)p,(uint32_t)value,__ATOMIC_RELAXED);return;
        case 8:__atomic_store_n((uint64_t*)p,value,__ATOMIC_RELAXED);return;
        }
    }
    for(unsigned i=0;i<size;++i)__atomic_store_n(p+i,(uint8_t)(value>>(8*i)),__ATOMIC_RELAXED);
}
static inline int aot_scalar_size(unsigned size) {return size==1||size==2||size==4||size==8;}
static inline uint64_t aot_load(GuestContext*c,uint64_t addr,unsigned size) {
    if(!aot_scalar_size(size)){c->halted=2;return 0;}
    const uint8_t* direct=aot_fm_read_ptr(c,addr,size);
    if(direct)return aot_scalar_read(direct,size);
    if(c->host_mem){
        const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
        if(!h->load)abort();
        return h->load(h->user,addr,size);
    }
    if(!c->mem||addr<c->mem_base_vaddr||size>c->mem_size||addr-c->mem_base_vaddr>c->mem_size-size){c->halted=2;return 0;}
    return aot_scalar_read(c->mem+(addr-c->mem_base_vaddr),size);
}
/* Pair reads: one page-table lookup for two normal-memory loads when the
 * entire pair fits in the same mapped page. Do not fuse callbacks, writes,
 * exclusive accesses or cross-page reads. Destination commit remains in
 * the caller, after both reads succeed. */
static inline int aot_load_pair(GuestContext*c,uint64_t addr,unsigned size,uint64_t*lo,uint64_t*hi){
#ifndef KART_AOT_SCALAR_PAIR
    if(size==4||size==8){
        const uint8_t* p=aot_fm_read_span(c,addr,2*size);
        if(p){
            *lo=aot_scalar_read(p,size);*hi=aot_scalar_read(p+size,size);return 1;
        }
    }
#endif
    uint64_t a=aot_load(c,addr,size);if(c->halted)return 0;
    uint64_t b=aot_load(c,addr+size,size);if(c->halted)return 0;
    *lo=a;*hi=b;return 1;
}
static inline void aot_store(GuestContext*c,uint64_t addr,unsigned size,uint64_t value) {
    if(!aot_scalar_size(size)){c->halted=2;return;}
    if(c->host_mem){
        const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
        if(!h->store)abort();
        h->store(h->user,addr,size,value);return;
    }
    if(!c->mem||addr<c->mem_base_vaddr||size>c->mem_size||addr-c->mem_base_vaddr>c->mem_size-size){c->halted=2;return;}
    aot_scalar_write(c->mem+(addr-c->mem_base_vaddr),size,value);
}
/* LDAR must perform one naturally aligned atomic load, not memcpy with a
 * runtime byte count: unoptimized compilers may lower that to byte copies.
 * The pinned host's ordinary scalar callbacks likewise use single-copy
 * atomic accesses for naturally aligned memory. */
static inline const uint8_t* aot_ordered_ptr(GuestContext*c,uint64_t addr,unsigned size) {
    if(c->host_mem)return aot_fm_read_ptr(c,addr,size);
    if(!c->mem||addr<c->mem_base_vaddr||size>c->mem_size||
       addr-c->mem_base_vaddr>c->mem_size-size)return NULL;
    return c->mem+(addr-c->mem_base_vaddr);
}
static inline uint64_t aot_ordered_load(GuestContext*c,uint64_t addr,unsigned size) {
    if(!(size==1||size==2||size==4||size==8)||(addr&(size-1))){c->halted=2;return 0;}
    const uint8_t*p=aot_ordered_ptr(c,addr,size);
    if(p&&!((uintptr_t)p&(size-1))){
        switch(size){
        case 1:return __atomic_load_n((const uint8_t*)p,__ATOMIC_ACQUIRE);
        case 2:return __atomic_load_n((const uint16_t*)p,__ATOMIC_ACQUIRE);
        case 4:return __atomic_load_n((const uint32_t*)p,__ATOMIC_ACQUIRE);
        default:return __atomic_load_n((const uint64_t*)p,__ATOMIC_ACQUIRE);
        }
    }
    if(!c->host_mem){c->halted=2;return 0;}
    const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
    if(!h->load){c->halted=2;return 0;}
    uint64_t v=h->load(h->user,addr,size);
    atomic_thread_fence(memory_order_acquire);return v;
}
static inline void aot_ordered_store(GuestContext*c,uint64_t addr,unsigned size,uint64_t value) {
    if(!(size==1||size==2||size==4||size==8)||(addr&(size-1))){c->halted=2;return;}
    if(c->host_mem){atomic_thread_fence(memory_order_release);aot_store(c,addr,size,value);return;}
    uint8_t*p=(uint8_t*)aot_ordered_ptr(c,addr,size);
    if(!p||((uintptr_t)p&(size-1))){c->halted=2;return;}
    switch(size){
    case 1:__atomic_store_n((uint8_t*)p,(uint8_t)value,__ATOMIC_RELEASE);break;
    case 2:__atomic_store_n((uint16_t*)p,(uint16_t)value,__ATOMIC_RELEASE);break;
    case 4:__atomic_store_n((uint32_t*)p,(uint32_t)value,__ATOMIC_RELEASE);break;
    default:__atomic_store_n((uint64_t*)p,value,__ATOMIC_RELEASE);break;
    }
}
/* LD2 commits each lane in memory order. Only a proven wholly readable FM1
 * page can bypass the ordered fault/callback path. */
static inline int aot_load_interleaved_pair(GuestContext*c,uint64_t addr,unsigned rt,
                                            unsigned total,unsigned lane) {
    const unsigned next=(rt+1)&31;
    const uint8_t* p=aot_fm_read_span(c,addr,2*total);
    if(p){
        uint64_t a[2]={0,0},b[2]={0,0};
        for(unsigned i=0;i<total/lane;++i){
            uint64_t x=aot_scalar_read(p+2*i*lane,lane),y=aot_scalar_read(p+(2*i+1)*lane,lane);
            memcpy((uint8_t*)a+i*lane,&x,lane);
            memcpy((uint8_t*)b+i*lane,&y,lane);
        }
        memcpy(c->vreg[rt],a,sizeof a);
        memcpy(c->vreg[next],b,sizeof b);
        return 1;
    }
    for(unsigned i=0;i<total/lane;++i){
        uint64_t a=aot_load(c,addr,lane);if(c->halted)return 0;
        aot_set_lane(c->vreg[rt],lane,i,a);
        if(total==8)c->vreg[rt][1]=0;
        uint64_t b=aot_load(c,addr+lane,lane);if(c->halted)return 0;
        aot_set_lane(c->vreg[next],lane,i,b);
        if(total==8)c->vreg[next][1]=0;
        addr+=2*lane;
    }
    return 1;
}
/* ST2/ST4 write the first lane of each register, then the second lane,
 * etc. Preserve an already-written prefix when an element faults. */
static inline int aot_store_interleaved(GuestContext*c,uint64_t addr,unsigned rt,
                                       unsigned total,unsigned lane,unsigned count) {
    for(unsigned i=0;i<total/lane;++i)for(unsigned j=0;j<count;++j){
        aot_store(c,addr,lane,aot_lane(c->vreg[(rt+j)&31],lane,i));if(c->halted)return 0;
        addr+=lane;
    }
    return 1;
}
static inline uint64_t aot_excl_load(GuestContext*c,uint64_t addr,unsigned size) {
    const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
    if(!h||!h->excl_load||(addr&(size-1))){c->halted=2;return 0;}
    return h->excl_load(h->user,addr,size);
}
static inline uint32_t aot_excl_store(GuestContext*c,uint64_t addr,unsigned size,uint64_t value) {
    const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
    if(!h||!h->excl_store||(addr&(size-1))){c->halted=2;return 1;}
    return h->excl_store(h->user,addr,size,value);
}
/* ABI6 pair callbacks are beyond the experimental six-field prefix.
 * A host must explicitly attest to the extended layout, or provide the
 * full pinned production ABI. Never read the tail of an unnegotiated prefix.
 * Size is per register, and the entire pair has one reservation. */
typedef void (*PairLoad)(void*,uint64_t,uint32_t,uint64_t*,uint64_t*);
typedef uint32_t (*PairStore)(void*,uint64_t,uint32_t,uint64_t,uint64_t);
typedef struct {
    HostMemoryPrefix prefix;
    uint64_t (*read_cntpct)(void*);
    PairLoad load_pair;
    PairStore store_pair;
} HostMemoryPairPrefix;
_Static_assert(offsetof(HostMemoryPairPrefix,read_cntpct)==48,"ABI6 counter callback");
_Static_assert(offsetof(HostMemoryPairPrefix,load_pair)==56,"ABI6 pair load");
static inline unsigned aot_cntpct_layout(uint32_t version,uint32_t offset,uint32_t bytes){
    return version==1&&offset==offsetof(HostMemoryPairPrefix,read_cntpct)&&
           bytes==offsetof(HostMemoryPairPrefix,load_pair);
}
static inline int aot_read_bound_cntpct(GuestContext*c,unsigned ready,uint64_t*out){
    if(!ready||!c->host_mem){c->halted=2;return 0;}
    AotCntpctCallback read;
    memcpy(&read,(const uint8_t*)c->host_mem+offsetof(HostMemoryPairPrefix,read_cntpct),sizeof read);
    return aot_read_cntpct(c,read,out);
}
_Static_assert(offsetof(HostMemoryPairPrefix,store_pair)==64,"ABI6 pair store");
_Static_assert(sizeof(HostMemoryPairPrefix)==72,"ABI6 pair prefix size");
static inline unsigned aot_pair_layout(uint32_t load,uint32_t store,uint32_t bytes) {
    return load==offsetof(HostMemoryPairPrefix,load_pair)&&
           store==offsetof(HostMemoryPairPrefix,store_pair)&&bytes==sizeof(HostMemoryPairPrefix);
}
static inline int aot_pair_address(GuestContext*c,unsigned ready,uint64_t addr,unsigned size) {
    if(!ready||!c->host_mem||(size!=4&&size!=8)||(addr&(2*size-1))||
       addr>UINT64_MAX-(2*size-1)){c->halted=2;return 0;}
    return 1;
}
static inline int aot_excl_load_pair(GuestContext*c,unsigned ready,uint64_t addr,unsigned size,uint64_t*lo,uint64_t*hi) {
    if(!aot_pair_address(c,ready,addr,size))return 0;
    HostMemoryPairPrefix h;
    memcpy(&h,c->host_mem,sizeof h);
    if(!h.load_pair){c->halted=2;return 0;}
    h.load_pair(h.prefix.user,addr,size,lo,hi);
    return !c->halted;
}
static inline int aot_excl_store_pair(GuestContext*c,unsigned ready,uint64_t addr,unsigned size,uint64_t lo,uint64_t hi,uint32_t*status) {
    if(!aot_pair_address(c,ready,addr,size))return 0;
    HostMemoryPairPrefix h;
    memcpy(&h,c->host_mem,sizeof h);
    if(!h.store_pair){c->halted=2;return 0;}
    if(size==4){lo=(uint32_t)lo;hi=(uint32_t)hi;}
    uint32_t r=h.store_pair(h.prefix.user,addr,size,lo,hi);
    if(c->halted)return 0;
    if(r>1){c->halted=2;return 0;}
    *status=r;return 1;
}
/* Experimental LSE v1 extension: not part of production ABI6. The
 * callback performs ONE indivisible RMW or CAS, validates read/write access
 * even on compare mismatch, and observes the requested order (bit 0 acquire,
 * bit 1 release). It returns 1 and the old value on success, including CAS
 * mismatch; 0 is a fault with no memory mutation. No scalar fallback.
 * The host and callback lifetime/configuration are quiescent operations. */
typedef unsigned (*AotLseCallback)(void*,uint64_t,uint32_t,uint32_t,uint32_t,
                                  uint64_t,uint64_t,uint64_t*);
static inline int aot_lse(GuestContext*c,AotLseCallback callback,uint64_t addr,
                          unsigned size,unsigned kind,unsigned flags,uint64_t value,
                          uint64_t compare,uint64_t*out) {
    const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
    if(!h||!callback||(size!=1&&size!=2&&size!=4&&size!=8)||
       (addr&(size-1))||kind>9||flags>3){c->halted=2;return 0;}
    const uint64_t mask=UINT64_MAX>>(64-size*8);
    uint64_t old=0;
    unsigned ok=callback(h->user,addr,size,kind,flags,value&mask,compare&mask,&old);
    if(ok!=1||c->halted){c->halted=2;return 0;}
    *out=old&mask;return 1;
}
static inline void aot_clear_excl(GuestContext*c) {
    const HostMemoryPrefix*h=(const HostMemoryPrefix*)c->host_mem;
    if(!h||!h->clear_excl){c->halted=2;return;}
    h->clear_excl(h->user);
}
#endif
