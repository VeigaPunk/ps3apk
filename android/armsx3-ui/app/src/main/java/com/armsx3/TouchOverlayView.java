package com.armsx3;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Build;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowInsets;

import java.util.HashMap;

public final class TouchOverlayView extends View {
    private static final int CTRL_NONE = 0;
    private static final int CTRL_STICK_L = 1;
    private static final int CTRL_STICK_R = 2;
    private static final int CTRL_UP = 3;
    private static final int CTRL_DOWN = 4;
    private static final int CTRL_LEFT = 5;
    private static final int CTRL_RIGHT = 6;
    private static final int CTRL_TRIANGLE = 7;
    private static final int CTRL_CIRCLE = 8;
    private static final int CTRL_CROSS = 9;
    private static final int CTRL_SQUARE = 10;
    private static final int CTRL_L1 = 11;
    private static final int CTRL_R1 = 12;
    private static final int CTRL_L2 = 13;
    private static final int CTRL_R2 = 14;
    private static final int CTRL_START = 15;
    private static final int CTRL_SELECT = 16;
    private static final int CTRL_PS = 17;

    private static final int COLOR_FILL = 0x33FFFFFF;
    private static final int COLOR_PRESSED = 0x99FFD24A;
    private static final int COLOR_STROKE = 0x99FFFFFF;

    private static final class Pointer {
        final int control;
        float nx;
        float ny;

        Pointer(int control) {
            this.control = control;
        }
    }

    private final PadState padState;
    private final HashMap<Integer, Pointer> pointers = new HashMap<>();
    private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final RectF rectUp = new RectF();
    private final RectF rectDown = new RectF();
    private final RectF rectLeft = new RectF();
    private final RectF rectRight = new RectF();
    private final RectF rectL1 = new RectF();
    private final RectF rectR1 = new RectF();
    private final RectF rectL2 = new RectF();
    private final RectF rectR2 = new RectF();
    private final RectF rectStart = new RectF();
    private final RectF rectSelect = new RectF();
    private final RectF rectPs = new RectF();

    private int layoutWidth;
    private int layoutHeight;
    private int insetLeft;
    private int insetTop;
    private int insetRight;
    private int insetBottom;
    private float minDim;
    private float stickLX;
    private float stickLY;
    private float stickRX;
    private float stickRY;
    private float stickRadius;
    private float faceCx;
    private float faceCy;
    private float faceOffset;
    private float faceRadius;

    public TouchOverlayView(Context context, PadState padState) {
        super(context);
        this.padState = padState;
        fillPaint.setStyle(Paint.Style.FILL);
        strokePaint.setStyle(Paint.Style.STROKE);
        strokePaint.setStrokeWidth(3f);
        strokePaint.setColor(COLOR_STROKE);
        textPaint.setColor(0xEEFFFFFF);
        textPaint.setTextAlign(Paint.Align.CENTER);
        setClickable(false);
        setFocusable(false);
    }

    @Override
    public boolean performClick() {
        return super.performClick();
    }

    public void clearPointers() {
        if (pointers.isEmpty()) return;
        pointers.clear();
        rebuildAndPush();
    }

    @Override
    public void onWindowFocusChanged(boolean hasWindowFocus) {
        super.onWindowFocusChanged(hasWindowFocus);
        if (!hasWindowFocus && !pointers.isEmpty()) {
            pointers.clear();
            rebuildAndPush();
        }
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        updateLayout(w, h);
    }

    private void updateLayout(int w, int h) {
        layoutWidth = w;
        layoutHeight = h;
        if (w <= 0 || h <= 0) return;
        float safeL = insetLeft;
        float safeT = insetTop;
        float safeR = w - insetRight;
        float safeB = h - insetBottom;
        float safeW = Math.max(1f, safeR - safeL);
        float safeH = Math.max(1f, safeB - safeT);
        minDim = Math.min(safeW, safeH);
        float margin = minDim * 0.025f;

        stickRadius = minDim * 0.105f;
        stickLX = safeL + safeW * 0.16f;
        stickLY = safeT + safeH * 0.72f;
        stickRX = safeL + safeW * 0.84f;
        stickRY = safeT + safeH * 0.72f;

        float dpadCx = safeL + safeW * 0.15f;
        float dpadCy = safeT + safeH * 0.34f;
        float cell = minDim * 0.075f;
        rectUp.set(dpadCx - cell * 0.5f, dpadCy - cell * 1.5f,
                dpadCx + cell * 0.5f, dpadCy - cell * 0.5f);
        rectDown.set(dpadCx - cell * 0.5f, dpadCy + cell * 0.5f,
                dpadCx + cell * 0.5f, dpadCy + cell * 1.5f);
        rectLeft.set(dpadCx - cell * 1.5f, dpadCy - cell * 0.5f,
                dpadCx - cell * 0.5f, dpadCy + cell * 0.5f);
        rectRight.set(dpadCx + cell * 0.5f, dpadCy - cell * 0.5f,
                dpadCx + cell * 1.5f, dpadCy + cell * 0.5f);

        faceCx = safeL + safeW * 0.85f;
        faceCy = safeT + safeH * 0.34f;
        faceOffset = minDim * 0.072f;
        faceRadius = minDim * 0.042f;

        float btnW = minDim * 0.11f;
        float btnH = minDim * 0.058f;
        float gap = minDim * 0.015f;
        float top = safeT + margin;
        float leftEdge = safeL + safeW * 0.04f;
        rectL2.set(leftEdge, top, leftEdge + btnW, top + btnH);
        rectL1.set(leftEdge + btnW + gap, top, leftEdge + 2f * btnW + gap, top + btnH);
        float rightEdge = safeL + safeW * 0.96f;
        rectR2.set(rightEdge - btnW, top, rightEdge, top + btnH);
        rectR1.set(rightEdge - 2f * btnW - gap, top, rightEdge - btnW - gap, top + btnH);

        float smallW = minDim * 0.07f;
        float smallH = minDim * 0.048f;
        float smallY = top + minDim * 0.005f;
        float cx = safeL + safeW * 0.5f;
        float smallGap = smallW * 0.25f;
        rectPs.set(cx - smallW * 0.5f, smallY, cx + smallW * 0.5f, smallY + smallH);
        rectSelect.set(cx - smallW * 1.5f - smallGap, smallY,
                cx - smallW * 0.5f - smallGap, smallY + smallH);
        rectStart.set(cx + smallW * 0.5f + smallGap, smallY,
                cx + smallW * 1.5f + smallGap, smallY + smallH);
    }

    private void ensureLayout() {
        if (layoutWidth != getWidth() || layoutHeight != getHeight()) {
            updateLayout(getWidth(), getHeight());
        }
    }

    @Override
    public WindowInsets onApplyWindowInsets(WindowInsets insets) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            Insets i = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout());
            insetLeft = i.left;
            insetTop = i.top;
            insetRight = i.right;
            insetBottom = i.bottom;
        } else {
            insetLeft = insets.getSystemWindowInsetLeft();
            insetTop = insets.getSystemWindowInsetTop();
            insetRight = insets.getSystemWindowInsetRight();
            insetBottom = insets.getSystemWindowInsetBottom();
        }
        updateLayout(getWidth(), getHeight());
        return super.onApplyWindowInsets(insets);
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        if (getVisibility() != VISIBLE) return false;
        ensureLayout();
        int action = event.getActionMasked();
        switch (action) {
            case MotionEvent.ACTION_DOWN:
            case MotionEvent.ACTION_POINTER_DOWN: {
                int idx = event.getActionIndex();
                int id = event.getPointerId(idx);
                float x = event.getX(idx);
                float y = event.getY(idx);
                int control = hitTest(x, y);
                if (control != CTRL_NONE) {
                    Pointer p = new Pointer(control);
                    if (control == CTRL_STICK_L || control == CTRL_STICK_R) {
                        updateStick(p, x, y);
                    }
                    pointers.put(id, p);
                    rebuildAndPush();
                }
                return true;
            }
            case MotionEvent.ACTION_MOVE: {
                boolean changed = false;
                for (int i = 0; i < event.getPointerCount(); i++) {
                    Pointer p = pointers.get(event.getPointerId(i));
                    if (p == null) continue;
                    if (p.control == CTRL_STICK_L || p.control == CTRL_STICK_R) {
                        updateStick(p, event.getX(i), event.getY(i));
                        changed = true;
                    }
                }
                if (changed) rebuildAndPush();
                return true;
            }
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_POINTER_UP: {
                int idx = event.getActionIndex();
                if (pointers.remove(event.getPointerId(idx)) != null) {
                    rebuildAndPush();
                }
                return true;
            }
            case MotionEvent.ACTION_CANCEL: {
                if (!pointers.isEmpty()) {
                    pointers.clear();
                    rebuildAndPush();
                }
                return true;
            }
            default:
                return true;
        }
    }

    private void updateStick(Pointer p, float x, float y) {
        float cx = p.control == CTRL_STICK_L ? stickLX : stickRX;
        float cy = p.control == CTRL_STICK_L ? stickLY : stickRY;
        if (stickRadius <= 0f) return;
        float nx = (x - cx) / stickRadius;
        float ny = (y - cy) / stickRadius;
        float len = (float) Math.hypot(nx, ny);
        if (len > 1f) {
            nx /= len;
            ny /= len;
            len = 1f;
        }
        if (len < 0.08f) {
            nx = 0f;
            ny = 0f;
        }
        p.nx = nx;
        p.ny = ny;
        invalidate();
    }

    private int hitTest(float x, float y) {
        if (rectL2.contains(x, y)) return CTRL_L2;
        if (rectL1.contains(x, y)) return CTRL_L1;
        if (rectR2.contains(x, y)) return CTRL_R2;
        if (rectR1.contains(x, y)) return CTRL_R1;
        if (rectSelect.contains(x, y)) return CTRL_SELECT;
        if (rectStart.contains(x, y)) return CTRL_START;
        if (rectPs.contains(x, y)) return CTRL_PS;
        if (inCircle(x, y, faceCx, faceCy - faceOffset, faceRadius * 1.35f)) return CTRL_TRIANGLE;
        if (inCircle(x, y, faceCx + faceOffset, faceCy, faceRadius * 1.35f)) return CTRL_CIRCLE;
        if (inCircle(x, y, faceCx, faceCy + faceOffset, faceRadius * 1.35f)) return CTRL_CROSS;
        if (inCircle(x, y, faceCx - faceOffset, faceCy, faceRadius * 1.35f)) return CTRL_SQUARE;
        if (rectUp.contains(x, y)) return CTRL_UP;
        if (rectDown.contains(x, y)) return CTRL_DOWN;
        if (rectLeft.contains(x, y)) return CTRL_LEFT;
        if (rectRight.contains(x, y)) return CTRL_RIGHT;
        if (inCircle(x, y, stickLX, stickLY, stickRadius * 1.15f)) return CTRL_STICK_L;
        if (inCircle(x, y, stickRX, stickRY, stickRadius * 1.15f)) return CTRL_STICK_R;
        return CTRL_NONE;
    }

    private static boolean inCircle(float x, float y, float cx, float cy, float r) {
        float dx = x - cx;
        float dy = y - cy;
        return dx * dx + dy * dy <= r * r;
    }

    private void rebuildAndPush() {
        int d1 = 0;
        int d2 = 0;
        int l2 = 0;
        int r2 = 0;
        int lx = 128;
        int ly = 128;
        int rx = 128;
        int ry = 128;
        boolean leftActive = false;
        boolean rightActive = false;
        for (Pointer p : pointers.values()) {
            switch (p.control) {
                case CTRL_UP: d1 |= PadState.D1_UP; break;
                case CTRL_DOWN: d1 |= PadState.D1_DOWN; break;
                case CTRL_LEFT: d1 |= PadState.D1_LEFT; break;
                case CTRL_RIGHT: d1 |= PadState.D1_RIGHT; break;
                case CTRL_TRIANGLE: d2 |= PadState.D2_TRIANGLE; break;
                case CTRL_CIRCLE: d2 |= PadState.D2_CIRCLE; break;
                case CTRL_CROSS: d2 |= PadState.D2_CROSS; break;
                case CTRL_SQUARE: d2 |= PadState.D2_SQUARE; break;
                case CTRL_L1: d2 |= PadState.D2_L1; break;
                case CTRL_R1: d2 |= PadState.D2_R1; break;
                case CTRL_L2: l2 = 255; break;
                case CTRL_R2: r2 = 255; break;
                case CTRL_START: d1 |= PadState.D1_START; break;
                case CTRL_SELECT: d1 |= PadState.D1_SELECT; break;
                case CTRL_PS: d1 |= PadState.D1_PS; break;
                case CTRL_STICK_L:
                    leftActive = true;
                    lx = stickByte(p.nx);
                    ly = stickByte(p.ny);
                    break;
                case CTRL_STICK_R:
                    rightActive = true;
                    rx = stickByte(p.nx);
                    ry = stickByte(p.ny);
                    break;
                default:
                    break;
            }
        }
        padState.setTouch(d1, d2, lx, ly, leftActive, rx, ry, rightActive, l2, r2);
        invalidate();
    }

    private static int stickByte(float n) {
        int v = Math.round(128f + n * 127f);
        return Math.max(0, Math.min(255, v));
    }

    private boolean hasControl(int control) {
        for (Pointer p : pointers.values()) {
            if (p.control == control) return true;
        }
        return false;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        ensureLayout();
        if (minDim <= 0f) return;

        drawStick(canvas, stickLX, stickLY, CTRL_STICK_L);
        drawStick(canvas, stickRX, stickRY, CTRL_STICK_R);

        drawRectControl(canvas, rectUp, "▲", CTRL_UP);
        drawRectControl(canvas, rectDown, "▼", CTRL_DOWN);
        drawRectControl(canvas, rectLeft, "◀", CTRL_LEFT);
        drawRectControl(canvas, rectRight, "▶", CTRL_RIGHT);

        drawCircleControl(canvas, faceCx, faceCy - faceOffset, "△", CTRL_TRIANGLE);
        drawCircleControl(canvas, faceCx + faceOffset, faceCy, "○", CTRL_CIRCLE);
        drawCircleControl(canvas, faceCx, faceCy + faceOffset, "✕", CTRL_CROSS);
        drawCircleControl(canvas, faceCx - faceOffset, faceCy, "□", CTRL_SQUARE);

        drawRectControl(canvas, rectL2, "L2", CTRL_L2);
        drawRectControl(canvas, rectL1, "L1", CTRL_L1);
        drawRectControl(canvas, rectR1, "R1", CTRL_R1);
        drawRectControl(canvas, rectR2, "R2", CTRL_R2);
        drawRectControl(canvas, rectSelect, "SELECT", CTRL_SELECT);
        drawRectControl(canvas, rectStart, "START", CTRL_START);
        drawRectControl(canvas, rectPs, "PS", CTRL_PS);
    }

    private void drawStick(Canvas canvas, float cx, float cy, int control) {
        boolean pressed = hasControl(control);
        fillPaint.setColor(pressed ? 0x44FFD24A : 0x22FFFFFF);
        canvas.drawCircle(cx, cy, stickRadius, fillPaint);
        canvas.drawCircle(cx, cy, stickRadius, strokePaint);
        float tx = cx;
        float ty = cy;
        Pointer active = null;
        for (Pointer p : pointers.values()) {
            if (p.control == control) {
                active = p;
                break;
            }
        }
        if (active != null) {
            tx = cx + active.nx * stickRadius * 0.72f;
            ty = cy + active.ny * stickRadius * 0.72f;
        }
        fillPaint.setColor(pressed ? COLOR_PRESSED : 0x55FFFFFF);
        canvas.drawCircle(tx, ty, stickRadius * 0.36f, fillPaint);
        canvas.drawCircle(tx, ty, stickRadius * 0.36f, strokePaint);
    }

    private void drawRectControl(Canvas canvas, RectF r, String label, int control) {
        boolean pressed = hasControl(control);
        fillPaint.setColor(pressed ? COLOR_PRESSED : COLOR_FILL);
        float radius = r.height() * 0.25f;
        canvas.drawRoundRect(r, radius, radius, fillPaint);
        canvas.drawRoundRect(r, radius, radius, strokePaint);
        drawLabel(canvas, label, r.centerX(), r.centerY(), r.width(), r.height());
    }

    private void drawCircleControl(Canvas canvas, float cx, float cy, String label, int control) {
        boolean pressed = hasControl(control);
        fillPaint.setColor(pressed ? COLOR_PRESSED : COLOR_FILL);
        canvas.drawCircle(cx, cy, faceRadius, fillPaint);
        canvas.drawCircle(cx, cy, faceRadius, strokePaint);
        drawLabel(canvas, label, cx, cy, faceRadius * 1.6f, faceRadius * 1.6f);
    }

    private void drawLabel(Canvas canvas, String label, float cx, float cy, float maxW, float maxH) {
        float byWidth = (maxW * 0.88f) / Math.max(1, label.length()) * 1.45f;
        float size = Math.min(maxH * 0.48f, byWidth);
        if (size <= 0f) return;
        textPaint.setTextSize(size);
        Paint.FontMetrics fm = textPaint.getFontMetrics();
        float baseline = cy - (fm.ascent + fm.descent) / 2f;
        canvas.drawText(label, cx, baseline, textPaint);
    }
}
