package com.armsx3;

import android.content.Context;
import android.provider.Settings;
import android.util.Log;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Iterator;
import java.util.Locale;

public final class GateLog {
    private static final String TAG = "PS3APK_GATE";
    private static final int LOGCAT_MAX = 3500;
    private static final Object LOCK = new Object();
    private static final SecureRandom RANDOM = new SecureRandom();

    private static File file;
    private static String sessionId = "";
    private static String clientId = "";
    private static boolean initialized;

    private GateLog() {}

    public static void init(Context context) {
        if (context == null) return;
        synchronized (LOCK) {
            if (initialized) return;
            Context app = context.getApplicationContext() != null ? context.getApplicationContext() : context;
            File dir = app.getExternalFilesDir(null);
            if (dir == null) dir = app.getFilesDir();
            if (dir != null) {
                if (!dir.exists()) dir.mkdirs();
                file = new File(dir, "gate_events.jsonl");
            }
            sessionId = randomHex(16);
            String androidId = "";
            try {
                androidId = Settings.Secure.getString(app.getContentResolver(), Settings.Secure.ANDROID_ID);
            } catch (Throwable ignored) {
            }
            clientId = sha256Hex(androidId != null ? androidId : "unknown").substring(0, 16);
            initialized = true;
        }
    }

    public static String filePath() {
        synchronized (LOCK) {
            return file != null ? file.getAbsolutePath() : "";
        }
    }

    /** Stable short hash for identifiers that must not appear raw in telemetry. */
    public static String hashId(String value) {
        if (value == null || value.isEmpty()) return "";
        return sha256Hex(value).substring(0, 16);
    }

    public static void event(String event, JSONObject fields) {
        JSONObject root = new JSONObject();
        try {
            root.put("t_mono_ns", System.nanoTime());
            root.put("session_id", sessionId);
            root.put("client_id", clientId);
            root.put("event", event != null ? event : "");
            root.put("fields", sanitize(fields != null ? fields : new JSONObject()));
        } catch (Throwable t) {
            return;
        }
        String line = root.toString();
        synchronized (LOCK) {
            if (file != null) {
                FileOutputStream out = null;
                try {
                    out = new FileOutputStream(file, true);
                    out.write((line + "\n").getBytes(StandardCharsets.UTF_8));
                    out.flush();
                } catch (Throwable ignored) {
                } finally {
                    if (out != null) {
                        try {
                            out.close();
                        } catch (Throwable ignored) {
                        }
                    }
                }
            }
        }
        String mirrored = line.length() > LOGCAT_MAX ? line.substring(0, LOGCAT_MAX) : line;
        Log.i(TAG, mirrored);
    }

    private static JSONObject sanitize(JSONObject fields) {
        JSONObject out = new JSONObject();
        try {
            Iterator<String> it = fields.keys();
            while (it.hasNext()) {
                String key = it.next();
                Object value = fields.opt(key);
                String lower = key.toLowerCase(Locale.US);
                boolean booleanFlag = lower.startsWith("has_") || lower.startsWith("has");
                boolean sensitive = lower.contains("password") || lower.contains("token")
                        || lower.equals("npid") || lower.equals("psid")
                        || lower.contains("secret") || lower.contains("credential")
                        || lower.contains("console_id") || lower.contains("consoleid")
                        || lower.equals("account");
                if (sensitive && !booleanFlag) {
                    out.put(key, "[redacted]");
                } else {
                    out.put(key, value);
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    private static String randomHex(int bytes) {
        byte[] data = new byte[bytes];
        RANDOM.nextBytes(data);
        return hex(data);
    }

    private static String sha256Hex(String input) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return hex(md.digest(input.getBytes(StandardCharsets.UTF_8)));
        } catch (Throwable t) {
            return hex(String.valueOf(input.hashCode()).getBytes(StandardCharsets.UTF_8)).substring(0, 16);
        }
    }

    private static String hex(byte[] data) {
        char[] digits = "0123456789abcdef".toCharArray();
        char[] out = new char[data.length * 2];
        for (int i = 0; i < data.length; i++) {
            int v = data[i] & 0xff;
            out[i * 2] = digits[v >>> 4];
            out[i * 2 + 1] = digits[v & 0x0f];
        }
        return new String(out);
    }
}
