cmake_minimum_required(VERSION 3.22.1)
project(armsx3-jni LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# Minimal JNI glue for the pure-Java shell. It dlopen()s libarmsx3-core.so at
# runtime and forwards to its _armsx3_* exports; it has no EGL/GLES, remote
# play, Discord, Flurry or menu-sound dependency of its own.
add_library(armsx3-jni SHARED jni_bridge.cpp)

target_compile_options(armsx3-jni PRIVATE -Wall -Wextra -Wpedantic)
target_link_libraries(armsx3-jni PRIVATE android log dl)
