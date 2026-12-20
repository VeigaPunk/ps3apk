// Host unit test for rpcs3/Emu/Cell/SPUArm64Trampoline.h.
// Encodes fragments and independently decodes the A64 instruction words and branch
// targets to check that the emitted stream matches the documented layout.

#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>

#include <Emu/Cell/SPUArm64Trampoline.h>

static std::uint32_t read_u32(const std::uint8_t* bytes)
{
	std::uint32_t value = 0;
	for (int i = 0; i < 4; ++i)
	{
		value |= static_cast<std::uint32_t>(bytes[i]) << (8 * i);
	}
	return value;
}

static std::uint64_t read_u64(const std::uint8_t* bytes)
{
	std::uint64_t value = 0;
	for (int i = 0; i < 8; ++i)
	{
		value |= static_cast<std::uint64_t>(bytes[i]) << (8 * i);
	}
	return value;
}

static std::int64_t sign_extend(std::uint64_t value, unsigned bits)
{
	const std::uint64_t sign_bit = std::uint64_t{1} << (bits - 1);
	return static_cast<std::int64_t>((value ^ sign_bit) - sign_bit);
}

// LDR Xt, <label>: opc=01, 011000, imm19, Rt.
static bool decode_ldr_literal_64(std::uint32_t insn, int& rt, std::int64_t& byte_offset)
{
	if ((insn & 0xFF000000u) != 0x58000000u)
	{
		return false;
	}
	rt = static_cast<int>(insn & 0x1Fu);
	byte_offset = sign_extend((insn >> 5) & 0x7FFFFu, 19) * 4;
	return true;
}

// LDR Wt, <label>: opc=00, 011000, imm19, Rt.
static bool decode_ldr_literal_32(std::uint32_t insn, int& rt, std::int64_t& byte_offset)
{
	if ((insn & 0xFF000000u) != 0x18000000u)
	{
		return false;
	}
	rt = static_cast<int>(insn & 0x1Fu);
	byte_offset = sign_extend((insn >> 5) & 0x7FFFFu, 19) * 4;
	return true;
}

// B.cond <label>: 01010100 imm19 0 cond.
static bool decode_b_cond(std::uint32_t insn, int& condition, std::int64_t& byte_offset)
{
	if ((insn & 0xFF000010u) != 0x54000000u)
	{
		return false;
	}
	condition = static_cast<int>(insn & 0xFu);
	byte_offset = sign_extend((insn >> 5) & 0x7FFFFu, 19) * 4;
	return true;
}

// B <label>: 000101 imm26.
static bool decode_b(std::uint32_t insn, std::int64_t& byte_offset)
{
	if ((insn & 0xFC000000u) != 0x14000000u)
	{
		return false;
	}
	byte_offset = sign_extend(insn & 0x03FFFFFFu, 26) * 4;
	return true;
}

// BR Xn: 1101011 0000 11111 000000 Rn 00000.
static bool decode_br(std::uint32_t insn, int& rn)
{
	if ((insn & 0xFFFFFC1Fu) != 0xD61F0000u)
	{
		return false;
	}
	rn = static_cast<int>((insn >> 5) & 0x1Fu);
	return true;
}

static void check_ldr_w1_x7_x9(std::uint32_t insn)
{
	assert(insn == 0xB869'68E1u);
	assert((insn >> 30) == 0b10u);              // 32-bit access
	assert(((insn >> 27) & 0x7u) == 0b111u);    // load/store group
	assert(((insn >> 26) & 0x1u) == 0u);        // V=0: general-purpose register
	assert(((insn >> 24) & 0x3u) == 0b00u);     // register-offset form
	assert(((insn >> 22) & 0x3u) == 0b01u);     // opc=01: LDR (W)
	assert(((insn >> 21) & 0x1u) == 1u);        // register offset flag
	assert(((insn >> 16) & 0x1Fu) == 9u);       // Rm = x9
	assert(((insn >> 13) & 0x7u) == 0b011u);    // option = LSL
	assert(((insn >> 12) & 0x1u) == 0u);        // S=0: shift #0
	assert(((insn >> 10) & 0x3u) == 0b10u);     // fixed 10
	assert(((insn >> 5) & 0x1Fu) == 7u);        // Rn = x7
	assert((insn & 0x1Fu) == 1u);               // Rt = w1
}

static void check_cmp_w1_w9(std::uint32_t insn)
{
	assert(insn == 0x6B09'003Fu);
	assert((insn >> 31) == 0u);                  // 32-bit operand size
	assert(((insn >> 30) & 0x1u) == 1u);         // op = SUB
	assert(((insn >> 29) & 0x1u) == 1u);         // S = 1: set flags
	assert(((insn >> 24) & 0x1Fu) == 0b01011u);  // ADD/SUB (shifted register)
	assert(((insn >> 22) & 0x3u) == 0b00u);      // shift = LSL
	assert(((insn >> 16) & 0x1Fu) == 9u);        // Rm = w9
	assert(((insn >> 10) & 0x3Fu) == 0u);        // shift amount #0
	assert(((insn >> 5) & 0x1Fu) == 1u);         // Rn = w1
	assert((insn & 0x1Fu) == 31u);               // Rd = WZR (cmp discards result)
}

static void test_put_helpers()
{
	using namespace spu_arm64_trampoline;

	std::array<std::uint8_t, 8> bytes;
	bytes.fill(0xCC);

	put_u32(bytes.data(), 0x1122'3344u);
	assert(bytes[0] == 0x44);
	assert(bytes[1] == 0x33);
	assert(bytes[2] == 0x22);
	assert(bytes[3] == 0x11);
	assert(bytes[4] == 0xCC); // put_u32 must not write past 4 bytes

	put_u64(bytes.data(), 0x0102'0304'0506'0708ull);
	assert(bytes[0] == 0x08);
	assert(bytes[1] == 0x07);
	assert(bytes[2] == 0x06);
	assert(bytes[3] == 0x05);
	assert(bytes[4] == 0x04);
	assert(bytes[5] == 0x03);
	assert(bytes[6] == 0x02);
	assert(bytes[7] == 0x01);
}

static void test_emit_jump_always()
{
	using namespace spu_arm64_trampoline;

	std::array<std::uint8_t, 64> out;
	out.fill(0xCC);

	const std::uint64_t target = 0x0000'1234'5678'9ABCu;
	const std::uint32_t written = emit_jump(out.data(), cond::always, target);
	assert(written == jump_size);
	assert(written == 24);
	assert(jump_target_offset == 16);

	const std::uint32_t w0 = read_u32(out.data() + 0);
	const std::uint32_t w1 = read_u32(out.data() + 4);
	const std::uint32_t w2 = read_u32(out.data() + 8);
	const std::uint32_t w3 = read_u32(out.data() + 12);

	// word0: ldr x9, #16 (64-bit literal load, imm19=4 -> pc+16, Rt=9)
	int rt = -1;
	std::int64_t literal_offset = 0;
	assert(decode_ldr_literal_64(w0, rt, literal_offset));
	assert(rt == 9);
	assert(literal_offset == static_cast<std::int64_t>(jump_target_offset));
	assert((w0 & 0xFF000000u) == 0x58000000u);
	assert(w0 == 0x5800'0089u);

	// word1: br x9
	int rn = -1;
	assert(decode_br(w1, rn));
	assert(rn == 9);
	assert(w1 == 0xD61F'0120u);

	// word2, word3: nop padding up to the literal at offset 16
	assert(w2 == 0xD503'201Fu);
	assert(w3 == 0xD503'201Fu);

	// target literal, little-endian u64 at offset 16
	assert(read_u64(out.data() + 16) == target);
	for (std::size_t i = 0; i < 8; ++i)
	{
		assert(out[16 + i] == static_cast<std::uint8_t>(target >> (8 * i)));
	}

	for (std::size_t i = 24; i < out.size(); ++i)
	{
		assert(out[i] == 0xCC);
	}
}

static void test_emit_jump_conditional()
{
	using namespace spu_arm64_trampoline;

	struct case_t
	{
		cond condition;
		std::uint32_t expected_cc;
		std::uint32_t expected_word1;
	};

	const case_t cases[] = {
		{cond::unsigned_lt, 3u, 0x5400'0043u},
		{cond::unsigned_gt, 8u, 0x5400'0048u},
	};

	for (const case_t& c : cases)
	{
		std::array<std::uint8_t, 64> out;
		out.fill(0xCC);

		const std::uint64_t target = 0xFEDC'BA98'7654'3210ull;
		assert(emit_jump(out.data(), c.condition, target) == jump_size);

		const std::uint32_t w0 = read_u32(out.data() + 0);
		const std::uint32_t w1 = read_u32(out.data() + 4);
		const std::uint32_t w2 = read_u32(out.data() + 8);
		const std::uint32_t w3 = read_u32(out.data() + 12);

		// word0: ldr x9, #16
		int rt = -1;
		std::int64_t literal_offset = 0;
		assert(decode_ldr_literal_64(w0, rt, literal_offset));
		assert(rt == 9);
		assert(literal_offset == 16);
		assert(w0 == 0x5800'0089u);

		// word1: b.cond #8 -> taken goes to offset 4 + 8 = offset 12 (br x9)
		assert(w1 == c.expected_word1);
		int branch_cond = -1;
		std::int64_t branch_offset = 0;
		assert(decode_b_cond(w1, branch_cond, branch_offset));
		assert(static_cast<std::uint32_t>(branch_cond) == c.expected_cc);
		assert(branch_offset == 8);
		const std::int64_t taken_target = 4 + branch_offset;
		assert(taken_target == 12);

		// word2: b #16 -> not-taken goes to offset 8 + 16 = offset 24 (next fragment)
		assert(w2 == 0x1400'0004u);
		std::int64_t skip_offset = 0;
		assert(decode_b(w2, skip_offset));
		assert(skip_offset == 16);
		const std::int64_t not_taken_target = 8 + skip_offset;
		assert(not_taken_target == 24);
		assert(not_taken_target == static_cast<std::int64_t>(jump_size));

		// word3: br x9 at offset 12 (the taken target)
		int rn = -1;
		assert(decode_br(w3, rn));
		assert(rn == 9);
		assert(w3 == 0xD61F'0120u);
		assert(read_u32(out.data() + taken_target) == w3);

		// target literal lives at offset 16, skipped by both paths
		assert(read_u64(out.data() + 16) == target);

		for (std::size_t i = 24; i < out.size(); ++i)
		{
			assert(out[i] == 0xCC);
		}
	}
}

static void test_emit_load_w1()
{
	using namespace spu_arm64_trampoline;

	std::array<std::uint8_t, 32> out;
	out.fill(0xCC);

	const std::uint32_t lsa_offset = 0x1234'5678u;
	const std::uint32_t written = emit_load_w1(out.data(), lsa_offset);
	assert(written == load_w1_size);
	assert(written == 16);

	const std::uint32_t w0 = read_u32(out.data() + 0);
	const std::uint32_t w1 = read_u32(out.data() + 4);
	const std::uint32_t w2 = read_u32(out.data() + 8);
	const std::uint32_t w3 = read_u32(out.data() + 12);

	// word0: ldr w9, #8 (32-bit literal load, imm19=2 -> pc+8, Rt=9)
	int rt = -1;
	std::int64_t literal_offset = 0;
	assert(decode_ldr_literal_32(w0, rt, literal_offset));
	assert(rt == 9);
	assert(literal_offset == 8);
	assert(w0 == 0x1800'0049u);

	// word1: b #8, from offset 4 lands on offset 12
	std::int64_t branch_offset = 0;
	assert(decode_b(w1, branch_offset));
	assert(branch_offset == 8);
	assert(4 + branch_offset == 12);
	assert(w1 == 0x1400'0002u);

	// word2: literal at offset 8
	assert(w2 == lsa_offset);

	// word3: ldr w1, [x7, x9]
	assert(w3 == 0xB869'68E1u);
	check_ldr_w1_x7_x9(w3);

	for (std::size_t i = 16; i < out.size(); ++i)
	{
		assert(out[i] == 0xCC);
	}
}

static void test_emit_compare_w1()
{
	using namespace spu_arm64_trampoline;

	std::array<std::uint8_t, 32> out;
	out.fill(0xCC);

	const std::uint32_t value = 0xDEAD'BEEFu;
	const std::uint32_t written = emit_compare_w1(out.data(), value);
	assert(written == compare_w1_size);
	assert(written == 16);

	const std::uint32_t w0 = read_u32(out.data() + 0);
	const std::uint32_t w1 = read_u32(out.data() + 4);
	const std::uint32_t w2 = read_u32(out.data() + 8);
	const std::uint32_t w3 = read_u32(out.data() + 12);

	// word0: ldr w9, #8
	int rt = -1;
	std::int64_t literal_offset = 0;
	assert(decode_ldr_literal_32(w0, rt, literal_offset));
	assert(rt == 9);
	assert(literal_offset == 8);
	assert(w0 == 0x1800'0049u);

	// word1: b #8 -> offset 12
	std::int64_t branch_offset = 0;
	assert(decode_b(w1, branch_offset));
	assert(branch_offset == 8);
	assert(4 + branch_offset == 12);
	assert(w1 == 0x1400'0002u);

	// word2: literal value at offset 8
	assert(w2 == value);

	// word3: cmp w1, w9
	assert(w3 == 0x6B09'003Fu);
	check_cmp_w1_w9(w3);

	for (std::size_t i = 16; i < out.size(); ++i)
	{
		assert(out[i] == 0xCC);
	}
}

static void test_patch_jump_target()
{
	using namespace spu_arm64_trampoline;

	std::array<std::uint8_t, 64> out;
	out.fill(0xAA);

	const std::uint64_t initial_target = 0x1111'2222'3333'4444ull;
	const std::uint64_t patched_target = 0xAAAA'BBBB'CCCC'DDDDull;

	std::uint8_t* const fragment = out.data() + 8;
	assert(emit_jump(fragment, cond::always, initial_target) == jump_size);
	std::uint8_t* const end = fragment + jump_size;

	std::array<std::uint8_t, 16> instructions_before{};
	std::memcpy(instructions_before.data(), fragment, instructions_before.size());
	assert(read_u64(fragment + jump_target_offset) == initial_target);

	patch_jump_target(end, patched_target);

	// Only the 8-byte literal at end - 8 (offset 16 inside the fragment) changes.
	assert(end - 8 == fragment + jump_target_offset);
	assert(std::memcmp(fragment, instructions_before.data(), instructions_before.size()) == 0);
	assert(read_u64(fragment + 16) == patched_target);
	for (std::size_t i = 0; i < 8; ++i)
	{
		assert(fragment[16 + i] == static_cast<std::uint8_t>(patched_target >> (8 * i)));
	}

	// Bytes before and after the fragment are untouched.
	for (std::size_t i = 0; i < 8; ++i)
	{
		assert(out[i] == 0xAA);
	}
	for (std::size_t i = 8 + jump_size; i < out.size(); ++i)
	{
		assert(out[i] == 0xAA);
	}

	// Patching a conditional jump leaves both branches and br x9 intact.
	std::array<std::uint8_t, 64> cond_out;
	cond_out.fill(0xBB);

	std::uint8_t* const cond_fragment = cond_out.data() + 8;
	assert(emit_jump(cond_fragment, cond::unsigned_lt, initial_target) == jump_size);
	std::array<std::uint8_t, 16> cond_instructions_before{};
	std::memcpy(cond_instructions_before.data(), cond_fragment, cond_instructions_before.size());

	patch_jump_target(cond_fragment + jump_size, patched_target);
	assert(std::memcmp(cond_fragment, cond_instructions_before.data(), cond_instructions_before.size()) == 0);
	assert(read_u64(cond_fragment + jump_target_offset) == patched_target);
	assert(read_u32(cond_fragment + 4) == 0x5400'0043u);
	assert(read_u32(cond_fragment + 8) == 0x1400'0004u);
	assert(read_u32(cond_fragment + 12) == 0xD61F'0120u);

	for (std::size_t i = 0; i < 8; ++i)
	{
		assert(cond_out[i] == 0xBB);
	}
	for (std::size_t i = 8 + jump_size; i < cond_out.size(); ++i)
	{
		assert(cond_out[i] == 0xBB);
	}
}

int main()
{
	test_put_helpers();
	test_emit_jump_always();
	test_emit_jump_conditional();
	test_emit_load_w1();
	test_emit_compare_w1();
	test_patch_jump_target();
	std::puts("PASS test_spu_arm64_trampoline");
	return 0;
}
