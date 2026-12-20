// SPDX-License-Identifier: GPL-2.0-only
//
// ARM64 instruction-cache publication probe for the RPCS3 JIT pattern.
//
// The SPU LLVM recompiler publishes freshly written code through a pointer that other SPU
// threads can branch into immediately, and it rewrites branch patchpoints and ubertrampoline
// fragments in place. On AArch64 a data write is not guaranteed to be visible to instruction
// fetch on any core until the range is cleaned and invalidated (DC CVAU + IC IVAU broadcast),
// which is what __builtin___clear_cache() performs. DSB ISH; ISB alone cleans nothing.
//
// This program builds small AArch64 functions in an RWX mapping and checks:
//   1. a fresh function written and flushed with __builtin___clear_cache() returns its value;
//   2. rewriting the same function in place and flushing makes the new body execute on the
//      same thread;
//   3. rewriting slots in place (reused after a full cycle, so previous bodies were executed)
//      and publishing them to reader threads via release/acquire with a barrier before each
//      rewrite makes every reader observe exactly the new value;
//   4. a negative control with only DSB ISH; ISB is measured and reported (it may or may not
//      execute stale code depending on the CPU/cache state, so it is informational only).
//
// Build (NDK): aarch64-linux-android29-clang -O2 -pthread icache_probe.c -o icache_probe
// Exit code: 0 all checked assertions passed, 1 a failure, 2 setup/environment error.

#define _GNU_SOURCE
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#ifndef MAP_ANONYMOUS
#define MAP_ANONYMOUS MAP_ANON
#endif

typedef uint32_t (*fn_t)(void);

enum
{
	k_slot_size = 16,
	k_slot_count = 64,
	k_readers = 4,
};

static uint8_t* g_code;
static size_t g_code_size;
static uint8_t* g_ring; // k_slot_count slots of k_slot_size, each holding a function
static uint8_t* g_literal_slot;

static _Atomic(fn_t) g_pub;
static _Atomic uint32_t g_expected;
static _Atomic uint32_t g_mismatches;
static _Atomic uint32_t g_first_bad_expected;
static _Atomic uint32_t g_first_bad_actual;
static _Atomic uint32_t g_first_bad_round;
static _Atomic uint32_t g_rounds_seen[k_readers];
static _Atomic int g_phase; // 0: writer preparing, 1: readers call, 2: done
static pthread_barrier_t g_barrier;

static void emit_movz_movk_ret(uint8_t* out, uint32_t value)
{
	// movz w0, #(value & 0xffff)
	// movk w0, #(value >> 16), lsl #16
	// ret
	const uint32_t movz = 0x52800000u | ((value & 0xffffu) << 5);
	const uint32_t movk = 0x72A00000u | (((value >> 16) & 0xffffu) << 5);
	const uint32_t ret = 0xD65F03C0u;
	memcpy(out + 0, &movz, 4);
	memcpy(out + 4, &movk, 4);
	memcpy(out + 8, &ret, 4);
}

static void emit_ldr_literal_ret(uint8_t* out, uint32_t value)
{
	// ldr w0, #8   (literal at offset 8)
	// ret
	// .word value
	const uint32_t ldr = 0x18000040u;
	const uint32_t ret = 0xD65F03C0u;
	memcpy(out + 0, &ldr, 4);
	memcpy(out + 4, &ret, 4);
	memcpy(out + 8, &value, 4);
}

static inline void flush_range(void* p, size_t len)
{
	__builtin___clear_cache((char*)p, (char*)p + len);
}

static inline void dsb_isb_only(void)
{
#if defined(__aarch64__)
	asm volatile("dsb ish; isb" ::: "memory");
#else
	__sync_synchronize();
#endif
}

static uint32_t call_slot(const uint8_t* slot)
{
	fn_t fn = NULL;
	memcpy(&fn, &slot, sizeof(fn));
	return fn ? fn() : 0;
}

static void record_mismatch(uint32_t round, uint32_t expected, uint32_t actual)
{
	const uint32_t slot = atomic_fetch_add_explicit(&g_mismatches, 1, memory_order_relaxed);
	if (slot == 0)
	{
		atomic_store_explicit(&g_first_bad_round, round, memory_order_relaxed);
		atomic_store_explicit(&g_first_bad_expected, expected, memory_order_relaxed);
		atomic_store_explicit(&g_first_bad_actual, actual, memory_order_relaxed);
	}
}

static void* reader_thread(void* arg)
{
	const uint32_t id = (uint32_t)(uintptr_t)arg;
	uint32_t seen = 0;

	for (;;)
	{
		// Wait until the writer has flushed and published the next slot.
		pthread_barrier_wait(&g_barrier);

		const int phase = atomic_load_explicit(&g_phase, memory_order_acquire);
		if (phase == 2)
		{
			break;
		}

		if (phase == 1)
		{
			fn_t fn = atomic_load_explicit(&g_pub, memory_order_acquire);
			const uint32_t expected = atomic_load_explicit(&g_expected, memory_order_acquire);
			const uint32_t actual = fn ? fn() : 0;
			seen++;
			if (actual != expected)
			{
				record_mismatch(seen, expected, actual);
			}
		}

		// Tell the writer this reader is no longer executing the published slot.
		pthread_barrier_wait(&g_barrier);
	}

	atomic_store_explicit(&g_rounds_seen[id], seen, memory_order_release);
	return NULL;
}

static int run_rounds(uint32_t rounds, int barrier_only, uint32_t* out_mismatches)
{
	atomic_store(&g_pub, (fn_t)NULL);
	atomic_store(&g_expected, 0u);
	atomic_store(&g_mismatches, 0u);
	atomic_store(&g_phase, 0);

	pthread_t readers[k_readers];

	if (pthread_barrier_init(&g_barrier, NULL, k_readers + 1) != 0)
	{
		return -1;
	}

	for (uint32_t i = 0; i < k_readers; i++)
	{
		if (pthread_create(&readers[i], NULL, reader_thread, (void*)(uintptr_t)i) != 0)
		{
			return -1;
		}
	}

	for (uint32_t round = 1; round <= rounds; round++)
	{
		uint8_t* const slot = g_ring + (round % k_slot_count) * k_slot_size;
		const uint32_t expected = 0x1000u + round;

		// Readers are blocked at the publish barrier here, so nobody is executing while the
		// slot is rewritten.
		emit_movz_movk_ret(slot, expected);
		if (barrier_only)
		{
			dsb_isb_only();
		}
		else
		{
			flush_range(slot, k_slot_size);
		}

		atomic_store_explicit(&g_expected, expected, memory_order_release);
		atomic_store_explicit(&g_pub, (fn_t)slot, memory_order_release);
		atomic_store_explicit(&g_phase, 1, memory_order_release);

		// Release the readers to call the slot, then wait for all of them to finish.
		pthread_barrier_wait(&g_barrier);
		pthread_barrier_wait(&g_barrier);
	}

	atomic_store_explicit(&g_phase, 2, memory_order_release);
	pthread_barrier_wait(&g_barrier);

	for (uint32_t i = 0; i < k_readers; i++)
	{
		pthread_join(readers[i], NULL);
	}

	pthread_barrier_destroy(&g_barrier);
	*out_mismatches = atomic_load_explicit(&g_mismatches, memory_order_acquire);
	return 0;
}

int main(int argc, char** argv)
{
	uint32_t rounds = 256;

	if (argc > 1)
	{
		rounds = (uint32_t)strtoul(argv[1], NULL, 10);
		if (rounds == 0)
		{
			rounds = 1;
		}
	}

	g_code_size = 64 * 1024;
	g_code = mmap(NULL, g_code_size, PROT_READ | PROT_WRITE | PROT_EXEC, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (g_code == MAP_FAILED)
	{
		perror("mmap RWX");
		return 2;
	}

	g_ring = g_code + 4096;
	g_literal_slot = g_code + 2048;

	int failures = 0;

	// 1. Fresh function, flushed, same thread.
	emit_movz_movk_ret(g_code, 0x1234u);
	flush_range(g_code, k_slot_size);
	const uint32_t fresh = call_slot(g_code);
	if (fresh != 0x1234u)
	{
		printf("FAIL fresh_call expected=0x1234 actual=0x%x\n", fresh);
		failures++;
	}
	else
	{
		printf("PASS fresh_call value=0x%x\n", fresh);
	}

	// 2. In-place rewrite of the same function, flushed, same thread.
	emit_movz_movk_ret(g_code, 0x5678u);
	flush_range(g_code, k_slot_size);
	const uint32_t rewritten = call_slot(g_code);
	if (rewritten != 0x5678u)
	{
		printf("FAIL rewrite_call expected=0x5678 actual=0x%x\n", rewritten);
		failures++;
	}
	else
	{
		printf("PASS rewrite_call value=0x%x\n", rewritten);
	}

	// 3. Literal-only patch (the ubertrampoline branch-target pattern). The instruction words are
	// unchanged, so this checks the data read path only; reported for completeness.
	emit_ldr_literal_ret(g_literal_slot, 0xAAAu);
	flush_range(g_literal_slot, k_slot_size);
	const uint32_t lit0 = call_slot(g_literal_slot);
	uint32_t patched = 0xBBBu;
	memcpy(g_literal_slot + 8, &patched, 4);
	flush_range(g_literal_slot, k_slot_size);
	const uint32_t lit1 = call_slot(g_literal_slot);
	if (lit0 != 0xAAAu || lit1 != 0xBBBu)
	{
		printf("FAIL literal_patch first=0x%x second=0x%x\n", lit0, lit1);
		failures++;
	}
	else
	{
		printf("PASS literal_patch first=0x%x second=0x%x\n", lit0, lit1);
	}

	// 4. Cross-thread publication with real instruction-cache maintenance.
	uint32_t clear_mismatches = 0;
	if (run_rounds(rounds, 0, &clear_mismatches) != 0)
	{
		printf("FAIL pthread setup\n");
		return 2;
	}

	if (clear_mismatches != 0)
	{
		printf("FAIL publish_rounds rounds=%u readers=%u mismatches=%u first_round=%u expected=0x%x actual=0x%x\n",
			rounds, k_readers, clear_mismatches,
			atomic_load(&g_first_bad_round), atomic_load(&g_first_bad_expected), atomic_load(&g_first_bad_actual));
		failures++;
	}
	else
	{
		printf("PASS publish_rounds rounds=%u readers=%u mismatches=0 rounds_seen=%u,%u,%u,%u\n",
			rounds, k_readers,
			atomic_load(&g_rounds_seen[0]), atomic_load(&g_rounds_seen[1]),
			atomic_load(&g_rounds_seen[2]), atomic_load(&g_rounds_seen[3]));
	}

	// 5. Negative control: same publication pattern without cache maintenance. Informational:
	// whether stale instructions are observed depends on cache state (on translated emulators it
	// was measured stale; on some hardware the lines may already have been written back).
	// Run this last so the ring slots are certainly already populated and executed.
	uint32_t barrier_mismatches = 0;
	if (run_rounds(rounds, 1, &barrier_mismatches) != 0)
	{
		printf("FAIL pthread setup (negative control)\n");
		return 2;
	}

	printf("INFO negative_control barrier_only_rounds=%u readers=%u stale_observations=%u\n",
		rounds, k_readers, barrier_mismatches);

	munmap(g_code, g_code_size);

	printf("ICACHE_PROBE result=%s failures=%d\n", failures == 0 ? "PASS" : "FAIL", failures);
	return failures == 0 ? 0 : 1;
}
