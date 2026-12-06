// SPDX-License-Identifier: GPL-3.0-or-later
#include "direct_memory.h"
#include <cassert>
#include <cerrno>
#include <cstdio>
using namespace KartRuntime::DirectMemory;
#if defined(__linux__) && defined(__x86_64__)
namespace {
int fail_signal=0;
unsigned registrations=0;
bool Missing(uint64_t) { return false; }
bool Other(uint64_t) { return false; }
}
extern "C" int __real_sigaction(int, const struct sigaction*, struct sigaction*);
extern "C" int __wrap_sigaction(int sig, const struct sigaction* sa, struct sigaction* old) {
    if (sa && (sa->sa_flags & SA_SIGINFO) &&
        (sa->sa_sigaction == &Detail::OnSegv || sa->sa_sigaction == &Detail::OnTrap)) {
        ++registrations;
        if (sig == fail_signal) { errno = EPERM; return -1; }
    }
    return __real_sigaction(sig,sa,old);
}
int main() {
    auto* base=static_cast<uint8_t*>(mmap(nullptr,0x3000,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0));
    assert(base!=MAP_FAILED);
    unsigned checks=0;
    auto check=[&](bool ok){assert(ok);++checks;};
    check(!Install(nullptr,0x3000,Missing));
    check(!Install(base,0,Missing));
    check(!Install(base+1,0x3000,Missing));
    check(!Install(base,0x3001,Missing));
    check(!Install(reinterpret_cast<uint8_t*>(UINTPTR_MAX & ~uintptr_t{0xfff}),0x2000,Missing));
    check(registrations==0);
    struct sigaction before_segv{},before_trap{},after{};
    assert(__real_sigaction(SIGSEGV,nullptr,&before_segv)==0);
    assert(__real_sigaction(SIGTRAP,nullptr,&before_trap)==0);
    auto clean=[&]{
        check(Detail::g_base.load()==nullptr && Detail::g_size.load()==0 && Detail::g_is_mapped.load()==nullptr);
        assert(__real_sigaction(SIGSEGV,nullptr,&after)==0);
        check(after.sa_handler==before_segv.sa_handler);
        assert(__real_sigaction(SIGTRAP,nullptr,&after)==0);
        check(after.sa_handler==before_trap.sa_handler);
    };
    fail_signal=SIGSEGV;check(!Install(base,0x3000,Missing));clean();
    fail_signal=SIGTRAP;check(!Install(base,0x3000,Missing));clean();
    fail_signal=0;check(Install(base,0x3000,Missing));
    check(Detail::g_base.load()==base && Detail::g_size.load()==0x3000 && Detail::g_is_mapped.load()==Missing);
    const auto installed=registrations;
    check(Install(base,0x3000,Missing));
    check(!Install(base,0x2000,Missing));
    check(!Install(base,0x3000,Other));
    check(!Install(base+0x1000,0x2000,Missing));
    check(registrations==installed);
    // Real CPU load and store on a PROT_NONE arena, not an emulated signal.
    volatile uint64_t* word=reinterpret_cast<volatile uint64_t*>(base+0x100);
    check(*word==0);*word=0x12345678;check(*word==0);
    check(GetStats().unmapped_reads.load()==1 && GetStats().unmapped_writes.load()==1);
    assert(__real_sigaction(SIGSEGV,&before_segv,nullptr)==0);
    assert(__real_sigaction(SIGTRAP,&before_trap,nullptr)==0);
    assert(munmap(base,0x3000)==0);
    std::printf("PASS %u DM1 install/rollback/fault cases\n",checks);
}
#else
int main(){return 0;}
#endif
