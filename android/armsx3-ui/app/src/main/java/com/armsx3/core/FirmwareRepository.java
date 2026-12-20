package com.armsx3.core;

public final class FirmwareRepository {
    private static String installedVersion = "";
    private static String compiledVersion = "";
    private static boolean installed;
    private static boolean compiled;

    private FirmwareRepository() {}

    public static synchronized void onFirmwareInstalled(String version) {
        installedVersion = version != null ? version : "";
        installed = true;
    }

    public static synchronized void onFirmwareCompiled(String version) {
        compiledVersion = version != null ? version : "";
        compiled = true;
    }

    public static synchronized String getInstalledVersion() {
        return installedVersion;
    }

    public static synchronized String getCompiledVersion() {
        return compiledVersion;
    }

    public static synchronized boolean wasInstalled() {
        return installed;
    }

    public static synchronized boolean wasCompiled() {
        return compiled;
    }
}
