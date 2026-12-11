// SPDX-License-Identifier: GPL-3.0-or-later
#include "../native_byte_ops.h"
#include <algorithm>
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

void TestSnapshot() {
    using KartRuntime::NativeBytes::CopySnapshot;
    std::array<uint8_t, 32768> memory{}, expected{};
    std::mt19937 rng(312);
    for (unsigned k = 0; k < 2048; ++k) {
        for (auto& x : memory) x = static_cast<uint8_t>(rng());
        expected = memory;
        const std::size_t n = rng() % 16385, src = rng() % (32769 - n), dst = rng() % (32769 - n);
        std::memmove(expected.data()+dst, expected.data()+src,n);
        bool read_done=false;
        const bool ok=CopySnapshot(n,[&](uint8_t* tmp,std::size_t count) {
            for(std::size_t i=0;i<count;) {
                auto part=std::min<std::size_t>(count-i,4096-((src+i)&4095));
                std::memcpy(tmp+i,memory.data()+src+i,part); i+=part;
            }
            read_done=true; return true;
        },[&](const uint8_t* tmp,std::size_t count) {
            assert(read_done);
            for(std::size_t i=0;i<count;) {
                auto part=std::min<std::size_t>(count-i,4096-((dst+i)&4095));
                std::memcpy(memory.data()+dst+i,tmp+i,part); i+=part;
            }
        });
        assert(ok && memory==expected);
    }
    // Exhaust small sizes across overlapping page boundaries, including
    // both sides of the stack/heap cutoff.
    for (std::size_t n=1; n<=768; ++n) {
        for (const bool reverse : {false, true}) {
            for (std::size_t i=0; i<8192; ++i) memory[i]=static_cast<uint8_t>(i*19+i/113);
            expected=memory;
            const std::size_t start=4096-n/2;
            const std::size_t src=start+(reverse?1:0), dst=start+(reverse?0:1);
            std::memmove(expected.data()+dst,expected.data()+src,n);
            assert(CopySnapshot(n,[&](uint8_t* scratch,std::size_t size) {
                std::memcpy(scratch,memory.data()+src,size);
                // Nested reads must not touch the outer snapshot.
                const auto read_inner=[](uint8_t* p,std::size_t) { p[0]=0x19; return true; };
                const auto write_inner=[&](const uint8_t* p,std::size_t) {
                    assert(p!=scratch && p[0]==0x19);
                };
                assert(CopySnapshot(1,read_inner,write_inner));
                return true;
            },[&](const uint8_t* scratch,std::size_t size) {
                std::memcpy(memory.data()+dst,scratch,size);
            }));
            assert(memory==expected);
        }
    }
    bool wrote=false;
    auto write=[&](const uint8_t*,std::size_t){wrote=true;};
    for (const std::size_t n : {16u,512u,513u,4096u})
        assert(!CopySnapshot(n,[](uint8_t* p,std::size_t){p[0]=1;return false;},write));
    assert(!wrote);
    assert(!CopySnapshot(SIZE_MAX,[](uint8_t*,std::size_t){assert(false);return false;},write));
    assert(CopySnapshot(0,[](uint8_t*,std::size_t){assert(false);return false;},write));
    assert(!wrote);
    std::puts("3584 snapshot overlap/fragment cases plus no-write failure paths passed");
}

int main() {
    TestSnapshot();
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
    // Different events in both vectors must return the first offset.
    // Only the string operation stops at an equal NUL in the prefix.
    a.fill(0x81); b=a;
    a[27]=b[27]=0;
    b[60]=1;
    assert(FirstEvent<true>(a.data(),b.data(),a.size())==27);
    assert(FirstEvent<false>(a.data(),b.data(),a.size())==60);
    b[35]=2;
    assert(FirstEvent<false>(a.data(),b.data(),a.size())==35);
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
