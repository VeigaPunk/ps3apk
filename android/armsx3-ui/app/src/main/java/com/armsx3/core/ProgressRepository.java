package com.armsx3.core;

import java.util.HashMap;
import java.util.Map;

public final class ProgressRepository {
    public static final class Snapshot {
        public final long id;
        public final long value;
        public final long max;
        public final String message;
        public final boolean cancelled;

        Snapshot(long id, long value, long max, String message, boolean cancelled) {
            this.id = id;
            this.value = value;
            this.max = max;
            this.message = message;
            this.cancelled = cancelled;
        }
    }

    private static final class Entry {
        long value;
        long max;
        String message = "";
        boolean cancelled;
    }

    private static final Map<Long, Entry> entries = new HashMap<>();

    private ProgressRepository() {}

    public static synchronized void register(long id) {
        entries.put(id, new Entry());
    }

    public static synchronized void unregister(long id) {
        entries.remove(id);
    }

    public static synchronized void cancel(long id) {
        Entry e = entries.get(id);
        if (e != null) e.cancelled = true;
    }

    public static synchronized boolean isCancelled(long id) {
        Entry e = entries.get(id);
        return e != null && e.cancelled;
    }

    public static synchronized Snapshot get(long id) {
        Entry e = entries.get(id);
        if (e == null) return null;
        return new Snapshot(id, e.value, e.max, e.message, e.cancelled);
    }

    public static synchronized boolean onProgressEvent(long id, long value, long max, String message) {
        Entry e = entries.get(id);
        if (e == null) return true;
        e.value = value;
        e.max = max;
        if (message != null) e.message = message;
        return !e.cancelled;
    }
}
