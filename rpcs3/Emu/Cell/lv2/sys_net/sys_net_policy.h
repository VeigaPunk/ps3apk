#pragma once

#include <array>
#include <cerrno>
#include <cstdint>
#include <optional>

#include "Emu/Cell/lv2/sys_net.h"

#ifdef _WIN32
#include <winsock2.h>
#endif

// Small, dependency-free policy decisions shared by sys_net and its standalone
// tests. Android divergences measured in R17 live here rather than in the
// socket call sites: EPERM from the DNS policy, unprivileged ports <1024, and
// non-routable IPv4 ranges treated as public while networking is disabled.
namespace sys_net_policy
{
	struct native_error_info
	{
		sys_net_error code;
		const char* name;
	};

	inline std::optional<native_error_info> map_native_error(int native_error)
	{
#ifdef _WIN32
#define SYS_NET_ERROR_CASE(error) \
	case WSA##error:              \
		return native_error_info{SYS_NET_##error, #error};
#else
#define SYS_NET_ERROR_CASE(error) \
	case error:                   \
		return native_error_info{SYS_NET_##error, #error};
#endif

		switch (native_error)
		{
#ifndef _WIN32
			SYS_NET_ERROR_CASE(ENOENT);
			SYS_NET_ERROR_CASE(ENOMEM);
			SYS_NET_ERROR_CASE(EBUSY);
			SYS_NET_ERROR_CASE(ENOSPC);
			SYS_NET_ERROR_CASE(EPIPE);
#endif
#ifndef _WIN32
			// Android's DNS policy returns EPERM for blocked UDP/53 payloads.
			// PS3 sys_net has no EPERM; EACCES is its permission error.
		case EPERM:
			return native_error_info{SYS_NET_EACCES, "EPERM"};
#endif
			SYS_NET_ERROR_CASE(EBADF);
			SYS_NET_ERROR_CASE(EACCES);
			SYS_NET_ERROR_CASE(EINVAL);
			SYS_NET_ERROR_CASE(EMFILE);
			SYS_NET_ERROR_CASE(EWOULDBLOCK);
			SYS_NET_ERROR_CASE(EINPROGRESS);
			SYS_NET_ERROR_CASE(EALREADY);
			SYS_NET_ERROR_CASE(EDESTADDRREQ);
			SYS_NET_ERROR_CASE(EMSGSIZE);
			SYS_NET_ERROR_CASE(EPROTOTYPE);
			SYS_NET_ERROR_CASE(ENOPROTOOPT);
			SYS_NET_ERROR_CASE(EPROTONOSUPPORT);
			SYS_NET_ERROR_CASE(EOPNOTSUPP);
			SYS_NET_ERROR_CASE(EPFNOSUPPORT);
			SYS_NET_ERROR_CASE(EAFNOSUPPORT);
			SYS_NET_ERROR_CASE(EADDRINUSE);
			SYS_NET_ERROR_CASE(EADDRNOTAVAIL);
			SYS_NET_ERROR_CASE(ENETDOWN);
			SYS_NET_ERROR_CASE(ENETUNREACH);
			SYS_NET_ERROR_CASE(ECONNABORTED);
			SYS_NET_ERROR_CASE(ECONNRESET);
			SYS_NET_ERROR_CASE(ENOBUFS);
			SYS_NET_ERROR_CASE(EISCONN);
			SYS_NET_ERROR_CASE(ENOTCONN);
			SYS_NET_ERROR_CASE(ESHUTDOWN);
			SYS_NET_ERROR_CASE(ETOOMANYREFS);
			SYS_NET_ERROR_CASE(ETIMEDOUT);
			SYS_NET_ERROR_CASE(ECONNREFUSED);
			SYS_NET_ERROR_CASE(EHOSTDOWN);
			SYS_NET_ERROR_CASE(EHOSTUNREACH);
#ifdef _WIN32
		case WSAENETRESET:
			return native_error_info{SYS_NET_ECONNRESET, "WSAENETRESET"};
#endif
		default:
			return std::nullopt;
		}
#undef SYS_NET_ERROR_CASE
	}

	struct bind_port_plan
	{
		u16 host_port;
		bool remapped;
	};

	// A guest port of 0 means "pick one", so it stays 0 and is never remapped.
	// UDP 3658 is reserved by RPCS3's P2P socket and has always been bound as 3659
	// on the host. Ports below 1024 are retried on an ephemeral host port only
	// after the host refuses the original bind with EACCES/EPERM.
	constexpr bool is_supported_socket_family(lv2_socket_family family)
	{
		return family == SYS_NET_AF_INET;
	}

	constexpr bool can_remap_privileged_port(u16 guest_port)
	{
		return guest_port > 0 && guest_port < 1024;
	}

	constexpr bind_port_plan plan_bind_port(lv2_socket_type type, u16 guest_port, bool privileged_fallback = false)
	{
		if (privileged_fallback)
		{
			return can_remap_privileged_port(guest_port) ? bind_port_plan{0, true} : bind_port_plan{guest_port, false};
		}

		if (type == SYS_NET_SOCK_DGRAM && guest_port == 3658)
		{
			return {3659, true};
		}

		return {guest_port, false};
	}

	constexpr u16 guest_sockname_port(u16 guest_port, u16 host_port, bool remapped)
	{
		return remapped ? guest_port : host_port;
	}

	// A fabricated DNS reply is larger than the guest query. recvfrom must copy
	// at most the guest's buffer and report the copied size instead of asserting.
	constexpr usz truncate_datagram_size(usz datagram_size, usz buffer_size)
	{
		return datagram_size < buffer_size ? datagram_size : buffer_size;
	}

	// Netmask/ranges include RFC1918, CGNAT (100.64/10), link-local (169.254/16),
	// benchmark/VPN (198.18/15), documentation/test networks and multicast/reserved.
	// Guest egress gating treats all of them as non-public while Internet is off.
	inline bool is_public_ipv4(const std::array<u8, 4>& ip)
	{
		if (ip[0] == 0 || ip[0] == 10 || ip[0] == 127)
		{
			return false;
		}

		if (ip[0] == 100 && (ip[1] & 0xC0) == 64)
		{
			return false;
		}

		if (ip[0] == 169 && ip[1] == 254)
		{
			return false;
		}

		if (ip[0] == 172 && ip[1] >= 16 && ip[1] <= 31)
		{
			return false;
		}

		if (ip[0] == 192 && ip[1] == 168)
		{
			return false;
		}

		if (ip[0] == 192 && ip[1] == 0 && (ip[2] == 0 || ip[2] == 2))
		{
			return false;
		}

		if (ip[0] == 198 && (ip[1] == 18 || ip[1] == 19 || (ip[1] == 51 && ip[2] == 100)))
		{
			return false;
		}

		if (ip[0] == 203 && ip[1] == 0 && ip[2] == 113)
		{
			return false;
		}

		if (ip[0] >= 224)
		{
			return false;
		}

		return true;
	}
} // namespace sys_net_policy
