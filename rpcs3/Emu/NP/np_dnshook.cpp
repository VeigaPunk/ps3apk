#include "stdafx.h"
#include "Emu/NP/np_dnshook.h"

#include "Emu/system_config.h"
#include "Utilities/StrUtil.h"
#include "util/logs.hpp"

#include <cstring>

#ifdef _WIN32
#include <WS2tcpip.h>
#else
#ifdef __clang__
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wold-style-cast"
#endif
#include <sys/socket.h>
#include <arpa/inet.h>
#ifdef __clang__
#pragma GCC diagnostic pop
#endif
#endif

LOG_CHANNEL(dnshook_log, "DnsHook");

namespace np
{
	dnshook::dnshook()
	{
		// Init switch map for dns
		const std::string swap_list = g_cfg.net.swap_list.to_string();
		const auto swaps = fmt::split_sv(swap_list, {"&&"});
		for (usz i = 0; i < swaps.size(); i++)
		{
			auto host_and_ip = fmt::split(swaps[i], {"="});
			if (host_and_ip.size() != 2)
			{
				dnshook_log.error("Pattern <%s> contains none or more than one '='", swaps[i]);
				continue;
			}

			in_addr conv{};
			if (!inet_pton(AF_INET, host_and_ip[1].c_str(), &conv))
			{
				dnshook_log.error("IP(%s) provided for %s in the switch list is invalid!", host_and_ip[1], host_and_ip[0]);
			}
			else
			{
				dnshook_protocol::swap_entry entry;
				entry.pattern = std::move(host_and_ip[0]);
				std::memcpy(entry.ipv4.data(), &conv.s_addr, entry.ipv4.size());
				m_redirs.push_back(std::move(entry));
			}
		}
	}

	void dnshook::add_dns_spy(u32 sock)
	{
		std::lock_guard lock(mutex);
		m_dns_spylist.emplace(std::make_pair(sock, std::queue<std::vector<u8>>()));
	}

	void dnshook::remove_dns_spy(u32 sock)
	{
		std::lock_guard lock(mutex);
		m_dns_spylist.erase(sock);
	}

	bool dnshook::is_dns(u32 sock)
	{
		std::lock_guard lock(mutex);
		return m_dns_spylist.contains(sock);
	}

	bool dnshook::is_dns_queue(u32 sock)
	{
		std::lock_guard lock(mutex);
		return !::at32(m_dns_spylist, sock).empty();
	}

	std::vector<u8> dnshook::get_dns_packet(u32 sock)
	{
		std::lock_guard lock(mutex);
		auto ret_vec = std::move(::at32(m_dns_spylist, sock).front());
		::at32(m_dns_spylist, sock).pop();

		return ret_vec;
	}

	s32 dnshook::analyze_dns_packet(s32 s, const u8* buf, u32 len)
	{
		std::lock_guard lock(mutex);

		if (!buf || len < dnshook_protocol::dns_header_size)
			return -1;

		dnshook_log.trace("DNS REQUEST:\n%s", fmt::buf_to_hexstring(buf, len));

		const auto query = dnshook_protocol::parse_dns_a_query(buf, len);
		if (!query)
			return -1;

		dnshook_log.warning("DNS query for %s", query->hostname);

		const auto match = dnshook_protocol::find_swap_ip(query->hostname, m_redirs);
		if (!match)
			return -1;

		std::vector<u8> fake = dnshook_protocol::build_dns_a_response(*query, match->ipv4);
		dnshook_log.trace("Matched '%s' to pattern '%s'", query->hostname, match->pattern);
		dnshook_log.warning("Solving %s to %d.%d.%d.%d", query->hostname, match->ipv4[0], match->ipv4[1], match->ipv4[2], match->ipv4[3]);

		m_dns_spylist[s].push(std::move(fake));
		return static_cast<s32>(len);
	}
} // namespace np
