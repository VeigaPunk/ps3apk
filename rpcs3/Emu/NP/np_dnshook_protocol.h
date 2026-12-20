#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace np::dnshook_protocol
{
	inline constexpr std::size_t dns_header_size = 12;
	inline constexpr std::size_t dns_max_name_wire_size = 255;
	inline constexpr std::uint16_t dns_qtype_a = 1;
	inline constexpr std::uint16_t dns_qclass_in = 1;

	struct swap_entry
	{
		std::string pattern;
		std::array<std::uint8_t, 4> ipv4{};
	};

	struct swap_match
	{
		std::string pattern;
		std::array<std::uint8_t, 4> ipv4{};
	};

	struct parsed_dns_query
	{
		std::array<std::uint8_t, dns_header_size> header{};
		std::string hostname;
		std::vector<std::uint8_t> question;
	};

	inline std::uint16_t read_u16_be(const std::uint8_t* data) noexcept
	{
		return static_cast<std::uint16_t>((static_cast<std::uint16_t>(data[0]) << 8) | data[1]);
	}

	// Skip one possibly compressed DNS name, validating label/pointer bounds and
	// rejecting forward/looping pointers. On success `offset` points past the
	// name as encoded in the message (i.e. past the first pointer, if present).
	inline bool skip_dns_name(const std::uint8_t* data, std::size_t len, std::size_t& offset)
	{
		if (!data || offset >= len)
		{
			return false;
		}

		std::size_t cursor = offset;
		std::size_t end_offset = 0;
		std::vector<std::size_t> pointer_positions;
		std::size_t steps = 0;

		while (true)
		{
			if (cursor >= len || ++steps > 512)
			{
				return false;
			}

			const std::uint8_t label = data[cursor];

			if (label == 0)
			{
				++cursor;
				offset = end_offset ? end_offset : cursor;
				return true;
			}

			if ((label & 0xC0) == 0xC0)
			{
				if (len - cursor < 2)
				{
					return false;
				}

				if (!end_offset)
				{
					end_offset = cursor + 2;
				}

				const std::size_t target = (static_cast<std::size_t>(label & 0x3F) << 8) | data[cursor + 1];

				if (target < dns_header_size || target >= len || target >= cursor)
				{
					return false;
				}

				if (std::find(pointer_positions.begin(), pointer_positions.end(), cursor) != pointer_positions.end() || pointer_positions.size() >= 16)
				{
					return false;
				}

				pointer_positions.push_back(cursor);
				cursor = target;
				continue;
			}

			if ((label & 0xC0) != 0)
			{
				return false;
			}

			const std::size_t label_size = label;
			++cursor;

			if (label_size > len - cursor)
			{
				return false;
			}

			cursor += label_size;
		}
	}

	// Strictly parse one non-truncated A/IN query. Additional records are
	// validated (bounds and compression-pointer safe) so real resolvers' EDNS
	// OPT queries still reach IP-swap interception; answer/authority must be empty.
	inline std::optional<parsed_dns_query> parse_dns_a_query(const std::uint8_t* data, std::size_t len)
	{
		if (!data || len < dns_header_size)
		{
			return std::nullopt;
		}

		const bool qr = (data[2] & 0x80) != 0;
		const bool tc = (data[2] & 0x02) != 0;
		const std::uint16_t qd_count = read_u16_be(data + 4);
		const std::uint16_t an_count = read_u16_be(data + 6);
		const std::uint16_t ns_count = read_u16_be(data + 8);
		const std::uint16_t ar_count = read_u16_be(data + 10);

		if (qr || tc || qd_count != 1 || an_count != 0 || ns_count != 0)
		{
			return std::nullopt;
		}

		std::size_t offset = dns_header_size;
		std::size_t name_wire_size = 0;
		std::string hostname;
		bool terminated = false;

		while (offset < len)
		{
			const std::uint8_t label_size = data[offset++];
			++name_wire_size;

			if (name_wire_size > dns_max_name_wire_size)
			{
				return std::nullopt;
			}

			if (label_size == 0)
			{
				terminated = true;
				break;
			}

			// DNS labels are at most 63 bytes; 0xC0 compression pointers and other high-bit lengths are invalid here.
			if (label_size > 63)
			{
				return std::nullopt;
			}

			if (label_size > len - offset)
			{
				return std::nullopt;
			}

			// Reserve one byte for the terminating root label.
			if (name_wire_size + label_size + 1 > dns_max_name_wire_size)
			{
				return std::nullopt;
			}

			if (!hostname.empty())
			{
				hostname.push_back('.');
			}

			hostname.append(reinterpret_cast<const char*>(data + offset), label_size);
			offset += label_size;
			name_wire_size += label_size;
		}

		if (!terminated)
		{
			return std::nullopt;
		}

		// QTYPE and QCLASS must both fit completely after the terminating root label.
		if (len - offset < 4)
		{
			return std::nullopt;
		}

		if (read_u16_be(data + offset) != dns_qtype_a || read_u16_be(data + offset + 2) != dns_qclass_in)
		{
			return std::nullopt;
		}

		offset += 4;
		const std::size_t question_end = offset;

		// Optional additional records (e.g. EDNS OPT): every RR must be complete
		// and accounted for; no unparsed trailing bytes are allowed.
		if (ar_count > (len - offset) / 11)
		{
			return std::nullopt;
		}

		for (std::uint16_t index = 0; index < ar_count; ++index)
		{
			if (!skip_dns_name(data, len, offset) || len - offset < 10)
			{
				return std::nullopt;
			}

			const std::uint16_t rd_length = read_u16_be(data + offset + 8);
			offset += 10;

			if (rd_length > len - offset)
			{
				return std::nullopt;
			}

			offset += rd_length;
		}

		if (offset != len)
		{
			return std::nullopt;
		}

		parsed_dns_query query;
		std::copy_n(data, dns_header_size, query.header.begin());
		query.hostname = std::move(hostname);
		query.question.assign(data + dns_header_size, data + question_end);
		return query;
	}

	// Preserves the dnshook swap-list semantics: dots and all non-'*' bytes are
	// literal, '*' matches any run (including empty), and ASCII case is ignored.
	// This avoids std::regex because RPCS3 builds with exceptions disabled.
	inline bool matches_swap_pattern(std::string_view hostname, std::string_view pattern) noexcept
	{
		auto lower = [](char c) noexcept
		{
			return c >= 'A' && c <= 'Z' ? static_cast<char>(c + ('a' - 'A')) : c;
		};

		std::size_t host_pos = 0;
		std::size_t pattern_pos = 0;
		std::size_t star_pos = std::string_view::npos;
		std::size_t star_match = 0;

		while (host_pos < hostname.size())
		{
			if (pattern_pos < pattern.size() && pattern[pattern_pos] == '*')
			{
				star_pos = pattern_pos++;
				star_match = host_pos;
			}
			else if (pattern_pos < pattern.size() && lower(hostname[host_pos]) == lower(pattern[pattern_pos]))
			{
				++host_pos;
				++pattern_pos;
			}
			else if (star_pos != std::string_view::npos)
			{
				pattern_pos = star_pos + 1;
				host_pos = ++star_match;
			}
			else
			{
				return false;
			}
		}

		while (pattern_pos < pattern.size() && pattern[pattern_pos] == '*')
		{
			++pattern_pos;
		}

		return pattern_pos == pattern.size();
	}

	inline std::optional<swap_match> find_swap_ip(std::string_view hostname, const std::vector<swap_entry>& swaps)
	{
		for (const swap_entry& entry : swaps)
		{
			if (matches_swap_pattern(hostname, entry.pattern))
			{
				return swap_match{entry.pattern, entry.ipv4};
			}
		}

		return std::nullopt;
	}

	inline std::vector<std::uint8_t> build_dns_a_response(const parsed_dns_query& query, const std::array<std::uint8_t, 4>& ipv4)
	{
		constexpr std::array<std::uint8_t, 12> answer_prefix{
			0xC0, 0x0C,             // pointer to the qname at offset 12
			0x00, 0x01,             // QTYPE A
			0x00, 0x01,             // QCLASS IN
			0x00, 0x00, 0x00, 0x3B, // TTL 59
			0x00, 0x04,             // RDLENGTH 4
		};

		std::vector<std::uint8_t> response;
		response.reserve(dns_header_size + query.question.size() + answer_prefix.size() + ipv4.size());
		response.insert(response.end(), query.header.begin(), query.header.end());

		response[2] |= 0x80;                  // QR
		response[3] = static_cast<std::uint8_t>((response[3] & 0xF0) | 0x80); // RA, RCODE=0
		response[6] = 0x00;                   // ANCOUNT = 1
		response[7] = 0x01;
		response[8] = 0x00;                   // NSCOUNT = 0
		response[9] = 0x00;
		response[10] = 0x00;                  // ARCOUNT = 0 (strip EDNS/OPT)
		response[11] = 0x00;

		response.insert(response.end(), query.question.begin(), query.question.end());
		response.insert(response.end(), answer_prefix.begin(), answer_prefix.end());
		response.insert(response.end(), ipv4.begin(), ipv4.end());
		return response;
	}
} // namespace np::dnshook_protocol
