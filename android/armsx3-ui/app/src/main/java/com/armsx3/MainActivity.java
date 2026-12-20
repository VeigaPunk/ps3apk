package com.armsx3;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.text.InputType;
import android.util.Log;
import android.util.TypedValue;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.window.OnBackInvokedDispatcher;

import com.armsx3.core.FirmwareRepository;
import com.armsx3.core.GameInfo;
import com.armsx3.core.GameRepository;
import com.armsx3.core.ProgressRepository;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;

public final class MainActivity extends Activity implements SurfaceHolder.Callback {
    private static final String TAG = "Armsx3Shell";
    private static final int REQ_FIRMWARE = 1001;
    private static final int REQ_GAME = 1002;
    private static final String FIRMWARE_REL = "config/dev_flash/vsh/module/vsh.self";
    private static final String RPCN_NOTE =
            "Custom RPCN server and saved host entries are supported. "
                    + "Use Network below for DNS and IP swap overrides (saved to config.yml; applied on next boot). "
                    + "Save config stores host/NPID/token/IPv6; Sign in (test) derives and saves the password.";
    // Matches the core's Net@@PSN status enum strings (system_config_types.cpp).
    private static final String[] PSN_STATUS_OPTIONS = {"Disconnected", "Simulated", "RPCN"};
    private static final long POLL_MS = 500L;
    private static final long FRAME_MS = 1000L;
    private static final long INPUT_MOTION_MIN_MS = 50L;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final AtomicLong progressSeq = new AtomicLong(1000);

    private ExecutorService worker;
    private SurfaceView surfaceView;
    private SurfaceHolder surfaceHolder;
    private TouchOverlayView touchOverlay;
    private ScrollView setupPanel;
    private LinearLayout content;
    private LinearLayout gamesContainer;
    private LinearLayout hostsContainer;
    private TextView errorBanner;
    private TextView statusView;
    private TextView messageView;
    private TextView firmwareView;
    private TextView progressView;
    private TextView rpcnStatusView;
    private TextView diagnosticsView;
    private EditText rpcnHost;
    private EditText rpcnNpid;
    private EditText rpcnPassword;
    private EditText rpcnToken;
    private CheckBox rpcnIpv6;
    private CheckBox rpcnFriendsSessionToggle;
    private boolean syncingRpcnSessionToggle;
    private volatile boolean rpcnSessionHeld;
    private TextView rpcnSocialStatusView;
    private TextView rpcnFriendsView;
    private LinearLayout rpcnInvitesContainer;
    private EditText rpcnFriendNpid;
    private EditText rpcnAccountNpid;
    private EditText rpcnAccountPassword;
    private EditText rpcnAccountOnlineName;
    private EditText rpcnAccountEmail;
    private EditText rpcnResetToken;
    private EditText netDns;
    private EditText netSwap;
    private CheckBox netEnabled;
    private CheckBox netUpnp;
    private EditText netBind;
    private Spinner netPsnStatus;
    private EditText netCountry;
    private TextView netStatusView;
    private EditText serverDesc;
    private EditText serverHost;
    private Button diagnosticsButton;
    private Button resumeButton;

    private PadState padState;
    private DualSenseUsb dualSenseUsb;
    private CheckBox directUsbToggle;
    private TextView directUsbStatusView;
    private boolean syncingDirectUsbToggle;
    private String directUsbStatusText =
            "Direct USB disabled; standard Android gamepad and touch remain active.";

    private File rootDir;
    private String rootArg = "";
    private String corePath = "";
    private volatile boolean jniLoaded;
    private volatile boolean coreLoaded;
    private volatile boolean initialized;
    private volatile String coreErrorText = "";
    private volatile String coreVersionText = "";
    private volatile String lastGameError = "";
    private String diagnosticsSystemInfo = "";

    private volatile boolean surfaceReady;
    private volatile boolean surfaceAttached;
    private volatile boolean activityResumed;
    private volatile boolean windowFocused;
    private volatile boolean pausedByLifecycle;
    private volatile boolean gameSession;
    private volatile boolean panelVisible = true;
    private volatile long activeProgressId = -1;
    private volatile boolean destroyed;
    private volatile int lastState;
    private volatile String lastTitle = "";
    private volatile boolean fatalErrorSeen;

    private int lastInputD1 = -1;
    private int lastInputD2 = -1;
    private int lastInputLx = -1;
    private int lastInputLy = -1;
    private int lastInputRx = -1;
    private int lastInputRy = -1;
    private long lastInputEmitMs;

    private long lastFrameId = -1;
    private long lastFrameMonoNs;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setupWindow();
        GateLog.init(getApplicationContext());
        worker = Executors.newSingleThreadExecutor(r -> {
            Thread t = new Thread(r, "armsx3-shell-worker");
            t.setDaemon(true);
            return t;
        });
        padState = new PadState(this::onPadUpdate);
        buildUi();
        dualSenseUsb = new DualSenseUsb(this, new DualSenseUsb.Listener() {
            @Override
            public void onUsbStatus(DualSenseUsb.Status status) {
                onDirectUsbStatus(status);
            }

            @Override
            public void onUsbInput(int digital1, int digital2, int lx, int ly,
                    int rx, int ry, int l2, int r2) {
                padState.applyDirectUsb(digital1, digital2, lx, ly, rx, ry, l2, r2);
            }

            @Override
            public void onUsbInputClear() {
                padState.clearDirectUsb();
            }
        });
        dualSenseUsb.setInputGate(this::isDirectUsbInputAllowed);
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::handleBack);
        }
        File ext = getExternalFilesDir(null);
        rootDir = ext != null ? ext : getFilesDir();
        rootArg = rootDir.getAbsolutePath() + "/";
        FixtureEvidence.init(rootDir);
        corePath = getApplicationInfo().nativeLibraryDir + "/libarmsx3-core.so";
        jniLoaded = NativeBridge.load();
        if (!jniLoaded) {
            coreErrorText = NativeBridge.loadError();
            showCoreFailure("Native JNI shim libarmsx3-jni.so failed to load"
                    + (coreErrorText.isEmpty() ? "." : ": " + coreErrorText));
            emitSessionStart("jni_load_failed", coreErrorText);
            emitCoreBootEvent(false, "jni_load_failed", coreErrorText, false, "");
            updateFirmwareUi(isFirmwarePresent());
            updateStatusUi(0, "", 0);
            updateDiagnostics();
        } else {
            worker.execute(this::startupCore);
        }
        ui.postDelayed(pollRunnable, POLL_MS);
        ui.postDelayed(frameRunnable, FRAME_MS);
    }

    private void setupWindow() {
        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            WindowManager.LayoutParams lp = window.getAttributes();
            lp.layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            window.setAttributes(lp);
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false);
        }
        // Insets control requires an installed DecorView. setupWindow runs before
        // buildUi()/setContentView(), so first application is onResume/focus below.
    }

    private void hideSystemBars() {
        Window window = getWindow();
        // Force decor installation before querying its insets controller.
        window.getDecorView();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                controller.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                controller.setSystemBarsBehavior(
                        WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        } else {
            View decor = window.getDecorView();
            decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        activityResumed = true;
        windowFocused = hasWindowFocus();
        hideSystemBars();
        if (dualSenseUsb != null) {
            dualSenseUsb.onResume();
            syncDirectUsbInputGate();
        }
        if (!jniLoaded || worker == null) return;
        final boolean shouldResume = coreReady() && gameSession && !panelVisible
                && surfaceAttached && pausedByLifecycle;
        if (shouldResume) pausedByLifecycle = false;
        workerExecute(() -> {
            try {
                NativeBridge.setAppBackgrounded(false);
                if (shouldResume) {
                    NativeBridge.resume();
                    emitResume("activity_resume");
                }
            } catch (Throwable t) {
                Log.w(TAG, "resume failed: " + t);
            }
        });
    }

    @Override
    protected void onPause() {
        super.onPause();
        activityResumed = false;
        if (dualSenseUsb != null) {
            dualSenseUsb.onPause();
            syncDirectUsbInputGate();
        }
        resetPad();
        if (coreReady() && gameSession && !panelVisible) {
            pausedByLifecycle = true;
            emitPause("activity_pause");
            workerExecute(() -> {
                try {
                    NativeBridge.pause();
                } catch (Throwable t) {
                    Log.w(TAG, "pause failed: " + t);
                }
            });
        }
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (dualSenseUsb != null) dualSenseUsb.stopForLifecycle();
        if (jniLoaded) {
            workerExecute(() -> {
                try {
                    NativeBridge.setAppBackgrounded(true);
                } catch (Throwable t) {
                    Log.w(TAG, "setAppBackgrounded failed: " + t);
                }
            });
        }
    }

    @Override
    protected void onDestroy() {
        destroyed = true;
        ui.removeCallbacksAndMessages(null);
        boolean bootPending = FixtureEvidence.isBootInProgress();
        FixtureEvidence.onRunEnded();
        int exitState = lastState;
        boolean stateKnown = false;
        boolean errorReadOk = false;
        if (coreReady()) {
            try {
                exitState = NativeBridge.getState();
                stateKnown = true;
            } catch (Throwable ignored) {
            }
            try {
                String pending = safe(NativeBridge.takeGameError());
                errorReadOk = true;
                if (!pending.isEmpty()) {
                    fatalErrorSeen = true;
                    lastGameError = pending;
                }
            } catch (Throwable ignored) {
            }
        }
        if (stateKnown) lastState = exitState;
        boolean clean = coreReady() && stateKnown && errorReadOk && exitState == 0
                && !fatalErrorSeen && !bootPending;
        JSONObject fields = new JSONObject();
        try {
            fields.put("reason", isFinishing() ? "finishing" : "destroyed");
            fields.put("state", exitState);
            fields.put("title", lastTitle);
            fields.put("clean", clean);
        } catch (Throwable ignored) {
        }
        GateLog.event("exit", fields);
        if (dualSenseUsb != null) {
            dualSenseUsb.release();
            dualSenseUsb = null;
        }
        if (touchOverlay != null) touchOverlay.clearPointers();
        if (rpcnSessionHeld && jniLoaded && worker != null) {
            try {
                worker.execute(() -> {
                    try {
                        NativeBridge.rpcnFriendsSession(false);
                    } catch (Throwable t) {
                        Log.w(TAG, "RPCN friends session close failed: " + t);
                    }
                });
            } catch (Throwable ignored) {
            }
            rpcnSessionHeld = false;
        }
        if (worker != null) {
            if (isFinishing() && jniLoaded) {
                try {
                    worker.execute(() -> {
                        try {
                            NativeBridge.pause();
                            NativeBridge.kill();
                            NativeBridge.shutdown();
                        } catch (Throwable t) {
                            Log.w(TAG, "shutdown failed: " + t);
                        }
                    });
                } catch (Throwable ignored) {
                }
            }
            worker.shutdown();
        }
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        windowFocused = hasFocus;
        if (hasFocus) {
            hideSystemBars();
            syncDirectUsbInputGate();
        } else {
            if (dualSenseUsb != null) dualSenseUsb.setInputActive(false);
            resetPad();
        }
    }

    @Override
    public void onBackPressed() {
        handleBack();
    }

    private void handleBack() {
        if (coreReady() && gameSession && !panelVisible) {
            pauseAndShowPanel("back_key");
        } else {
            finish();
        }
    }

    private void pauseAndShowPanel(String reason) {
        resetPad();
        if (coreReady() && gameSession) {
            emitPause(reason);
            workerExecute(() -> {
                try {
                    NativeBridge.pause();
                } catch (Throwable t) {
                    Log.w(TAG, "pause failed: " + t);
                }
            });
        }
        showPanel();
        setMessage("Game paused. Use Resume game to continue, or press Back again to exit.");
    }

    private void resumeFromPanel() {
        if (!coreReady() || !gameSession) return;
        hidePanel();
        pausedByLifecycle = false;
        if (!surfaceAttached) {
            pausedByLifecycle = true;
            return;
        }
        workerExecute(() -> {
            try {
                NativeBridge.setAppBackgrounded(false);
                NativeBridge.resume();
                emitResume("panel_resume");
            } catch (Throwable t) {
                Log.w(TAG, "resume from panel failed: " + t);
            }
        });
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        surfaceReady = true;
        surfaceAttached = false;
        attachSurfaceIfReady();
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
        surfaceReady = true;
        if (!coreReady()) return;
        Surface surface = holder.getSurface();
        if (surface == null || !surface.isValid()) return;
        try {
            NativeBridge.surfaceSizeChanged(width, height);
            NativeBridge.surfaceEvent(surface, surfaceAttached ? 1 : 0);
            surfaceAttached = true;
            maybeResumeAfterSurfaceAttach();
        } catch (Throwable t) {
            Log.w(TAG, "surfaceChanged failed: " + t);
        }
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        surfaceReady = false;
        if (!coreReady()) {
            surfaceAttached = false;
            return;
        }
        Surface surface = holder.getSurface();
        try {
            if (surface != null) NativeBridge.surfaceEvent(surface, 2);
        } catch (Throwable t) {
            Log.w(TAG, "surfaceDestroyed failed: " + t);
        }
        surfaceAttached = false;
    }

    private void attachSurfaceIfReady() {
        if (!coreReady() || surfaceAttached || !surfaceReady) return;
        SurfaceHolder holder = surfaceHolder;
        if (holder == null) return;
        Surface surface = holder.getSurface();
        if (surface == null || !surface.isValid()) return;
        int w = surfaceView != null ? surfaceView.getWidth() : 0;
        int h = surfaceView != null ? surfaceView.getHeight() : 0;
        if (w <= 0 || h <= 0) {
            Rect frame = holder.getSurfaceFrame();
            if (frame != null) {
                w = frame.width();
                h = frame.height();
            }
        }
        if (w <= 0 || h <= 0) return;
        try {
            NativeBridge.surfaceSizeChanged(w, h);
            NativeBridge.surfaceEvent(surface, 0);
            surfaceAttached = true;
            maybeResumeAfterSurfaceAttach();
        } catch (Throwable t) {
            Log.w(TAG, "surface attach failed: " + t);
        }
    }

    private void maybeResumeAfterSurfaceAttach() {
        if (!activityResumed || !coreReady() || !gameSession || panelVisible
                || !surfaceAttached || !pausedByLifecycle) {
            return;
        }
        pausedByLifecycle = false;
        workerExecute(() -> {
            try {
                NativeBridge.setAppBackgrounded(false);
                NativeBridge.resume();
                emitResume("surface_reattached");
            } catch (Throwable t) {
                Log.w(TAG, "resume after surface attach failed: " + t);
            }
        });
    }

    private void startupCore() {
        boolean opened = false;
        String openErr = "";
        String version = "";
        try {
            opened = NativeBridge.openCore(corePath);
            openErr = safe(NativeBridge.coreError());
            version = safe(NativeBridge.coreVersion());
        } catch (Throwable t) {
            openErr = "openCore exception: " + t;
        }
        final String ver = version;
        if (!opened) {
            final String err = openErr.isEmpty() ? "openCore returned false" : openErr;
            postUi(() -> {
                coreLoaded = false;
                initialized = false;
                coreErrorText = err;
                coreVersionText = ver;
                showCoreFailure("Core library failed to open from " + corePath);
                emitSessionStart("core_open_failed", err);
                emitCoreBootEvent(false, "core_open_failed", err, false, "");
                updateFirmwareUi(isFirmwarePresent());
                updateDiagnostics();
                updateStatusUi(0, "", 0);
            });
            return;
        }
        boolean initOk = false;
        String initErr = "";
        try {
            NativeBridge.setPrivateCacheDir(getCacheDir().getAbsolutePath());
            NativeBridge.setSocInfo(socInfo());
            initOk = NativeBridge.initialize(rootArg, "00000001");
            if (!initOk) {
                initErr = safe(NativeBridge.coreError());
                if (initErr.isEmpty()) initErr = "initialize() returned false";
            }
        } catch (Throwable t) {
            initErr = "initialize exception: " + t;
        }
        if (!initOk) {
            final String err = initErr;
            postUi(() -> {
                coreLoaded = true;
                initialized = false;
                coreErrorText = err;
                coreVersionText = ver;
                showCoreFailure("Core initialize() failed: " + err);
                emitSessionStart("init_failed", err);
                emitCoreBootEvent(false, "init_failed", err, false, "");
                updateFirmwareUi(isFirmwarePresent());
                updateDiagnostics();
                updateStatusUi(0, "", 0);
            });
            return;
        }
        coreLoaded = true;
        initialized = true;
        coreVersionText = version;
        coreErrorText = "";
        startProcessorThread("armsx3-main-thread", () -> {
            boolean r = NativeBridge.startMainThreadProcessor();
            if (!r) Log.w(TAG, "startMainThreadProcessor returned false");
        });
        startProcessorThread("armsx3-compile-queue", () -> {
            boolean r = NativeBridge.processCompilationQueue();
            if (!r) Log.w(TAG, "processCompilationQueue returned false");
        });
        boolean collected = false;
        String collectErr = "";
        try {
            collected = NativeBridge.collectGameInfo(rootArg, -1L);
        } catch (Throwable t) {
            collectErr = String.valueOf(t);
        }
        final boolean col = collected;
        final String colErr = collectErr;
        postUi(() -> {
            clearErrorBanner();
            emitSessionStart("ok", "");
            emitCoreBootEvent(true, "ok", "", col, colErr);
            attachSurfaceIfReady();
            padState.reset();
            renderGames();
            updateFirmwareUi(isFirmwarePresent());
            updateDiagnostics();
            updateResumeButton();
            int state = 0;
            String title = "";
            int compileState = 0;
            try {
                state = NativeBridge.getState();
                title = safe(NativeBridge.getTitle());
                compileState = NativeBridge.getPlayCompileState();
            } catch (Throwable ignored) {
            }
            lastState = state;
            if (!title.isEmpty()) lastTitle = title;
            updateStatusUi(state, title, compileState);
        });
        refreshRpcnFromCore(true);
        refreshRpcnSocial();
        refreshNetworkFromCore();
    }

    private void startProcessorThread(String name, Runnable body) {
        Thread t = new Thread(() -> {
            try {
                body.run();
            } catch (Throwable e) {
                Log.w(TAG, name + " stopped: " + e);
            }
        }, name);
        t.setDaemon(true);
        t.start();
    }

    private boolean coreReady() {
        return jniLoaded && coreLoaded && initialized;
    }

    private boolean isFirmwarePresent() {
        return rootDir != null && new File(rootDir, FIRMWARE_REL).isFile();
    }

    private String socInfo() {
        if (Build.VERSION.SDK_INT >= 31) {
            String model = Build.SOC_MODEL;
            return (model == null || model.isEmpty() ? "unknown" : model) + "/" + Build.HARDWARE;
        }
        return Build.HARDWARE;
    }

    private static String safe(String s) {
        return s == null ? "" : s;
    }

    private void postUi(Runnable r) {
        if (destroyed) return;
        ui.post(() -> {
            if (!destroyed) r.run();
        });
    }

    private void workerExecute(Runnable r) {
        if (worker == null || destroyed) return;
        try {
            worker.execute(r);
        } catch (Throwable ignored) {
        }
    }

    private void showCoreFailure(String summary) {
        String err = coreErrorText == null ? "" : coreErrorText;
        String title = coreLoaded ? "CORE INITIALIZATION FAILED" : "CORE NOT LOADED";
        StringBuilder msg = new StringBuilder();
        msg.append(title).append('\n')
                .append(summary).append('\n')
                .append("Expected core: ").append(corePath).append('\n')
                .append("nativeLibraryDir: ").append(getApplicationInfo().nativeLibraryDir).append('\n')
                .append("coreError(): ").append(err.isEmpty() ? "(none)" : err).append('\n');
        if (!coreLoaded) {
            msg.append("This shell is compile-only until libarmsx3-core.so is built and packaged ")
                    .append("(a missing core is expected in compile-only builds).");
        } else {
            msg.append("The core loaded but initialize() failed; see coreError() above.");
        }
        errorBanner.setText(msg.toString());
        errorBanner.setVisibility(View.VISIBLE);
        updateResumeButton();
        if (rpcnStatusView != null) rpcnStatusView.setText("RPCN unavailable: core not loaded.");
        if (rpcnSocialStatusView != null) rpcnSocialStatusView.setText("RPCN unavailable: core not loaded.");
        if (hostsContainer != null) hostsContainer.removeAllViews();
        setMessage("Core not loaded. The UI stays usable for diagnostics; see the error above for the expected native library path.");
    }

    private void clearErrorBanner() {
        errorBanner.setText("");
        errorBanner.setVisibility(View.GONE);
    }

    private void emitSessionStart(String stage, String error) {
        JSONObject f = new JSONObject();
        try {
            f.put("stage", safe(stage));
            f.put("core_path", corePath);
            f.put("jni_loaded", jniLoaded);
            f.put("core_loaded", coreLoaded);
            f.put("initialized", initialized);
            f.put("core_version", safe(coreVersionText));
            f.put("core_error", safe(coreErrorText));
            f.put("jni_load_error", safe(NativeBridge.loadError()));
            f.put("abi", Build.SUPPORTED_ABIS != null && Build.SUPPORTED_ABIS.length > 0
                    ? Build.SUPPORTED_ABIS[0] : "");
            f.put("sdk", Build.VERSION.SDK_INT);
            f.put("soc", socInfo());
            f.put("firmware_present", isFirmwarePresent());
            f.put("root_dir", rootArg);
            f.put("telemetry_file", GateLog.filePath());
            if (error != null && !error.isEmpty()) f.put("error", error);
        } catch (Throwable ignored) {
        }
        GateLog.event("session_start", f);
    }

    private void emitCoreBootEvent(boolean ok, String stage, String error,
            boolean collected, String collectErr) {
        JSONObject f = new JSONObject();
        try {
            f.put("kind", "core_init");
            f.put("ok", ok);
            f.put("stage", safe(stage));
            f.put("core_loaded", coreLoaded);
            f.put("initialized", initialized);
            f.put("core_version", safe(coreVersionText));
            f.put("firmware_present", isFirmwarePresent());
            putLaunchIdentity(f);
            if (error != null && !error.isEmpty()) f.put("error", error);
            if (ok) {
                f.put("games_collected", collected);
                if (collectErr != null && !collectErr.isEmpty()) {
                    f.put("collect_error", collectErr);
                }
                if (coreReady()) f.put("state", NativeBridge.getState());
            }
        } catch (Throwable ignored) {
        }
        GateLog.event("boot", f);
    }

    private void putLaunchIdentity(JSONObject f) {
        try {
            f.put("launch_origin", "ui");
            f.put("launcher_entry", true);
            f.put("package", getPackageName());
            f.put("activity", MainActivity.class.getName());
        } catch (Throwable ignored) {
        }
    }

    private void emitPause(String reason) {
        JSONObject f = new JSONObject();
        try {
            f.put("reason", safe(reason));
            f.put("state", lastState);
        } catch (Throwable ignored) {
        }
        GateLog.event("pause", f);
    }

    private void emitResume(String reason) {
        int state = lastState;
        try {
            state = NativeBridge.getState();
        } catch (Throwable ignored) {
        }
        JSONObject f = new JSONObject();
        try {
            f.put("reason", safe(reason));
            f.put("state", state);
        } catch (Throwable ignored) {
        }
        GateLog.event("resume", f);
    }

    private final Runnable pollRunnable = new Runnable() {
        @Override
        public void run() {
            if (destroyed) return;
            try {
                pollOnce();
            } catch (Throwable t) {
                Log.w(TAG, "poll failed: " + t);
            }
            ui.postDelayed(this, POLL_MS);
        }
    };

    private final Runnable frameRunnable = new Runnable() {
        @Override
        public void run() {
            if (destroyed) return;
            try {
                emitFrameIfRunning();
            } catch (Throwable t) {
                Log.w(TAG, "frame event failed: " + t);
            }
            ui.postDelayed(this, FRAME_MS);
        }
    };

    private void pollOnce() {
        updateFirmwareUi(isFirmwarePresent());
        updateProgressUi();
        if (!coreReady()) {
            syncDirectUsbInputGate();
            updateDiagnostics();
            return;
        }
        int state = lastState;
        int compileState = 0;
        String title = "";
        String error = "";
        boolean stateOk = false;
        try {
            state = NativeBridge.getState();
            stateOk = true;
            title = safe(NativeBridge.getTitle());
            error = safe(NativeBridge.takeGameError());
            compileState = NativeBridge.getPlayCompileState();
        } catch (Throwable t) {
            Log.w(TAG, "core poll failed: " + t);
        }
        int prevState = lastState;
        if (stateOk) lastState = state;
        if (!title.isEmpty()) lastTitle = title;
        if (!error.isEmpty()) {
            fatalErrorSeen = true;
            lastGameError = error;
        }
        updateStatusUi(state, title, compileState);
        updateDiagnostics();
        if (stateOk && gameSession && state == 0) {
            FixtureEvidence.onRunEnded();
            boolean fromActive = prevState != 0;
            gameSession = false;
            String err = lastGameError;
            lastGameError = "";
            showPanel();
            String msg = fromActive ? "Game stopped (state returned to stopped)." : "Game stopped.";
            if (!err.isEmpty()) msg += " Error: " + err;
            setMessage(msg);
        }
        updateResumeButton();
        syncDirectUsbInputGate();
    }

    private void emitFrameIfRunning() {
        if (!coreReady()) {
            lastFrameId = -1;
            lastFrameMonoNs = 0;
            return;
        }
        int state;
        try {
            state = NativeBridge.getState();
        } catch (Throwable t) {
            return;
        }
        if (state != 3 || panelVisible) {
            lastFrameId = -1;
            lastFrameMonoNs = 0;
            return;
        }
        long now = System.nanoTime();
        long frameId = NativeBridge.getPresentedFrames();
        long periodNs = NativeBridge.getFramePeriodNs();
        long workNs = NativeBridge.getFrameWorkNs();
        if (lastFrameId < 0) {
            lastFrameId = frameId;
            lastFrameMonoNs = now;
            return;
        }
        long deltaFrames = frameId - lastFrameId;
        long deltaNs = now - lastFrameMonoNs;
        double intervalMs = deltaFrames > 0 && deltaNs > 0
                ? (deltaNs / 1_000_000.0) / deltaFrames : 0.0;
        if (Double.isNaN(intervalMs) || Double.isInfinite(intervalMs)) intervalMs = 0.0;
        JSONObject f = new JSONObject();
        try {
            f.put("frame_id", frameId);
            f.put("present_mono_ns", now);
            f.put("interval_ms", intervalMs);
            f.put("frame_period_ns", periodNs);
            f.put("frame_work_ns", workNs);
        } catch (Throwable ignored) {
        }
        GateLog.event("frame", f);
        lastFrameId = frameId;
        lastFrameMonoNs = now;
    }

    private synchronized void onPadUpdate(String source, int d1, int d2, int lx, int ly,
            int rx, int ry) {
        boolean first = lastInputD1 < 0;
        boolean digitalChanged = d1 != lastInputD1 || d2 != lastInputD2;
        boolean motionChanged = lx != lastInputLx || ly != lastInputLy
                || rx != lastInputRx || ry != lastInputRy;
        if (!digitalChanged && !motionChanged) return;
        if ("reset".equals(source) && first) return;
        long nowMs = SystemClock.elapsedRealtime();
        if (!digitalChanged && nowMs - lastInputEmitMs < INPUT_MOTION_MIN_MS) return;
        JSONObject f = new JSONObject();
        try {
            f.put("source", safe(source));
            f.put("digital1", d1);
            f.put("digital2", d2);
            f.put("lx", lx);
            f.put("ly", ly);
            f.put("rx", rx);
            f.put("ry", ry);
        } catch (Throwable ignored) {
        }
        GateLog.event("input", f);
        lastInputD1 = d1;
        lastInputD2 = d2;
        lastInputLx = lx;
        lastInputLy = ly;
        lastInputRx = rx;
        lastInputRy = ry;
        lastInputEmitMs = nowMs;
    }

    private void onDirectUsbStatus(DualSenseUsb.Status status) {
        if (status == null) return;
        String text = status.displayText();
        directUsbStatusText = text;
        if (directUsbStatusView != null) directUsbStatusView.setText(text);
        if (directUsbToggle != null && directUsbToggle.isChecked() != status.enabled) {
            syncingDirectUsbToggle = true;
            directUsbToggle.setChecked(status.enabled);
            syncingDirectUsbToggle = false;
        }
        Log.i(TAG, "direct-usb " + status.code + ": " + text.replace('\n', ' '));
        updateDiagnostics();
    }

    private boolean isDirectUsbInputAllowed() {
        boolean running = false;
        if (coreReady()) {
            try {
                running = NativeBridge.getState() == 3;
            } catch (Throwable ignored) {
            }
        }
        return activityResumed && windowFocused && !panelVisible
                && coreReady() && gameSession && running;
    }

    private void syncDirectUsbInputGate() {
        if (dualSenseUsb == null) return;
        dualSenseUsb.setInputActive(isDirectUsbInputAllowed());
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (panelVisible) return super.dispatchKeyEvent(event);
        if (event.getKeyCode() == KeyEvent.KEYCODE_BACK) {
            if (event.getAction() == KeyEvent.ACTION_UP && !event.isCanceled()) handleBack();
            return true;
        }
        int keyCode = event.getKeyCode();
        if (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN
                || keyCode == KeyEvent.KEYCODE_VOLUME_MUTE) {
            return super.dispatchKeyEvent(event);
        }
        if (!coreReady() || !gameSession) return super.dispatchKeyEvent(event);
        int action = event.getAction();
        if (action != KeyEvent.ACTION_DOWN && action != KeyEvent.ACTION_UP) return true;
        if (padState.applyKeyEvent(event)) return true;
        boolean pressed = action == KeyEvent.ACTION_DOWN;
        boolean repeat = event.getRepeatCount() > 0;
        boolean running = false;
        try {
            running = NativeBridge.getState() == 3;
        } catch (Throwable ignored) {
        }
        if (running) {
            try {
                NativeBridge.keyboardKey(event.getKeyCode(), event.getUnicodeChar(), pressed, repeat);
            } catch (Throwable t) {
                Log.w(TAG, "keyboardKey failed: " + t);
            }
            JSONObject f = new JSONObject();
            try {
                f.put("source", "keyboard");
                f.put("code", event.getKeyCode());
                f.put("pressed", pressed);
                f.put("repeat", repeat);
            } catch (Throwable ignored) {
            }
            GateLog.event("input", f);
        }
        return true;
    }

    @Override
    public boolean onGenericMotionEvent(MotionEvent event) {
        if (panelVisible) return super.onGenericMotionEvent(event);
        if (!coreReady() || !gameSession) return super.onGenericMotionEvent(event);
        if (padState.applyGenericMotion(event)) return true;
        return super.onGenericMotionEvent(event);
    }

    private void buildUi() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        surfaceView = new SurfaceView(this);
        surfaceHolder = surfaceView.getHolder();
        surfaceHolder.addCallback(this);
        root.addView(surfaceView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        touchOverlay = new TouchOverlayView(this, padState);
        touchOverlay.setVisibility(View.GONE);
        root.addView(touchOverlay, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        setupPanel = new ScrollView(this);
        setupPanel.setFillViewport(true);
        setupPanel.setBackgroundColor(Color.rgb(16, 20, 24));
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        int padPx = dp(16);
        content.setPadding(padPx, padPx, padPx, dp(32));
        setupPanel.addView(content, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        add(content, label("ARMSX3 shell — PS3 emulation (MW2 2009 / BO1 2010 multiplayer)",
                18, Color.WHITE, true), 0);

        errorBanner = new TextView(this);
        errorBanner.setTextColor(Color.WHITE);
        errorBanner.setBackgroundColor(Color.rgb(140, 24, 24));
        errorBanner.setPadding(dp(10), dp(10), dp(10), dp(10));
        errorBanner.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        errorBanner.setVisibility(View.GONE);
        add(content, errorBanner, 10);

        statusView = label("Initializing…", 13, Color.WHITE, false);
        add(content, statusView, 10);
        messageView = label("", 13, Color.rgb(140, 220, 255), false);
        add(content, messageView, 6);
        firmwareView = label("Firmware (vsh.self): checking…", 13, Color.LTGRAY, false);
        add(content, firmwareView, 6);
        progressView = label("", 13, Color.rgb(255, 220, 120), false);
        progressView.setVisibility(View.GONE);
        add(content, progressView, 6);
        resumeButton = button("Resume game", v -> resumeFromPanel());
        resumeButton.setVisibility(View.GONE);
        add(content, resumeButton, 6);

        add(content, section("Direct USB controller"), 18);
        directUsbToggle = new CheckBox(this);
        directUsbToggle.setText("Enable Direct USB DualSense (054C:0CE6)");
        directUsbToggle.setTextColor(Color.WHITE);
        directUsbToggle.setChecked(false);
        directUsbToggle.setOnCheckedChangeListener((buttonView, isChecked) -> {
            if (syncingDirectUsbToggle || dualSenseUsb == null) return;
            dualSenseUsb.setEnabled(isChecked);
        });
        add(content, directUsbToggle, 2);
        add(content, label(
                "Optional direct USB HID interrupt IN path. Off by default; standard Android "
                        + "gamepad input and the touch overlay remain available. Reports actual "
                        + "bInterval and measured report rate; no fixed Hz is promised.",
                12, Color.LTGRAY, false), 2);
        directUsbStatusView = label(directUsbStatusText, 12, Color.WHITE, false);
        directUsbStatusView.setTextIsSelectable(true);
        add(content, directUsbStatusView, 4);

        add(content, button("Import firmware (PUP)", v -> launchImport(REQ_FIRMWARE)), 12);
        add(content, button("Import game (PKG / split PKG)", v -> launchImport(REQ_GAME)), 6);

        add(content, section("Games"), 18);
        gamesContainer = new LinearLayout(this);
        gamesContainer.setOrientation(LinearLayout.VERTICAL);
        add(content, gamesContainer, 4);

        add(content, section("RPCN"), 18);
        add(content, label(RPCN_NOTE, 12, Color.LTGRAY, false), 2);
        rpcnHost = edit("RPCN host (e.g. np.rpcs3.net)",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        add(content, rpcnHost, 8);
        rpcnNpid = edit("NPID (username)", InputType.TYPE_CLASS_TEXT);
        add(content, rpcnNpid, 4);
        rpcnPassword = edit("Password (saved by Sign in; leave blank to keep saved)",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        add(content, rpcnPassword, 4);
        rpcnToken = edit("Token (leave blank to keep saved)",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        add(content, rpcnToken, 4);
        rpcnIpv6 = new CheckBox(this);
        rpcnIpv6.setText("Enable IPv6");
        rpcnIpv6.setTextColor(Color.WHITE);
        add(content, rpcnIpv6, 4);

        LinearLayout rpcButtons = new LinearLayout(this);
        rpcButtons.setOrientation(LinearLayout.HORIZONTAL);
        rpcButtons.addView(button("Save config", v -> onRpcnSaveClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        rpcButtons.addView(button("Sign in (test)", v -> onRpcnSignInClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        rpcButtons.addView(button("Reset hosts", v -> onRpcnResetClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        add(content, rpcButtons, 6);

        rpcnStatusView = label("", 12, Color.WHITE, false);
        add(content, rpcnStatusView, 6);
        hostsContainer = new LinearLayout(this);
        hostsContainer.setOrientation(LinearLayout.VERTICAL);
        add(content, hostsContainer, 4);

        LinearLayout addRow = new LinearLayout(this);
        addRow.setOrientation(LinearLayout.HORIZONTAL);
        serverDesc = edit("Server description", InputType.TYPE_CLASS_TEXT);
        serverHost = edit("Server host", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        addRow.addView(serverDesc, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        addRow.addView(serverHost, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        addRow.addView(button("Add server", v -> onAddServerClicked()),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        add(content, addRow, 6);

        add(content, section("RPCN Social"), 18);
        add(content, label(
                "Friends and invites use a running game's RPCN session or the keepalive "
                        + "session below; account recovery uses the saved RPCN server. "
                        + "Passwords and tokens are cleared after use.",
                12, Color.LTGRAY, false), 2);
        rpcnFriendsSessionToggle = new CheckBox(this);
        rpcnFriendsSessionToggle.setText("Keep RPCN session open for friends list (outside a game)");
        rpcnFriendsSessionToggle.setTextColor(Color.WHITE);
        rpcnFriendsSessionToggle.setChecked(false);
        rpcnFriendsSessionToggle.setOnCheckedChangeListener((buttonView, isChecked) -> {
            if (syncingRpcnSessionToggle) return;
            onRpcnFriendsSessionToggled(isChecked);
        });
        add(content, rpcnFriendsSessionToggle, 4);
        add(content, button("Refresh friends & invites", v -> onRefreshRpcnSocialClicked()), 6);
        rpcnFriendsView = label("Friends: (not loaded)", 12, Color.WHITE, false);
        rpcnFriendsView.setTextIsSelectable(true);
        add(content, rpcnFriendsView, 6);
        rpcnInvitesContainer = new LinearLayout(this);
        rpcnInvitesContainer.setOrientation(LinearLayout.VERTICAL);
        add(rpcnInvitesContainer, label("Invites: (not loaded)", 12, Color.LTGRAY, false), 2);
        add(content, rpcnInvitesContainer, 4);

        LinearLayout friendRow = new LinearLayout(this);
        friendRow.setOrientation(LinearLayout.HORIZONTAL);
        rpcnFriendNpid = edit("Friend NPID", InputType.TYPE_CLASS_TEXT);
        friendRow.addView(rpcnFriendNpid,
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        friendRow.addView(button("Add friend", v -> onRpcnFriendClicked(true)),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        friendRow.addView(button("Remove friend", v -> onRpcnFriendClicked(false)),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        add(content, friendRow, 6);

        add(content, label("Account recovery", 13, Color.WHITE, true), 10);
        rpcnAccountNpid = edit("Account NPID", InputType.TYPE_CLASS_TEXT);
        add(content, rpcnAccountNpid, 4);
        rpcnAccountPassword = edit("Account password (cleared after use)",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        add(content, rpcnAccountPassword, 4);
        rpcnAccountOnlineName = edit("Online name", InputType.TYPE_CLASS_TEXT);
        add(content, rpcnAccountOnlineName, 4);
        rpcnAccountEmail = edit("Email",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS);
        add(content, rpcnAccountEmail, 4);
        rpcnResetToken = edit("Email token (cleared after use)",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        add(content, rpcnResetToken, 4);
        LinearLayout accountRowA = new LinearLayout(this);
        accountRowA.setOrientation(LinearLayout.HORIZONTAL);
        accountRowA.addView(button("Create account", v -> onRpcnCreateAccountClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        accountRowA.addView(button("Resend token", v -> onRpcnResendTokenClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        add(content, accountRowA, 6);
        LinearLayout accountRowB = new LinearLayout(this);
        accountRowB.setOrientation(LinearLayout.HORIZONTAL);
        accountRowB.addView(button("Send reset token", v -> onRpcnSendResetTokenClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        accountRowB.addView(button("Reset password", v -> onRpcnResetPasswordClicked()),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        add(content, accountRowB, 6);

        add(content, button("Delete synced trophies", v -> onRpcnDeleteTrophiesClicked()), 10);
        rpcnSocialStatusView = label("", 12, Color.rgb(140, 220, 255), false);
        add(content, rpcnSocialStatusView, 6);

        add(content, section("Network"), 18);
        add(content, label(
                "Network settings are written to config.yml and applied on the next boot. "
                        + "IP swap syntax: host=ip&&host2=ip2. PSN status other than Disconnected "
                        + "needs Internet enabled (Connected), or the core resets it to Disconnected on boot.",
                12, Color.LTGRAY, false), 2);
        netDns = edit("DNS address (e.g. 8.8.8.8)",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        add(content, netDns, 8);
        netSwap = edit("IP swap list (host=ip&&host2=ip2)", InputType.TYPE_CLASS_TEXT);
        add(content, netSwap, 4);
        netEnabled = new CheckBox(this);
        netEnabled.setText("Internet enabled (Connected)");
        netEnabled.setTextColor(Color.WHITE);
        add(content, netEnabled, 4);
        netUpnp = new CheckBox(this);
        netUpnp.setText("UPnP enabled");
        netUpnp.setTextColor(Color.WHITE);
        add(content, netUpnp, 4);
        netBind = edit("Bind address (e.g. 0.0.0.0)", InputType.TYPE_CLASS_TEXT);
        add(content, netBind, 4);
        add(content, label("PSN status", 12, Color.WHITE, false), 4);
        netPsnStatus = new Spinner(this);
        ArrayAdapter<String> psnAdapter = new ArrayAdapter<String>(
                this, android.R.layout.simple_spinner_item, PSN_STATUS_OPTIONS) {
            @Override
            public View getView(int position, View convertView, ViewGroup parent) {
                TextView v = (TextView) super.getView(position, convertView, parent);
                v.setTextColor(Color.WHITE);
                return v;
            }

            @Override
            public View getDropDownView(int position, View convertView, ViewGroup parent) {
                TextView v = (TextView) super.getDropDownView(position, convertView, parent);
                v.setTextColor(Color.BLACK);
                return v;
            }
        };
        psnAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        netPsnStatus.setAdapter(psnAdapter);
        add(content, netPsnStatus, 2);
        netCountry = edit("PSN Country (2-letter code, e.g. us)", InputType.TYPE_CLASS_TEXT);
        add(content, netCountry, 4);
        add(content, button("Save network settings", v -> onNetworkSaveClicked()), 6);
        netStatusView = label("", 12, Color.WHITE, false);
        add(content, netStatusView, 6);

        add(content, section("Diagnostics"), 18);
        diagnosticsButton = button("Refresh systemInfo()", v -> refreshSystemInfo());
        add(content, diagnosticsButton, 2);
        diagnosticsView = new TextView(this);
        diagnosticsView.setTextColor(Color.LTGRAY);
        diagnosticsView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        diagnosticsView.setTypeface(Typeface.MONOSPACE);
        diagnosticsView.setTextIsSelectable(true);
        add(content, diagnosticsView, 6);

        root.addView(setupPanel, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
        updateDiagnostics();
        renderGames();
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics()));
    }

    private TextView label(String text, float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    private TextView section(String text) {
        return label(text, 15, Color.rgb(255, 210, 90), true);
    }

    private Button button(String text, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(listener);
        return b;
    }

    private EditText edit(String hint, int inputType) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setInputType(inputType);
        e.setSingleLine(true);
        e.setTextColor(Color.BLACK);
        e.setHintTextColor(Color.rgb(90, 100, 110));
        return e;
    }

    private void add(LinearLayout parent, View view, int topDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = dp(topDp);
        parent.addView(view, p);
    }

    private void showPanel() {
        panelVisible = true;
        if (dualSenseUsb != null) syncDirectUsbInputGate();
        setupPanel.setVisibility(View.VISIBLE);
        resetPad();
        touchOverlay.setVisibility(View.GONE);
        updateResumeButton();
    }

    private void hidePanel() {
        panelVisible = false;
        setupPanel.setVisibility(View.GONE);
        touchOverlay.setVisibility(View.VISIBLE);
        if (dualSenseUsb != null) syncDirectUsbInputGate();
        updateResumeButton();
    }

    private void updateResumeButton() {
        if (resumeButton == null) return;
        resumeButton.setVisibility(coreReady() && gameSession && panelVisible
                ? View.VISIBLE : View.GONE);
    }

    private void resetPad() {
        if (touchOverlay != null) touchOverlay.clearPointers();
        if (padState != null) padState.reset();
    }

    private void setMessage(String text) {
        if (messageView != null) messageView.setText(text != null ? text : "");
    }

    private void updateStatusUi(int state, String title, int compileState) {
        StringBuilder sb = new StringBuilder();
        sb.append("State: ").append(stateName(state)).append(" (").append(state).append(")");
        if (title != null && !title.isEmpty()) sb.append("  Title: ").append(title);
        sb.append("  play_compile_state: ").append(compileState);
        sb.append("  Firmware: ").append(isFirmwarePresent() ? "present" : "missing");
        statusView.setText(sb.toString());
    }

    private void updateFirmwareUi(boolean present) {
        StringBuilder sb = new StringBuilder("Firmware (vsh.self): ")
                .append(present ? "present" : "missing");
        String installed = FirmwareRepository.getInstalledVersion();
        String compiled = FirmwareRepository.getCompiledVersion();
        if (!installed.isEmpty()) sb.append("  installed=").append(installed);
        if (!compiled.isEmpty()) sb.append("  compiled=").append(compiled);
        firmwareView.setText(sb.toString());
    }

    private void updateDiagnostics() {
        if (diagnosticsView == null) return;
        StringBuilder sb = new StringBuilder();
        sb.append("Core path: ").append(corePath).append('\n');
        sb.append("JNI loaded: ").append(jniLoaded ? "yes" : "no").append('\n');
        sb.append("Core loaded: ").append(coreLoaded ? "yes" : "no").append('\n');
        sb.append("Core version: ").append(coreVersionText.isEmpty() ? "(unavailable)" : coreVersionText).append('\n');
        String loadErr = safe(NativeBridge.loadError());
        String err = coreErrorText.isEmpty() ? loadErr : coreErrorText;
        sb.append("Core error: ").append(err.isEmpty() ? "(none)" : err).append('\n');
        sb.append("ABI: ").append(abiList()).append('\n');
        sb.append("SDK: ").append(Build.VERSION.SDK_INT).append('\n');
        sb.append("SoC: ").append(socInfo()).append('\n');
        sb.append("Root dir: ").append(rootArg).append('\n');
        sb.append("Firmware present: ").append(isFirmwarePresent() ? "yes" : "no").append('\n');
        sb.append("State: ").append(stateName(lastState)).append(" (").append(lastState).append(")\n");
        sb.append("Title: ").append(lastTitle.isEmpty() ? "(none)" : lastTitle).append('\n');
        sb.append("Telemetry: ").append(GateLog.filePath()).append('\n');
        sb.append("Direct USB: ").append(directUsbStatusText.replace('\n', ' ')).append('\n');
        sb.append("systemInfo(): ").append(diagnosticsSystemInfo.isEmpty()
                ? "(press button)" : diagnosticsSystemInfo);
        diagnosticsView.setText(sb.toString());
    }

    private String abiList() {
        String[] abis = Build.SUPPORTED_ABIS;
        if (abis == null || abis.length == 0) return "(unknown)";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < abis.length; i++) {
            if (i > 0) sb.append(", ");
            sb.append(abis[i]);
        }
        return sb.toString();
    }

    private void refreshSystemInfo() {
        if (!coreReady()) {
            diagnosticsSystemInfo = "(core not loaded)";
            updateDiagnostics();
            return;
        }
        diagnosticsButton.setEnabled(false);
        workerExecute(() -> {
            String info;
            try {
                info = safe(NativeBridge.systemInfo());
            } catch (Throwable t) {
                info = "systemInfo failed: " + t;
            }
            final String out = info.isEmpty() ? "(empty)" : info;
            postUi(() -> {
                diagnosticsSystemInfo = out;
                diagnosticsButton.setEnabled(true);
                updateDiagnostics();
            });
        });
    }

    private static String stateName(int state) {
        switch (state) {
            case 0: return "stopped";
            case 1: return "loading";
            case 2: return "stopping";
            case 3: return "running";
            case 4: return "paused";
            case 5: return "frozen";
            case 6: return "ready";
            case 7: return "starting";
            default: return "unknown";
        }
    }

    private static String bootResultName(int result) {
        switch (result) {
            case 0: return "no_errors";
            case 1: return "generic_error";
            case 2: return "nothing_to_boot";
            case 3: return "wrong_disc_location";
            case 4: return "invalid_file_or_folder";
            case 5: return "invalid_bdvd_folder";
            case 6: return "install_failed";
            case 7: return "decryption_error";
            case 8: return "file_creation_error";
            case 9: return "firmware_missing";
            case 10: return "firmware_version";
            case 11: return "unsupported_disc_type";
            case 12: return "savestate_corrupted";
            case 13: return "savestate_version_unsupported";
            case 14: return "still_running";
            case 15: return "already_added";
            case 16: return "currently_restricted";
            case 17: return "database_config_missing";
            default: return "unknown_result_" + result;
        }
    }

    private void renderGames() {
        GameInfo[] games = GameRepository.getGames();
        gamesContainer.removeAllViews();
        if (games.length == 0) {
            TextView empty = label("No games installed yet. Import a PKG or game image via SAF above.",
                    13, Color.LTGRAY, false);
            add(gamesContainer, empty, 4);
            return;
        }
        for (final GameInfo game : games) {
            if (game == null) continue;
            String labelText = game.name != null && !game.name.isEmpty()
                    ? game.name : (game.path != null ? game.path : "(unnamed game)");
            Button b = button(labelText, v -> {
                if (activeProgressId >= 0) {
                    setMessage("Import in progress — wait before booting a game.");
                    return;
                }
                bootGame(game.path);
            });
            add(gamesContainer, b, 4);
        }
    }

    private void bootGame(String path) {
        if (!coreReady()) {
            setMessage("Core not loaded — cannot boot a game.");
            return;
        }
        if (path == null || path.isEmpty()) return;
        setMessage("Booting " + path + "…");
        gameSession = false;
        workerExecute(() -> {
            if (destroyed) return;
            int result;
            String error = "";
            fatalErrorSeen = false;
            lastGameError = "";
            if (FixtureEvidence.hasActiveRun()) {
                // Stop the previous run before taking the new TTY offset so its output
                // cannot be attributed to this run.
                try {
                    NativeBridge.kill();
                } catch (Throwable t) {
                    Log.w(TAG, "pre-boot kill failed: " + t);
                }
                for (int i = 0; i < 100 && !destroyed; i++) {
                    int st = 0;
                    try {
                        st = NativeBridge.getState();
                    } catch (Throwable t) {
                        break;
                    }
                    if (st == 0) break;
                    try {
                        Thread.sleep(50L);
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                        break;
                    }
                }
            }
            if (destroyed) return;
            FixtureEvidence.onBootStart(path);
            try {
                NativeBridge.takeGameError();
                result = NativeBridge.boot(path);
                error = safe(NativeBridge.takeGameError());
            } catch (Throwable t) {
                result = 1;
                error = "boot exception: " + t;
            }
            if (!error.isEmpty()) fatalErrorSeen = true;
            String resultName = bootResultName(result);
            boolean ok = result == 0;
            if (ok) FixtureEvidence.onBootSucceeded();
            JSONObject f = new JSONObject();
            try {
                f.put("kind", "game");
                f.put("path", path);
                f.put("result", result);
                f.put("result_name", resultName);
                f.put("ok", ok);
                if (!error.isEmpty()) f.put("error", error);
                putLaunchIdentity(f);
            } catch (Throwable ignored) {
            }
            GateLog.event("boot", f);
            if (!ok) FixtureEvidence.onRunEnded();
            if (!error.isEmpty()) lastGameError = error;
            final int resF = result;
            final String errF = error;
            final String resultNameF = resultName;
            postUi(() -> {
                if (resF == 0) {
                    gameSession = true;
                    pausedByLifecycle = false;
                    lastGameError = "";
                    updateResumeButton();
                    int state = 0;
                    int compileState = 0;
                    String title = "";
                    try {
                        state = NativeBridge.getState();
                        title = safe(NativeBridge.getTitle());
                        compileState = NativeBridge.getPlayCompileState();
                    } catch (Throwable ignored) {
                    }
                    lastState = state;
                    if (!title.isEmpty()) lastTitle = title;
                    hidePanel();
                    setMessage("Game booted." + (title.isEmpty() ? "" : " Title: " + title));
                    updateStatusUi(state, title, compileState);
                } else {
                    gameSession = false;
                    showPanel();
                    updateResumeButton();
                    String detail = !errF.isEmpty() ? errF : lastGameError;
                    lastGameError = "";
                    String msg = "Boot failed: " + resultNameF + " (" + resF + ")";
                    if (!detail.isEmpty()) msg += " — " + detail;
                    setMessage(msg);
                    updateDiagnostics();
                }
            });
        });
    }

    private void launchImport(int requestCode) {
        if (!coreReady()) {
            setMessage("Core is not loaded — import is unavailable until libarmsx3-core.so is integrated.");
            return;
        }
        if (activeProgressId >= 0) {
            setMessage("An import is already running.");
            return;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        if (requestCode == REQ_GAME) {
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        }
        try {
            startActivityForResult(intent, requestCode);
        } catch (Throwable t) {
            setMessage("Cannot open document picker: " + t);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FIRMWARE && requestCode != REQ_GAME) return;
        if (resultCode != RESULT_OK || data == null) {
            setMessage("Import cancelled.");
            return;
        }
        List<Uri> uris = new ArrayList<>();
        if (requestCode == REQ_GAME && data.getClipData() != null) {
            ClipData clip = data.getClipData();
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null) uris.add(uri);
            }
        }
        if (uris.isEmpty() && data.getData() != null) uris.add(data.getData());
        if (uris.isEmpty()) {
            setMessage("No file selected.");
            return;
        }
        if (activeProgressId >= 0) {
            setMessage("An import is already running.");
            return;
        }
        if (requestCode == REQ_FIRMWARE) {
            if (uris.size() != 1) {
                setMessage("Select exactly one firmware file.");
                return;
            }
            final Uri uri = uris.get(0);
            final long pid = progressSeq.incrementAndGet();
            activeProgressId = pid;
            ProgressRepository.register(pid);
            setMessage("Installing firmware…");
            workerExecute(() -> importFirmwareOnWorker(uri, pid));
        } else {
            final List<Uri> selected = uris;
            final long pid = progressSeq.incrementAndGet();
            activeProgressId = pid;
            ProgressRepository.register(pid);
            setMessage("Installing game package…");
            workerExecute(() -> importGameOnWorker(selected, pid));
        }
    }

    private void importFirmwareOnWorker(Uri uri, long pid) {
        String failure = "";
        boolean ok = false;
        ParcelFileDescriptor pfd = null;
        try {
            ContentResolver resolver = getContentResolver();
            pfd = resolver.openFileDescriptor(uri, "r");
            if (pfd == null) {
                failure = "Cannot open the selected firmware file.";
            } else {
                ok = NativeBridge.installFw(pfd.getFd(), pid);
                ProgressRepository.Snapshot snap = ProgressRepository.get(pid);
                String msg = snap != null ? safe(snap.message) : "";
                if (!ok) {
                    failure = msg.isEmpty() ? "Firmware install was rejected by the core." : msg;
                }
            }
        } catch (Throwable t) {
            failure = "Firmware import failed: " + t;
        } finally {
            if (pfd != null) {
                try {
                    pfd.close();
                } catch (Throwable ignored) {
                }
            }
            ProgressRepository.unregister(pid);
            activeProgressId = -1;
        }
        final boolean okF = ok;
        final String failF = failure;
        postUi(() -> {
            updateFirmwareUi(isFirmwarePresent());
            updateProgressUi();
            updateDiagnostics();
            if (okF) {
                String version = FirmwareRepository.getInstalledVersion();
                setMessage("Firmware installed." + (version.isEmpty() ? "" : " Version: " + version));
            } else {
                setMessage("Firmware import failed: " + failF);
            }
        });
    }

    private void importGameOnWorker(List<Uri> uris, long pid) {
        String failure = "";
        boolean ok = false;
        List<ParcelFileDescriptor> pfds = new ArrayList<>();
        try {
            ContentResolver resolver = getContentResolver();
            for (Uri uri : uris) {
                ParcelFileDescriptor pfd = resolver.openFileDescriptor(uri, "r");
                if (pfd == null) {
                    failure = "Cannot open selected file: " + uri;
                    break;
                }
                pfds.add(pfd);
            }
            if (failure.isEmpty()) {
                if (pfds.size() == 1) {
                    int fd = pfds.get(0).getFd();
                    if (!NativeBridge.isInstallableFile(fd)) {
                        failure = "Selected file is not an installable PKG/ISO image.";
                    } else {
                        ok = NativeBridge.install(fd, pid);
                    }
                } else {
                    int[] fds = new int[pfds.size()];
                    for (int i = 0; i < fds.length; i++) fds[i] = pfds.get(i).getFd();
                    ok = NativeBridge.installSplitPkg(fds, pid);
                }
                if (!ok && failure.isEmpty()) {
                    ProgressRepository.Snapshot snap = ProgressRepository.get(pid);
                    String msg = snap != null ? safe(snap.message) : "";
                    failure = msg.isEmpty() ? "Game install was rejected by the core." : msg;
                }
            }
        } catch (Throwable t) {
            failure = "Game import failed: " + t;
        } finally {
            for (int i = pfds.size() - 1; i >= 0; i--) {
                try {
                    pfds.get(i).close();
                } catch (Throwable ignored) {
                }
            }
        }
        if (ok) {
            try {
                NativeBridge.collectGameInfo(rootArg, -1L);
            } catch (Throwable t) {
                Log.w(TAG, "collectGameInfo failed: " + t);
            }
        }
        ProgressRepository.unregister(pid);
        activeProgressId = -1;
        final boolean okF = ok;
        final String failF = failure;
        postUi(() -> {
            renderGames();
            updateFirmwareUi(isFirmwarePresent());
            updateProgressUi();
            updateDiagnostics();
            if (okF) {
                setMessage("Game package installed and library refreshed.");
            } else {
                setMessage("Game import failed: " + failF);
            }
        });
    }

    private void updateProgressUi() {
        if (progressView == null) return;
        long pid = activeProgressId;
        if (pid < 0) {
            if (progressView.getVisibility() != View.GONE) progressView.setVisibility(View.GONE);
            return;
        }
        progressView.setVisibility(View.VISIBLE);
        ProgressRepository.Snapshot snap = ProgressRepository.get(pid);
        if (snap == null) {
            progressView.setText("Import running…");
            return;
        }
        String text = "Import progress: " + snap.value + " / " + snap.max;
        if (snap.message != null && !snap.message.isEmpty()) text += " — " + snap.message;
        progressView.setText(text);
    }

    private void emitNetEvent(String op, String host, boolean ok, boolean ipv6,
            boolean hasPassword, boolean hasToken) {
        JSONObject f = new JSONObject();
        try {
            f.put("op", safe(op));
            f.put("host_present", host != null && !host.isEmpty());
            f.put("host_hash", host == null || host.isEmpty() ? "" : GateLog.hashId(host));
            f.put("ok", ok);
            f.put("ipv6", ipv6);
            f.put("has_password", hasPassword);
            f.put("has_token", hasToken);
        } catch (Throwable ignored) {
        }
        GateLog.event("net", f);
    }

    private void refreshNetworkFromCore() {
        refreshNetworkFromCore(false);
    }

    private void refreshNetworkFromCore(boolean savedNotice) {
        if (!coreReady()) {
            postUi(() -> {
                if (netStatusView != null) {
                    netStatusView.setText("Network settings unavailable: core not loaded.");
                }
            });
            return;
        }
        final String dns = settingsGetSafe("Net@@DNS address");
        final String swap = settingsGetSafe("Net@@IP swap list");
        final String net = settingsGetSafe("Net@@Internet enabled");
        final String upnp = settingsGetSafe("Net@@UPNP Enabled");
        final String bind = settingsGetSafe("Net@@Bind address");
        final String psn = settingsGetSafe("Net@@PSN status");
        final String country = settingsGetSafe("Net@@PSN Country");
        postUi(() -> applyNetworkState(dns, swap, net, upnp, bind, psn, country, savedNotice));
    }

    private static String settingsGetSafe(String path) {
        try {
            return safe(NativeBridge.settingsGet(path));
        } catch (Throwable t) {
            Log.w(TAG, "Network settings probe failed: " + t);
            return "";
        }
    }

    private static String settingsValue(String json) {
        if (json == null || json.isEmpty()) return "";
        try {
            JSONObject o = new JSONObject(json);
            return o.optString("value", "");
        } catch (Throwable ignored) {
            return "";
        }
    }

    private static boolean settingsBool(String json, boolean fallback) {
        if (json == null || json.isEmpty()) return fallback;
        try {
            JSONObject o = new JSONObject(json);
            if (!o.has("value")) return fallback;
            return o.optBoolean("value", fallback);
        } catch (Throwable ignored) {
            return fallback;
        }
    }

    private static void selectSpinnerItem(Spinner spinner, String value) {
        if (spinner == null || value == null || value.isEmpty()) return;
        if (!(spinner.getAdapter() instanceof ArrayAdapter)) return;
        ArrayAdapter<?> adapter = (ArrayAdapter<?>) spinner.getAdapter();
        for (int i = 0; i < adapter.getCount(); i++) {
            if (value.equals(String.valueOf(adapter.getItem(i)))) {
                if (spinner.getSelectedItemPosition() != i) spinner.setSelection(i);
                return;
            }
        }
    }

    private void applyNetworkState(String dnsJson, String swapJson, String netJson,
            String upnpJson, String bindJson, String psnJson, String countryJson,
            boolean savedNotice) {
        if (netStatusView == null) return;
        String dns = settingsValue(dnsJson);
        String swap = settingsValue(swapJson);
        String internet = settingsValue(netJson);
        boolean upnp = settingsBool(upnpJson, false);
        String bind = settingsValue(bindJson);
        String psn = settingsValue(psnJson);
        String country = settingsValue(countryJson);
        if (netDns != null && !dns.isEmpty()) netDns.setText(dns);
        if (netSwap != null) netSwap.setText(swap);
        if (netEnabled != null) netEnabled.setChecked("Connected".equals(internet));
        if (netUpnp != null && !upnpJson.isEmpty()) netUpnp.setChecked(upnp);
        if (netBind != null && !bind.isEmpty()) netBind.setText(bind);
        if (netPsnStatus != null) selectSpinnerItem(netPsnStatus, psn);
        if (netCountry != null && !country.isEmpty()) netCountry.setText(country);
        String upnpText = upnpJson.isEmpty() ? "unknown" : (upnp ? "on" : "off");
        String summary = "Network: " + (internet.isEmpty() ? "unknown" : internet)
                + " · UPnP " + upnpText
                + " · Bind " + (bind.isEmpty() ? "(default)" : bind)
                + " · PSN " + (psn.isEmpty() ? "unknown" : psn)
                + (country.isEmpty() ? "" : " (" + country + ")")
                + " · DNS " + (dns.isEmpty() ? "(default)" : dns)
                + " · IP swaps " + (swap.isEmpty() ? "0" : swap.split("&&").length)
                + " (next boot)";
        if (savedNotice) {
            summary = "Network settings saved. Restart the game for changes to take effect. " + summary;
        }
        netStatusView.setText(summary);
    }

    private void setNetworkStatusText(String text) {
        if (netStatusView != null) netStatusView.setText(text != null ? text : "");
    }

    private void onNetworkSaveClicked() {
        if (!coreReady()) {
            setNetworkStatusText("Network settings unavailable: core not loaded.");
            return;
        }
        final String dns = netDns != null ? netDns.getText().toString().trim() : "";
        final String swap = netSwap != null ? netSwap.getText().toString().trim() : "";
        final boolean internet = netEnabled != null && netEnabled.isChecked();
        final boolean upnp = netUpnp != null && netUpnp.isChecked();
        final String bind = netBind != null ? netBind.getText().toString().trim() : "";
        final String psn = netPsnStatus != null && netPsnStatus.getSelectedItem() != null
                ? String.valueOf(netPsnStatus.getSelectedItem()) : PSN_STATUS_OPTIONS[0];
        final String country = netCountry != null
                ? netCountry.getText().toString().trim().toLowerCase(Locale.ROOT) : "";
        if (bind.isEmpty() || bind.matches(".*\\s.*")) {
            setNetworkStatusText("Network settings not saved: Bind address must be a non-empty "
                    + "address without spaces (e.g. 0.0.0.0).");
            return;
        }
        if (!country.matches("[a-z]{2}")) {
            setNetworkStatusText("Network settings not saved: PSN Country must be a 2-letter code (e.g. us).");
            return;
        }
        setNetworkStatusText("Saving network settings…");
        workerExecute(() -> {
            List<String> failed = new ArrayList<>();
            String err = "";
            try {
                if (!NativeBridge.settingsSet("Net@@DNS address", JSONObject.quote(dns))) {
                    failed.add("DNS address");
                }
                if (!NativeBridge.settingsSet("Net@@IP swap list", JSONObject.quote(swap))) {
                    failed.add("IP swap list");
                }
                if (!NativeBridge.settingsSet("Net@@Internet enabled",
                        JSONObject.quote(internet ? "Connected" : "Disconnected"))) {
                    failed.add("Internet enabled");
                }
                if (!NativeBridge.settingsSet("Net@@UPNP Enabled", upnp ? "true" : "false")) {
                    failed.add("UPNP Enabled");
                }
                if (!NativeBridge.settingsSet("Net@@Bind address", JSONObject.quote(bind))) {
                    failed.add("Bind address");
                }
                if (!NativeBridge.settingsSet("Net@@PSN status", JSONObject.quote(psn))) {
                    failed.add("PSN status");
                }
                if (!NativeBridge.settingsSet("Net@@PSN Country", JSONObject.quote(country))) {
                    failed.add("PSN Country");
                }
            } catch (Throwable t) {
                err = String.valueOf(t);
            }
            final boolean saved = err.isEmpty() && failed.isEmpty();
            final String failure = err;
            final String failedList = String.join(", ", failed);
            postUi(() -> {
                if (saved) {
                    refreshNetworkFromCore(true);
                } else {
                    String msg = "Network settings not saved";
                    if (!failedList.isEmpty()) msg += " (" + failedList + ")";
                    if (!failure.isEmpty()) msg += ": " + failure;
                    else msg += " (stop the running game and retry).";
                    setNetworkStatusText(msg);
                }
            });
        });
    }

    private void refreshRpcnFromCore(boolean prefillFields) {
        if (!coreReady()) {
            postUi(() -> {
                if (rpcnStatusView != null) {
                    rpcnStatusView.setText("RPCN unavailable: core not loaded.");
                }
                if (hostsContainer != null) hostsContainer.removeAllViews();
            });
            return;
        }
        String cfgJson = "";
        String statusJson = "";
        try {
            cfgJson = safe(NativeBridge.rpcnGetConfig());
            statusJson = safe(NativeBridge.rpcnStatus());
        } catch (Throwable t) {
            Log.w(TAG, "RPCN probe failed: " + t);
        }
        final String cfg = cfgJson;
        final String status = statusJson;
        postUi(() -> applyRpcnState(cfg, status, prefillFields));
    }

    private void applyRpcnState(String cfgJson, String statusJson, boolean prefillFields) {
        if (rpcnStatusView == null) return;
        JSONObject cfg = null;
        try {
            if (!cfgJson.isEmpty()) cfg = new JSONObject(cfgJson);
        } catch (Throwable ignored) {
        }
        JSONObject status = null;
        try {
            if (!statusJson.isEmpty()) status = new JSONObject(statusJson);
        } catch (Throwable ignored) {
        }
        String host = "";
        String npid = "";
        boolean hasPassword = false;
        boolean hasToken = false;
        boolean ipv6 = false;
        JSONArray hosts = new JSONArray();
        if (cfg != null) {
            host = cfg.optString("host", "");
            npid = cfg.optString("npid", "");
            hasPassword = cfg.optBoolean("hasPassword", false);
            hasToken = cfg.optBoolean("hasToken", false);
            ipv6 = cfg.optBoolean("ipv6", false);
            JSONArray parsedHosts = cfg.optJSONArray("hosts");
            if (parsedHosts != null) hosts = parsedHosts;
        }
        rpcnHost.setText(host);
        rpcnNpid.setText(npid);
        if (prefillFields) {
            rpcnPassword.setText("");
            rpcnToken.setText("");
            rpcnIpv6.setChecked(ipv6);
        }
        rpcnPassword.setHint(hasPassword
                ? "Password saved — leave blank to keep saved"
                : "Password (leave blank to keep saved)");
        rpcnToken.setHint(hasToken
                ? "Token saved — leave blank to keep saved"
                : "Token (leave blank to keep saved)");

        StringBuilder sb = new StringBuilder();
        sb.append("Stored credentials: hasPassword=").append(hasPassword)
                .append(", hasToken=").append(hasToken)
                .append(", ipv6=").append(ipv6 ? "on" : "off");
        if (status != null) {
            sb.append("\nRPCN status: configured=").append(status.optBoolean("configured", false))
                    .append(", connected=").append(status.optBoolean("connected", false))
                    .append(", authentified=").append(status.optBoolean("authentified", false));
        } else if (statusJson.isEmpty()) {
            sb.append("\nRPCN status: unavailable");
        } else {
            sb.append("\nRPCN status: invalid JSON from core");
        }
        rpcnStatusView.setText(sb.toString());

        hostsContainer.removeAllViews();
        if (hosts.length() == 0) {
            add(hostsContainer, label("Saved hosts: (none)", 12, Color.LTGRAY, false), 2);
        } else {
            add(hostsContainer, label("Saved hosts:", 12, Color.WHITE, true), 2);
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null) continue;
                String desc = h.optString("desc", "");
                String entryHost = h.optString("host", "");
                TextView row = label("• " + (desc.isEmpty() ? "(no description)" : desc)
                        + " — " + entryHost, 12, Color.LTGRAY, false);
                row.setTextIsSelectable(true);
                add(hostsContainer, row, 2);
            }
        }
    }

    private void setRpcnStatusText(String text) {
        if (rpcnStatusView != null) rpcnStatusView.setText(text != null ? text : "");
    }

    private void onRpcnSaveClicked() {
        if (!coreReady()) {
            setRpcnStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String host = rpcnHost.getText().toString().trim();
        final String npid = rpcnNpid.getText().toString().trim();
        final String password = rpcnPassword.getText().toString();
        final String token = rpcnToken.getText().toString();
        final boolean ipv6 = rpcnIpv6.isChecked();
        final boolean hadToken = !token.isEmpty();
        final boolean typedPassword = !password.isEmpty();
        rpcnToken.setText("");
        setRpcnStatusText("Saving RPCN config…");
        workerExecute(() -> {
            boolean ok = true;
            String error = "";
            try {
                // The core derives and stores the password only in _armsx3_rpcnSignIn;
                // rpcnSetConfig stores its argument verbatim and would save the typed form.
                NativeBridge.rpcnSetConfig(host, npid, "", token);
                NativeBridge.rpcnSetIpv6(ipv6);
            } catch (Throwable t) {
                ok = false;
                error = "RPCN config save failed: " + t;
            }
            emitNetEvent("config_saved", host, ok, ipv6, false, hadToken);
            refreshRpcnFromCore(false);
            final boolean okF = ok;
            final String errorF = error;
            final boolean passwordPending = typedPassword;
            postUi(() -> setRpcnStatusText(okF
                    ? (passwordPending
                            ? "RPCN host/NPID/token saved. Press Sign in (test) to derive and save the password."
                            : "RPCN config saved.")
                    : errorF));
        });
    }

    private void onRpcnSignInClicked() {
        if (!coreReady()) {
            setRpcnStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String host = rpcnHost.getText().toString().trim();
        final String npid = rpcnNpid.getText().toString().trim();
        final String password = rpcnPassword.getText().toString();
        final String token = rpcnToken.getText().toString();
        final boolean ipv6 = rpcnIpv6.isChecked();
        final boolean useSavedPassword = password.isEmpty();
        final boolean hadPassword = !password.isEmpty();
        final boolean hadToken = !token.isEmpty();
        rpcnPassword.setText("");
        rpcnToken.setText("");
        setRpcnStatusText("Signing in (test)…");
        workerExecute(() -> {
            String result;
            try {
                NativeBridge.rpcnSetIpv6(ipv6);
                if (useSavedPassword) {
                    NativeBridge.rpcnSetConfig(host, npid, "", token);
                    result = safe(NativeBridge.rpcnTestLogin());
                } else {
                    result = safe(NativeBridge.rpcnSignIn(host, npid, password, token));
                }
            } catch (Throwable t) {
                result = "Sign-in failed: " + t;
            }
            boolean ok = result.isEmpty();
            emitNetEvent(useSavedPassword ? "test_login" : "sign_in", host, ok, ipv6,
                    hadPassword, hadToken);
            refreshRpcnFromCore(false);
            final boolean okF = ok;
            final String msg = result;
            postUi(() -> setRpcnStatusText(okF
                    ? "RPCN sign-in test succeeded." : "RPCN sign-in failed: " + msg));
        });
    }

    private void onAddServerClicked() {
        if (!coreReady()) {
            setRpcnStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String desc = serverDesc.getText().toString().trim();
        final String host = serverHost.getText().toString().trim();
        if (host.isEmpty()) {
            setRpcnStatusText("Enter a server host to add.");
            return;
        }
        serverDesc.setText("");
        serverHost.setText("");
        setRpcnStatusText("Adding server…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(NativeBridge.rpcnAddHost(desc, host));
            } catch (Throwable t) {
                result = "Add server failed: " + t;
            }
            boolean ok = result.isEmpty();
            emitNetEvent("add_host", host, ok, false, false, false);
            refreshRpcnFromCore(false);
            final String msg = result;
            postUi(() -> setRpcnStatusText(ok ? "Server added." : "Add server failed: " + msg));
        });
    }

    private void onRpcnResetClicked() {
        if (!coreReady()) {
            setRpcnStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        setRpcnStatusText("Resetting saved hosts…");
        workerExecute(() -> {
            boolean ok = true;
            try {
                NativeBridge.rpcnResetHosts();
            } catch (Throwable t) {
                ok = false;
                Log.w(TAG, "RPCN reset hosts failed: " + t);
            }
            emitNetEvent("reset_hosts", "", ok, false, false, false);
            refreshRpcnFromCore(false);
            final boolean okF = ok;
            postUi(() -> setRpcnStatusText(okF ? "Saved hosts reset." : "Reset saved hosts failed."));
        });
    }

    private void setRpcnSocialStatusText(String text) {
        if (rpcnSocialStatusView != null) rpcnSocialStatusView.setText(text != null ? text : "");
    }

    private void onRpcnFriendsSessionToggled(final boolean checked) {
        if (!coreReady()) {
            syncingRpcnSessionToggle = true;
            if (rpcnFriendsSessionToggle != null) rpcnFriendsSessionToggle.setChecked(false);
            syncingRpcnSessionToggle = false;
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        rpcnSessionHeld = checked;
        setRpcnSocialStatusText(checked
                ? "Opening RPCN friends session…" : "Closing RPCN friends session…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(NativeBridge.rpcnFriendsSession(checked));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent(checked ? "rpcn_friends_session_open" : "rpcn_friends_session_close",
                    "", ok, false, false, false);
            if (ok) {
                refreshRpcnSocial(checked
                        ? "RPCN friends session open; friends list refreshed."
                        : "RPCN friends session closed.");
            } else {
                final String msg = result;
                postUi(() -> setRpcnSocialStatusText((checked ? "Open" : "Close")
                        + " friends session failed: " + msg));
            }
        });
    }

    private void onRefreshRpcnSocialClicked() {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        setRpcnSocialStatusText("Refreshing friends and invites…");
        refreshRpcnSocial();
    }

    private void refreshRpcnSocial() {
        refreshRpcnSocial("Friends and invites refreshed.");
    }

    private void refreshRpcnSocial(final String successText) {
        if (!coreReady()) {
            postUi(() -> {
                setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
                applyRpcnFriends("");
                applyRpcnInvites("");
            });
            return;
        }
        workerExecute(() -> {
            String friendsJson = "";
            String invitesJson = "";
            String error = "";
            try {
                friendsJson = safe(NativeBridge.rpcnGetFriends());
                invitesJson = safe(NativeBridge.rpcnGetInvites());
            } catch (Throwable t) {
                error = String.valueOf(t);
            }
            final String friends = friendsJson;
            final String invites = invitesJson;
            final String err = error;
            postUi(() -> {
                applyRpcnFriends(friends);
                applyRpcnInvites(invites);
                if (!err.isEmpty()) {
                    setRpcnSocialStatusText("RPCN social refresh failed: " + err);
                } else if (friends.isEmpty() || invites.isEmpty()) {
                    setRpcnSocialStatusText("RPCN social API is unavailable in this core.");
                } else if (successText != null) {
                    setRpcnSocialStatusText(successText);
                } else {
                    setRpcnSocialStatusText("Friends and invites refreshed.");
                }
            });
        });
    }

    private static String joinRpcnNpids(JSONArray arr) {
        if (arr == null || arr.length() == 0) return "(none)";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < arr.length(); i++) {
            String npid = arr.optString(i, "");
            if (npid.isEmpty()) continue;
            if (sb.length() > 0) sb.append(", ");
            sb.append(npid);
        }
        return sb.length() == 0 ? "(none)" : sb.toString();
    }

    private void applyRpcnFriends(String json) {
        if (rpcnFriendsView == null) return;
        if (json == null || json.isEmpty()) {
            rpcnFriendsView.setText("Friends: (unavailable)");
            return;
        }
        JSONObject obj;
        try {
            obj = new JSONObject(json);
        } catch (Throwable t) {
            rpcnFriendsView.setText("Friends: invalid JSON from core");
            return;
        }
        boolean signedIn = obj.optBoolean("signedIn", false);
        StringBuilder sb = new StringBuilder();
        sb.append("RPCN session: ").append(signedIn ? "signed in" : "not signed in");
        if (rpcnFriendsSessionToggle != null && rpcnFriendsSessionToggle.isChecked()) {
            sb.append(" (keepalive requested)");
        }
        sb.append("\nFriends:");
        JSONArray friends = obj.optJSONArray("friends");
        int shown = 0;
        if (friends != null) {
            for (int i = 0; i < friends.length(); i++) {
                JSONObject f = friends.optJSONObject(i);
                if (f == null) continue;
                StringBuilder line = new StringBuilder();
                line.append("• ").append(f.optString("npid", ""))
                        .append(" — ").append(f.optBoolean("online", false) ? "online" : "offline");
                String title = f.optString("title", "");
                if (!title.isEmpty()) line.append(" · ").append(title);
                String status = f.optString("status", "");
                if (!status.isEmpty()) line.append(" · ").append(status);
                String comment = f.optString("comment", "");
                if (!comment.isEmpty()) line.append(" · ").append(comment);
                sb.append('\n').append(line);
                shown++;
            }
        }
        if (shown == 0) sb.append("\n  (none)");
        sb.append("\nFriend requests received: ").append(joinRpcnNpids(obj.optJSONArray("received")));
        sb.append("\nFriend requests sent: ").append(joinRpcnNpids(obj.optJSONArray("sent")));
        rpcnFriendsView.setText(sb.toString());
    }

    private void applyRpcnInvites(String json) {
        if (rpcnInvitesContainer == null) return;
        rpcnInvitesContainer.removeAllViews();
        if (json == null || json.isEmpty()) {
            add(rpcnInvitesContainer, label("Invites: (unavailable)", 12, Color.LTGRAY, false), 2);
            return;
        }
        JSONArray invites;
        try {
            invites = new JSONArray(json);
        } catch (Throwable t) {
            add(rpcnInvitesContainer, label("Invites: invalid JSON from core", 12, Color.LTGRAY, false), 2);
            return;
        }
        if (invites.length() == 0) {
            add(rpcnInvitesContainer, label(
                    "Invites: (none). Invites appear here while a supported game is running online.",
                    12, Color.LTGRAY, false), 2);
            return;
        }
        add(rpcnInvitesContainer, label("Invites:", 12, Color.WHITE, true), 2);
        for (int i = 0; i < invites.length(); i++) {
            JSONObject inv = invites.optJSONObject(i);
            if (inv == null) continue;
            final long inviteId = inv.optLong("id", -1L);
            if (inviteId < 0) continue;
            String from = inv.optString("from", "");
            String subject = inv.optString("subject", "");
            String body = inv.optString("body", "");
            String text = from + " — " + subject + (body.isEmpty() ? "" : ": " + body);
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.addView(label(text, 12, Color.WHITE, false),
                    new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            row.addView(button("Accept", v -> onRpcnInviteClicked(inviteId, true)),
                    new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT));
            row.addView(button("Decline", v -> onRpcnInviteClicked(inviteId, false)),
                    new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT));
            add(rpcnInvitesContainer, row, 2);
        }
    }

    private void onRpcnInviteClicked(final long id, final boolean accept) {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        setRpcnSocialStatusText(accept ? "Accepting invite…" : "Declining invite…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(accept ? NativeBridge.rpcnAcceptInvite(id)
                        : NativeBridge.rpcnDeclineInvite(id));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent(accept ? "rpcn_accept_invite" : "rpcn_decline_invite",
                    "", ok, false, false, false);
            if (ok) {
                refreshRpcnSocial(accept ? "Invite accepted; the game was notified." : "Invite declined.");
            } else {
                final String msg = result;
                postUi(() -> setRpcnSocialStatusText("Invite failed: " + msg));
            }
        });
    }

    private void onRpcnFriendClicked(final boolean add) {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String npid = rpcnFriendNpid.getText().toString().trim();
        if (npid.isEmpty()) {
            setRpcnSocialStatusText("Enter a friend NPID first.");
            return;
        }
        rpcnFriendNpid.setText("");
        setRpcnSocialStatusText(add ? "Adding friend…" : "Removing friend…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(add ? NativeBridge.rpcnAddFriend(npid)
                        : NativeBridge.rpcnRemoveFriend(npid));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent(add ? "rpcn_add_friend" : "rpcn_remove_friend", "", ok, false, false, false);
            if (ok) {
                refreshRpcnSocial((add ? "Friend added (request sent): " : "Removed friend: ") + npid);
            } else {
                final String msg = result;
                postUi(() -> setRpcnSocialStatusText((add ? "Add friend failed: " : "Remove friend failed: ")
                        + msg));
            }
        });
    }

    private void onRpcnCreateAccountClicked() {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String npid = rpcnAccountNpid.getText().toString().trim();
        final String password = rpcnAccountPassword.getText().toString();
        final String onlineName = rpcnAccountOnlineName.getText().toString().trim();
        final String email = rpcnAccountEmail.getText().toString().trim();
        if (npid.isEmpty()) {
            setRpcnSocialStatusText("Enter an account NPID first.");
            return;
        }
        if (password.isEmpty()) {
            setRpcnSocialStatusText("Enter a password for the new account.");
            return;
        }
        if (onlineName.isEmpty()) {
            setRpcnSocialStatusText("Enter an online name first.");
            return;
        }
        if (email.isEmpty()) {
            setRpcnSocialStatusText("Enter an email address first.");
            return;
        }
        rpcnAccountPassword.setText("");
        setRpcnSocialStatusText("Creating account…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(NativeBridge.rpcnCreateAccount(npid, password, onlineName, email));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent("rpcn_create_account", "", ok, false, true, false);
            if (ok) refreshRpcnFromCore(false);
            final String msg = result;
            postUi(() -> setRpcnSocialStatusText(ok
                    ? "Account created. Check your email for the activation code, then enter it as the token in the RPCN section and sign in."
                    : "Create account failed: " + msg));
        });
    }

    private void onRpcnResendTokenClicked() {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String npid = rpcnAccountNpid.getText().toString().trim();
        final String password = rpcnAccountPassword.getText().toString();
        if (npid.isEmpty()) {
            setRpcnSocialStatusText("Enter an account NPID first.");
            return;
        }
        if (password.isEmpty()) {
            setRpcnSocialStatusText("Enter the account password first.");
            return;
        }
        rpcnAccountPassword.setText("");
        setRpcnSocialStatusText("Resending activation token…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(NativeBridge.rpcnResendToken(npid, password));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent("rpcn_resend_token", "", ok, false, true, false);
            final String msg = result;
            postUi(() -> setRpcnSocialStatusText(ok
                    ? "Activation code resent. Check your email."
                    : "Resend token failed: " + msg));
        });
    }

    private void onRpcnSendResetTokenClicked() {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String npid = rpcnAccountNpid.getText().toString().trim();
        final String email = rpcnAccountEmail.getText().toString().trim();
        if (npid.isEmpty()) {
            setRpcnSocialStatusText("Enter an account NPID first.");
            return;
        }
        if (email.isEmpty()) {
            setRpcnSocialStatusText("Enter an email address first.");
            return;
        }
        setRpcnSocialStatusText("Sending reset token…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(NativeBridge.rpcnSendResetToken(npid, email));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent("rpcn_send_reset_token", "", ok, false, false, false);
            final String msg = result;
            postUi(() -> setRpcnSocialStatusText(ok
                    ? "Reset code sent. Check your email for the token."
                    : "Send reset token failed: " + msg));
        });
    }

    private void onRpcnResetPasswordClicked() {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        final String npid = rpcnAccountNpid.getText().toString().trim();
        final String token = rpcnResetToken.getText().toString().trim();
        final String password = rpcnAccountPassword.getText().toString();
        if (npid.isEmpty()) {
            setRpcnSocialStatusText("Enter an account NPID first.");
            return;
        }
        if (token.isEmpty()) {
            setRpcnSocialStatusText("Enter the reset token from your email first.");
            return;
        }
        if (password.isEmpty()) {
            setRpcnSocialStatusText("Enter a new password first.");
            return;
        }
        rpcnAccountPassword.setText("");
        rpcnResetToken.setText("");
        setRpcnSocialStatusText("Resetting password…");
        workerExecute(() -> {
            String result;
            try {
                result = safe(NativeBridge.rpcnResetPassword(npid, token, password));
            } catch (Throwable t) {
                result = String.valueOf(t);
            }
            boolean ok = result.isEmpty();
            emitNetEvent("rpcn_reset_password", "", ok, false, true, true);
            if (ok) refreshRpcnFromCore(false);
            final String msg = result;
            postUi(() -> setRpcnSocialStatusText(ok
                    ? "Password reset. The new password was saved for RPCN sign-in."
                    : "Reset password failed: " + msg));
        });
    }

    private void onRpcnDeleteTrophiesClicked() {
        if (!coreReady()) {
            setRpcnSocialStatusText("RPCN unavailable: core not loaded.");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Delete synced RPCN trophies?")
                .setMessage("This removes every trophy synced to RPCN for this account. It cannot be undone.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Delete", (dialog, which) -> {
                    setRpcnSocialStatusText("Deleting synced trophies…");
                    workerExecute(() -> {
                        String result;
                        try {
                            result = safe(NativeBridge.rpcnDeleteTrophies());
                        } catch (Throwable t) {
                            result = String.valueOf(t);
                        }
                        boolean ok = result.isEmpty();
                        emitNetEvent("rpcn_delete_trophies", "", ok, false, false, false);
                        final String msg = result;
                        postUi(() -> setRpcnSocialStatusText(ok
                                ? "Synced trophies deleted."
                                : "Delete trophies failed: " + msg));
                    });
                })
                .show();
    }
}
