// SPDX-License-Identifier: GPL-3.0-or-later
#include "../native_byte_ops.h"
#include <array>
#include <cassert>
#include <cstdio>
#include <random>
#if defined(__linux__)
#include <sys/mman.h>
#include <unistd.h>
#endif

using KartRuntime::NativeBytes::FirstEvent;

template <bool z>
std::size_t Reference(const uint8_t* a, const uint8_t* b, std::size_t n) {
    for (std::size_t i=0; i<n; ++i)
        if (a[i]!=b[i] || (z && a[i]==0)) return i;
    return n;
}

void Check(const uint8_t* a, const uint8_t* b, std::size_t n) {
    assert(FirstEvent<false>(a,b,n)==Reference<false>(a,b,n));
    assert(FirstEvent<true>(a,b,n)==Reference<true>(a,b,n));
}

void TestSinglePage() {
    using namespace KartRuntime::NativeBytes;
    std::array<uint8_t,8192> a{}, expected{};
    std::mt19937 rng(42);
    unsigned maps=0;
    auto page=[&](uint64_t va)->uint8_t* {
        ++maps;
        return va>=0x1000 && va<0x3000 ? a.data()+va-0x1000 : nullptr;
    };
    for (unsigned k=0; k<20000; ++k) {
        for (auto& x:a) x=static_cast<uint8_t>(rng());
        expected=a;
        const uint64_t d=rng()%8192, s=rng()%8192, n=rng()%4097;
        const bool fits=n<=PageRemaining(d) && n<=PageRemaining(s);
        maps=0;
        const auto r=CopySinglePage(page,0x1000+d,0x1000+s,n);
        if (fits) {
            std::memmove(expected.data()+d,expected.data()+s,n);
            assert(r==PageResult::Done && maps==(n?2u:0u));
        } else assert(r==PageResult::Fragmented && maps==0);
        assert(a==expected);
        maps=0;
        const int value=rng()&255;
        const auto f=FillSinglePage(page,0x1000+d,value,n);
        if (n<=PageRemaining(d)) {
            std::memset(expected.data()+d,value,n);
            assert(f==PageResult::Done && maps==(n?1u:0u));
        } else assert(f==PageResult::Fragmented && maps==0);
        assert(a==expected);
    }
    expected=a; maps=0;
    assert(CopySinglePage(page,0x1000,0x5000,16)==PageResult::Invalid);
    assert(a==expected && maps==2);
    maps=0;
    assert(FillSinglePage(page,UINT64_MAX,0,2)==PageResult::Invalid && maps==0);
    assert(CopySinglePage(page,UINT64_MAX,0,2)==PageResult::Invalid && maps==0);
    assert(CopySinglePage(page,UINT64_MAX,UINT64_MAX,0)==PageResult::Done && maps==0);
    std::puts("40000 randomized copy/fill cases plus invalid mappings/overflow passed");
}

int main() {
    TestSinglePage();
    std::array<uint8_t,256> a{}, b{};
    std::mt19937 rng(73);
    size_t cases=0;
    for (std::size_t off=0; off<16; ++off) {
        for (std::size_t n=0; n<=129; ++n) {
            a.fill(0xff); b.fill(0xff);
            Check(a.data()+off,b.data()+15-off,n); ++cases;
            for (std::size_t at=0; at<n; ++at) {
                a[off+at]=0; b[15-off+at]=0;
                Check(a.data()+off,b.data()+15-off,n); ++cases;
                b[15-off+at]=1;
                Check(a.data()+off,b.data()+15-off,n); ++cases;
                a[off+at]=0xff; b[15-off+at]=0xff;
            }
        }
    }
    for (unsigned k=0; k<10000; ++k) {
        for (auto& x:a) x=static_cast<uint8_t>(rng());
        b=a;
        for (unsigned i=0; i<5; ++i) b[rng()%b.size()]^=static_cast<uint8_t>(rng());
        Check(a.data(),b.data(),rng()%a.size()); ++cases;
    }
#if defined(__linux__)
    const auto page=static_cast<std::size_t>(sysconf(_SC_PAGESIZE));
    auto* p=static_cast<uint8_t*>(mmap(nullptr,page*4,PROT_READ|PROT_WRITE,
                                       MAP_PRIVATE|MAP_ANONYMOUS,-1,0));
    assert(p!=MAP_FAILED);
    assert(mprotect(p+page,page,PROT_NONE)==0);
    assert(mprotect(p+3*page,page,PROT_NONE)==0);
    for (std::size_t n=1; n<=129; ++n) {
        auto* x=p+page-n; auto* y=p+3*page-n;
        for (std::size_t i=0; i<n; ++i) x[i]=y[i]=1;
        Check(x,y,n); ++cases;
        y[n-1]=0;
        Check(x,y,n); ++cases;
    }
    munmap(p,page*4);
#endif
    std::printf("%zu span cases passed (both modes)\n",cases);
}
