// Standalone deterministic tests for the pure sys_net Android policy helpers.
// Build: g++ -std=c++20 -Wall -Wextra -I rpcs3 -I .
//        tools/netlab/runner/test_sys_net_policy.cpp -o <scratch>/test_sys_net_policy

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <string>

#include "Emu/Cell/lv2/sys_net/sys_net_policy.h"

namespace
{
	int failures = 0;

	void check(bool condition, const char* expression, int line)
	{
		if (!condition)
		{
			std::fprintf(stderr, "FAIL line %d: %s\n", line, expression);
			++failures;
		}
	}

#define CHECK(expression) check((expression), #expression, __LINE__)

	void test_error_mapping()
	{
		const auto eperm = sys_net_policy::map_native_error(EPERM);
		CHECK(eperm.has_value());
		CHECK(eperm && eperm->code == SYS_NET_EACCES);
		CHECK(eperm && std::string(eperm->name) == "EPERM");

		const auto eacces = sys_net_policy::map_native_error(EACCES);
		CHECK(eacces && eacces->code == SYS_NET_EACCES);

		const auto econnrefused = sys_net_policy::map_native_error(ECONNREFUSED);
		CHECK(econnrefused && econnrefused->code == SYS_NET_ECONNREFUSED);

		const auto enoprotoopt = sys_net_policy::map_native_error(ENOPROTOOPT);
		CHECK(enoprotoopt && enoprotoopt->code == SYS_NET_ENOPROTOOPT);

		// Unknown errors must remain unknown so convert_error() still throws.
		CHECK(!sys_net_policy::map_native_error(9999).has_value());
	}

	void test_socket_family_policy()
	{
		CHECK(sys_net_policy::is_supported_socket_family(SYS_NET_AF_INET));
		// R17: AF_INET6/AF_UNSPEC used to continue and hit an ensure later; reject
		// deterministically up front instead.
		CHECK(!sys_net_policy::is_supported_socket_family(SYS_NET_AF_INET6));
		CHECK(!sys_net_policy::is_supported_socket_family(SYS_NET_AF_UNSPEC));
	}

	void test_bind_port_plan()
	{
		// P2P reserves UDP 3658 internally; guest-visible port stays 3658.
		const auto p2p = sys_net_policy::plan_bind_port(SYS_NET_SOCK_DGRAM, 3658);
		CHECK(p2p.host_port == 3659);
		CHECK(p2p.remapped);
		CHECK(sys_net_policy::guest_sockname_port(3658, p2p.host_port, p2p.remapped) == 3658);

		// TCP 3658 is not the P2P reservation.
		const auto tcp3658 = sys_net_policy::plan_bind_port(SYS_NET_SOCK_STREAM, 3658);
		CHECK(tcp3658.host_port == 3658);
		CHECK(!tcp3658.remapped);

		// Normal unprivileged ports bind as requested.
		const auto normal = sys_net_policy::plan_bind_port(SYS_NET_SOCK_DGRAM, 3074);
		CHECK(normal.host_port == 3074);
		CHECK(!normal.remapped);

		// Port 0 means "pick one" and is never remapped as privileged.
		const auto ephemeral = sys_net_policy::plan_bind_port(SYS_NET_SOCK_DGRAM, 0);
		CHECK(ephemeral.host_port == 0);
		CHECK(!ephemeral.remapped);
		CHECK(!sys_net_policy::can_remap_privileged_port(0));

		CHECK(sys_net_policy::can_remap_privileged_port(1));
		CHECK(sys_net_policy::can_remap_privileged_port(53));
		CHECK(sys_net_policy::can_remap_privileged_port(1023));
		CHECK(!sys_net_policy::can_remap_privileged_port(1024));

		// First attempt uses guest port (failed with EACCES on Android); retry uses
		// an ephemeral host port while getsockname() still reports 53.
		const auto first = sys_net_policy::plan_bind_port(SYS_NET_SOCK_DGRAM, 53);
		CHECK(first.host_port == 53);
		CHECK(!first.remapped);

		const auto retry = sys_net_policy::plan_bind_port(SYS_NET_SOCK_DGRAM, 53, true);
		CHECK(retry.host_port == 0);
		CHECK(retry.remapped);
		CHECK(sys_net_policy::guest_sockname_port(53, 41000, retry.remapped) == 53);

		// The fallback never rewrites an already-unprivileged port.
		const auto retry_normal = sys_net_policy::plan_bind_port(SYS_NET_SOCK_DGRAM, 3074, true);
		CHECK(retry_normal.host_port == 3074);
		CHECK(!retry_normal.remapped);
	}

	void test_dns_truncation()
	{
		// Query length 29, fabricated A reply 45, small guest buffer 32.
		CHECK(sys_net_policy::truncate_datagram_size(45, 32) == 32);
		CHECK(sys_net_policy::truncate_datagram_size(45, 512) == 45);
		CHECK(sys_net_policy::truncate_datagram_size(45, 45) == 45);
		CHECK(sys_net_policy::truncate_datagram_size(45, 1) == 1);
	}

	void test_ip_public_policy()
	{
		CHECK(sys_net_policy::is_public_ipv4({8, 8, 8, 8}));
		CHECK(sys_net_policy::is_public_ipv4({185, 34, 107, 28}));
		CHECK(sys_net_policy::is_public_ipv4({100, 128, 0, 1}));

		CHECK(!sys_net_policy::is_public_ipv4({10, 0, 2, 2}));
		CHECK(!sys_net_policy::is_public_ipv4({127, 0, 0, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({172, 16, 0, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({172, 31, 255, 254}));
		CHECK(sys_net_policy::is_public_ipv4({172, 32, 0, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({192, 168, 1, 1}));

		// R17 measured: CGNAT, link-local and benchmark/VPN ranges were treated as
		// public and rejected as EADDRNOTAVAIL while Internet was disabled.
		CHECK(!sys_net_policy::is_public_ipv4({100, 64, 0, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({100, 127, 255, 254}));
		CHECK(!sys_net_policy::is_public_ipv4({169, 254, 1, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({198, 18, 0, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({198, 19, 255, 254}));
		CHECK(!sys_net_policy::is_public_ipv4({0, 0, 0, 0}));
		CHECK(!sys_net_policy::is_public_ipv4({224, 0, 0, 1}));
		CHECK(!sys_net_policy::is_public_ipv4({255, 255, 255, 255}));
	}
} // namespace

int main()
{
	test_error_mapping();
	test_socket_family_policy();
	test_bind_port_plan();
	test_dns_truncation();
	test_ip_public_policy();

	if (failures)
	{
		std::fprintf(stderr, "sys_net policy tests: %d failure(s)\n", failures);
		return 1;
	}

	std::printf("sys_net policy tests: OK (5 groups)\n");
	return 0;
}
