package com.armsx3.core;

import java.util.LinkedHashMap;

public final class GameRepository {
    private static final LinkedHashMap<String, GameInfo> games = new LinkedHashMap<>();

    private GameRepository() {}

    public static synchronized void add(GameInfo[] incoming, long progressId) {
        if (incoming == null) return;
        for (GameInfo g : incoming) {
            if (g == null || g.path == null || g.path.isEmpty()) continue;
            games.put(g.path, g);
        }
    }

    public static synchronized GameInfo[] getGames() {
        return games.values().toArray(new GameInfo[0]);
    }
}
