// SPDX-License-Identifier: GPL-3.0-or-later
#include "../guest_module_layout.h"
#include <array>
#include <cassert>
#include <iostream>
using namespace KartRuntime;
int main() {
    const std::array<std::string_view,3> expected{"rtld", "main", "sdk"};
    const std::array<GuestModuleLayout,3> good{{
        {"rtld",0x1000,0x2000,0,0x1000,0},
        {"main",0x3000,0x5000,0x1000,0x2000,0x1004},
        {"sdk",0x9000,0x3000,0,0x1000,0xffc}
    }};
    unsigned n=0;
    auto check=[&](auto layouts, GuestLayoutError error, std::size_t index=0,
                   std::uint64_t begin=0x1000, std::uint64_t end=0xc000,
                   std::uint64_t page=0x1000) {
        const auto r=ValidateGuestModuleLayouts(expected,layouts,begin,end,page);
        assert(r.error==error && r.module==index); ++n;
    };
    check(good,GuestLayoutError::None);
    check(std::span{good}.first(2),GuestLayoutError::ModuleCount);
    check(std::span<const GuestModuleLayout>{},GuestLayoutError::ModuleCount);
    check(good,GuestLayoutError::InvalidAddressSpace,0,0x1000,0xc000,0);
    check(good,GuestLayoutError::InvalidAddressSpace,0,0x1000,0xc000,0x3000);
    check(good,GuestLayoutError::InvalidAddressSpace,0,0xc000,0xc000);
    auto m=good; m[1].name="sdk"; check(m,GuestLayoutError::Identity,1);
    m=good; m[1].name=""; check(m,GuestLayoutError::Identity,1);
    m=good; m[1].base=0x2000; check(m,GuestLayoutError::OverlapOrOrder,1);
    m=good; m[1].base=0x1000; check(m,GuestLayoutError::OverlapOrOrder,1);
    m=good; m[1].base=0x3001; check(m,GuestLayoutError::InvalidRange,1);
    m=good; m[1].size=0; check(m,GuestLayoutError::InvalidRange,1);
    m=good; m[1].size=0x1001; check(m,GuestLayoutError::InvalidRange,1);
    m=good; m[0].base=0; check(m,GuestLayoutError::InvalidRange,0);
    m=good; m[2].base=0xc000; check(m,GuestLayoutError::InvalidRange,2);
    m=good; m[2].size=0x4000; check(m,GuestLayoutError::InvalidRange,2);
    m=good; m[2].base=0xffffffffffffe000ull; m[2].size=0x4000;
    check(m,GuestLayoutError::InvalidRange,2,0x1000,0xffffffffffffffffull);
    m=good; m[1].text_size=0; check(m,GuestLayoutError::InvalidText,1);
    m=good; m[1].text_offset=1; check(m,GuestLayoutError::InvalidText,1);
    m=good; m[1].text_size=3; check(m,GuestLayoutError::InvalidText,1);
    m=good; m[1].text_offset=0x5000; check(m,GuestLayoutError::InvalidText,1);
    m=good; m[1].text_size=0x5000; check(m,GuestLayoutError::InvalidText,1);
    m=good; m[1].entry_offset=0xffc; check(m,GuestLayoutError::InvalidEntry,1);
    m=good; m[1].entry_offset=0x3000; check(m,GuestLayoutError::InvalidEntry,1);
    m=good; m[1].entry_offset=0x1001; check(m,GuestLayoutError::InvalidEntry,1);
    m=good; m[2].entry_offset=0xffffffffffffffffull; check(m,GuestLayoutError::InvalidEntry,2);
    m=good; m[1].name="rtld";
    const std::array<std::string_view,3> duplicate{"rtld","rtld","sdk"};
    auto r=ValidateGuestModuleLayouts(duplicate,m,0x1000,0xc000,0x1000);
    assert(r.error==GuestLayoutError::DuplicateIdentity && r.module==1); ++n;
    std::cout << "PASS " << n << " guest module layout cases\n";
}
