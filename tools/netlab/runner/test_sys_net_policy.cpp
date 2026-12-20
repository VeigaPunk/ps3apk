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

	void test_low_port_bind_returns_eacces_without_remap()
	{
		// Privileged ports are never rewritten to an ephemeral host port. The
		// native bind error is returned to the guest; EACCES and Android's EPERM
		// policy both map to SYS_NET_EACCES.
		for (const u16 port : {u16{1}, u16{53}, u16{80}, u16{443}, u16{1023}})
		{
			CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_DGRAM, port) == port);
			CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_STREAM, port) == port);
		}

		CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_DGRAM, 1024) == 1024);
		CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_DGRAM, 3074) == 3074);
		CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_DGRAM, 0) == 0);

		const auto eacces = sys_net_policy::map_native_error(EACCES);
		CHECK(eacces && eacces->code == SYS_NET_EACCES);
		const auto eperm = sys_net_policy::map_native_error(EPERM);
		CHECK(eperm && eperm->code == SYS_NET_EACCES);

		// Historical UDP 3658 P2P reservation remains; TCP 3658 is untouched.
		CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_DGRAM, 3658) == 3659);
		CHECK(sys_net_policy::host_bind_port(SYS_NET_SOCK_STREAM, 3658) == 3658);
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
	test_low_port_bind_returns_eacces_without_remap();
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
