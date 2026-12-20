package com.armsx3;

import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;

import java.util.Arrays;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * PS3 pad state for port 0: physical key/gamepad input merged with the touch overlay.
 *
 * Digital transitions are paced so a short press cannot land entirely between two guest pad
 * polls. A press stays visible for at least TRANSITION_MIN_MS, then its release is visible for
 * at least TRANSITION_MIN_MS before the next press, so rapid mashing arrives as distinct
 * presses instead of one long hold (the same contract the old Compose shell enforced).
 */
public final class PadState {
    public static final int PORT = 0;

    // digital1
    public static final int D1_SELECT = 0x1;
    public static final int D1_L3 = 0x2;
    public static final int D1_R3 = 0x4;
    public static final int D1_START = 0x8;
    public static final int D1_UP = 0x10;
    public static final int D1_RIGHT = 0x20;
    public static final int D1_DOWN = 0x40;
    public static final int D1_LEFT = 0x80;
    public static final int D1_PS = 0x100;

    // digital2
    public static final int D2_L2 = 0x1;
    public static final int D2_R2 = 0x2;
    public static final int D2_L1 = 0x4;
    public static final int D2_R1 = 0x8;
    public static final int D2_TRIANGLE = 0x10;
    public static final int D2_CIRCLE = 0x20;
    public static final int D2_CROSS = 0x40;
    public static final int D2_SQUARE = 0x80;

    // pressure slots, in core order
    public static final int PRESS_DPAD_RIGHT = 0;
    public static final int PRESS_DPAD_LEFT = 1;
    public static final int PRESS_DPAD_UP = 2;
    public static final int PRESS_DPAD_DOWN = 3;
    public static final int PRESS_TRIANGLE = 4;
    public static final int PRESS_CIRCLE = 5;
    public static final int PRESS_CROSS = 6;
    public static final int PRESS_SQUARE = 7;
    public static final int PRESS_L1 = 8;
    public static final int PRESS_R1 = 9;
    public static final int PRESS_L2 = 10;
    public static final int PRESS_R2 = 11;
    public static final int PRESS_COUNT = 12;

    private static final int TRIGGER_THRESHOLD = 128;
    private static final float STICK_DEADZONE = 0.08f;
    private static final float RIGHT_STICK_DEADZONE = 0.06f;
    private static final float TRIGGER_DEADZONE = 0.05f;
    private static final long TRANSITION_MIN_MS = 40L;
    private static final int TRANSITION_MAX_PENDING = 8;
    private static final long DRAIN_TICK_MS = 10L;

    private static final int[] D1_MASKS = {
            D1_SELECT, D1_L3, D1_R3, D1_START, D1_UP, D1_RIGHT, D1_DOWN, D1_LEFT, D1_PS
    };
    private static final int[] D2_MASKS = {
            D2_L2, D2_R2, D2_L1, D2_R1, D2_TRIANGLE, D2_CIRCLE, D2_CROSS, D2_SQUARE
    };
    private static final int BIT_COUNT = 17;

    public interface Listener {
        void onPadUpdate(String source, int digital1, int digital2,
                int lx, int ly, int rx, int ry);
    }

    private final Listener listener;
    private final ScheduledExecutorService scheduler;

    // physical source
    private int physButtons1;
    private int physDpad;
    private int physHatDpad;
    private int physButtons2;
    private int physL2;
    private int physR2;
    private int physLx = 128;
    private int physLy = 128;
    private int physRx = 128;
    private int physRy = 128;

    // direct USB source (DualSense HID)
    private boolean directActive;
    private int directD1;
    private int directD2;
    private int directL2;
    private int directR2;
    private int directLx = 128;
    private int directLy = 128;
    private int directRx = 128;
    private int directRy = 128;
    private int directTouchedD1;
    private int directTouchedD2;

    // touch source
    private int touchD1;
    private int touchD2;
    private int touchL2;
    private int touchR2;
    private int touchLx = 128;
    private int touchLy = 128;
    private int touchRx = 128;
    private int touchRy = 128;
    private boolean touchLeftActive;
    private boolean touchRightActive;

    // paced digital state (indices 0..8 are D1_MASKS, 9..16 are D2_MASKS)
    private final boolean[] requested = new boolean[BIT_COUNT];
    private final boolean[] visible = new boolean[BIT_COUNT];
    private final long[] nextAt = new long[BIT_COUNT];
    private final boolean[][] queue = new boolean[BIT_COUNT][TRANSITION_MAX_PENDING];
    private final int[] qHead = new int[BIT_COUNT];
    private final int[] qLen = new int[BIT_COUNT];
    private boolean drainActive;

    // last sent full state
    private int lastD1 = -1;
    private int lastD2 = -1;
    private int lastLx = -1;
    private int lastLy = -1;
    private int lastRx = -1;
    private int lastRy = -1;
    private int[] lastPressure;

    public PadState(Listener listener) {
        this.listener = listener;
        this.scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "armsx3-pad-pacing");
            t.setDaemon(true);
            return t;
        });
    }

    public synchronized void reset() {
        physButtons1 = 0;
        physDpad = 0;
        physHatDpad = 0;
        physButtons2 = 0;
        physL2 = 0;
        physR2 = 0;
        physLx = physLy = physRx = physRy = 128;
        directActive = false;
        directD1 = 0;
        directD2 = 0;
        directL2 = 0;
        directR2 = 0;
        directLx = directLy = directRx = directRy = 128;
        directTouchedD1 = 0;
        directTouchedD2 = 0;
        touchD1 = 0;
        touchD2 = 0;
        touchL2 = 0;
        touchR2 = 0;
        touchLx = touchLy = touchRx = touchRy = 128;
        touchLeftActive = false;
        touchRightActive = false;
        for (int i = 0; i < BIT_COUNT; i++) {
            requested[i] = false;
            visible[i] = false;
            nextAt[i] = 0L;
            qHead[i] = 0;
            qLen[i] = 0;
        }
        lastD1 = lastD2 = lastLx = lastLy = lastRx = lastRy = -1;
        lastPressure = null;
        sendPad("reset");
    }

    public synchronized boolean applyKeyEvent(KeyEvent event) {
        int action = event.getAction();
        if (action != KeyEvent.ACTION_DOWN && action != KeyEvent.ACTION_UP) return false;
        int keyCode = event.getKeyCode();
        boolean pressed = action == KeyEvent.ACTION_DOWN;

        if (keyCode == KeyEvent.KEYCODE_BUTTON_L2) {
            if (pressed && event.getRepeatCount() > 0) return true;
            physL2 = pressed ? 255 : 0;
            push("key");
            return true;
        }
        if (keyCode == KeyEvent.KEYCODE_BUTTON_R2) {
            if (pressed && event.getRepeatCount() > 0) return true;
            physR2 = pressed ? 255 : 0;
            push("key");
            return true;
        }

        int bit1 = 0;
        int bit2 = 0;
        boolean dpad = false;
        switch (keyCode) {
            case KeyEvent.KEYCODE_DPAD_UP: bit1 = D1_UP; dpad = true; break;
            case KeyEvent.KEYCODE_DPAD_RIGHT: bit1 = D1_RIGHT; dpad = true; break;
            case KeyEvent.KEYCODE_DPAD_DOWN: bit1 = D1_DOWN; dpad = true; break;
            case KeyEvent.KEYCODE_DPAD_LEFT: bit1 = D1_LEFT; dpad = true; break;
            case KeyEvent.KEYCODE_BUTTON_A: bit2 = D2_CROSS; break;
            case KeyEvent.KEYCODE_BUTTON_B: bit2 = D2_CIRCLE; break;
            case KeyEvent.KEYCODE_BUTTON_X: bit2 = D2_SQUARE; break;
            case KeyEvent.KEYCODE_BUTTON_Y: bit2 = D2_TRIANGLE; break;
            case KeyEvent.KEYCODE_BUTTON_L1: bit2 = D2_L1; break;
            case KeyEvent.KEYCODE_BUTTON_R1: bit2 = D2_R1; break;
            case KeyEvent.KEYCODE_BUTTON_THUMBL: bit1 = D1_L3; break;
            case KeyEvent.KEYCODE_BUTTON_THUMBR: bit1 = D1_R3; break;
            case KeyEvent.KEYCODE_BUTTON_START: bit1 = D1_START; break;
            case KeyEvent.KEYCODE_BUTTON_SELECT: bit1 = D1_SELECT; break;
            case KeyEvent.KEYCODE_BUTTON_MODE: bit1 = D1_PS; break;
            default: return false;
        }
        if (pressed && event.getRepeatCount() > 0) return true;
        if (dpad) {
            physDpad = pressed ? (physDpad | bit1) : (physDpad & ~bit1);
        } else if (bit1 != 0) {
            physButtons1 = pressed ? (physButtons1 | bit1) : (physButtons1 & ~bit1);
        } else {
            physButtons2 = pressed ? (physButtons2 | bit2) : (physButtons2 & ~bit2);
        }
        push("key");
        return true;
    }

    public synchronized boolean applyGenericMotion(MotionEvent event) {
        if (!event.isFromSource(InputDevice.SOURCE_GAMEPAD)
                && !event.isFromSource(InputDevice.SOURCE_JOYSTICK)) {
            return false;
        }
        boolean changed = false;

        if (hasAxis(event, MotionEvent.AXIS_LTRIGGER)) {
            int v = triggerToByte(event.getAxisValue(MotionEvent.AXIS_LTRIGGER));
            if (v != physL2) { physL2 = v; changed = true; }
        } else if (hasAxis(event, MotionEvent.AXIS_BRAKE)) {
            int v = triggerToByte(event.getAxisValue(MotionEvent.AXIS_BRAKE));
            if (v != physL2) { physL2 = v; changed = true; }
        }
        if (hasAxis(event, MotionEvent.AXIS_RTRIGGER)) {
            int v = triggerToByte(event.getAxisValue(MotionEvent.AXIS_RTRIGGER));
            if (v != physR2) { physR2 = v; changed = true; }
        } else if (hasAxis(event, MotionEvent.AXIS_GAS)) {
            int v = triggerToByte(event.getAxisValue(MotionEvent.AXIS_GAS));
            if (v != physR2) { physR2 = v; changed = true; }
        }

        if (hasAxis(event, MotionEvent.AXIS_X)) {
            int v = stickToByte(event.getAxisValue(MotionEvent.AXIS_X), STICK_DEADZONE);
            if (v != physLx) { physLx = v; changed = true; }
        }
        if (hasAxis(event, MotionEvent.AXIS_Y)) {
            int v = stickToByte(event.getAxisValue(MotionEvent.AXIS_Y), STICK_DEADZONE);
            if (v != physLy) { physLy = v; changed = true; }
        }
        if (hasAxis(event, MotionEvent.AXIS_RX)) {
            int v = stickToByte(event.getAxisValue(MotionEvent.AXIS_RX), RIGHT_STICK_DEADZONE);
            if (v != physRx) { physRx = v; changed = true; }
        } else if (hasAxis(event, MotionEvent.AXIS_Z)) {
            int v = stickToByte(event.getAxisValue(MotionEvent.AXIS_Z), RIGHT_STICK_DEADZONE);
            if (v != physRx) { physRx = v; changed = true; }
        }
        if (hasAxis(event, MotionEvent.AXIS_RY)) {
            int v = stickToByte(event.getAxisValue(MotionEvent.AXIS_RY), RIGHT_STICK_DEADZONE);
            if (v != physRy) { physRy = v; changed = true; }
        } else if (hasAxis(event, MotionEvent.AXIS_RZ)) {
            int v = stickToByte(event.getAxisValue(MotionEvent.AXIS_RZ), RIGHT_STICK_DEADZONE);
            if (v != physRy) { physRy = v; changed = true; }
        }

        int hat = 0;
        if (hasAxis(event, MotionEvent.AXIS_HAT_X)) {
            float hx = event.getAxisValue(MotionEvent.AXIS_HAT_X);
            if (hx <= -0.5f) hat |= D1_LEFT;
            else if (hx >= 0.5f) hat |= D1_RIGHT;
        }
        if (hasAxis(event, MotionEvent.AXIS_HAT_Y)) {
            float hy = event.getAxisValue(MotionEvent.AXIS_HAT_Y);
            if (hy <= -0.5f) hat |= D1_UP;
            else if (hy >= 0.5f) hat |= D1_DOWN;
        }
        if (hat != physHatDpad) {
            physHatDpad = hat;
            changed = true;
        }

        if (changed) push("motion");
        return true;
    }

    public synchronized void setTouch(int digital1, int digital2,
            int leftX, int leftY, boolean leftActive,
            int rightX, int rightY, boolean rightActive,
            int l2, int r2) {
        touchD1 = digital1;
        touchD2 = digital2;
        touchL2 = clampByte(l2);
        touchR2 = clampByte(r2);
        touchLx = clampByte(leftX);
        touchLy = clampByte(leftY);
        touchRx = clampByte(rightX);
        touchRy = clampByte(rightY);
        touchLeftActive = leftActive;
        touchRightActive = rightActive;
        push("touch");
    }

    /**
     * Applies one direct USB DualSense report. Digital bits OR with standard input and touch,
     * triggers take the maximum, and direct stick axes take precedence over standard Android axes
     * while direct state is active; the touch overlay still wins stick axes when active.
     */
    public synchronized void applyDirectUsb(int digital1, int digital2,
            int lx, int ly, int rx, int ry, int l2, int r2) {
        int dlx = deadzoneStickByte(lx, STICK_DEADZONE);
        int dly = deadzoneStickByte(ly, STICK_DEADZONE);
        int drx = deadzoneStickByte(rx, RIGHT_STICK_DEADZONE);
        int dry = deadzoneStickByte(ry, RIGHT_STICK_DEADZONE);
        int dl2 = clampByte(l2);
        int dr2 = clampByte(r2);
        boolean changed = !directActive || directD1 != digital1 || directD2 != digital2
                || directLx != dlx || directLy != dly || directRx != drx || directRy != dry
                || directL2 != dl2 || directR2 != dr2;
        directActive = true;
        directD1 = digital1;
        directD2 = digital2;
        directLx = dlx;
        directLy = dly;
        directRx = drx;
        directRy = dry;
        directL2 = dl2;
        directR2 = dr2;
        directTouchedD1 |= digital1;
        directTouchedD2 |= digital2;
        if (dl2 >= TRIGGER_THRESHOLD) directTouchedD2 |= D2_L2;
        if (dr2 >= TRIGGER_THRESHOLD) directTouchedD2 |= D2_R2;
        if (changed) push("usb");
        pruneDirectTouched();
    }

    /** Forget touched markers once direct is no longer holding the bit and pacing has drained. */
    private void pruneDirectTouched() {
        for (int i = 0; i < D1_MASKS.length; i++) {
            int mask = D1_MASKS[i];
            if ((directD1 & mask) == 0 && qLen[i] == 0) {
                directTouchedD1 &= ~mask;
            }
        }
        for (int i = 0; i < D2_MASKS.length; i++) {
            int mask = D2_MASKS[i];
            int idx = D1_MASKS.length + i;
            boolean held = (directD2 & mask) != 0
                    || (mask == D2_L2 && directL2 >= TRIGGER_THRESHOLD)
                    || (mask == D2_R2 && directR2 >= TRIGGER_THRESHOLD);
            if (!held && qLen[idx] == 0) {
                directTouchedD2 &= ~mask;
            }
        }
    }

    /** Clears direct USB state so standard Android gamepad input and touch still work. */
    public synchronized void clearDirectUsb() {
        boolean wasActive = directActive || directD1 != 0 || directD2 != 0
                || directL2 != 0 || directR2 != 0
                || directLx != 128 || directLy != 128 || directRx != 128 || directRy != 128
                || directTouchedD1 != 0 || directTouchedD2 != 0;
        if (!wasActive) return;
        int touchedD1 = directTouchedD1;
        int touchedD2 = directTouchedD2;
        directActive = false;
        directD1 = 0;
        directD2 = 0;
        directL2 = 0;
        directR2 = 0;
        directLx = directLy = directRx = directRy = 128;
        directTouchedD1 = 0;
        directTouchedD2 = 0;

        // Flush any paced transitions that direct USB contributed so a press queued before
        // detach cannot replay after clear. Non-direct holds stay visible immediately.
        long now = SystemClock.uptimeMillis();
        int nonDirectD1 = physButtons1 | physDpad | physHatDpad | touchD1;
        int nonDirectL2 = Math.max(physL2, touchL2);
        int nonDirectR2 = Math.max(physR2, touchR2);
        int nonDirectD2 = physButtons2 | touchD2;
        if (nonDirectL2 >= TRIGGER_THRESHOLD) nonDirectD2 |= D2_L2;
        if (nonDirectR2 >= TRIGGER_THRESHOLD) nonDirectD2 |= D2_R2;
        for (int i = 0; i < D1_MASKS.length; i++) {
            int mask = D1_MASKS[i];
            if ((touchedD1 & mask) != 0) {
                flushDirectBit(i, (nonDirectD1 & mask) != 0, now);
            }
        }
        for (int i = 0; i < D2_MASKS.length; i++) {
            int mask = D2_MASKS[i];
            if ((touchedD2 & mask) != 0) {
                flushDirectBit(D1_MASKS.length + i, (nonDirectD2 & mask) != 0, now);
            }
        }
        push("usb");
    }

    private void flushDirectBit(int idx, boolean want, long now) {
        qLen[idx] = 0;
        qHead[idx] = 0;
        requested[idx] = want;
        visible[idx] = want;
        nextAt[idx] = now;
    }

    private synchronized void push(String source) {
        long now = SystemClock.uptimeMillis();
        int d1 = physButtons1 | physDpad | physHatDpad | touchD1 | directD1;
        int l2 = Math.max(Math.max(physL2, touchL2), directL2);
        int r2 = Math.max(Math.max(physR2, touchR2), directR2);
        int d2 = physButtons2 | touchD2 | directD2;
        if (l2 >= TRIGGER_THRESHOLD) d2 |= D2_L2;
        if (r2 >= TRIGGER_THRESHOLD) d2 |= D2_R2;

        for (int i = 0; i < D1_MASKS.length; i++) {
            requestDigital(i, (d1 & D1_MASKS[i]) != 0, now);
        }
        for (int i = 0; i < D2_MASKS.length; i++) {
            requestDigital(D1_MASKS.length + i, (d2 & D2_MASKS[i]) != 0, now);
        }
        sendPad(source);
    }

    private void requestDigital(int idx, boolean want, long now) {
        if (requested[idx] == want) return;
        requested[idx] = want;

        if (qLen[idx] == 0 && now >= nextAt[idx]) {
            nextAt[idx] = now + TRANSITION_MIN_MS;
            visible[idx] = want;
            return;
        }

        if (qLen[idx] >= TRANSITION_MAX_PENDING) {
            // Never drop a release: losing a press costs one input, losing a release leaves
            // the pad holding a button the user let go of.
            if (!want) {
                qLen[idx] = 0;
                qHead[idx] = 0;
                visible[idx] = false;
                nextAt[idx] = now + TRANSITION_MIN_MS;
            }
            return;
        }

        int tail = (qHead[idx] + qLen[idx]) % TRANSITION_MAX_PENDING;
        queue[idx][tail] = want;
        qLen[idx]++;
        ensureDrain(now);
    }

    private void ensureDrain(long now) {
        if (drainActive) return;
        drainActive = true;
        long delay = DRAIN_TICK_MS;
        try {
            scheduler.schedule(this::drainTick, delay, TimeUnit.MILLISECONDS);
        } catch (Throwable t) {
            drainActive = false;
        }
    }

    private synchronized void drainTick() {
        long now = SystemClock.uptimeMillis();
        boolean changed = false;
        boolean remaining = false;
        for (int i = 0; i < BIT_COUNT; i++) {
            while (qLen[i] > 0 && now >= nextAt[i]) {
                boolean v = queue[i][qHead[i]];
                qHead[i] = (qHead[i] + 1) % TRANSITION_MAX_PENDING;
                qLen[i]--;
                if (visible[i] != v) {
                    visible[i] = v;
                    changed = true;
                }
                nextAt[i] = now + TRANSITION_MIN_MS;
            }
            if (qLen[i] > 0) remaining = true;
        }
        pruneDirectTouched();
        if (changed) sendPad("input");
        if (remaining) {
            try {
                scheduler.schedule(this::drainTick, DRAIN_TICK_MS, TimeUnit.MILLISECONDS);
            } catch (Throwable t) {
                drainActive = false;
            }
        } else {
            drainActive = false;
        }
    }

    private void sendPad(String source) {
        int d1 = 0;
        int d2 = 0;
        for (int i = 0; i < D1_MASKS.length; i++) {
            if (visible[i]) d1 |= D1_MASKS[i];
        }
        for (int i = 0; i < D2_MASKS.length; i++) {
            if (visible[D1_MASKS.length + i]) d2 |= D2_MASKS[i];
        }

        int lx = touchLeftActive ? touchLx : (directActive ? directLx : physLx);
        int ly = touchLeftActive ? touchLy : (directActive ? directLy : physLy);
        int rx = touchRightActive ? touchRx : (directActive ? directRx : physRx);
        int ry = touchRightActive ? touchRy : (directActive ? directRy : physRy);

        int l2 = Math.max(Math.max(physL2, touchL2), directL2);
        int r2 = Math.max(Math.max(physR2, touchR2), directR2);
        int[] pressure = new int[PRESS_COUNT];
        pressure[PRESS_L2] = l2;
        pressure[PRESS_R2] = r2;

        boolean changed = d1 != lastD1 || d2 != lastD2 || lx != lastLx || ly != lastLy
                || rx != lastRx || ry != lastRy;
        boolean pressureChanged = lastPressure == null || !Arrays.equals(pressure, lastPressure);
        if (!changed && !pressureChanged) return;

        if (NativeBridge.load()) {
            if (pressureChanged) {
                NativeBridge.overlayPadPressure(PORT, pressure);
            }
            NativeBridge.overlayPadData(PORT, d1, d2, lx, ly, rx, ry);
        }
        lastD1 = d1;
        lastD2 = d2;
        lastLx = lx;
        lastLy = ly;
        lastRx = rx;
        lastRy = ry;
        lastPressure = pressure;
        if (listener != null) {
            listener.onPadUpdate(source, d1, d2, lx, ly, rx, ry);
        }
    }

    private static boolean hasAxis(MotionEvent event, int axis) {
        InputDevice device = event.getDevice();
        if (device == null) return false;
        return device.getMotionRange(axis, event.getSource()) != null;
    }

    private static int stickToByte(float value, float deadzone) {
        if (Float.isNaN(value) || Math.abs(value) < deadzone) return 128;
        int out = Math.round((value + 1f) * 127.5f);
        return Math.max(0, Math.min(255, out));
    }

    private static int triggerToByte(float value) {
        if (Float.isNaN(value) || value <= TRIGGER_DEADZONE) return 0;
        float clamped = Math.max(0f, Math.min(1f, value));
        return Math.max(0, Math.min(255, Math.round(clamped * 255f)));
    }

    static int deadzoneStickByte(int raw, float deadzone) {
        int v = clampByte(raw);
        float normalized = (v - 128) / 127.5f;
        return Math.abs(normalized) < deadzone ? 128 : v;
    }

    private static int clampByte(int v) {
        return Math.max(0, Math.min(255, v));
    }
}
