// SPDX-License-Identifier: GPL-3.0-or-later
#include "kart_module_manifest.h"
#include <cassert>
#include <iostream>
using namespace KartStaticRecomp;
int main(int argc,char** argv) {
    assert(argc==2);
    ModuleManifest m;
    unsigned n=0;
    const auto parse=[&](std::string_view s,bool good){assert(ParseModuleManifest(s,m)==good);++n;};
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["rtld","image","subsdk0","sdk"]})",true);
    parse(R"({"modules":["image"],"update":"3.0.4","engineVersion":"dev"})",true);
    parse(R"({"engineVersion":"dev","update":"4.0.1"})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":[]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["rtld","sdk"]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["image","rtld"]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["image","image"]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["image","../sdk"]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["image","subsdk10"]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["image",]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["image"],"modules":["image"]})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":"image"})",false);
    parse(R"({"engineVersion":"dev","update":"4.0.1","modules":["rtld","image","sdk"]})",true);
    auto dir=std::filesystem::path(argv[1]);
    const auto check=[&](bool good){assert(ValidateModuleFiles(dir,m,".so")==good);++n;};
    const auto touch=[&](const char* f){std::ofstream{dir/f} << "fixture";};
    const auto rm=[&](const char* f){std::filesystem::remove(dir/f);};
    check(false);
    touch("recompiled_image.so"); check(false);
    touch("recompiled_rtld.so"); check(false);
    touch("recompiled_sdk.so"); check(true);
    touch("unrelated.json"); check(true);
    touch("recompiled_subsdk0.so"); check(false); rm("recompiled_subsdk0.so");
    touch("recompiled_unknown.so"); check(false); rm("recompiled_unknown.so");
    touch("recompiled_SDK.SO"); check(false); rm("recompiled_SDK.SO");
    rm("recompiled_sdk.so"); std::filesystem::create_directory(dir/"recompiled_sdk.so"); check(false); rm("recompiled_sdk.so");
    std::filesystem::create_symlink("recompiled_image.so",dir/"recompiled_sdk.so"); check(false); rm("recompiled_sdk.so");
    std::filesystem::create_symlink("missing",dir/"recompiled_sdk.so"); check(false); rm("recompiled_sdk.so");
    touch("recompiled_sdk.so"); check(true);
    assert(!ValidateModuleFiles(dir,m,".dll"));++n;
    assert(!ValidateModuleFiles(dir,m,".bogus"));++n;
    std::cout << "PASS " << n << " inventory cases\n";
}
