#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <regex>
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

	// Strictly parse one non-truncated A/IN query with no answer, authority, or additional records.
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

		if (qr || tc || qd_count != 1 || an_count != 0 || ns_count != 0 || ar_count != 0)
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

		// A strict single-question query has no trailing bytes after QTYPE/QCLASS.
		if (offset != len)
		{
			return std::nullopt;
		}

		parsed_dns_query query;
		std::copy_n(data, dns_header_size, query.header.begin());
		query.hostname = std::move(hostname);
		query.question.assign(data + dns_header_size, data + offset);
		return query;
	}

	// Preserves the dnshook swap-list semantics: dots are escaped, '*' matches any run of characters, case-insensitive.
	inline bool matches_swap_pattern(std::string_view hostname, std::string_view pattern)
	{
		std::string regex_source;
		regex_source.reserve(pattern.size() + 4);

		for (const char c : pattern)
		{
			if (c == '.')
			{
				regex_source += "\\.";
			}
			else if (c == '*')
			{
				regex_source += ".*";
			}
			else
			{
				regex_source.push_back(c);
			}
		}

		try
		{
			const std::regex regex_pattern(regex_source, std::regex_constants::icase);
			const std::string host(hostname);
			return std::regex_match(host, regex_pattern);
		}
		catch (const std::regex_error&)
		{
			return false;
		}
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

		response[2] |= 0x80; // QR
		response[3] |= 0x80; // RA
		response[6] = 0x00;  // ANCOUNT = 1
		response[7] = 0x01;

		response.insert(response.end(), query.question.begin(), query.question.end());
		response.insert(response.end(), answer_prefix.begin(), answer_prefix.end());
		response.insert(response.end(), ipv4.begin(), ipv4.end());
		return response;
	}
} // namespace np::dnshook_protocol
