// SPDX-License-Identifier: GPL-3.0-or-later
#include "kart_native_library.h"
#include <cassert>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>
#include <type_traits>
#include <vector>
using KartStaticRecomp::NativeLibrary;
using Abi = unsigned (*)();
static std::string events(const char* p) { std::ifstream f(p); return {std::istreambuf_iterator<char>(f), {}}; }
int main(int argc, char** argv) {
    assert(argc == 3);
    static_assert(!std::is_copy_constructible_v<NativeLibrary>);
    static_assert(std::is_nothrow_move_constructible_v<NativeLibrary>);
    const char* path=argv[1]; const char* log=argv[2];
    std::remove(log); assert(setenv("KART_TEST_EVENTS",log,1)==0);
    NativeLibrary missing("/does-not-exist/kart-native-test.so");
    assert(!missing && !missing.Symbol<Abi>("recomp_image_abi"));
    { NativeLibrary a(path); assert(a && events(log)=="L");
      assert(a.Symbol<Abi>("recomp_image_abi")()==6);
      assert(!a.Symbol<Abi>("not_an_export"));
      NativeLibrary b(std::move(a)); assert(!a && b);
      std::vector<NativeLibrary> v; v.push_back(std::move(b));
      for(int i=0;i<32;++i) v.emplace_back();
      assert(!b && v[0].Symbol<Abi>("recomp_image_abi")()==6 && events(log)=="L");
      NativeLibrary c; c=std::move(v[0]); assert(c && !v[0]);
      auto* self=&c; c=std::move(*self); assert(c && events(log)=="L");
    } assert(events(log)=="LU");
    { NativeLibrary a(path), b(path); assert(events(log)=="LUL"); a=std::move(b); assert(!b && a); }
    assert(events(log)=="LULU");
    { std::vector<NativeLibrary> pending; pending.emplace_back(path); pending.emplace_back("/does-not-exist/kart-native-test.so"); assert(pending[0] && !pending[1]); }
    assert(events(log)=="LULULU");
    std::cout << "PASS: symbol validation, missing library, move, vector growth, move assignment, self-move, rollback and unload\n";
}
