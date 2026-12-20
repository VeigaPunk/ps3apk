package com.armsx3.core;

public final class GameInfo {
    public String path;
    public String name;
    public String iconPath;
    public int flags;

    public GameInfo(String path, String name, String iconPath, int flags) {
        this.path = path;
        this.name = name;
        this.iconPath = iconPath;
        this.flags = flags;
    }
}
