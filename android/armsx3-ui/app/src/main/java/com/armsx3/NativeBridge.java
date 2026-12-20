package com.armsx3;

public final class NativeBridge {
    private static boolean loadAttempted;
    private static boolean loaded;
    private static String loadError = "";

    private NativeBridge() {}

    public static synchronized boolean load() {
        if (loadAttempted) return loaded;
        loadAttempted = true;
        try {
            System.loadLibrary("armsx3-jni");
            loaded = true;
            loadError = "";
        } catch (UnsatisfiedLinkError e) {
            loaded = false;
            loadError = e.getMessage() != null ? e.getMessage() : String.valueOf(e);
        } catch (Throwable t) {
            loaded = false;
            loadError = t.getMessage() != null ? t.getMessage() : String.valueOf(t);
        }
        return loaded;
    }

    public static String loadError() {
        return loadError;
    }

    public static native boolean openCore(String path);
    public static native String coreError();
    public static native String coreVersion();

    public static native void setSocInfo(String socInfo);
    public static native void setPrivateCacheDir(String dir);
    public static native boolean initialize(String rootDir, String user);
    public static native void logPreviousExit(String line);

    public static native boolean surfaceEvent(android.view.Surface surface, int event);
    public static native void surfaceSizeChanged(int width, int height);

    public static native int boot(String path);
    public static native int getState();
    public static native void pause();
    public static native void resume();
    public static native void setAppBackgrounded(boolean backgrounded);
    public static native void kill();
    public static native void shutdown();
    public static native String takeGameError();
    public static native String getTitle();
    public static native String getTitleId();
    public static native long getPresentedFrames();
    public static native long getFramePeriodNs();
    public static native long getFrameWorkNs();
    public static native int getPlayCompileState();
    public static native String systemInfo();
    public static native String getVersion();

    public static native boolean startMainThreadProcessor();
    public static native boolean processCompilationQueue();

    public static native boolean overlayPadData(int port, int digital1, int digital2,
            int leftStickX, int leftStickY, int rightStickX, int rightStickY);
    public static native boolean overlayPadPressure(int port, int[] values);
    public static native boolean keyboardKey(int androidKeyCode, int unicode,
            boolean pressed, boolean repeat);
    public static native void setPadSensor(int port, int x, int y, int z, int g);

    public static native boolean isInstallableFile(int fd);
    public static native String probePkgInfo(int fd);
    public static native boolean install(int fd, long progressId);
    public static native boolean installFw(int fd, long progressId);
    public static native boolean installSplitPkg(int[] fds, long progressId);
    public static native boolean collectGameInfo(String rootDir, long progressId);

    public static native String rpcnGetConfig();
    public static native void rpcnSetConfig(String host, String npid, String password, String token);
    public static native String rpcnStatus();
    public static native String rpcnSignIn(String host, String npid, String password, String token);
    public static native String rpcnTestLogin();
    public static native boolean rpcnSignedIn();
    public static native String rpcnAddHost(String desc, String host);
    public static native String rpcnDelHost(String desc, String host);
    public static native void rpcnResetHosts();
    public static native void rpcnSetIpv6(boolean enabled);

    public static native String rpcnAddFriend(String npid);
    public static native String rpcnRemoveFriend(String npid);
    public static native String rpcnGetFriends();
    public static native String rpcnGetInvites();
    public static native String rpcnAcceptInvite(long id);
    public static native String rpcnDeclineInvite(long id);
    public static native String rpcnFriendsSession(boolean open);
    public static native String rpcnCreateAccount(String npid, String password,
            String onlineName, String email);
    public static native String rpcnDeleteTrophies();
    public static native String rpcnResendToken(String npid, String password);
    public static native String rpcnSendResetToken(String npid, String email);
    public static native String rpcnResetPassword(String npid, String token, String password);

    public static native String settingsGet(String path);
    public static native boolean settingsSet(String path, String value);
}
