package com.armsx3;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.security.MessageDigest;
import java.util.Locale;

/**
 * Per-run evidence for the gate's G1.legal_fixture rung.
 *
 * The core writes guest TTY output to <root>/cache/TTY.log: on Android fs::get_log_dir()
 * is g_android_cache_dir, and Emulator::Init opens the file once per process with
 * rewrite+append (rpcs3/Emu/System.cpp:661-671). A run's slice is the bytes appended after
 * the size recorded before NativeBridge.boot. The booted EBOOT's SHA-256 is matched against
 * the pinned PSL1GHT fc534dab hashes in tools/gate/gate_spec.json; result PASS is claimed
 * only when the boot succeeded and the slice itself contains "PASS" and was copied out.
 */
public final class FixtureEvidence {
    private static final byte[] PASS_BYTES = {'P', 'A', 'S', 'S'};
    private static final String[][] PINNED = {
            {"rsxtimestamp",
                    "9dc85e7dbea46baf5f25eeccacea87167e404d7191f8c079393809ec625fe38a",
                    "5383c440052abce8849d9ae0f73feb9cf24e575919d9a5f59a1d178d6b1060d1",
                    "c34a1439016259e7d898ca549f271cbcd7e47c58a68e5ca07569d98d2ac6cf42"},
            {"threadtest",
                    "fe6e0a609d09488410b882c057ea093aed4106e2ac6428ec13848efa5ab156dd",
                    "a30bed0e6855abda7eb13f0d772d718adb849c3f2abb452e8277882b78f5d273",
                    "89461afb06e83956da26a90d1931321feb42000a0a737ef135c80e996e840a24"},
    };

    private static final Object LOCK = new Object();
    private static File ttyLog;
    private static File ttyOut;
    private static ActiveRun active;
    private static boolean initialized;

    private FixtureEvidence() {}

    private static final class ActiveRun {
        final String sha256;
        final String fixtureId;
        final long ttyStart;
        boolean bootOk;

        ActiveRun(String sha256, String fixtureId, long ttyStart) {
            this.sha256 = sha256;
            this.fixtureId = fixtureId;
            this.ttyStart = ttyStart;
        }
    }

    private static final class CopyResult {
        boolean ok;
        boolean written;
        boolean pass;
    }

    public static void init(File rootDir) {
        if (rootDir == null) return;
        synchronized (LOCK) {
            ttyLog = new File(new File(rootDir, "cache"), "TTY.log");
            ttyOut = new File(rootDir, "fixture_tty.log");
            if (!initialized) {
                // One process owns one fixture_tty.log; a stale file from an earlier
                // process must not be mistaken for this process's run.
                if (ttyOut.exists()) ttyOut.delete();
                active = null;
                initialized = true;
            }
        }
    }

    public static boolean hasActiveRun() {
        synchronized (LOCK) {
            return active != null;
        }
    }

    public static boolean isBootInProgress() {
        synchronized (LOCK) {
            return active != null && !active.bootOk;
        }
    }

    public static void onBootSucceeded() {
        synchronized (LOCK) {
            if (active != null) active.bootOk = true;
        }
    }

    /** Finalizes any earlier run, then records this run's TTY offset and EBOOT identity. */
    public static void onBootStart(String bootPath) {
        synchronized (LOCK) {
            finishLocked();
            if (ttyOut != null && ttyOut.exists()) ttyOut.delete();
            long start = ttyLog != null && ttyLog.isFile() ? ttyLog.length() : 0L;
            File eboot = resolveEboot(bootPath);
            String digest = eboot != null ? sha256(eboot) : null;
            active = new ActiveRun(digest, fixtureIdFor(digest), start);
        }
    }

    /** Captures the run's TTY slice, writes fixture_tty.log and emits the last fixture_state. */
    public static void onRunEnded() {
        synchronized (LOCK) {
            finishLocked();
        }
    }

    private static void finishLocked() {
        ActiveRun run = active;
        if (run == null) return;
        active = null;
        CopyResult copy = copySlice(run.ttyStart);
        boolean pass = run.fixtureId != null && run.bootOk && copy.ok && copy.written && copy.pass;
        JSONObject f = new JSONObject();
        try {
            if (run.fixtureId != null) {
                f.put("fixture_id", run.fixtureId);
                f.put("fixture_sha256", run.sha256);
                f.put("result", pass ? "PASS" : "FAIL");
                f.put("commercial_game", false);
                f.put("network", false);
            } else {
                // Not a pinned legal fixture: invalidate any earlier PASS in this session.
                f.put("fixture_id", "none");
                if (run.sha256 != null && !run.sha256.isEmpty()) {
                    f.put("fixture_sha256", run.sha256);
                }
                f.put("result", "FAIL");
            }
        } catch (Throwable ignored) {
        }
        GateLog.event("fixture_state", f);
    }

    private static File resolveEboot(String bootPath) {
        if (bootPath == null || bootPath.isEmpty()) return null;
        File root = new File(bootPath);
        if (root.isFile()) return root;
        if (!root.isDirectory()) return null;
        String[] suffixes = {
                "EBOOT.BIN",
                "USRDIR/EBOOT.BIN",
                "USRDIR/ISO.BIN.EDAT",
                "PS3_GAME/USRDIR/EBOOT.BIN",
        };
        for (String suffix : suffixes) {
            File f = new File(root, suffix);
            if (f.isFile()) return f;
        }
        return null;
    }

    private static String sha256(File file) {
        try (InputStream in = new FileInputStream(file)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                md.update(buf, 0, n);
            }
            return GateLog.hex(md.digest());
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static String fixtureIdFor(String digest) {
        if (digest == null || digest.isEmpty()) return null;
        String needle = digest.toLowerCase(Locale.US);
        for (String[] entry : PINNED) {
            for (int i = 1; i < entry.length; i++) {
                if (needle.equals(entry[i])) return entry[0];
            }
        }
        return null;
    }

    /**
     * Streams the run's TTY slice into fixture_tty.log via a temp file and scans it for PASS
     * in the same pass. The whole slice is copied (no truncation); a failed read or write
     * never yields PASS.
     */
    private static CopyResult copySlice(long start) {
        CopyResult result = new CopyResult();
        if (ttyOut == null) return result;
        File tmp = new File(ttyOut.getPath() + ".tmp");
        FileInputStream in = null;
        FileOutputStream out = null;
        boolean readOk = true;
        int matched = 0;
        try {
            out = new FileOutputStream(tmp, false);
            if (ttyLog != null && ttyLog.isFile()) {
                in = new FileInputStream(ttyLog);
                long length = ttyLog.length();
                if (length < start) start = 0L;
                byte[] buf = new byte[64 * 1024];
                long remaining = start;
                while (remaining > 0) {
                    int n = in.read(buf, 0, (int) Math.min(buf.length, remaining));
                    if (n < 0) break;
                    remaining -= n;
                }
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    if (!result.pass) {
                        for (int i = 0; i < n; i++) {
                            byte b = buf[i];
                            if (b == PASS_BYTES[matched]) {
                                matched++;
                                if (matched == PASS_BYTES.length) {
                                    result.pass = true;
                                    break;
                                }
                            } else {
                                matched = b == PASS_BYTES[0] ? 1 : 0;
                            }
                        }
                    }
                }
            }
        } catch (Throwable ignored) {
            readOk = false;
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Throwable ignored) {
                    readOk = false;
                }
            }
            if (out != null) {
                try {
                    out.flush();
                    out.close();
                } catch (Throwable ignored) {
                    readOk = false;
                }
            }
        }
        result.ok = readOk;
        if (readOk) {
            try {
                if (!ttyOut.exists() || ttyOut.delete()) {
                    result.written = tmp.renameTo(ttyOut);
                }
            } catch (Throwable ignored) {
            }
        }
        if (!result.written) {
            try {
                tmp.delete();
            } catch (Throwable ignored) {
            }
        }
        return result;
    }
}
