cmake_minimum_required(VERSION 3.22)
project(mk8dx_web LANGUAGES C CXX)

if(NOT EMSCRIPTEN)
    message(FATAL_ERROR
        "The browser target must be configured through Emscripten: "
        "emcmake cmake -S web -B build/web")
endif()

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(WEB_DIST_DIR "${CMAKE_BINARY_DIR}/dist")
file(MAKE_DIRECTORY "${WEB_DIST_DIR}")

# This deliberately tiny side module tests the same browser-side ABI shape
# that the eventual per-game AOT modules will need.
add_library(mk8dx_web_side_module SHARED
    src/side_module_fixture.c
)
target_compile_options(mk8dx_web_side_module PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)
target_link_options(mk8dx_web_side_module PRIVATE
    "-sSIDE_MODULE=2"
)
set_target_properties(mk8dx_web_side_module PROPERTIES
    PREFIX ""
    OUTPUT_NAME "mk8dx_web_side_module"
    SUFFIX ".wasm"
    LIBRARY_OUTPUT_DIRECTORY "${WEB_DIST_DIR}"
)

add_executable(mk8dx_web
    src/main.cpp
)
target_compile_options(mk8dx_web PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)
target_link_options(mk8dx_web PRIVATE
    "-sALLOW_MEMORY_GROWTH=1"
    "-sMODULARIZE=1"
    "-sEXPORT_ES6=1"
    "-sENVIRONMENT=web"
    "-sEXIT_RUNTIME=0"
    "-sASSERTIONS=1"
    "-sMAIN_MODULE=2"
    "-sFORCE_FILESYSTEM=1"
    "--preload-file=$<TARGET_FILE:mk8dx_web_side_module>@/mk8dx_web_side_module.wasm"
)
set_target_properties(mk8dx_web PROPERTIES
    OUTPUT_NAME "mk8dx_web"
    SUFFIX ".js"
    RUNTIME_OUTPUT_DIRECTORY "${WEB_DIST_DIR}"
)
add_dependencies(mk8dx_web mk8dx_web_side_module)

configure_file(
    "${CMAKE_CURRENT_SOURCE_DIR}/index.html"
    "${WEB_DIST_DIR}/index.html"
    COPYONLY
)
