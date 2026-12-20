// Minimal JNI glue between the pure-Java shell (com.armsx3.NativeBridge) and
// libarmsx3-core.so. The core is dlopen()ed at runtime and every call is
// null-safe while it is absent.

#include <jni.h>

#include <dlfcn.h>

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>

namespace {

constexpr jsize kMaxPadPressureValues = 16;

using u64 = std::uint64_t;

struct CoreApi {
  void *handle = nullptr;

  // Required exports: openCore fails if any of these is missing.
  bool (*initialize)(std::string_view rootDir, std::string_view user) = nullptr;
  bool (*surfaceEvent)(JNIEnv *env, jobject surface, jint event) = nullptr;
  void (*surfaceSizeChanged)(int width, int height) = nullptr;
  int (*boot)(std::string_view path) = nullptr;
  int (*getState)() = nullptr;
  void (*pause)() = nullptr;
  void (*resume)() = nullptr;
  void (*setAppBackgrounded)(bool backgrounded) = nullptr;
  void (*kill)() = nullptr;
  void (*shutdown)() = nullptr;
  bool (*overlayPadData)(int port, int digital1, int digital2, int leftStickX,
                         int leftStickY, int rightStickX, int rightStickY) = nullptr;
  bool (*install)(JNIEnv *env, int fd, long progressId) = nullptr;
  bool (*installFw)(JNIEnv *env, int fd, long progressId) = nullptr;
  bool (*installSplitPkg)(JNIEnv *env, const int *fds, int count,
                          long progressId) = nullptr;
  bool (*isInstallableFile)(jint fd) = nullptr;
  bool (*collectGameInfo)(JNIEnv *env, std::string_view rootDir,
                          long progressId) = nullptr;
  const char *(*rpcnGetConfig)() = nullptr;
  void (*rpcnSetConfig)(std::string_view host, std::string_view npid,
                        std::string_view password,
                        std::string_view token) = nullptr;
  const char *(*rpcnStatus)() = nullptr;
  const char *(*rpcnSignIn)(std::string_view host, std::string_view npid,
                            std::string_view password,
                            std::string_view token) = nullptr;
  const char *(*rpcnTestLogin)() = nullptr;
  bool (*rpcnSignedIn)() = nullptr;
  const char *(*rpcnAddHost)(std::string_view desc,
                             std::string_view host) = nullptr;
  const char *(*rpcnDelHost)(std::string_view desc,
                             std::string_view host) = nullptr;
  void (*rpcnResetHosts)() = nullptr;
  void (*rpcnSetIpv6)(bool enabled) = nullptr;
  std::string (*settingsGet)(std::string_view path) = nullptr;
  bool (*settingsSet)(std::string_view path, std::string_view value) = nullptr;
  bool (*startMainThreadProcessor)(JNIEnv *env) = nullptr;
  bool (*processCompilationQueue)(JNIEnv *env) = nullptr;

  // Optional exports: every call site checks for null before invoking.
  void (*setSocInfo)(std::string_view socInfo) = nullptr;
  void (*setPrivateCacheDir)(std::string_view dir) = nullptr;
  void (*logPreviousExit)(std::string_view line) = nullptr;
  const char *(*takeGameError)() = nullptr;
  std::string (*getTitle)() = nullptr;
  std::string (*getTitleId)() = nullptr;
  u64 (*getPresentedFrames)() = nullptr;
  u64 (*getFramePeriodNs)() = nullptr;
  u64 (*getFrameWorkNs)() = nullptr;
  int (*getPlayCompileState)() = nullptr;
  std::string (*systemInfo)() = nullptr;
  std::string (*getVersion)() = nullptr;
  bool (*overlayPadPressure)(int port, const int *values, int count) = nullptr;
  bool (*keyboardKey)(int androidKeyCode, int unicode, bool pressed,
                      bool repeat) = nullptr;
  void (*setPadSensor)(int port, int x, int y, int z, int g) = nullptr;
  jstring (*probePkgInfo)(JNIEnv *env, jint fd) = nullptr;
  void (*logAndroid)(const char *message) = nullptr;

  // RPCN social/account exports (optional so older cores still open).
  const char *(*rpcnAddFriend)(std::string_view npid) = nullptr;
  const char *(*rpcnRemoveFriend)(std::string_view npid) = nullptr;
  const char *(*rpcnGetFriends)() = nullptr;
  const char *(*rpcnGetInvites)() = nullptr;
  const char *(*rpcnAcceptInvite)(u64 id) = nullptr;
  const char *(*rpcnDeclineInvite)(u64 id) = nullptr;
  const char *(*rpcnFriendsSession)(bool open) = nullptr;
  const char *(*rpcnCreateAccount)(std::string_view npid,
                                   std::string_view password,
                                   std::string_view onlineName,
                                   std::string_view email) = nullptr;
  const char *(*rpcnDeleteTrophies)() = nullptr;
  const char *(*rpcnResendToken)(std::string_view npid,
                                 std::string_view password) = nullptr;
  const char *(*rpcnSendResetToken)(std::string_view npid,
                                    std::string_view email) = nullptr;
  const char *(*rpcnResetPassword)(std::string_view npid,
                                   std::string_view token,
                                   std::string_view password) = nullptr;
};

std::mutex g_mutex;
CoreApi g_api;
std::string g_error;

template <typename Fn>
bool resolve_symbol(void *handle, const char *symbol, Fn &out) {
  void *raw = dlsym(handle, symbol);
  if (raw == nullptr) {
    out = nullptr;
    return false;
  }
  static_assert(sizeof(Fn) == sizeof(raw), "function pointer size mismatch");
  std::memcpy(&out, &raw, sizeof(out));
  return true;
}

template <typename Fn>
Fn core_fn(Fn CoreApi::*member) {
  std::lock_guard<std::mutex> lock(g_mutex);
  return g_api.*member;
}

std::string jstring_to_string(JNIEnv *env, jstring value) {
  if (env == nullptr || value == nullptr) {
    return {};
  }
  const char *chars = env->GetStringUTFChars(value, nullptr);
  if (chars == nullptr) {
    env->ExceptionClear();
    return {};
  }
  std::string out(chars);
  env->ReleaseStringUTFChars(value, chars);
  return out;
}

jstring to_jstring(JNIEnv *env, const std::string &value) {
  if (env == nullptr) {
    return nullptr;
  }
  jstring result = env->NewStringUTF(value.c_str());
  if (result == nullptr) {
    env->ExceptionClear();
    result = env->NewStringUTF("");
    if (result == nullptr) {
      env->ExceptionClear();
    }
  }
  return result;
}

jstring to_jstring(JNIEnv *env, const char *value) {
  return to_jstring(env, std::string(value != nullptr ? value : ""));
}

jboolean to_jboolean(bool value) { return value ? JNI_TRUE : JNI_FALSE; }

#define ARMSX3_RESOLVE_REQUIRED(field, symbol) \
  do {                                         \
    if (!resolve_symbol(handle, symbol, api.field)) { \
      missing.emplace_back(symbol);            \
    }                                          \
  } while (false)

#define ARMSX3_RESOLVE_OPTIONAL(field, symbol) \
  (void)resolve_symbol(handle, symbol, api.field)

}  // namespace

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_openCore(JNIEnv *env, jclass, jstring path) {
  const std::string path_str = jstring_to_string(env, path);
  std::lock_guard<std::mutex> lock(g_mutex);

  if (g_api.handle != nullptr) {
    dlclose(g_api.handle);
    g_api = CoreApi{};
  }
  g_error.clear();

  if (path_str.empty()) {
    g_error = "openCore: library path is empty";
    return JNI_FALSE;
  }

  // With extractNativeLibs=false the linker maps the uncompressed core
  // directly from the APK; nativeLibraryDir/libarmsx3-core.so is not an
  // extracted file. Try the supplied path for extracted installs, then load
  // by soname through the app's linker namespace for APK-direct installs.
  void *handle = dlopen(path_str.c_str(), RTLD_LOCAL | RTLD_NOW);
  std::string attempted = path_str;
  if (handle == nullptr) {
    attempted = "libarmsx3-core.so";
    handle = dlopen(attempted.c_str(), RTLD_LOCAL | RTLD_NOW);
  }
  if (handle == nullptr) {
    const char *detail = dlerror();
    g_error = "dlopen(" + attempted + ") failed: " +
              (detail != nullptr ? detail : "unknown error");
    return JNI_FALSE;
  }

  CoreApi api;
  api.handle = handle;
  std::vector<std::string> missing;

  ARMSX3_RESOLVE_REQUIRED(initialize, "_armsx3_initialize");
  ARMSX3_RESOLVE_REQUIRED(surfaceEvent, "_armsx3_surfaceEvent");
  ARMSX3_RESOLVE_REQUIRED(surfaceSizeChanged, "_armsx3_surfaceSizeChanged");
  ARMSX3_RESOLVE_REQUIRED(boot, "_armsx3_boot");
  ARMSX3_RESOLVE_REQUIRED(getState, "_armsx3_getState");
  ARMSX3_RESOLVE_REQUIRED(pause, "_armsx3_pause");
  ARMSX3_RESOLVE_REQUIRED(resume, "_armsx3_resume");
  ARMSX3_RESOLVE_REQUIRED(kill, "_armsx3_kill");
  ARMSX3_RESOLVE_REQUIRED(shutdown, "_armsx3_shutdown");
  ARMSX3_RESOLVE_REQUIRED(overlayPadData, "_armsx3_overlayPadData");
  ARMSX3_RESOLVE_REQUIRED(install, "_armsx3_install");
  ARMSX3_RESOLVE_REQUIRED(installFw, "_armsx3_installFw");
  ARMSX3_RESOLVE_REQUIRED(installSplitPkg, "_armsx3_installSplitPkg");
  ARMSX3_RESOLVE_REQUIRED(isInstallableFile, "_armsx3_isInstallableFile");
  ARMSX3_RESOLVE_REQUIRED(collectGameInfo, "_armsx3_collectGameInfo");
  ARMSX3_RESOLVE_REQUIRED(rpcnGetConfig, "_armsx3_rpcnGetConfig");
  ARMSX3_RESOLVE_REQUIRED(rpcnSetConfig, "_armsx3_rpcnSetConfig");
  ARMSX3_RESOLVE_REQUIRED(rpcnStatus, "_armsx3_rpcnStatus");
  ARMSX3_RESOLVE_REQUIRED(rpcnSignIn, "_armsx3_rpcnSignIn");
  ARMSX3_RESOLVE_REQUIRED(rpcnTestLogin, "_armsx3_rpcnTestLogin");
  ARMSX3_RESOLVE_REQUIRED(rpcnSignedIn, "_armsx3_rpcnSignedIn");
  ARMSX3_RESOLVE_REQUIRED(rpcnAddHost, "_armsx3_rpcnAddHost");
  ARMSX3_RESOLVE_REQUIRED(rpcnDelHost, "_armsx3_rpcnDelHost");
  ARMSX3_RESOLVE_REQUIRED(rpcnResetHosts, "_armsx3_rpcnResetHosts");
  ARMSX3_RESOLVE_REQUIRED(rpcnSetIpv6, "_armsx3_rpcnSetIpv6");
  ARMSX3_RESOLVE_OPTIONAL(settingsGet, "_armsx3_settingsGet");
  ARMSX3_RESOLVE_OPTIONAL(settingsSet, "_armsx3_settingsSet");
  ARMSX3_RESOLVE_REQUIRED(startMainThreadProcessor,
                           "_armsx3_startMainThreadProcessor");
  ARMSX3_RESOLVE_REQUIRED(processCompilationQueue,
                           "_armsx3_processCompilationQueue");

  ARMSX3_RESOLVE_OPTIONAL(setSocInfo, "_armsx3_setSocInfo");
  ARMSX3_RESOLVE_OPTIONAL(setAppBackgrounded, "_armsx3_setAppBackgrounded");
  ARMSX3_RESOLVE_OPTIONAL(setPrivateCacheDir, "_armsx3_setPrivateCacheDir");
  ARMSX3_RESOLVE_OPTIONAL(logPreviousExit, "_armsx3_logPreviousExit");
  ARMSX3_RESOLVE_OPTIONAL(takeGameError, "_armsx3_takeGameError");
  ARMSX3_RESOLVE_OPTIONAL(getTitle, "_armsx3_getTitle");
  ARMSX3_RESOLVE_OPTIONAL(getTitleId, "_armsx3_getTitleId");
  ARMSX3_RESOLVE_OPTIONAL(getPresentedFrames, "_armsx3_getPresentedFrames");
  ARMSX3_RESOLVE_OPTIONAL(getFramePeriodNs, "_armsx3_getFramePeriodNs");
  ARMSX3_RESOLVE_OPTIONAL(getFrameWorkNs, "_armsx3_getFrameWorkNs");
  ARMSX3_RESOLVE_OPTIONAL(getPlayCompileState, "_armsx3_getPlayCompileState");
  ARMSX3_RESOLVE_OPTIONAL(systemInfo, "_armsx3_systemInfo");
  ARMSX3_RESOLVE_OPTIONAL(getVersion, "_armsx3_getVersion");
  ARMSX3_RESOLVE_OPTIONAL(overlayPadPressure, "_armsx3_overlayPadPressure");
  ARMSX3_RESOLVE_OPTIONAL(keyboardKey, "_armsx3_keyboardKey");
  ARMSX3_RESOLVE_OPTIONAL(setPadSensor, "_armsx3_setPadSensor");
  ARMSX3_RESOLVE_OPTIONAL(probePkgInfo, "_armsx3_probePkgInfo");
  ARMSX3_RESOLVE_OPTIONAL(logAndroid, "_armsx3_logAndroid");
  ARMSX3_RESOLVE_OPTIONAL(rpcnAddFriend, "_armsx3_rpcnAddFriend");
  ARMSX3_RESOLVE_OPTIONAL(rpcnRemoveFriend, "_armsx3_rpcnRemoveFriend");
  ARMSX3_RESOLVE_OPTIONAL(rpcnGetFriends, "_armsx3_rpcnGetFriends");
  ARMSX3_RESOLVE_OPTIONAL(rpcnGetInvites, "_armsx3_rpcnGetInvites");
  ARMSX3_RESOLVE_OPTIONAL(rpcnAcceptInvite, "_armsx3_rpcnAcceptInvite");
  ARMSX3_RESOLVE_OPTIONAL(rpcnDeclineInvite, "_armsx3_rpcnDeclineInvite");
  ARMSX3_RESOLVE_OPTIONAL(rpcnFriendsSession, "_armsx3_rpcnFriendsSession");
  ARMSX3_RESOLVE_OPTIONAL(rpcnCreateAccount, "_armsx3_rpcnCreateAccount");
  ARMSX3_RESOLVE_OPTIONAL(rpcnDeleteTrophies, "_armsx3_rpcnDeleteTrophies");
  ARMSX3_RESOLVE_OPTIONAL(rpcnResendToken, "_armsx3_rpcnResendToken");
  ARMSX3_RESOLVE_OPTIONAL(rpcnSendResetToken, "_armsx3_rpcnSendResetToken");
  ARMSX3_RESOLVE_OPTIONAL(rpcnResetPassword, "_armsx3_rpcnResetPassword");

  if (!missing.empty()) {
    std::string list;
    for (const std::string &symbol : missing) {
      if (!list.empty()) {
        list += ", ";
      }
      list += symbol;
    }
    g_error = "libarmsx3-core.so is missing required exports: " + list;
    dlclose(handle);
    return JNI_FALSE;
  }

  g_api = api;
  return JNI_TRUE;
}

#undef ARMSX3_RESOLVE_REQUIRED
#undef ARMSX3_RESOLVE_OPTIONAL

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_coreError(JNIEnv *env, jclass) {
  std::string error;
  {
    std::lock_guard<std::mutex> lock(g_mutex);
    error = g_error;
  }
  return to_jstring(env, error);
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_coreVersion(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::getVersion)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_setSocInfo(JNIEnv *env, jclass, jstring socInfo) {
  if (auto fn = core_fn(&CoreApi::setSocInfo)) {
    fn(jstring_to_string(env, socInfo));
  }
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_setPrivateCacheDir(JNIEnv *env, jclass,
                                                jstring dir) {
  if (auto fn = core_fn(&CoreApi::setPrivateCacheDir)) {
    fn(jstring_to_string(env, dir));
  }
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_initialize(JNIEnv *env, jclass, jstring rootDir,
                                        jstring user) {
  auto fn = core_fn(&CoreApi::initialize);
  if (!fn) {
    return JNI_FALSE;
  }
  const std::string root = jstring_to_string(env, rootDir);
  const std::string user_str = jstring_to_string(env, user);
  return to_jboolean(fn(root, user_str));
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_logPreviousExit(JNIEnv *env, jclass,
                                             jstring line) {
  if (auto fn = core_fn(&CoreApi::logPreviousExit)) {
    fn(jstring_to_string(env, line));
  }
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_surfaceEvent(JNIEnv *env, jclass, jobject surface,
                                          jint event) {
  auto fn = core_fn(&CoreApi::surfaceEvent);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(env, surface, event));
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_surfaceSizeChanged(JNIEnv *, jclass, jint width,
                                                jint height) {
  if (auto fn = core_fn(&CoreApi::surfaceSizeChanged)) {
    fn(width, height);
  }
}

extern "C" JNIEXPORT jint JNICALL
Java_com_armsx3_NativeBridge_boot(JNIEnv *env, jclass, jstring path) {
  auto fn = core_fn(&CoreApi::boot);
  if (!fn) {
    return 0;
  }
  const std::string path_str = jstring_to_string(env, path);
  return fn(path_str);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_armsx3_NativeBridge_getState(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::getState)) {
    return fn();
  }
  return 0;
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_pause(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::pause)) {
    fn();
  }
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_resume(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::resume)) {
    fn();
  }
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_setAppBackgrounded(JNIEnv *, jclass,
                                                jboolean backgrounded) {
  if (auto fn = core_fn(&CoreApi::setAppBackgrounded)) {
    fn(backgrounded != JNI_FALSE);
  }
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_kill(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::kill)) {
    fn();
  }
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_shutdown(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::shutdown)) {
    fn();
  }
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_takeGameError(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::takeGameError)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_getTitle(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::getTitle)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_getTitleId(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::getTitleId)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_armsx3_NativeBridge_getPresentedFrames(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::getPresentedFrames)) {
    return static_cast<jlong>(fn());
  }
  return 0;
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_armsx3_NativeBridge_getFramePeriodNs(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::getFramePeriodNs)) {
    return static_cast<jlong>(fn());
  }
  return 0;
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_armsx3_NativeBridge_getFrameWorkNs(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::getFrameWorkNs)) {
    return static_cast<jlong>(fn());
  }
  return 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_armsx3_NativeBridge_getPlayCompileState(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::getPlayCompileState)) {
    return fn();
  }
  return 0;
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_systemInfo(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::systemInfo)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_getVersion(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::getVersion)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_startMainThreadProcessor(JNIEnv *env, jclass) {
  auto fn = core_fn(&CoreApi::startMainThreadProcessor);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(env));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_processCompilationQueue(JNIEnv *env, jclass) {
  auto fn = core_fn(&CoreApi::processCompilationQueue);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(env));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_overlayPadData(JNIEnv *, jclass, jint port,
                                            jint digital1, jint digital2,
                                            jint leftStickX, jint leftStickY,
                                            jint rightStickX, jint rightStickY) {
  auto fn = core_fn(&CoreApi::overlayPadData);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(port, digital1, digital2, leftStickX, leftStickY,
                        rightStickX, rightStickY));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_overlayPadPressure(JNIEnv *env, jclass, jint port,
                                                jintArray values) {
  auto fn = core_fn(&CoreApi::overlayPadPressure);
  if (!fn || values == nullptr) {
    return JNI_FALSE;
  }
  const jsize length = env->GetArrayLength(values);
  const jsize count =
      std::min<jsize>(length, static_cast<jsize>(kMaxPadPressureValues));
  int stack_values[kMaxPadPressureValues] = {};
  if (count > 0) {
    env->GetIntArrayRegion(values, 0, count, stack_values);
    if (env->ExceptionCheck()) {
      env->ExceptionClear();
      return JNI_FALSE;
    }
  }
  return to_jboolean(fn(port, stack_values, static_cast<int>(count)));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_keyboardKey(JNIEnv *, jclass, jint androidKeyCode,
                                         jint unicode, jboolean pressed,
                                         jboolean repeat) {
  auto fn = core_fn(&CoreApi::keyboardKey);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(androidKeyCode, unicode, pressed != JNI_FALSE,
                        repeat != JNI_FALSE));
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_setPadSensor(JNIEnv *, jclass, jint port, jint x,
                                          jint y, jint z, jint g) {
  if (auto fn = core_fn(&CoreApi::setPadSensor)) {
    fn(port, x, y, z, g);
  }
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_isInstallableFile(JNIEnv *, jclass, jint fd) {
  auto fn = core_fn(&CoreApi::isInstallableFile);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(fd));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_probePkgInfo(JNIEnv *env, jclass, jint fd) {
  auto fn = core_fn(&CoreApi::probePkgInfo);
  if (!fn) {
    return to_jstring(env, "");
  }
  jstring result = fn(env, fd);
  if (result == nullptr) {
    if (env->ExceptionCheck()) {
      env->ExceptionClear();
    }
    return to_jstring(env, "");
  }
  return result;
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_install(JNIEnv *env, jclass, jint fd,
                                     jlong progressId) {
  auto fn = core_fn(&CoreApi::install);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(env, fd, progressId));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_installFw(JNIEnv *env, jclass, jint fd,
                                       jlong progressId) {
  auto fn = core_fn(&CoreApi::installFw);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn(env, fd, progressId));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_installSplitPkg(JNIEnv *env, jclass,
                                             jintArray fds, jlong progressId) {
  auto fn = core_fn(&CoreApi::installSplitPkg);
  if (!fn) {
    return JNI_FALSE;
  }

  std::vector<int> list;
  if (fds != nullptr) {
    const jsize length = env->GetArrayLength(fds);
    list.resize(static_cast<size_t>(length));
    if (length > 0) {
      env->GetIntArrayRegion(fds, 0, length, list.data());
      if (env->ExceptionCheck()) {
        env->ExceptionClear();
        return JNI_FALSE;
      }
    }
  }

  return to_jboolean(fn(env, list.data(), static_cast<int>(list.size()),
                        progressId));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_collectGameInfo(JNIEnv *env, jclass,
                                             jstring rootDir,
                                             jlong progressId) {
  auto fn = core_fn(&CoreApi::collectGameInfo);
  if (!fn) {
    return JNI_FALSE;
  }
  const std::string root = jstring_to_string(env, rootDir);
  return to_jboolean(fn(env, root, progressId));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnGetConfig(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::rpcnGetConfig)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_rpcnSetConfig(JNIEnv *env, jclass, jstring host,
                                           jstring npid, jstring password,
                                           jstring token) {
  if (auto fn = core_fn(&CoreApi::rpcnSetConfig)) {
    const std::string host_str = jstring_to_string(env, host);
    const std::string npid_str = jstring_to_string(env, npid);
    const std::string password_str = jstring_to_string(env, password);
    const std::string token_str = jstring_to_string(env, token);
    fn(host_str, npid_str, password_str, token_str);
  }
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnStatus(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::rpcnStatus)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnSignIn(JNIEnv *env, jclass, jstring host,
                                        jstring npid, jstring password,
                                        jstring token) {
  auto fn = core_fn(&CoreApi::rpcnSignIn);
  if (!fn) {
    return to_jstring(env, "");
  }
  const std::string host_str = jstring_to_string(env, host);
  const std::string npid_str = jstring_to_string(env, npid);
  const std::string password_str = jstring_to_string(env, password);
  const std::string token_str = jstring_to_string(env, token);
  return to_jstring(env, fn(host_str, npid_str, password_str, token_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnTestLogin(JNIEnv *env, jclass) {
  if (auto fn = core_fn(&CoreApi::rpcnTestLogin)) {
    return to_jstring(env, fn());
  }
  return to_jstring(env, "");
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_rpcnSignedIn(JNIEnv *, jclass) {
  auto fn = core_fn(&CoreApi::rpcnSignedIn);
  if (!fn) {
    return JNI_FALSE;
  }
  return to_jboolean(fn());
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnAddHost(JNIEnv *env, jclass, jstring desc,
                                         jstring host) {
  auto fn = core_fn(&CoreApi::rpcnAddHost);
  if (!fn) {
    return to_jstring(env, "");
  }
  const std::string desc_str = jstring_to_string(env, desc);
  const std::string host_str = jstring_to_string(env, host);
  return to_jstring(env, fn(desc_str, host_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnDelHost(JNIEnv *env, jclass, jstring desc,
                                         jstring host) {
  auto fn = core_fn(&CoreApi::rpcnDelHost);
  if (!fn) {
    return to_jstring(env, "");
  }
  const std::string desc_str = jstring_to_string(env, desc);
  const std::string host_str = jstring_to_string(env, host);
  return to_jstring(env, fn(desc_str, host_str));
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_rpcnResetHosts(JNIEnv *, jclass) {
  if (auto fn = core_fn(&CoreApi::rpcnResetHosts)) {
    fn();
  }
}

extern "C" JNIEXPORT void JNICALL
Java_com_armsx3_NativeBridge_rpcnSetIpv6(JNIEnv *, jclass, jboolean enabled) {
  if (auto fn = core_fn(&CoreApi::rpcnSetIpv6)) {
    fn(enabled != JNI_FALSE);
  }
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnAddFriend(JNIEnv *env, jclass, jstring npid) {
  auto fn = core_fn(&CoreApi::rpcnAddFriend);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  const std::string npid_str = jstring_to_string(env, npid);
  return to_jstring(env, fn(npid_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnRemoveFriend(JNIEnv *env, jclass,
                                              jstring npid) {
  auto fn = core_fn(&CoreApi::rpcnRemoveFriend);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  const std::string npid_str = jstring_to_string(env, npid);
  return to_jstring(env, fn(npid_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnGetFriends(JNIEnv *env, jclass) {
  auto fn = core_fn(&CoreApi::rpcnGetFriends);
  if (!fn) {
    return to_jstring(env, "");
  }
  return to_jstring(env, fn());
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnGetInvites(JNIEnv *env, jclass) {
  auto fn = core_fn(&CoreApi::rpcnGetInvites);
  if (!fn) {
    return to_jstring(env, "");
  }
  return to_jstring(env, fn());
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnAcceptInvite(JNIEnv *env, jclass, jlong id) {
  auto fn = core_fn(&CoreApi::rpcnAcceptInvite);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  return to_jstring(env, fn(static_cast<u64>(id)));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnDeclineInvite(JNIEnv *env, jclass, jlong id) {
  auto fn = core_fn(&CoreApi::rpcnDeclineInvite);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  return to_jstring(env, fn(static_cast<u64>(id)));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnFriendsSession(JNIEnv *env, jclass,
                                                jboolean open) {
  auto fn = core_fn(&CoreApi::rpcnFriendsSession);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  return to_jstring(env, fn(open != JNI_FALSE));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnCreateAccount(
    JNIEnv *env, jclass, jstring npid, jstring password, jstring onlineName,
    jstring email) {
  auto fn = core_fn(&CoreApi::rpcnCreateAccount);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  const std::string npid_str = jstring_to_string(env, npid);
  const std::string password_str = jstring_to_string(env, password);
  const std::string online_name_str = jstring_to_string(env, onlineName);
  const std::string email_str = jstring_to_string(env, email);
  return to_jstring(
      env, fn(npid_str, password_str, online_name_str, email_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnDeleteTrophies(JNIEnv *env, jclass) {
  auto fn = core_fn(&CoreApi::rpcnDeleteTrophies);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  return to_jstring(env, fn());
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnResendToken(JNIEnv *env, jclass,
                                             jstring npid,
                                             jstring password) {
  auto fn = core_fn(&CoreApi::rpcnResendToken);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  const std::string npid_str = jstring_to_string(env, npid);
  const std::string password_str = jstring_to_string(env, password);
  return to_jstring(env, fn(npid_str, password_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnSendResetToken(JNIEnv *env, jclass,
                                                jstring npid, jstring email) {
  auto fn = core_fn(&CoreApi::rpcnSendResetToken);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  const std::string npid_str = jstring_to_string(env, npid);
  const std::string email_str = jstring_to_string(env, email);
  return to_jstring(env, fn(npid_str, email_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_rpcnResetPassword(JNIEnv *env, jclass,
                                               jstring npid, jstring token,
                                               jstring password) {
  auto fn = core_fn(&CoreApi::rpcnResetPassword);
  if (!fn) {
    return to_jstring(env, "RPCN social API is unavailable in this core.");
  }
  const std::string npid_str = jstring_to_string(env, npid);
  const std::string token_str = jstring_to_string(env, token);
  const std::string password_str = jstring_to_string(env, password);
  return to_jstring(env, fn(npid_str, token_str, password_str));
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_armsx3_NativeBridge_settingsGet(JNIEnv *env, jclass, jstring path) {
  auto fn = core_fn(&CoreApi::settingsGet);
  if (!fn) {
    return to_jstring(env, "");
  }
  const std::string path_str = jstring_to_string(env, path);
  return to_jstring(env, fn(path_str));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_armsx3_NativeBridge_settingsSet(JNIEnv *env, jclass, jstring path,
                                         jstring value) {
  auto fn = core_fn(&CoreApi::settingsSet);
  if (!fn) {
    return JNI_FALSE;
  }
  const std::string path_str = jstring_to_string(env, path);
  const std::string value_str = jstring_to_string(env, value);
  return to_jboolean(fn(path_str, value_str));
}

extern "C" JNIEXPORT jint JNICALL JNI_OnLoad(JavaVM *, void *) {
  return JNI_VERSION_1_6;
}
