// Host unit test for rpcs3/Emu/Cell/SPUCompileClaim.h.
// No engine dependencies: the claim protocol is exercised through a small mutex +
// condition_variable adapter matching the Atomic/Timeout interface.

#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <set>
#include <thread>
#include <vector>

#include <Emu/Cell/SPUCompileClaim.h>

using test_timeout = std::chrono::milliseconds;

// Adapter matching the interface used by spu_compile_claim: load(),
// compare_and_swap(old, new) returning the previous value, release(v),
// notify_all() and wait(old, timeout).
class test_atomic
{
public:
	std::uint32_t load() const
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		return m_state;
	}

	std::uint32_t compare_and_swap(std::uint32_t old_value, std::uint32_t new_value)
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		const std::uint32_t previous = m_state;
		if (previous == old_value)
		{
			m_state = new_value;
		}
		return previous;
	}

	void release(std::uint32_t value)
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		m_state = value;
	}

	void notify_all()
	{
		m_cv.notify_all();
	}

	void wait(std::uint32_t old_value, test_timeout timeout)
	{
		{
			std::lock_guard<std::mutex> lock(m_waiters_mutex);
			m_waiters.insert(std::this_thread::get_id());
		}

		std::unique_lock<std::mutex> lock(m_mutex);
		m_cv.wait_for(lock, timeout, [this, old_value] { return m_state != old_value; });
	}

	// Number of distinct threads that have entered wait() at least once. Once a
	// thread has waited, its claim() call can only leave with complete or failed.
	std::size_t distinct_waiters() const
	{
		std::lock_guard<std::mutex> lock(m_waiters_mutex);
		return m_waiters.size();
	}

private:
	mutable std::mutex m_mutex;
	std::condition_variable m_cv;
	std::uint32_t m_state = spu_compile_claim_state::unclaimed;

	mutable std::mutex m_waiters_mutex;
	std::set<std::thread::id> m_waiters;
};

using claim_t = spu_compile_claim<test_atomic, test_timeout>;
using outcome_t = claim_t::outcome;

template <typename Predicate>
static bool wait_until(Predicate predicate, std::chrono::milliseconds limit = std::chrono::milliseconds(2000))
{
	const auto deadline = std::chrono::steady_clock::now() + limit;
	while (!predicate())
	{
		if (std::chrono::steady_clock::now() >= deadline)
		{
			return false;
		}
		std::this_thread::sleep_for(std::chrono::milliseconds(1));
	}
	return true;
}

static void test_claim_complete_cycle()
{
	test_atomic state;
	claim_t claim(state, test_timeout(200));

	assert(state.load() == spu_compile_claim_state::unclaimed);
	assert(claim.claim() == outcome_t::claimed);
	assert(state.load() == spu_compile_claim_state::compiling);

	claim.complete();
	assert(state.load() == spu_compile_claim_state::complete);

	// A fresh caller observes completion without modifying the state.
	claim_t later(state, test_timeout(200));
	assert(later.claim() == outcome_t::complete);
	assert(state.load() == spu_compile_claim_state::complete);
}

static void test_fail_transition_and_no_clobber()
{
	test_atomic state;
	claim_t first(state, test_timeout(200));
	assert(first.claim() == outcome_t::claimed);
	assert(state.load() == spu_compile_claim_state::compiling);

	// fail() transitions compiling (1) -> failed (3) and returns true.
	assert(first.fail());
	assert(state.load() == spu_compile_claim_state::failed);

	// A repeated fail() cannot transition failed -> failed.
	assert(!first.fail());
	assert(state.load() == spu_compile_claim_state::failed);

	// fail() must not clobber a completed item (state 2).
	test_atomic completed;
	claim_t owner(completed, test_timeout(200));
	assert(owner.claim() == outcome_t::claimed);
	owner.complete();
	assert(completed.load() == spu_compile_claim_state::complete);

	assert(!owner.fail());
	assert(completed.load() == spu_compile_claim_state::complete);
}

static void test_retry_after_failure()
{
	test_atomic state;
	claim_t first(state, test_timeout(200));
	assert(first.claim() == outcome_t::claimed);
	assert(first.fail());
	assert(state.load() == spu_compile_claim_state::failed);

	// Regression: a fresh caller arriving at failed state may claim it (CAS 3 -> 1).
	// Before the fix state 3 was permanently unclaimable, so ARM64 retries after a
	// TBL2/FMA compile failure always failed.
	claim_t retry(state, test_timeout(200));
	assert(retry.claim() == outcome_t::claimed);
	assert(state.load() == spu_compile_claim_state::compiling);

	// A new claim() call on an already-used object also retries: `waited` is local
	// to each claim() invocation.
	assert(retry.fail());
	assert(state.load() == spu_compile_claim_state::failed);
	assert(retry.claim() == outcome_t::claimed);
	assert(state.load() == spu_compile_claim_state::compiling);

	retry.complete();
	assert(state.load() == spu_compile_claim_state::complete);
	assert(first.claim() == outcome_t::complete);
	assert(retry.claim() == outcome_t::complete);
}

static void test_concurrent_claim()
{
	constexpr int kThreads = 8;

	test_atomic state;
	std::array<int, kThreads> outcomes{};
	std::atomic<int> ready{0};

	std::vector<std::thread> threads;
	threads.reserve(kThreads);

	for (int i = 0; i < kThreads; ++i)
	{
		threads.emplace_back([&, i] {
			ready.fetch_add(1, std::memory_order_acq_rel);
			while (ready.load(std::memory_order_acquire) < kThreads)
			{
				std::this_thread::yield();
			}

			claim_t claim(state, test_timeout(200));
			const outcome_t result = claim.claim();
			if (result == outcome_t::claimed)
			{
				// Hold ownership until all other callers are parked in wait(), so
				// completion deterministically exercises notify_all().
				assert(wait_until([&] { return state.distinct_waiters() >= static_cast<std::size_t>(kThreads - 1); }));
				claim.complete();
			}

			outcomes[static_cast<std::size_t>(i)] = static_cast<int>(result);
		});
	}

	for (std::thread& thread : threads)
	{
		thread.join();
	}

	int claimed = 0;
	int complete = 0;
	int failed = 0;
	for (int result : outcomes)
	{
		if (result == static_cast<int>(outcome_t::claimed))
		{
			++claimed;
		}
		else if (result == static_cast<int>(outcome_t::complete))
		{
			++complete;
		}
		else if (result == static_cast<int>(outcome_t::failed))
		{
			++failed;
		}
		else
		{
			assert(false);
		}
	}

	assert(claimed == 1);
	assert(complete == kThreads - 1);
	assert(failed == 0);
	assert(state.load() == spu_compile_claim_state::complete);
}

static void test_waiter_sees_failed()
{
	test_atomic state;
	claim_t owner(state, test_timeout(200));
	assert(owner.claim() == outcome_t::claimed);

	std::atomic<bool> waiter_started{false};
	std::atomic<bool> waiter_done{false};
	outcome_t waiter_result = outcome_t::complete;

	std::thread waiter([&] {
		claim_t claim(state, test_timeout(200));
		waiter_started.store(true, std::memory_order_release);
		waiter_result = claim.claim();
		waiter_done.store(true, std::memory_order_release);
	});

	assert(wait_until([&] { return waiter_started.load(std::memory_order_acquire); }));
	assert(wait_until([&] { return state.distinct_waiters() >= 1; }));

	// The waiter blocks while the owner is still compiling.
	std::this_thread::sleep_for(std::chrono::milliseconds(5));
	assert(!waiter_done.load(std::memory_order_acquire));

	// Failure wakes the waiter, which must return failed instead of retrying or hanging.
	assert(owner.fail());
	assert(state.load() == spu_compile_claim_state::failed);

	waiter.join();
	assert(waiter_done.load(std::memory_order_acquire));
	assert(waiter_result == outcome_t::failed);
	assert(state.load() == spu_compile_claim_state::failed);

	// Only a fresh explicit entry may claim the failed item again.
	claim_t retry(state, test_timeout(200));
	assert(retry.claim() == outcome_t::claimed);
	assert(state.load() == spu_compile_claim_state::compiling);
	retry.complete();
	assert(state.load() == spu_compile_claim_state::complete);
}

static void test_stress_rounds()
{
	constexpr int kThreads = 8;
	constexpr int kRounds = 120;

	for (int round = 0; round < kRounds; ++round)
	{
		test_atomic state;

		if ((round & 1) == 0)
		{
			// Even rounds: N concurrent claimers, one owner completes.
			std::array<int, kThreads> outcomes{};
			std::atomic<int> ready{0};

			std::vector<std::thread> threads;
			threads.reserve(kThreads);

			for (int i = 0; i < kThreads; ++i)
			{
				threads.emplace_back([&, i] {
					ready.fetch_add(1, std::memory_order_acq_rel);
					while (ready.load(std::memory_order_acquire) < kThreads)
					{
						std::this_thread::yield();
					}

					claim_t claim(state, test_timeout(200));
					const outcome_t result = claim.claim();
					if (result == outcome_t::claimed)
					{
						const bool all_waiting = wait_until([&] {
							return state.distinct_waiters() >= static_cast<std::size_t>(kThreads - 1);
						});
						assert(all_waiting);
						claim.complete();
					}

					outcomes[static_cast<std::size_t>(i)] = static_cast<int>(result);
				});
			}

			for (std::thread& thread : threads)
			{
				thread.join();
			}

			int claimed = 0;
			int complete = 0;
			for (int result : outcomes)
			{
				if (result == static_cast<int>(outcome_t::claimed))
				{
					++claimed;
				}
				else if (result == static_cast<int>(outcome_t::complete))
				{
					++complete;
				}
				else
				{
					assert(false);
				}
			}

			assert(claimed == 1);
			assert(complete == kThreads - 1);
			assert(state.load() == spu_compile_claim_state::complete);

			claim_t late(state, test_timeout(200));
			assert(late.claim() == outcome_t::complete);
		}
		else
		{
			// Odd rounds: owner fails while N-1 waiters are blocked; waiters leave with
			// failed; then an explicit new entry retries (3 -> 1), fails once more, and
			// finally completes.
			claim_t owner(state, test_timeout(200));
			assert(owner.claim() == outcome_t::claimed);

			constexpr int kWaiters = kThreads - 1;
			std::array<int, kWaiters> outcomes{};
			std::atomic<int> started{0};

			std::vector<std::thread> waiters;
			waiters.reserve(kWaiters);

			for (int i = 0; i < kWaiters; ++i)
			{
				waiters.emplace_back([&, i] {
					started.fetch_add(1, std::memory_order_acq_rel);
					claim_t claim(state, test_timeout(200));
					outcomes[static_cast<std::size_t>(i)] = static_cast<int>(claim.claim());
				});
			}

			const bool all_waiting = wait_until([&] {
				return started.load(std::memory_order_acquire) == kWaiters &&
					state.distinct_waiters() >= static_cast<std::size_t>(kWaiters);
			});
			assert(all_waiting);

			assert(owner.fail());

			for (std::thread& thread : waiters)
			{
				thread.join();
			}

			for (int result : outcomes)
			{
				assert(result == static_cast<int>(outcome_t::failed));
			}
			assert(state.load() == spu_compile_claim_state::failed);

			claim_t retry(state, test_timeout(200));
			assert(retry.claim() == outcome_t::claimed);
			assert(state.load() == spu_compile_claim_state::compiling);

			assert(retry.fail());
			assert(state.load() == spu_compile_claim_state::failed);

			assert(retry.claim() == outcome_t::claimed);
			assert(state.load() == spu_compile_claim_state::compiling);

			retry.complete();
			assert(state.load() == spu_compile_claim_state::complete);

			claim_t late(state, test_timeout(200));
			assert(late.claim() == outcome_t::complete);
		}
	}
}

int main()
{
	test_claim_complete_cycle();
	test_fail_transition_and_no_clobber();
	test_retry_after_failure();
	test_concurrent_claim();
	test_waiter_sees_failed();
	test_stress_rounds();
	std::puts("PASS test_spu_compile_claim");
	return 0;
}
