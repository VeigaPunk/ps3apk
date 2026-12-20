#pragma once

#include <cstdint>
#include <cstring>

// Instruction encoders for the ARM64 SPU ubertrampoline generated in
// spu_runtime::rebuild_ubertrampoline. Header-only and free of engine dependencies so the
// emitted instruction stream can be decoded and checked directly on any host.
//
// Calling convention expected by the trampoline: x7 points at the SPU local-store word at the
// guest PC, and the dispatcher index (first word >> 12) has already selected this trampoline.
// A dispatch node compares LS words against compiled programs and jumps to the matching
// compiled function, or to the fallback dispatcher if no range matches.
namespace spu_arm64_trampoline
{
	enum class cond : std::uint8_t
	{
		always,
		// Unsigned lower / higher on the flag written by the compare sequence below.
		unsigned_lt,
		unsigned_gt,
	};

	// Sizes of the emitted fragments, in bytes.
	inline constexpr std::uint32_t jump_size = 24;
	inline constexpr std::uint32_t load_w1_size = 16;
	inline constexpr std::uint32_t compare_w1_size = 16;

	// Offset of the embedded target literal inside a jump fragment.
	inline constexpr std::uint32_t jump_target_offset = 16;

	inline void put_u32(std::uint8_t* out, std::uint32_t value)
	{
		std::memcpy(out, &value, sizeof(value));
	}

	inline void put_u64(std::uint8_t* out, std::uint64_t value)
	{
		std::memcpy(out, &value, sizeof(value));
	}

	// Emit a jump to an absolute target:
	//   ldr x9, #16        ; load the target literal below
	//   [br x9 | b.cond do_branch; b cont; br x9]
	//   .quad target
	// For a conditional jump, taken goes to offset 12 (br x9) and not-taken to offset 24 (the
	// next fragment); both paths skip the literal. Returns the bytes written.
	inline std::uint32_t emit_jump(std::uint8_t* out, cond condition, std::uint64_t target)
	{
		// ldr x9, #16: literal at pc + 16, i.e. the target at offset 16.
		put_u32(out + 0, 0x5800'0089u);

		if (condition == cond::always)
		{
			// br x9
			put_u32(out + 4, 0xD61F'0120u);
			// nop
			put_u32(out + 8, 0xD503'201Fu);
			// nop
			put_u32(out + 12, 0xD503'201Fu);
		}
		else
		{
			// Condition codes: CC/LO (3) for unsigned less-than, HI (8) for unsigned greater-than,
			// matching the flags produced by cmp w1, w9.
			const std::uint32_t cc = condition == cond::unsigned_lt ? 3u : 8u;
			// b.cond #8 -> branch to br x9 at offset 12.
			put_u32(out + 4, 0x5400'0040u | cc);
			// b #16 -> skip the literal to offset 24 (the next fragment).
			put_u32(out + 8, 0x1400'0004u);
			// br x9
			put_u32(out + 12, 0xD61F'0120u);
		}

		put_u64(out + jump_target_offset, target);
		return jump_size;
	}

	// Emit: load the LS word at byte offset `lsa_offset` into w1.
	//   ldr w9, #8
	//   b #8
	//   .word lsa_offset
	//   ldr w1, [x7, x9]
	inline std::uint32_t emit_load_w1(std::uint8_t* out, std::uint32_t lsa_offset)
	{
		put_u32(out + 0, 0x1800'0049u); // ldr w9, #8
		put_u32(out + 4, 0x1400'0002u); // b #8
		put_u32(out + 8, lsa_offset);   // literal
		put_u32(out + 12, 0xB869'68E1u); // ldr w1, [x7, x9]
		return load_w1_size;
	}

	// Emit: compare w1 with a 32-bit guest instruction word.
	//   ldr w9, #8
	//   b #8
	//   .word value
	//   cmp w1, w9
	inline std::uint32_t emit_compare_w1(std::uint8_t* out, std::uint32_t value)
	{
		put_u32(out + 0, 0x1800'0049u); // ldr w9, #8
		put_u32(out + 4, 0x1400'0002u); // b #8
		put_u32(out + 8, value);        // literal
		put_u32(out + 12, 0x6B09'003Fu); // cmp w1, w9
		return compare_w1_size;
	}

	// Rewrite the literal of a jump emitted at `end - jump_size` (the pointer callers keep as
	// `rel32` is the address just past the fragment).
	inline void patch_jump_target(std::uint8_t* end, std::uint64_t target)
	{
		put_u64(end - jump_size + jump_target_offset, target);
	}
}
