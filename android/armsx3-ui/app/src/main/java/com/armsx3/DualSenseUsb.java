package com.armsx3;

import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.hardware.usb.UsbConfiguration;
import android.hardware.usb.UsbConstants;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbEndpoint;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import android.hardware.usb.UsbRequest;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import java.nio.ByteBuffer;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeoutException;

/**
 * Direct USB HID input for the Sony DualSense (USB VID 054C / PID 0CE6).
 *
 * <p>Android's {@link UsbDeviceConnection} public API (through API 36) has no
 * {@code interruptTransfer} method: only {@code bulkTransfer}, {@code controlTransfer}, and the
 * asynchronous {@link UsbRequest} API. The framework documents interrupt endpoints as asynchronous
 * ({@code UsbRequest.queue()} + {@code UsbDeviceConnection.requestWait()}), so this class uses
 * that path. The kernel programs the endpoint's real {@code bInterval}; this class reports the
 * descriptor value and the rate actually sampled from reports instead of assuming a fixed rate.
 *
 * <p>Protocol layout follows the Linux {@code hid-playstation} driver
 * ({@code drivers/hid/hid-playstation.c: dualsense_input_report}, report ID 0x01, 64-byte USB
 * report including the report ID). Only the standard DualSense PID 0x0CE6 is matched; Bluetooth
 * report 0x31 is intentionally rejected.
 */
public final class DualSenseUsb {
    private static final String TAG = "Armsx3DirectUsb";

    public static final int SONY_VENDOR_ID = 0x054C;
    public static final int DUALSENSE_PRODUCT_ID = 0x0CE6;
    public static final int USB_INPUT_REPORT_ID = 0x01;
    public static final int USB_INPUT_REPORT_SIZE = 64;

    private static final int REQUEST_COUNT = 8;
    private static final long POLL_TIMEOUT_MS = 50L;
    private static final long MIN_STALL_TIMEOUT_MS = 500L;
    private static final long MAX_STALL_TIMEOUT_MS = 3000L;
    private static final long METRICS_INTERVAL_NS = 1_000_000_000L;
    private static final int MAX_CONSECUTIVE_REJECTS = 5;
    private static final String EXTRA_PERMISSION_TOKEN = "com.armsx3.extra.USB_PERMISSION_TOKEN";

    private static final int D1_SELECT = PadState.D1_SELECT;
    private static final int D1_L3 = PadState.D1_L3;
    private static final int D1_R3 = PadState.D1_R3;
    private static final int D1_START = PadState.D1_START;
    private static final int D1_UP = PadState.D1_UP;
    private static final int D1_RIGHT = PadState.D1_RIGHT;
    private static final int D1_DOWN = PadState.D1_DOWN;
    private static final int D1_LEFT = PadState.D1_LEFT;
    private static final int D1_PS = PadState.D1_PS;

    private static final int D2_L2 = PadState.D2_L2;
    private static final int D2_R2 = PadState.D2_R2;
    private static final int D2_L1 = PadState.D2_L1;
    private static final int D2_R1 = PadState.D2_R1;
    private static final int D2_TRIANGLE = PadState.D2_TRIANGLE;
    private static final int D2_CIRCLE = PadState.D2_CIRCLE;
    private static final int D2_CROSS = PadState.D2_CROSS;
    private static final int D2_SQUARE = PadState.D2_SQUARE;

    /** Mutable parsed state; reused by the reader to avoid per-report allocations. */
    public static final class InputState {
        public int digital1;
        public int digital2;
        public int lx = 128;
        public int ly = 128;
        public int rx = 128;
        public int ry = 128;
        public int l2;
        public int r2;
        public int sequence;

        public void reset() {
            digital1 = 0;
            digital2 = 0;
            lx = 128;
            ly = 128;
            rx = 128;
            ry = 128;
            l2 = 0;
            r2 = 0;
            sequence = 0;
        }
    }

    /** Optional live gate checked from the reader thread before delivering input. */
    public interface InputGate {
        boolean isInputAllowed();
    }

    public interface Listener {
        /** Delivered on the main thread whenever the connection state or sampled metrics change. */
        void onUsbStatus(Status status);

        /** Delivered on the USB reader thread while direct input is active. Do not retain state. */
        void onUsbInput(int digital1, int digital2, int lx, int ly,
                int rx, int ry, int l2, int r2);

        /** Clears previously delivered direct input; safe to call repeatedly. */
        void onUsbInputClear();
    }

    public static final class Status {
        public final String code;
        public final String summary;
        public final String detail;
        public final boolean enabled;
        public final boolean connected;
        public final boolean fatal;

        Status(String code, String summary, String detail,
                boolean enabled, boolean connected, boolean fatal) {
            this.code = code != null ? code : "";
            this.summary = summary != null ? summary : "";
            this.detail = detail != null ? detail : "";
            this.enabled = enabled;
            this.connected = connected;
            this.fatal = fatal;
        }

        public String displayText() {
            if (detail.isEmpty()) return summary;
            if (summary.isEmpty()) return detail;
            return summary + "\n" + detail;
        }
    }

    private static final class Candidate {
        final UsbInterface usbInterface;
        final UsbEndpoint endpoint;
        final int interfaceId;
        final int endpointAddress;
        final int maxPacketSize;
        final int bInterval;

        Candidate(UsbInterface usbInterface, UsbEndpoint endpoint) {
            this.usbInterface = usbInterface;
            this.endpoint = endpoint;
            this.interfaceId = usbInterface.getId();
            this.endpointAddress = endpoint.getAddress();
            this.maxPacketSize = endpoint.getMaxPacketSize();
            this.bInterval = endpoint.getInterval();
        }
    }

    private static final class CandidateSearch {
        final Candidate candidate;
        final String mismatch;

        CandidateSearch(Candidate candidate, String mismatch) {
            this.candidate = candidate;
            this.mismatch = mismatch;
        }
    }

    private static final class Slot {
        final UsbRequest request;
        final ByteBuffer buffer;
        boolean queued;

        Slot(UsbRequest request, ByteBuffer buffer) {
            this.request = request;
            this.buffer = buffer;
        }
    }

    private final Context appContext;
    private final UsbManager usbManager;
    private final Listener listener;
    private final Handler mainHandler;
    private final String permissionAction;
    private final String permissionToken;
    private final Object inputLock = new Object();
    private final BroadcastReceiver usbReceiver;

    private boolean registered;
    private String registrationError = "";
    private volatile boolean released;
    private volatile boolean enabled;
    private volatile boolean inputActive;
    private volatile InputGate inputGate;
    private boolean foreground;
    private UsbDevice pendingPermissionDevice;
    private volatile ReaderSession session;
    private volatile ReaderSession closingSession;

    public DualSenseUsb(Context context, Listener listener) {
        Context app = context.getApplicationContext();
        this.appContext = app != null ? app : context;
        this.usbManager = (UsbManager) appContext.getSystemService(Context.USB_SERVICE);
        this.listener = listener;
        this.mainHandler = new Handler(Looper.getMainLooper());
        this.permissionAction = appContext.getPackageName() + ".action.USB_PERMISSION";
        this.permissionToken = UUID.randomUUID().toString();
        this.usbReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent intent) {
                handleUsbBroadcast(intent);
            }
        };
        try {
            IntentFilter filter = new IntentFilter();
            filter.addAction(permissionAction);
            filter.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
            filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
            appContext.registerReceiver(usbReceiver, filter, null, mainHandler,
                    Context.RECEIVER_EXPORTED);
            registered = true;
        } catch (Throwable t) {
            registrationError = String.valueOf(t);
            Log.w(TAG, "USB receiver registration failed: " + t);
        }
    }

    public boolean isEnabled() {
        return enabled;
    }

    /** Explicit user control; must be called on the main thread. */
    public void setEnabled(boolean want) {
        if (released) return;
        if (want == enabled) {
            if (want) ensureConnectedOrRequestPermission();
            return;
        }
        enabled = want;
        if (!want) {
            pendingPermissionDevice = null;
            stopSession("disabled",
                    "Direct USB disabled; standard Android gamepad and touch remain active.",
                    false, true);
            return;
        }
        ensureConnectedOrRequestPermission();
    }

    /** Main-thread lifecycle hook: reconnect an explicitly enabled session after resume. */
    public void onResume() {
        if (released) return;
        foreground = true;
        if (enabled) ensureConnectedOrRequestPermission();
    }

    /** Main-thread lifecycle hook: stop reading input while the activity is not resumed. */
    public void onPause() {
        foreground = false;
    }

    /** Main-thread lifecycle hook: release USB resources on stop but keep the user's enable choice. */
    public void stopForLifecycle() {
        foreground = false;
        if (session != null) {
            stopSession("stopped",
                    enabled
                            ? "Direct USB closed (activity stopped); will reconnect on resume because Direct USB is enabled."
                            : "Direct USB closed (activity stopped).",
                    enabled, false);
        }
    }

    /** Main-thread terminal cleanup: release USB resources and unregister the receiver. */
    public void release() {
        if (released) return;
        released = true;
        enabled = false;
        pendingPermissionDevice = null;
        ReaderSession s = session;
        session = null;
        if (s != null) s.requestStop();
        clearInput();
        if (s != null) {
            s.join(400L);
            if (s.isAlive()) closingSession = s;
        }
        if (registered) {
            registered = false;
            try {
                appContext.unregisterReceiver(usbReceiver);
            } catch (Throwable ignored) {
            }
        }
        mainHandler.removeCallbacksAndMessages(null);
    }

    public void setInputGate(InputGate gate) {
        inputGate = gate;
    }

    /** Gate direct pad delivery to the same game-session window as Android key/motion input. */
    public void setInputActive(boolean active) {
        synchronized (inputLock) {
            boolean changed = inputActive != active;
            inputActive = active;
            if (changed && !active && listener != null) {
                listener.onUsbInputClear();
            }
        }
    }

    private void clearInput() {
        synchronized (inputLock) {
            if (listener != null) listener.onUsbInputClear();
        }
    }

    private void clearInputFor(ReaderSession owner) {
        synchronized (inputLock) {
            if (released) return;
            if (session != null && session != owner) return;
            if (listener != null) listener.onUsbInputClear();
        }
    }

    private void handleUsbBroadcast(Intent intent) {
        if (released || intent == null || intent.getAction() == null) return;
        String action = intent.getAction();
        if (permissionAction.equals(action)) {
            handlePermissionResult(intent);
            return;
        }
        UsbDevice device = getUsbDeviceExtra(intent);
        if (device == null || !isDualSense(device)) return;
        if (UsbManager.ACTION_USB_DEVICE_ATTACHED.equals(action)) {
            handleAttached(device);
        } else if (UsbManager.ACTION_USB_DEVICE_DETACHED.equals(action)) {
            handleDetached(device);
        }
    }

    private void handlePermissionResult(Intent intent) {
        String token = intent.getStringExtra(EXTRA_PERMISSION_TOKEN);
        if (!permissionToken.equals(token)) {
            Log.w(TAG, "Ignoring USB permission broadcast with unexpected token");
            return;
        }
        UsbDevice device = getUsbDeviceExtra(intent);
        if (device == null || !isDualSense(device)) return;
        if (pendingPermissionDevice == null
                || pendingPermissionDevice.getDeviceId() != device.getDeviceId()) {
            return;
        }
        pendingPermissionDevice = null;
        boolean granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false);
        if (!granted) {
            fail("permission_denied",
                    "USB permission denied for DualSense (054C:0CE6); Direct USB left off.",
                    "Android did not grant UsbManager access to " + device.getDeviceName() + ".");
            return;
        }
        if (!enabled) return;
        CandidateSearch search = searchCandidate(device);
        if (search.candidate == null) {
            failEndpointMismatch(search.mismatch);
            return;
        }
        if (foreground) {
            connect(device, search.candidate);
        } else {
            publish(new Status("permission_granted",
                    "USB permission granted; Direct USB will connect on resume.",
                    candidateDetail(search.candidate), true, false, false));
        }
    }

    private void handleAttached(UsbDevice device) {
        if (enabled) {
            if (foreground && session == null) {
                ensureConnectedOrRequestPermission();
            } else if (session == null) {
                publish(new Status("attached",
                        "DualSense attached while Direct USB is enabled; waiting for resume.",
                        "device " + device.getDeviceName(), true, false, false));
            }
        } else {
            publish(new Status("attached",
                    "DualSense attached; enable Direct USB to use direct HID input.",
                    "standard Android gamepad and touch path remain active", false, false, false));
        }
    }

    private void handleDetached(UsbDevice device) {
        if (pendingPermissionDevice != null
                && pendingPermissionDevice.getDeviceId() == device.getDeviceId()) {
            pendingPermissionDevice = null;
        }
        ReaderSession s = session;
        if (s != null) {
            if (s.device.getDeviceId() == device.getDeviceId()) {
                stopSession("detached",
                        enabled
                                ? "DualSense detached; Direct USB waits for reattach."
                                : "DualSense detached; Direct USB disabled.",
                        enabled, true);
            }
            return;
        }
        if (enabled) {
            publish(new Status("no_device",
                    "DualSense detached; no matching USB device attached.",
                    "waiting for 054C:0CE6 reattach", true, false, false));
        } else {
            publish(new Status("disabled",
                    "Direct USB disabled (DualSense detached).",
                    "standard Android gamepad and touch remain active", false, false, false));
        }
    }

    private void ensureConnectedOrRequestPermission() {
        if (released) return;
        if (session != null) return;
        ReaderSession closing = closingSession;
        if (closing != null) {
            if (closing.isAlive()) {
                publish(new Status("closing", "Waiting for previous USB session to close.",
                        "Direct USB will reconnect after teardown completes.", enabled, false, false));
                mainHandler.postDelayed(() -> {
                    if (!released && enabled && foreground) ensureConnectedOrRequestPermission();
                }, 100L);
                return;
            }
            closingSession = null;
        }
        if (usbManager == null) {
            fail("unsupported", "USB host service is unavailable; Direct USB left off.", "");
            return;
        }
        if (!registered) {
            fail("unsupported", "USB broadcast receiver could not be registered; Direct USB left off.",
                    registrationError);
            return;
        }
        UsbDevice device = findDualSense();
        if (device == null) {
            publish(new Status("no_device",
                    "No DualSense (054C:0CE6) USB device attached; Direct USB waits for attach.",
                    "Direct USB is explicitly enabled; standard Android gamepad and touch remain active",
                    true, false, false));
            return;
        }
        CandidateSearch search = searchCandidate(device);
        if (search.candidate == null) {
            failEndpointMismatch(search.mismatch);
            return;
        }
        if (usbManager.hasPermission(device)) {
            pendingPermissionDevice = null;
            connect(device, search.candidate);
            return;
        }
        if (pendingPermissionDevice != null
                && pendingPermissionDevice.getDeviceId() == device.getDeviceId()) {
            return;
        }
        pendingPermissionDevice = device;
        publish(new Status("permission_requested",
                "Waiting for Android USB permission for DualSense (054C:0CE6).",
                candidateDetail(search.candidate), true, false, false));
        try {
            // Mutable is required: the system USB permission dialog fills EXTRA_DEVICE and
            // EXTRA_PERMISSION_GRANTED through PendingIntent.send(); an immutable PendingIntent
            // drops those send-time extras (AOSP PendingIntentRecord.sendInner).
            Intent permissionIntent = new Intent(permissionAction);
            permissionIntent.setPackage(appContext.getPackageName());
            permissionIntent.putExtra(EXTRA_PERMISSION_TOKEN, permissionToken);
            PendingIntent pi = PendingIntent.getBroadcast(appContext, 0, permissionIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE);
            usbManager.requestPermission(device, pi);
        } catch (Throwable t) {
            pendingPermissionDevice = null;
            fail("permission_error", "UsbManager.requestPermission failed: " + t,
                    "Direct USB left off; standard Android gamepad and touch remain active.");
        }
    }

    private void connect(UsbDevice device, Candidate candidate) {
        UsbDeviceConnection connection = null;
        boolean claimed = false;
        boolean started = false;
        Slot[] slots = new Slot[REQUEST_COUNT];
        try {
            connection = usbManager.openDevice(device);
            if (connection == null) {
                fail("usb_open_failed",
                        "UsbManager.openDevice returned null for DualSense; Direct USB left off.",
                        "device=" + device.getDeviceName() + " permission=" + usbManager.hasPermission(device));
                return;
            }
            if (!connection.claimInterface(candidate.usbInterface, true)) {
                fail("usb_claim_failed",
                        "claimInterface failed for DualSense HID interface " + candidate.interfaceId + ".",
                        candidateDetail(candidate) + "; force=true was requested");
                return;
            }
            claimed = true;
            for (int i = 0; i < REQUEST_COUNT; i++) {
                UsbRequest request = new UsbRequest();
                ByteBuffer buffer = ByteBuffer.allocateDirect(USB_INPUT_REPORT_SIZE);
                Slot slot = new Slot(request, buffer);
                slots[i] = slot;
                request.setClientData(slot);
                if (!request.initialize(connection, candidate.endpoint)) {
                    throw new IllegalStateException("UsbRequest.initialize failed for interrupt IN endpoint");
                }
                if (!request.queue(buffer)) {
                    throw new IllegalStateException("UsbRequest.queue failed for interrupt IN endpoint");
                }
                slot.queued = true;
            }
            ReaderSession newSession = new ReaderSession(device, connection, candidate, slots);
            session = newSession;
            publish(newSession.buildStatus("connected",
                    "Direct USB connected; waiting for first DualSense input report.",
                    true, true, false));
            newSession.start();
            started = true;
            Log.i(TAG, "Connected " + candidateDetail(candidate) + " reason=" + device.getDeviceName());
        } catch (Throwable t) {
            fail("usb_setup_failed",
                    "Direct USB setup failed: " + t,
                    candidateDetail(candidate));
        } finally {
            if (!started) {
                if (session != null && session.connection == connection) session = null;
                cleanupResources(connection, claimed ? candidate.usbInterface : null, slots);
            }
        }
    }

    private static void cleanupResources(UsbDeviceConnection connection, UsbInterface usbInterface,
            Slot[] slots) {
        cancelAndDrainRequests(connection, slots);
        if (connection != null) {
            if (usbInterface != null) {
                try {
                    connection.releaseInterface(usbInterface);
                } catch (Throwable ignored) {
                }
            }
            try {
                connection.close();
            } catch (Throwable ignored) {
            }
        }
        if (slots != null) {
            for (Slot slot : slots) {
                if (slot != null) {
                    try {
                        slot.request.close();
                    } catch (Throwable ignored) {
                    }
                    slot.queued = false;
                }
            }
        }
    }

    private static void cancelAndDrainRequests(UsbDeviceConnection connection, Slot[] slots) {
        if (slots == null) return;
        boolean anyQueued = false;
        for (Slot slot : slots) {
            if (slot != null && slot.queued) {
                anyQueued = true;
                try {
                    slot.request.cancel();
                } catch (Throwable ignored) {
                }
            }
        }
        if (!anyQueued || connection == null) return;
        long deadlineNs = System.nanoTime() + 100_000_000L;
        int emptySpins = 0;
        while (hasQueuedSlot(slots) && System.nanoTime() < deadlineNs) {
            boolean reaped = false;
            for (int i = 0; i < slots.length; i++) {
                UsbRequest done;
                try {
                    done = connection.requestWait(0L);
                } catch (TimeoutException e) {
                    break;
                } catch (Throwable t) {
                    return;
                }
                if (done == null) break;
                reaped = true;
                Object clientData = done.getClientData();
                if (clientData instanceof Slot) {
                    ((Slot) clientData).queued = false;
                }
            }
            if (!hasQueuedSlot(slots)) break;
            if (!reaped) {
                emptySpins++;
                try {
                    Thread.sleep(2L);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
            if (emptySpins > 25) break;
        }
    }

    private static boolean hasQueuedSlot(Slot[] slots) {
        if (slots == null) return false;
        for (Slot slot : slots) {
            if (slot != null && slot.queued) return true;
        }
        return false;
    }

    private void failEndpointMismatch(String mismatch) {
        fail("endpoint_mismatch",
                "DualSense (054C:0CE6) found, but no usable HID interrupt IN endpoint was found.",
                mismatch == null ? "no HID interrupt IN endpoint with maxPacket >= 64 and bInterval >= 1"
                        : mismatch);
    }

    private void fail(String code, String summary, String detail) {
        enabled = false;
        pendingPermissionDevice = null;
        publish(new Status(code, summary, detail, false, false, true));
    }

    private void publish(Status status) {
        if (released) return;
        if (listener != null) listener.onUsbStatus(status);
    }

    private boolean stopSession(String code, String summary, boolean enabledFlag,
            boolean publishWhenIdle) {
        ReaderSession s = session;
        session = null;
        if (s != null) s.requestStop();
        clearInput();
        Status status = null;
        if (s != null) {
            s.join(400L);
            if (s.isAlive()) {
                closingSession = s;
                status = new Status(code, summary, "USB reader teardown is still completing.",
                        enabledFlag, false, false);
            } else {
                status = s.buildStatus(code, summary, enabledFlag, false, false);
            }
        } else if (publishWhenIdle) {
            status = new Status(code, summary, "", enabledFlag, false, false);
        }
        if (status != null) publish(status);
        return s != null;
    }

    private UsbDevice findDualSense() {
        if (usbManager == null) return null;
        try {
            Map<String, UsbDevice> devices = usbManager.getDeviceList();
            if (devices == null) return null;
            for (UsbDevice device : devices.values()) {
                if (isDualSense(device)) return device;
            }
        } catch (Throwable t) {
            Log.w(TAG, "USB device enumeration failed: " + t);
        }
        return null;
    }

    private static boolean isDualSense(UsbDevice device) {
        return device != null
                && device.getVendorId() == SONY_VENDOR_ID
                && device.getProductId() == DUALSENSE_PRODUCT_ID;
    }

    private boolean isDevicePresent(UsbDevice target) {
        if (usbManager == null || target == null) return false;
        try {
            Map<String, UsbDevice> devices = usbManager.getDeviceList();
            if (devices == null) return false;
            for (UsbDevice device : devices.values()) {
                if (device != null && device.getDeviceId() == target.getDeviceId()
                        && isDualSense(device)) {
                    return true;
                }
            }
        } catch (Throwable t) {
            Log.w(TAG, "USB presence check failed: " + t);
        }
        return false;
    }

    private static UsbDevice getUsbDeviceExtra(Intent intent) {
        try {
            return intent.getParcelableExtra(UsbManager.EXTRA_DEVICE, UsbDevice.class);
        } catch (Throwable t) {
            return null;
        }
    }

    private static CandidateSearch searchCandidate(UsbDevice device) {
        int configurationCount = device.getConfigurationCount();
        if (configurationCount <= 0) {
            return new CandidateSearch(null, "device exposes no USB configuration");
        }
        String mismatch = "no HID interface found";
        for (int ci = 0; ci < configurationCount; ci++) {
            UsbConfiguration config = device.getConfiguration(ci);
            if (config == null) continue;
            for (int ii = 0; ii < config.getInterfaceCount(); ii++) {
                UsbInterface intf = config.getInterface(ii);
                if (intf == null) continue;
                if (intf.getInterfaceClass() != UsbConstants.USB_CLASS_HID) continue;
                UsbEndpoint largeIntIn = null;
                UsbEndpoint anyIntIn = null;
                for (int ei = 0; ei < intf.getEndpointCount(); ei++) {
                    UsbEndpoint endpoint = intf.getEndpoint(ei);
                    if (endpoint == null) continue;
                    if (endpoint.getType() != UsbConstants.USB_ENDPOINT_XFER_INT) continue;
                    if (endpoint.getDirection() != UsbConstants.USB_DIR_IN) continue;
                    if (anyIntIn == null) anyIntIn = endpoint;
                    if (endpoint.getMaxPacketSize() >= USB_INPUT_REPORT_SIZE
                            && endpoint.getInterval() >= 1) {
                        largeIntIn = endpoint;
                        break;
                    }
                }
                if (largeIntIn == null) {
                    if (anyIntIn == null) {
                        mismatch = "HID interface " + intf.getId() + " has no interrupt IN endpoint";
                    } else if (anyIntIn.getMaxPacketSize() < USB_INPUT_REPORT_SIZE) {
                        mismatch = "HID interface " + intf.getId() + " interrupt IN maxPacket="
                                + anyIntIn.getMaxPacketSize() + " < " + USB_INPUT_REPORT_SIZE;
                    } else {
                        mismatch = "HID interface " + intf.getId() + " endpoint 0x"
                                + String.format(Locale.US, "%02x", anyIntIn.getAddress())
                                + " has bInterval=" + anyIntIn.getInterval();
                    }
                    continue;
                }
                return new CandidateSearch(new Candidate(intf, largeIntIn), null);
            }
        }
        return new CandidateSearch(null, mismatch);
    }

    private static String candidateDetail(Candidate candidate) {
        return String.format(Locale.US,
                "iface %d, ep 0x%02x (interrupt IN), maxPacket=%d, bInterval=%d; %s; "
                        + "USB device speed is not exposed by Android USB API",
                candidate.interfaceId, candidate.endpointAddress, candidate.maxPacketSize,
                candidate.bInterval, nominalIntervalText(candidate.bInterval));
    }

    // ---- Protocol parsing (pure Java; exercised by DualSenseUsbParserTest) ----

    /**
     * USB DualSense input report: 64 bytes including report ID 0x01.
     * Layout (Linux hid-playstation.hid-playstation.c struct dualsense_input_report):
     * data[1..2] left X/Y, [3..4] right X/Y, [5] L2, [6] R2, [7] sequence,
     * [8] hat(0..3)+square/cross/circle/triangle, [9] L1/R1/L2/R2/create/options/L3/R3,
     * [10] PS/touchpad/mic. Only report ID 0x01 and the standard 0x0CE6 mapping are accepted.
     */
    public static String inputReportError(byte[] data, int length) {
        if (data == null) return "null report";
        if (length < 0) return "negative report length " + length;
        if (length != USB_INPUT_REPORT_SIZE) {
            return "length " + length + " != " + USB_INPUT_REPORT_SIZE;
        }
        if (data.length < length) {
            return "length " + length + " exceeds buffer " + data.length;
        }
        int reportId = data[0] & 0xff;
        if (reportId != USB_INPUT_REPORT_ID) {
            return String.format(Locale.US, "report id 0x%02x != 0x%02x", reportId, USB_INPUT_REPORT_ID);
        }
        return null;
    }

    public static boolean parseUsbInputReport(byte[] data, int length, InputState out) {
        if (out == null) return false;
        if (inputReportError(data, length) != null) return false;
        out.reset();
        out.lx = data[1] & 0xff; // left stick X: 0 left, 128 centre, 255 right
        out.ly = data[2] & 0xff; // left stick Y: 0 up, 128 centre, 255 down
        out.rx = data[3] & 0xff; // right stick X (HID usage Z in descriptor)
        out.ry = data[4] & 0xff; // right stick Y (HID usage Rz in descriptor)
        out.l2 = data[5] & 0xff; // L2 analog (HID usage Rx)
        out.r2 = data[6] & 0xff; // R2 analog (HID usage Ry)
        out.sequence = data[7] & 0xff;

        int b0 = data[8] & 0xff;
        int b1 = data[9] & 0xff;
        int b2 = data[10] & 0xff;
        out.digital1 = hatToDpad(b0 & 0x0f);
        if ((b0 & 0x10) != 0) out.digital2 |= D2_SQUARE;
        if ((b0 & 0x20) != 0) out.digital2 |= D2_CROSS;
        if ((b0 & 0x40) != 0) out.digital2 |= D2_CIRCLE;
        if ((b0 & 0x80) != 0) out.digital2 |= D2_TRIANGLE;

        if ((b1 & 0x01) != 0) out.digital2 |= D2_L1;
        if ((b1 & 0x02) != 0) out.digital2 |= D2_R1;
        if ((b1 & 0x04) != 0) out.digital2 |= D2_L2;
        if ((b1 & 0x08) != 0) out.digital2 |= D2_R2;
        if ((b1 & 0x10) != 0) out.digital1 |= D1_SELECT;  // Create
        if ((b1 & 0x20) != 0) out.digital1 |= D1_START;   // Options
        if ((b1 & 0x40) != 0) out.digital1 |= D1_L3;
        if ((b1 & 0x80) != 0) out.digital1 |= D1_R3;

        if ((b2 & 0x01) != 0) out.digital1 |= D1_PS;
        // Touchpad and mic-mute bits have no PadState slot and are intentionally ignored.
        return true;
    }

    private static int hatToDpad(int hat) {
        // Linux ps_gamepad_hat_mapping: 0=N, 1=NE, 2=E, 3=SE, 4=S, 5=SW, 6=W, 7=NW,
        // 8+ = centre/null.
        switch (hat) {
            case 0: return D1_UP;
            case 1: return D1_UP | D1_RIGHT;
            case 2: return D1_RIGHT;
            case 3: return D1_DOWN | D1_RIGHT;
            case 4: return D1_DOWN;
            case 5: return D1_DOWN | D1_LEFT;
            case 6: return D1_LEFT;
            case 7: return D1_UP | D1_LEFT;
            default: return 0;
        }
    }

    static double highSpeedIntervalMs(int bInterval) {
        if (bInterval < 1 || bInterval > 16) return -1.0;
        return 0.125 * (1L << (bInterval - 1));
    }

    static double fullSpeedIntervalMs(int bInterval) {
        if (bInterval < 1 || bInterval > 255) return -1.0;
        return bInterval;
    }

    static String formatInterval(double ms) {
        if (ms < 1.0) return Math.round(ms * 1000.0) + " us";
        if (Math.abs(ms - Math.rint(ms)) < 1e-9) {
            return String.format(Locale.US, "%.0f ms", ms);
        }
        return String.format(Locale.US, "%.3f ms", ms);
    }

    static String nominalIntervalText(int bInterval) {
        double hs = highSpeedIntervalMs(bInterval);
        double fs = fullSpeedIntervalMs(bInterval);
        String hsText = hs > 0 ? formatInterval(hs) : "invalid (bInterval outside 1..16)";
        String fsText = fs > 0 ? formatInterval(fs) : "invalid";
        return "high-speed nominal " + hsText + "; full-speed nominal " + fsText;
    }

    static String classifyCadence(int bInterval, double meanIntervalMs) {
        if (!(meanIntervalMs > 0.0)) return "speed indeterminate (no interval samples)";
        double hs = highSpeedIntervalMs(bInterval);
        double fs = fullSpeedIntervalMs(bInterval);
        boolean hsMatch = hs > 0 && Math.abs(meanIntervalMs - hs) <= hs * 0.25;
        boolean fsMatch = fs > 0 && Math.abs(meanIntervalMs - fs) <= fs * 0.25;
        if (hsMatch && !fsMatch) return "observed cadence matches high-speed nominal";
        if (fsMatch && !hsMatch) return "observed cadence matches full-speed nominal";
        if (hsMatch && fsMatch) return "observed cadence matches both nominal intervals";
        return "observed cadence differs from nominal intervals (speed indeterminate)";
    }

    private final class ReaderSession implements Runnable {
        final UsbDevice device;
        final UsbDeviceConnection connection;
        final Candidate candidate;
        final Slot[] slots;
        final InputState parseState = new InputState();
        final byte[] reportBytes = new byte[USB_INPUT_REPORT_SIZE];
        final long stallTimeoutMs;
        final int timeoutLimit;

        volatile boolean stopRequested;
        private Thread thread;

        long reports;
        long rejected;
        long timeouts;
        long errors;
        long firstReportNs;
        long lastReportNs;
        long lastStatusNs;
        int consecutiveTimeouts;
        int consecutiveRejected;
        String lastReject = "";
        long lastGateCheckNs;
        boolean gateAllowed = true;
        boolean fatal;
        String fatalCode = "";
        String fatalSummary = "";

        ReaderSession(UsbDevice device, UsbDeviceConnection connection, Candidate candidate,
                Slot[] slots) {
            this.device = device;
            this.connection = connection;
            this.candidate = candidate;
            this.slots = slots;
            double hs = highSpeedIntervalMs(candidate.bInterval);
            double fs = fullSpeedIntervalMs(candidate.bInterval);
            double worstMs = Math.max(hs, fs);
            if (worstMs <= 0) worstMs = 1000.0;
            long stall = Math.max(MIN_STALL_TIMEOUT_MS, (long) Math.ceil(worstMs * 4.0));
            this.stallTimeoutMs = Math.min(MAX_STALL_TIMEOUT_MS, stall);
            this.timeoutLimit = (int) Math.max(1L,
                    (stallTimeoutMs + POLL_TIMEOUT_MS - 1L) / POLL_TIMEOUT_MS);
        }

        void start() {
            thread = new Thread(this, "armsx3-usb-dualsense");
            thread.setDaemon(true);
            thread.start();
        }

        void requestStop() {
            stopRequested = true;
        }

        boolean isAlive() {
            return thread != null && thread.isAlive();
        }

        void join(long millis) {
            if (thread == null) return;
            try {
                thread.join(millis);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }

        @Override
        public void run() {
            try {
                runLoop();
            } catch (Throwable t) {
                if (!stopRequested) {
                    fatal = true;
                    fatalCode = "usb_error";
                    fatalSummary = "Direct USB reader failed: " + t;
                }
            } finally {
                try {
                    cleanup();
                } finally {
                    clearInputFor(this);
                }
            }
            if (fatal && !stopRequested) {
                Status status = buildStatus(fatalCode, fatalSummary, false, false, true);
                postSessionStatus(this, status);
            }
        }

        private void runLoop() {
            while (!stopRequested && !released) {
                UsbRequest request;
                try {
                    request = connection.requestWait(POLL_TIMEOUT_MS);
                } catch (TimeoutException e) {
                    if (stopRequested) break;
                    if (countTimeout()) break;
                    continue;
                } catch (Throwable t) {
                    if (stopRequested) break;
                    setFatal("usb_error", "USB interrupt read failed: " + t);
                    break;
                }
                if (request == null) {
                    if (stopRequested) break;
                    setFatal("usb_error",
                            "USB interrupt read returned no request (device removed or USB error).");
                    break;
                }
                Object clientData = request.getClientData();
                Slot slot = clientData instanceof Slot ? (Slot) clientData : null;
                if (slot == null) {
                    errors++;
                    setFatal("usb_error", "USB request completed without its buffer slot");
                    break;
                }
                slot.queued = false;
                int length;
                try {
                    length = slot.buffer.position();
                } catch (Throwable t) {
                    length = -1;
                }
                if (stopRequested) break;

                if (length == USB_INPUT_REPORT_SIZE) {
                    slot.buffer.clear();
                    slot.buffer.get(reportBytes, 0, USB_INPUT_REPORT_SIZE);
                    slot.buffer.clear();
                } else {
                    slot.buffer.clear();
                }
                boolean queued;
                try {
                    queued = request.queue(slot.buffer);
                } catch (Throwable t) {
                    queued = false;
                    Log.w(TAG, "USB requeue threw: " + t);
                }
                if (!queued) {
                    errors++;
                    setFatal("usb_error", "Failed to requeue USB interrupt IN request");
                    break;
                }
                slot.queued = true;
                consecutiveTimeouts = 0;
                if (stopRequested) break;

                if (length != USB_INPUT_REPORT_SIZE) {
                    reject("length " + length + " != " + USB_INPUT_REPORT_SIZE);
                    if (consecutiveRejected >= MAX_CONSECUTIVE_REJECTS) {
                        setFatal("usb_protocol_error",
                                "Rejected " + consecutiveRejected + " consecutive USB reports ("
                                        + lastReject + ")");
                        break;
                    }
                    maybePostMetrics();
                    continue;
                }
                String error = inputReportError(reportBytes, USB_INPUT_REPORT_SIZE);
                if (error != null) {
                    reject(error);
                    if (consecutiveRejected >= MAX_CONSECUTIVE_REJECTS) {
                        setFatal("usb_protocol_error",
                                "Rejected " + consecutiveRejected + " consecutive USB reports ("
                                        + lastReject + ")");
                        break;
                    }
                    maybePostMetrics();
                    continue;
                }
                if (!parseUsbInputReport(reportBytes, USB_INPUT_REPORT_SIZE, parseState)) {
                    reject("parser rejected report");
                    if (consecutiveRejected >= MAX_CONSECUTIVE_REJECTS) {
                        setFatal("usb_protocol_error", "Parser rejected consecutive USB reports");
                        break;
                    }
                    maybePostMetrics();
                    continue;
                }
                consecutiveRejected = 0;
                long nowNs = System.nanoTime();
                if (reports == 0) {
                    firstReportNs = nowNs;
                    lastReportNs = nowNs;
                    lastStatusNs = nowNs;
                    reports = 1;
                    deliverInput();
                    postSessionStatus(this, buildStatus("streaming",
                            "Direct USB streaming; receiving input reports.",
                            true, true, false));
                    continue;
                }
                reports++;
                lastReportNs = nowNs;
                deliverInput();
                if (nowNs - lastStatusNs >= METRICS_INTERVAL_NS) {
                    lastStatusNs = nowNs;
                    postSessionStatus(this, buildStatus("streaming", "Direct USB streaming.",
                            true, true, false));
                }
            }
        }

        private boolean countTimeout() {
            timeouts++;
            consecutiveTimeouts++;
            if (consecutiveTimeouts >= timeoutLimit) {
                setFatal("usb_timeout",
                        "No DualSense input reports observed for about " + stallTimeoutMs
                                + " ms; stopping direct USB (device removed or stalled).");
                return true;
            }
            return false;
        }

        private void maybePostMetrics() {
            long nowNs = System.nanoTime();
            if (nowNs - lastStatusNs >= METRICS_INTERVAL_NS) {
                lastStatusNs = nowNs;
                postSessionStatus(this, buildStatus("streaming",
                        "Direct USB connected; rejecting malformed reports.",
                        true, true, false));
            }
        }

        private void reject(String reason) {
            rejected++;
            consecutiveRejected++;
            lastReject = reason != null ? reason : "unknown";
        }

        private void setFatal(String code, String summary) {
            fatal = true;
            fatalCode = code;
            fatalSummary = summary;
        }

        private boolean inputAllowed() {
            InputGate gate = inputGate;
            if (gate == null) return true;
            long now = System.nanoTime();
            if (now - lastGateCheckNs < 10_000_000L) return gateAllowed;
            lastGateCheckNs = now;
            try {
                gateAllowed = gate.isInputAllowed();
            } catch (Throwable t) {
                gateAllowed = false;
            }
            return gateAllowed;
        }

        private void deliverInput() {
            synchronized (inputLock) {
                if (inputActive && !stopRequested && !released && listener != null
                        && inputAllowed()) {
                    listener.onUsbInput(parseState.digital1, parseState.digital2,
                            parseState.lx, parseState.ly, parseState.rx, parseState.ry,
                            parseState.l2, parseState.r2);
                }
            }
        }

        private void cleanup() {
            cancelAndDrainRequests(connection, slots);
            try {
                connection.releaseInterface(candidate.usbInterface);
            } catch (Throwable ignored) {
            }
            try {
                connection.close();
            } catch (Throwable ignored) {
            }
            for (Slot slot : slots) {
                if (slot != null) {
                    try {
                        slot.request.close();
                    } catch (Throwable ignored) {
                    }
                    slot.queued = false;
                }
            }
        }

        Status buildStatus(String code, String summary, boolean enabledFlag,
                boolean connectedFlag, boolean fatalFlag) {
            StringBuilder detail = new StringBuilder(candidateDetail(candidate));
            long spanNs = lastReportNs - firstReportNs;
            if (reports >= 2 && spanNs > 0) {
                double hz = (reports - 1) * 1_000_000_000.0 / spanNs;
                double meanMs = spanNs / 1_000_000.0 / (reports - 1);
                detail.append(String.format(Locale.US,
                        "; sampled %.1f Hz (%.4f ms mean) over %d reports/%.2f s; %s",
                        hz, meanMs, reports, spanNs / 1_000_000_000.0,
                        classifyCadence(candidate.bInterval, meanMs)));
            } else if (reports == 1) {
                detail.append("; sampled: 1 report (rate needs at least 2 reports)");
            } else {
                detail.append("; no input reports sampled yet");
            }
            detail.append(String.format(Locale.US,
                    "; rejected=%d timeouts=%d errors=%d",
                    rejected, timeouts, errors));
            if (!lastReject.isEmpty()) {
                detail.append("; last_reject=").append(lastReject);
            }
            return new Status(code, summary, detail.toString(), enabledFlag,
                    connectedFlag, fatalFlag);
        }

        private void postSessionStatus(final ReaderSession session, final Status status) {
            if (released) return;
            mainHandler.post(() -> {
                if (released) return;
                if (DualSenseUsb.this.session != session) return;
                if (status.fatal) {
                    DualSenseUsb.this.session = null;
                    boolean present = isDevicePresent(session.device);
                    if (!present) {
                        publish(new Status("detached",
                                "DualSense disconnected; Direct USB waits for reattach.",
                                status.detail, enabled, false, false));
                    } else if ("usb_error".equals(status.code)) {
                        // A disconnect can surface as a read error just before the detach
                        // broadcast; keep the explicit opt-in and show the failure.
                        publish(new Status(status.code, status.summary, status.detail,
                                enabled, false, true));
                    } else {
                        enabled = false;
                        publish(status);
                    }
                } else {
                    publish(status);
                }
            });
        }
    }
}
