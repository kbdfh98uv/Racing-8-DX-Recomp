# SPDX-License-Identifier: GPL-3.0-or-later
cmake_minimum_required(VERSION 3.22)
project(kartrecomp_a64_to_x64 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

enable_testing()
add_library(kartrecomp_a64_to_x64 STATIC src/a64_to_x64.cpp)
target_include_directories(kartrecomp_a64_to_x64 PUBLIC include)
target_compile_options(kartrecomp_a64_to_x64 PRIVATE -Wall -Wextra -Werror)

if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|AMD64" AND CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(test_a64_to_x64 tests/test_a64_to_x64.cpp)
    target_link_libraries(test_a64_to_x64 PRIVATE kartrecomp_a64_to_x64)
    target_compile_options(test_a64_to_x64 PRIVATE -Wall -Wextra -Werror)
    add_test(NAME a64_to_x64 COMMAND test_a64_to_x64)
else()
    message(STATUS "AArch64-to-x86-64 execution test is currently Linux x86-64 only")
endif()
