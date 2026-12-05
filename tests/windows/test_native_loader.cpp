// SPDX-License-Identifier: GPL-3.0-or-later
#include "kart_native_library.h"
#include "kart_module_manifest.h"
#include <cassert>
#include <iostream>
#include <type_traits>
using KartStaticRecomp::NativeLibrary;
namespace fs = std::filesystem;
static bool Loaded(const fs::path& path) {
#ifdef _WIN32
    return GetModuleHandleW(path.filename().c_str()) != nullptr;
#else
    auto handle = dlopen(path.c_str(), RTLD_NOW | RTLD_NOLOAD);
    if (!handle) return false;
    dlclose(handle);
    return true;
#endif
}
int main(int argc, char** argv) {
    assert(argc == 3);
    static_assert(!std::is_copy_constructible_v<NativeLibrary>);
    static_assert(std::is_nothrow_move_constructible_v<NativeLibrary>);
    const fs::path src = fs::absolute(argv[1]);
    const fs::path dir = fs::absolute(argv[2]);
#ifdef _WIN32
    constexpr auto ext = ".dll";
#else
    constexpr auto ext = ".so";
#endif
    const auto image = dir / (std::string("recompiled_image") + ext);
    const auto sdk = dir / (std::string("recompiled_sdk") + ext);
    const auto extra = dir / (std::string("recompiled_unknown") + ext);
    fs::copy_file(src, image);
    unsigned n = 0;
    const auto check = [&](bool value) { assert(value); ++n; };
    KartStaticRecomp::ModuleManifest m;
    check(KartStaticRecomp::ParseModuleManifest(R"({"engineVersion":"dev","update":"4.0.1","modules":["image","sdk"]})", m));
    check(!KartStaticRecomp::ValidateModuleFiles(dir, m, ext));
    fs::copy_file(src, sdk);
    check(KartStaticRecomp::ValidateModuleFiles(dir, m, ext));
    fs::copy_file(src, extra);
    check(!KartStaticRecomp::ValidateModuleFiles(dir, m, ext));
    fs::remove(extra);
    check(KartStaticRecomp::ValidateModuleFiles(dir, m, ext));
    check(!Loaded(image));
    {
        NativeLibrary missing(dir / "does-not-exist");
        check(!missing);
        NativeLibrary first(image);
        check(static_cast<bool>(first) && Loaded(image));
        using Abi = unsigned (*)();
        auto abi = first.Symbol<Abi>("recomp_image_abi");
        check(abi && abi() == 6);
        check(!first.Symbol<Abi>("absent_export"));
        NativeLibrary second(std::move(first));
        check(!first && second && Loaded(image));
        NativeLibrary third(image);
        check(third && Loaded(image));
        third = std::move(second);
        check(!second && third && Loaded(image));
    }
    check(!Loaded(image));
    {
        std::vector<NativeLibrary> candidate;
        candidate.emplace_back(image);
        candidate.emplace_back(sdk);
        check(candidate[0] && candidate[1] && Loaded(image) && Loaded(sdk));
        candidate.emplace_back(dir / "missing-library");
        check(!candidate[2]);
    }
    check(!Loaded(image) && !Loaded(sdk));
    std::cout << "PASS " << n << " native module ownership/inventory cases\n";
}
