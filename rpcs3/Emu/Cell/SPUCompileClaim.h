#pragma once

#include <cstdint>

// Ownership protocol for compiling one spu_item's LLVM program.
//
// State word values (spu_item::llvm_compile_state):
//   0 = never claimed
//   1 = compiling (at most one owner)
//   2 = complete; `compiled` is published (or null when the owner reported no code)
//   3 = the last attempt failed (or the owner left without completing)
//
// A failed attempt must not be terminal for the item: the ARM64 recompiler retries the same
// program without TBL2/TBX2 and then without strict FMA, through a fresh compiler instance,
// and a later call may also arrive after an out-of-memory or transient LLVM failure. State 3
// therefore marks the attempt as over (so late waiters can leave instead of sleeping on a
// publication that will never come) while still allowing a new entry to claim the item.
//
// The engine passes atomic_t<u32> and atomic_wait_timeout; tests pass a matching adapter. The
// protocol itself has no engine dependencies so it can be exercised directly under contention.
namespace spu_compile_claim_state
{
	constexpr std::uint32_t unclaimed = 0;
	constexpr std::uint32_t compiling = 1;
	constexpr std::uint32_t complete = 2;
	constexpr std::uint32_t failed = 3;
}

template <typename Atomic, typename Timeout>
class spu_compile_claim
{
public:
	enum class outcome
	{
		// The caller now owns the compilation and must call complete() or fail() on every exit.
		claimed,
		// Another caller completed the item; its `compiled` pointer is published.
		complete,
		// The owner of the attempt this caller waited on failed. Do not spin here.
		failed,
	};

	spu_compile_claim(Atomic& state, Timeout timeout) noexcept
		: m_state(state)
		, m_timeout(timeout)
	{
	}

	outcome claim()
	{
		// `waited` distinguishes a retry arriving at an item whose previous attempt already
		// failed from a waiter that was asleep during that attempt. An explicit retry may
		// claim state 3; a waiter must leave, otherwise N concurrent callers would each
		// recompile a deterministically failing program in a ring.
		bool waited = false;

		for (;;)
		{
			const std::uint32_t state = m_state.load();

			if (state == spu_compile_claim_state::complete)
			{
				return outcome::complete;
			}

			if (state == spu_compile_claim_state::unclaimed ||
				(state == spu_compile_claim_state::failed && !waited))
			{
				if (m_state.compare_and_swap(state, spu_compile_claim_state::compiling) == state)
				{
					return outcome::claimed;
				}

				continue;
			}

			if (state == spu_compile_claim_state::failed)
			{
				return outcome::failed;
			}

			// Another thread owns the compilation. The bounded wait covers a missed
			// notification if a failure transition happens between the state load and sleep.
			waited = true;
			m_state.wait(spu_compile_claim_state::compiling, m_timeout);
		}
	}

	void complete() noexcept
	{
		m_state.release(spu_compile_claim_state::complete);
		m_state.notify_all();
	}

	// Returns true when this call changed the state from compiling to failed. A caller that
	// already completed (state 2) must not be clobbered.
	bool fail() noexcept
	{
		if (m_state.compare_and_swap(spu_compile_claim_state::compiling, spu_compile_claim_state::failed) != spu_compile_claim_state::compiling)
		{
			return false;
		}

		m_state.notify_all();
		return true;
	}

private:
	Atomic& m_state;
	Timeout m_timeout;
};
