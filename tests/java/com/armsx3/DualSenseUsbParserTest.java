package com.armsx3;

/**
 * Pure-Java checks for the DualSense USB input report parser and rate/cadence reporting helpers.
 * Run with the javac/java command documented in README.md; no JUnit or runtime dependencies.
 */
public final class DualSenseUsbParserTest {
    private static int checks;

    private DualSenseUsbParserTest() {}

    // Neutral USB report sample from the DualSense HID report documentation
    // (https://nondebug.github.io/dualsense/), cross-checked against Linux hid-playstation parses.
    private static final String NEUTRAL_USB_REPORT =
            "01 7e 81 84 84 00 00 4b 08 00 00 00 ac 0a af 14 "
            + "f2 ff 0a 00 f2 ff b8 ff ff 1d 9e 08 da 8f e8 ae "
            + "1b fc 3e 00 26 f9 7f 87 0b bd 09 09 00 00 00 00 "
            + "00 92 a0 e8 ae 29 08 00 b0 7e c8 76 f8 cc a2 2b";

    public static void main(String[] args) {
        testNeutralSample();
        testAxesAndTriggers();
        testHatMapping();
        testFaceButtons();
        testShoulderAndMenuButtons();
        testPsAndIgnoredBits();
        testCombinedDigitalState();
        testRejects();
        testTrailingBytesIgnored();
        testNominalAndCadenceReporting();
        testStickDeadzones();
        System.out.println("DualSenseUsbParserTest OK (" + checks + " checks)");
    }

    private static void testNeutralSample() {
        byte[] raw = hex(NEUTRAL_USB_REPORT);
        check(raw.length == 64, "sample length is 64");
        check(DualSenseUsb.inputReportError(raw, raw.length) == null,
                "neutral sample is accepted");
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        check(DualSenseUsb.parseUsbInputReport(raw, raw.length, st),
                "neutral sample parses");
        check(st.lx == 0x7e, "neutral lx=0x7e");
        check(st.ly == 0x81, "neutral ly=0x81");
        check(st.rx == 0x84, "neutral rx=0x84");
        check(st.ry == 0x84, "neutral ry=0x84");
        check(st.l2 == 0, "neutral l2=0");
        check(st.r2 == 0, "neutral r2=0");
        check(st.sequence == 0x4b, "neutral sequence=0x4b");
        check(st.digital1 == 0, "neutral hat is centred");
        check(st.digital2 == 0, "neutral buttons clear");
    }

    private static void testAxesAndTriggers() {
        byte[] raw = baseReport();
        raw[1] = (byte) 0x00;
        raw[2] = (byte) 0xff;
        raw[3] = (byte) 0x12;
        raw[4] = (byte) 0xfe;
        raw[5] = (byte) 0x7f;
        raw[6] = (byte) 0xff;
        raw[7] = (byte) 0xa5;
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        check(DualSenseUsb.parseUsbInputReport(raw, raw.length, st),
                "axes/triggers report parses");
        check(st.lx == 0x00 && st.ly == 0xff, "left stick maps bytes 1 and 2");
        check(st.rx == 0x12 && st.ry == 0xfe, "right stick maps bytes 3 and 4");
        check(st.l2 == 0x7f && st.r2 == 0xff, "triggers map bytes 5 and 6");
        check(st.sequence == 0xa5, "sequence maps byte 7");
        check(st.digital1 == 0 && st.digital2 == 0,
                "axes alone do not synthesize digital buttons");

        raw[1] = (byte) 0xff;
        raw[2] = (byte) 0x00;
        raw[3] = (byte) 0xff;
        raw[4] = (byte) 0x00;
        raw[5] = 0;
        raw[6] = 0;
        check(DualSenseUsb.parseUsbInputReport(raw, raw.length, st),
                "opposite axis boundaries parse");
        check(st.lx == 0xff && st.ly == 0x00, "left stick full right/up");
        check(st.rx == 0xff && st.ry == 0x00, "right stick full right/up");
        check(st.l2 == 0 && st.r2 == 0, "triggers return to 0");
    }

    private static void testHatMapping() {
        int[] expected = {
                PadState.D1_UP,
                PadState.D1_UP | PadState.D1_RIGHT,
                PadState.D1_RIGHT,
                PadState.D1_DOWN | PadState.D1_RIGHT,
                PadState.D1_DOWN,
                PadState.D1_DOWN | PadState.D1_LEFT,
                PadState.D1_LEFT,
                PadState.D1_UP | PadState.D1_LEFT,
                0
        };
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        for (int hat = 0; hat <= 7; hat++) {
            byte[] raw = baseReport();
            raw[8] = (byte) hat; // high nibble face bits clear
            check(DualSenseUsb.parseUsbInputReport(raw, raw.length, st),
                    "hat " + hat + " parses");
            check(st.digital1 == expected[hat],
                    "hat " + hat + " maps to expected dpad bits, got 0x" + Integer.toHexString(st.digital1));
            check(st.digital2 == 0, "hat " + hat + " leaves face buttons clear");
        }
        for (int invalid = 9; invalid <= 15; invalid++) {
            byte[] raw = baseReport();
            raw[8] = (byte) invalid;
            check(DualSenseUsb.parseUsbInputReport(raw, raw.length, st),
                    "invalid hat " + invalid + " still parses report");
            check(st.digital1 == 0, "invalid hat " + invalid + " is centre/null");
        }
        byte[] fullNibble = baseReport();
        fullNibble[8] = (byte) 0x0f;
        check(DualSenseUsb.parseUsbInputReport(fullNibble, fullNibble.length, st),
                "0x0f hat nibble parses");
        check(st.digital1 == 0 && st.digital2 == 0,
                "0x0f is null hat, not all directions");
    }

    private static void testFaceButtons() {
        int[] masks = {0x10, 0x20, 0x40, 0x80};
        int[] expected = {
                PadState.D2_SQUARE, PadState.D2_CROSS,
                PadState.D2_CIRCLE, PadState.D2_TRIANGLE
        };
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        for (int i = 0; i < masks.length; i++) {
            byte[] raw = baseReport();
            raw[8] = (byte) (0x08 | masks[i]);
            check(DualSenseUsb.parseUsbInputReport(raw, raw.length, st),
                    "face button mask 0x" + Integer.toHexString(masks[i]) + " parses");
            check(st.digital2 == expected[i], "face button mask maps correctly");
            check(st.digital1 == 0, "face button does not affect digital1");
        }
    }

    private static void testShoulderAndMenuButtons() {
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        byte[] raw = baseReport();

        raw[9] = 0x01;
        parse(raw, st);
        check(st.digital2 == PadState.D2_L1, "b1 bit0 is L1");
        raw[9] = 0x02;
        parse(raw, st);
        check(st.digital2 == PadState.D2_R1, "b1 bit1 is R1");
        raw[9] = 0x04;
        parse(raw, st);
        check(st.digital2 == PadState.D2_L2, "b1 bit2 is L2 digital");
        raw[9] = 0x08;
        parse(raw, st);
        check(st.digital2 == PadState.D2_R2, "b1 bit3 is R2 digital");
        check(st.l2 == 0 && st.r2 == 0, "L2/R2 digital bits do not fake analog values");

        raw[9] = 0x10;
        parse(raw, st);
        check(st.digital1 == PadState.D1_SELECT, "b1 bit4 is Create/Select");
        raw[9] = 0x20;
        parse(raw, st);
        check(st.digital1 == PadState.D1_START, "b1 bit5 is Options/Start");
        raw[9] = 0x40;
        parse(raw, st);
        check(st.digital1 == PadState.D1_L3, "b1 bit6 is L3");
        raw[9] = (byte) 0x80;
        parse(raw, st);
        check(st.digital1 == PadState.D1_R3, "b1 bit7 is R3");

        raw[9] = (byte) 0xff;
        parse(raw, st);
        check(st.digital1 == (PadState.D1_SELECT | PadState.D1_START
                        | PadState.D1_L3 | PadState.D1_R3),
                "all b1 menu/stick buttons map");
        check(st.digital2 == (PadState.D2_L1 | PadState.D2_R1
                        | PadState.D2_L2 | PadState.D2_R2),
                "all b1 shoulder/trigger buttons map");
    }

    private static void testPsAndIgnoredBits() {
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        byte[] raw = baseReport();
        raw[10] = 0x01;
        parse(raw, st);
        check(st.digital1 == PadState.D1_PS, "b2 bit0 is PS");
        raw[10] = 0x06;
        parse(raw, st);
        check(st.digital1 == 0 && st.digital2 == 0,
                "touchpad/mic bits have no PadState slot and do not leak");
        raw[10] = (byte) 0xf8; // Edge extra bits + vendor bit, without PS
        parse(raw, st);
        check(st.digital1 == 0 && st.digital2 == 0,
                "Edge extra bits are ignored for standard 0x0CE6 mapping");
    }

    private static void testCombinedDigitalState() {
        byte[] raw = baseReport();
        raw[8] = (byte) (0xf0 | 0x03); // all four face buttons + SE hat
        raw[9] = (byte) 0xff;
        raw[10] = 0x01;
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        parse(raw, st);
        int expectedD1 = PadState.D1_RIGHT | PadState.D1_DOWN
                | PadState.D1_SELECT | PadState.D1_START
                | PadState.D1_L3 | PadState.D1_R3 | PadState.D1_PS;
        int expectedD2 = PadState.D2_L1 | PadState.D2_R1 | PadState.D2_L2
                | PadState.D2_R2 | PadState.D2_TRIANGLE | PadState.D2_CIRCLE
                | PadState.D2_CROSS | PadState.D2_SQUARE;
        check(st.digital1 == expectedD1,
                "combined digital1, got 0x" + Integer.toHexString(st.digital1));
        check(st.digital2 == expectedD2,
                "combined digital2, got 0x" + Integer.toHexString(st.digital2));
    }

    private static void testRejects() {
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        st.lx = 7;
        st.digital1 = 9;
        byte[] raw = baseReport();

        check(DualSenseUsb.inputReportError(null, 64) != null, "null report rejected");
        check(DualSenseUsb.inputReportError(new byte[0], -1) != null, "negative length rejected");
        check(DualSenseUsb.inputReportError(raw, 0) != null, "zero length rejected");
        check(DualSenseUsb.inputReportError(raw, 63) != null, "63-byte report rejected");
        check(DualSenseUsb.inputReportError(raw, 65) != null, "65-byte report rejected");
        check(DualSenseUsb.inputReportError(new byte[10], 64) != null,
                "length beyond backing buffer rejected");
        check(!DualSenseUsb.parseUsbInputReport(null, 64, st), "null report parse returns false");
        check(!DualSenseUsb.parseUsbInputReport(raw, 63, st), "short report parse returns false");
        check(!DualSenseUsb.parseUsbInputReport(raw, 65, st), "long report parse returns false");
        check(!DualSenseUsb.parseUsbInputReport(raw, 64, null), "null output rejected");

        int[] badIds = {0x00, 0x02, 0x31, 0x80, 0xff};
        for (int id : badIds) {
            byte[] bad = baseReport();
            bad[0] = (byte) id;
            String err = DualSenseUsb.inputReportError(bad, bad.length);
            check(err != null && err.contains("report id"),
                    "report id 0x" + Integer.toHexString(id) + " rejected");
            check(!DualSenseUsb.parseUsbInputReport(bad, bad.length, st),
                    "report id 0x" + Integer.toHexString(id) + " parse false");
        }
        check(st.lx == 7 && st.digital1 == 9,
                "failed parses do not partially mutate output state");
    }

    private static void testTrailingBytesIgnored() {
        byte[] padded = new byte[80];
        System.arraycopy(baseReport(), 0, padded, 0, 64);
        for (int i = 64; i < padded.length; i++) padded[i] = (byte) 0x5a;
        DualSenseUsb.InputState st = new DualSenseUsb.InputState();
        check(DualSenseUsb.inputReportError(padded, 64) == null,
                "exactly 64 bytes accepted even with trailing buffer bytes");
        check(DualSenseUsb.parseUsbInputReport(padded, 64, st),
                "first 64 bytes parsed");
        check(st.digital1 == 0 && st.digital2 == 0, "trailing bytes do not affect state");
    }

    private static void testStickDeadzones() {
        check(PadState.deadzoneStickByte(118, 0.08f) == 128,
                "left stick -10 raw units snaps to centre at 0.08");
        check(PadState.deadzoneStickByte(117, 0.08f) == 117,
                "left stick -11 raw units survives 0.08 deadzone");
        check(PadState.deadzoneStickByte(121, 0.06f) == 128,
                "right stick -7 raw units snaps to centre at 0.06");
        check(PadState.deadzoneStickByte(120, 0.06f) == 120,
                "right stick -8 raw units survives 0.06 deadzone");
        check(PadState.deadzoneStickByte(135, 0.06f) == 128,
                "right stick +7 raw units snaps to centre at 0.06");
        check(PadState.deadzoneStickByte(136, 0.06f) == 136,
                "right stick +8 raw units survives 0.06 deadzone");
    }

    private static void testNominalAndCadenceReporting() {
        check(DualSenseUsb.highSpeedIntervalMs(1) == 0.125,
                "bInterval=1 high-speed is 125 us");
        check(DualSenseUsb.fullSpeedIntervalMs(1) == 1.0,
                "bInterval=1 full-speed is 1 ms");
        String b1 = DualSenseUsb.nominalIntervalText(1);
        check(b1.contains("125 us") && b1.contains("1 ms"),
                "bInterval=1 text distinguishes 125 us and 1 ms: " + b1);
        check(!b1.contains("8000"),
                "nominal text does not advertise an unobserved 8000 Hz rate: " + b1);
        String b6 = DualSenseUsb.nominalIntervalText(6);
        check(b6.contains("4 ms") && b6.contains("6 ms"),
                "bInterval=6 text shows 4 ms high-speed / 6 ms full-speed: " + b6);
        check(DualSenseUsb.classifyCadence(1, 0.126).contains("high-speed"),
                "125 us observed cadence classifies as high-speed nominal");
        check(DualSenseUsb.classifyCadence(1, 1.0).contains("full-speed"),
                "1 ms observed cadence classifies as full-speed nominal");
        check(DualSenseUsb.classifyCadence(6, 4.0).contains("high-speed"),
                "bInterval=6 4 ms observed cadence classifies as high-speed nominal");
        check(DualSenseUsb.classifyCadence(6, 6.0).contains("full-speed"),
                "bInterval=6 6 ms observed cadence classifies as full-speed nominal");
        check(DualSenseUsb.classifyCadence(1, 2.5).contains("differs"),
                "unexpected cadence is reported as differing");
        check(DualSenseUsb.classifyCadence(1, 0.0).contains("indeterminate"),
                "missing cadence is reported as indeterminate");
        check(DualSenseUsb.highSpeedIntervalMs(0) < 0 && DualSenseUsb.highSpeedIntervalMs(17) < 0,
                "invalid high-speed bInterval rejected");
        check(DualSenseUsb.fullSpeedIntervalMs(0) < 0 && DualSenseUsb.fullSpeedIntervalMs(256) < 0,
                "invalid full-speed bInterval rejected");
    }

    private static void parse(byte[] raw, DualSenseUsb.InputState out) {
        check(DualSenseUsb.parseUsbInputReport(raw, raw.length, out), "report parses");
    }

    private static byte[] baseReport() {
        byte[] raw = new byte[64];
        raw[0] = 0x01;
        raw[1] = (byte) 128;
        raw[2] = (byte) 128;
        raw[3] = (byte) 128;
        raw[4] = (byte) 128;
        raw[8] = 0x08; // hat centred, no buttons
        return raw;
    }

    private static byte[] hex(String text) {
        String clean = text.replaceAll("\\s+", "");
        if ((clean.length() & 1) != 0) {
            throw new IllegalArgumentException("odd hex length");
        }
        byte[] out = new byte[clean.length() / 2];
        for (int i = 0; i < out.length; i++) {
            out[i] = (byte) Integer.parseInt(clean.substring(i * 2, i * 2 + 2), 16);
        }
        return out;
    }

    private static void check(boolean condition, String message) {
        checks++;
        if (!condition) throw new AssertionError(message);
    }
}
