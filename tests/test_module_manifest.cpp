#include "kart_module_manifest.h"
#include <cassert>
#include <iostream>
using namespace KartStaticRecomp;
int main(int argc, char** argv) {
    assert(argc == 2);
    const std::string_view good[] = {
        R"({"engineVersion":"aabbcc-abi6","update":"4.0.1","modules":["image"]})",
        " \n{ \"update\" : \"3.0.4\", \"engineVersion\" : \"dev\", \"modules\" : [\"image\"] }\r\n"
    };
    const std::string_view bad[] = {
        "", "{}", "[]", R"({"engineVersion":"dev"})", R"({"update":"4.0.1"})",
        R"({"engineVersion":"","update":"4.0.1"})", R"({"engineVersion":6,"update":"4.0.1"})",
        R"({"engineVersion":"dev","update":"4.0.0"})", R"({"engineVersion":"dev","update":"4.0.1",})",
        R"({"engineVersion":"dev","engineVersion":"dev"})", R"({"engineVersion":"dev","update":"4.0.1","extra":"x"})",
        R"({"engineVersion":"dev","update":"4.0.1"} garbage)", R"({"engineVersion":"dev" "update":"4.0.1"})",
        R"({"engineVersion":"dev","update":null})", R"({"engineVersion":"dev","update":"4.0.1})",
        R"({"engineVersion":"../dev","update":"4.0.1"})", R"({"engineVersion":"dev\u0000","update":"4.0.1"})",
        "{\"engineVersion\":\"dev\n\",\"update\":\"4.0.1\"}", R"({"engineVersion":"dev","update":"4.0.1"} {})"
    };
    ModuleManifest m;
    unsigned count = 0;
    for (auto s : good) { assert(ParseModuleManifest(s,m)); ++count; }
    for (auto s : bad) { assert(!ParseModuleManifest(s,m)); assert(m.engine_version == "dev"); ++count; }
    const auto dir = std::filesystem::path(argv[1]);
    const auto file = dir / "module.json";
    assert(!ReadModuleManifest(file,m)); ++count;
    { std::ofstream f(file); f << good[0]; }
    assert(ReadModuleManifest(file,m) && m.engine_version == "aabbcc-abi6"); ++count;
    { std::ofstream f(file); f << good[0] << std::string(4096,' '); }
    assert(!ReadModuleManifest(file,m)); ++count;
    assert(!ReadModuleManifest(dir,m)); ++count;
    std::filesystem::remove(file);
#ifndef _WIN32
    { std::ofstream f(dir / "other.json"); f << good[0]; }
    std::filesystem::create_symlink("other.json", file);
    assert(!ReadModuleManifest(file,m)); ++count;
    std::filesystem::remove(file);
    std::filesystem::remove(dir / "other.json");
#endif
    std::cout << "PASS " << count << " manifest cases\n";
}
