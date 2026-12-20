# Prebuilt native libraries

Not built by Gradle. Gradle only builds the minimal JNI glue (`src/main/cpp`).

| file | origin | why it is here |
|---|---|---|
| `libarmsx3-core.so` | `android/configure.sh` + `ninja armsx3-core`, then `llvm-strip --strip-unneeded` | The emulator core. Staged at integration time (ignored by git). The shell dlopen()s it at runtime and shows an actionable error when it is absent. |

The shell itself declares no ANGLE, shader-chain, or WebRTC prebuilts: the minimal shell
targets the core's Vulkan path and the PS3 multiplayer essentials only.
