#include "Emu/NP/np_dnshook_protocol.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

using namespace np::dnshook_protocol;

namespace
{
	using bytes = std::vector<std::uint8_t>;

	int g_failures = 0;

	void check(bool condition, const char* expression, int line)
	{
		if (!condition)
		{
			std::fprintf(stderr, "FAIL line %d: %s\n", line, expression);
			++g_failures;
		}
	}

#define CHECK(expr) check((expr), #expr, __LINE__)

	void append_u16(bytes& out, std::uint16_t value)
	{
		out.push_back(static_cast<std::uint8_t>(value >> 8));
		out.push_back(static_cast<std::uint8_t>(value));
	}

	bytes make_header(std::uint16_t id, std::uint16_t flags, std::uint16_t qd_count = 1,
		std::uint16_t an_count = 0, std::uint16_t ns_count = 0, std::uint16_t ar_count = 0)
	{
		bytes out;
		append_u16(out, id);
		append_u16(out, flags);
		append_u16(out, qd_count);
		append_u16(out, an_count);
		append_u16(out, ns_count);
		append_u16(out, ar_count);
		return out;
	}

	bytes encode_qname(std::string_view name)
	{
		bytes out;

		if (!name.empty())
		{
			std::size_t start = 0;
			while (true)
			{
				const std::size_t dot = name.find('.', start);
				const std::size_t end = dot == std::string_view::npos ? name.size() : dot;
				const std::size_t label_size = end - start;
				out.push_back(static_cast<std::uint8_t>(label_size));
				out.insert(out.end(), name.begin() + static_cast<std::ptrdiff_t>(start), name.begin() + static_cast<std::ptrdiff_t>(end));
				if (dot == std::string_view::npos)
				{
					break;
				}
				start = dot + 1;
			}
		}

		out.push_back(0);
		return out;
	}

	void append_question(bytes& out, std::string_view name, std::uint16_t qtype = 1, std::uint16_t qclass = 1)
	{
		const bytes qname = encode_qname(name);
		out.insert(out.end(), qname.begin(), qname.end());
		append_u16(out, qtype);
		append_u16(out, qclass);
	}

	bytes make_query(std::string_view name, std::uint16_t id = 0x1234, std::uint16_t flags = 0x0100,
		std::uint16_t qtype = 1, std::uint16_t qclass = 1, std::uint16_t qd_count = 1,
		std::uint16_t an_count = 0, std::uint16_t ns_count = 0, std::uint16_t ar_count = 0)
	{
		bytes out = make_header(id, flags, qd_count, an_count, ns_count, ar_count);
		append_question(out, name, qtype, qclass);
		return out;
	}

	// R17 host-dns53.log measured a real guest query with the same shape:
	// qname raw.githubusercontent.com + A/IN question + one root-named EDNS OPT
	// additional RR (type 41, zero TTL/RDLENGTH, ARCOUNT=1). The resolver's
	// advertised UDP size is 4096 (0x1000); 0xffe4 from the log printout is also
	// accepted because OPT CLASS is a transport hint, not a match constraint.
	bytes make_measured_edns_opt_query(std::uint16_t id, std::uint16_t udp_size)
	{
		bytes out = make_header(id, 0x0100, 1, 0, 0, 1);
		append_question(out, "raw.githubusercontent.com", 1, 1);
		out.push_back(0x00); // OPT owner name: root
		append_u16(out, 41); // TYPE = OPT
		append_u16(out, udp_size);
		append_u16(out, 0);  // TTL upper 16 bits
		append_u16(out, 0);  // TTL lower 16 bits
		append_u16(out, 0);  // RDLENGTH = 0
		return out;
	}

	bytes append_additional_fields(bytes out, std::uint16_t type, std::uint16_t value, std::uint16_t rdlength,
		bytes rdata = {})
	{
		append_u16(out, type);
		append_u16(out, value);
		append_u16(out, 0);
		append_u16(out, 0);
		append_u16(out, rdlength);
		out.insert(out.end(), rdata.begin(), rdata.end());
		return out;
	}

	struct hook_result
	{
		std::int32_t result = -1;
		std::optional<bytes> reply;
	};

	// Composes the same pure parsing, matching, response-building, and return mapping as dnshook::analyze_dns_packet.
	hook_result analyze_swapped_a_query(const bytes& packet, const std::vector<swap_entry>& swaps)
	{
		const auto query = parse_dns_a_query(packet.data(), packet.size());
		if (!query)
		{
			return {-1, std::nullopt};
		}

		const auto match = find_swap_ip(query->hostname, swaps);
		if (!match)
		{
			return {-1, std::nullopt};
		}

		return {static_cast<std::int32_t>(packet.size()), build_dns_a_response(*query, match->ipv4)};
	}

	void check_rejected(const bytes& packet, const std::vector<swap_entry>& swaps, int line)
	{
		const hook_result analyzed = analyze_swapped_a_query(packet, swaps);
		check(analyzed.result == -1, "result == -1", line);
		check(!analyzed.reply.has_value(), "!reply", line);
	}

#define CHECK_REJECTED(packet, swaps) check_rejected((packet), (swaps), __LINE__)

	void test_valid_a_in_synthetic_name_reply()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};
		const bytes query = make_query("ps3test.invalid", 0x4A7B, 0x0100);
		const bytes original_query = query;

		const auto parsed = parse_dns_a_query(query.data(), query.size());
		CHECK(parsed.has_value());
		if (!parsed)
		{
			return;
		}

		CHECK(parsed->hostname == "ps3test.invalid");
		CHECK(parsed->question.size() == query.size() - dns_header_size);

		const auto match = find_swap_ip(parsed->hostname, swaps);
		CHECK(match.has_value());
		if (!match)
		{
			return;
		}

		CHECK(match->pattern == "ps3test.invalid");
		CHECK((match->ipv4 == std::array<std::uint8_t, 4>{127, 0, 0, 1}));

		const bytes response = build_dns_a_response(*parsed, match->ipv4);
		const bytes expected_response{
			0x4A, 0x7B, 0x81, 0x80, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00,
			0x07, 'p', 's', '3', 't', 'e', 's', 't', 0x07, 'i', 'n', 'v', 'a', 'l', 'i', 'd', 0x00,
			0x00, 0x01, 0x00, 0x01,
			0xC0, 0x0C, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x3B, 0x00, 0x04, 0x7F, 0x00, 0x00, 0x01,
		};

		CHECK(response == expected_response);
		CHECK(response.size() == 49);
		CHECK(query == original_query);

		const hook_result analyzed = analyze_swapped_a_query(query, swaps);
		CHECK(analyzed.result == static_cast<std::int32_t>(query.size()));
		CHECK(analyzed.reply.has_value() && *analyzed.reply == expected_response);
	}

	void test_edns_opt_query_still_matches_swap_and_response_strips_opt()
	{
		const std::vector<swap_entry> swaps{{"raw.githubusercontent.com", {127, 0, 0, 1}}};

		for (const std::uint16_t udp_size : {std::uint16_t{4096}, std::uint16_t{65508}})
		{
			const bytes query = make_measured_edns_opt_query(3791, udp_size);
			CHECK(query.size() == 54);

			const auto parsed = parse_dns_a_query(query.data(), query.size());
			CHECK(parsed.has_value());
			if (!parsed)
			{
				continue;
			}

			CHECK(parsed->hostname == "raw.githubusercontent.com");
			CHECK(parsed->question.size() == 31);

			const auto match = find_swap_ip(parsed->hostname, swaps);
			CHECK(match.has_value());
			if (!match)
			{
				continue;
			}

			const bytes response = build_dns_a_response(*parsed, match->ipv4);
			// Header 12 + question 31 + answer 16. The 11-byte EDNS OPT record
			// is not copied and all header counts describe only the answer.
			CHECK(response.size() == 59);
			CHECK(response.size() == query.size() - 11 + 16);
			CHECK(response[0] == 0x0E && response[1] == 0xCF);
			CHECK(response[2] == 0x81 && response[3] == 0x80);
			CHECK(response[4] == 0x00 && response[5] == 0x01);
			CHECK(response[6] == 0x00 && response[7] == 0x01);
			CHECK(response[8] == 0x00 && response[9] == 0x00);
			CHECK(response[10] == 0x00 && response[11] == 0x00);

			const bytes expected_question(query.begin() + dns_header_size,
				query.begin() + static_cast<std::ptrdiff_t>(dns_header_size + parsed->question.size()));
			CHECK(std::equal(expected_question.begin(), expected_question.end(), response.begin() + dns_header_size));
			const bytes expected_answer{
				0xC0, 0x0C, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x3B, 0x00, 0x04,
				127, 0, 0, 1,
			};
			CHECK(std::equal(expected_answer.begin(), expected_answer.end(), response.begin() + dns_header_size + 31));

			const hook_result analyzed = analyze_swapped_a_query(query, swaps);
			CHECK(analyzed.result == static_cast<std::int32_t>(query.size()));
			CHECK(analyzed.reply.has_value() && *analyzed.reply == response);
		}

		const bytes unmatched = make_measured_edns_opt_query(3792, 4096);
		const std::vector<swap_entry> other_swaps{{"other.invalid", {127, 0, 0, 1}}};
		CHECK(parse_dns_a_query(unmatched.data(), unmatched.size()).has_value());
		CHECK_REJECTED(unmatched, other_swaps);
	}

	void test_accepts_two_well_formed_additional_records_and_compressed_owner()
	{
		const std::vector<swap_entry> swaps{{"raw.githubusercontent.com", {127, 0, 0, 1}}};
		const bytes base = make_measured_edns_opt_query(0x4242, 4096);
		// Replace root OPT name (1 byte) with a valid backwards compression pointer
		// to the question qname at offset 12, then add a second well-formed RR.
		bytes query(base.begin(), base.begin() + static_cast<std::ptrdiff_t>(base.size() - 11));
		query.push_back(0xC0);
		query.push_back(0x0C);
		query = append_additional_fields(std::move(query), 41, 4096, 0);
		query.push_back(0x00); // second RR owner name: root
		query = append_additional_fields(std::move(query), 1, 1, 4, {127, 0, 0, 1});
		query[10] = 0x00; // ARCOUNT = 2
		query[11] = 0x02;

		const auto parsed = parse_dns_a_query(query.data(), query.size());
		CHECK(parsed.has_value());
		if (parsed)
		{
			CHECK(parsed->hostname == "raw.githubusercontent.com");
			const bytes response = build_dns_a_response(*parsed, {127, 0, 0, 1});
			CHECK(response.size() == 59);
			CHECK(response[10] == 0x00 && response[11] == 0x00);
		}
		CHECK(analyze_swapped_a_query(query, swaps).reply.has_value());
	}

	void test_rejects_malformed_additional_records()
	{
		const std::vector<swap_entry> swaps{{"raw.githubusercontent.com", {127, 0, 0, 1}}};
		const bytes valid = make_measured_edns_opt_query(0x5555, 4096);

		for (std::size_t prefix_size = 0; prefix_size < valid.size(); ++prefix_size)
		{
			CHECK(!parse_dns_a_query(valid.data(), prefix_size).has_value());
		}

		bytes trailing = valid;
		trailing.push_back(0x00);
		CHECK(!parse_dns_a_query(trailing.data(), trailing.size()).has_value());
		CHECK_REJECTED(trailing, swaps);

		// RDLENGTH claims one byte but no RDATA remains.
		bytes bad_rdlength = valid;
		bad_rdlength[53] = 0x01;
		CHECK(!parse_dns_a_query(bad_rdlength.data(), bad_rdlength.size()).has_value());

		// Replace the OPT owner with malformed compression pointers: out-of-bounds,
		// forward/to-header target, self pointer, and a two-node pointer loop.
		const std::size_t owner_offset = 43;
		bytes out_of_bounds = valid;
		out_of_bounds[owner_offset] = 0xC0;
		out_of_bounds[owner_offset + 1] = 0xFF;
		CHECK(!parse_dns_a_query(out_of_bounds.data(), out_of_bounds.size()).has_value());

		bytes to_header = valid;
		to_header[owner_offset] = 0xC0;
		to_header[owner_offset + 1] = 0x00;
		CHECK(!parse_dns_a_query(to_header.data(), to_header.size()).has_value());

		bytes forward_pointer = valid;
		forward_pointer[owner_offset] = 0xC0;
		forward_pointer[owner_offset + 1] = static_cast<std::uint8_t>(owner_offset + 2);
		CHECK(!parse_dns_a_query(forward_pointer.data(), forward_pointer.size()).has_value());

		bytes self_pointer = valid;
		self_pointer[owner_offset] = 0xC0;
		self_pointer[owner_offset + 1] = static_cast<std::uint8_t>(owner_offset);
		CHECK(!parse_dns_a_query(self_pointer.data(), self_pointer.size()).has_value());

		bytes loop_query = make_header(0x5556, 0x0100, 1, 0, 0, 2);
		append_question(loop_query, "raw.githubusercontent.com", 1, 1);
		const std::size_t first_owner = loop_query.size();
		loop_query.push_back(0xC0);
		loop_query.push_back(static_cast<std::uint8_t>(first_owner + 12)); // forward to second name
		loop_query = append_additional_fields(std::move(loop_query), 41, 4096, 0);
		loop_query.push_back(0xC0);
		loop_query.push_back(static_cast<std::uint8_t>(first_owner)); // back to first pointer
		loop_query = append_additional_fields(std::move(loop_query), 1, 1, 0);
		CHECK(!parse_dns_a_query(loop_query.data(), loop_query.size()).has_value());
		CHECK_REJECTED(loop_query, swaps);
	}

	void test_case_insensitive_and_wildcard_matching()
	{
		const std::vector<swap_entry> swaps{
			{"*.Example.COM", {10, 20, 30, 40}},
			{"ps3test.invalid", {127, 0, 0, 1}},
		};

		const bytes wildcard_query = make_query("A.B.EXAMPLE.com", 0x1111, 0x0000);
		const auto wildcard_parsed = parse_dns_a_query(wildcard_query.data(), wildcard_query.size());
		CHECK(wildcard_parsed.has_value());
		if (wildcard_parsed)
		{
			CHECK(wildcard_parsed->hostname == "A.B.EXAMPLE.com");
			const auto wildcard_match = find_swap_ip(wildcard_parsed->hostname, swaps);
			CHECK(wildcard_match.has_value());
			if (wildcard_match)
			{
				CHECK((wildcard_match->ipv4 == std::array<std::uint8_t, 4>{10, 20, 30, 40}));
			}

			const bytes wildcard_response = build_dns_a_response(*wildcard_parsed, {10, 20, 30, 40});
			CHECK(wildcard_response.size() == wildcard_query.size() + 16);
			CHECK(wildcard_response[0] == 0x11 && wildcard_response[1] == 0x11);
			CHECK(wildcard_response[2] == 0x80);
			CHECK(wildcard_response[3] == 0x80);
			CHECK(std::equal(wildcard_query.begin() + dns_header_size, wildcard_query.end(), wildcard_response.begin() + dns_header_size));
		}

		CHECK(!find_swap_ip("example.com", swaps).has_value());
		CHECK(matches_swap_pattern("PS3TEST.INVALID", "ps3test.invalid"));
		CHECK(matches_swap_pattern("anything.invalid", "*"));

		const bytes exact_query = make_query("PS3TEST.INVALID");
		const hook_result exact_analysis = analyze_swapped_a_query(exact_query, swaps);
		CHECK(exact_analysis.result == static_cast<std::int32_t>(exact_query.size()));
		CHECK(exact_analysis.reply.has_value());
		if (exact_analysis.reply)
		{
			CHECK((bytes(exact_analysis.reply->end() - 4, exact_analysis.reply->end()) == bytes{127, 0, 0, 1}));
		}

		CHECK_REJECTED(make_query("example.com"), swaps);
		CHECK_REJECTED(make_query("xps3test.invalid"), swaps);
		CHECK_REJECTED(make_query("ps3test.invalid.example"), swaps);
	}

	void test_rejects_non_a_qtype_without_reply()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};

		for (const std::uint16_t qtype : {std::uint16_t{0}, std::uint16_t{5}, std::uint16_t{28}, std::uint16_t{255}})
		{
			const bytes query = make_query("ps3test.invalid", 0x2222, 0x0100, qtype);
			CHECK(!parse_dns_a_query(query.data(), query.size()).has_value());
			CHECK_REJECTED(query, swaps);
		}
	}

	void test_rejects_non_in_qclass_without_reply()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};

		for (const std::uint16_t qclass : {std::uint16_t{0}, std::uint16_t{3}, std::uint16_t{4}, std::uint16_t{255}})
		{
			const bytes query = make_query("ps3test.invalid", 0x3333, 0x0100, 1, qclass);
			CHECK(!parse_dns_a_query(query.data(), query.size()).has_value());
			CHECK_REJECTED(query, swaps);
		}
	}

	void test_rejects_truncated_or_missing_fields()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};
		const bytes valid_query = make_query("ps3test.invalid", 0x4444);

		CHECK(!parse_dns_a_query(nullptr, 0).has_value());
		CHECK(!parse_dns_a_query(nullptr, valid_query.size()).has_value());

		for (std::size_t prefix_size = 0; prefix_size < valid_query.size(); ++prefix_size)
		{
			const bytes prefix(valid_query.begin(), valid_query.begin() + static_cast<std::ptrdiff_t>(prefix_size));
			CHECK(!parse_dns_a_query(valid_query.data(), prefix_size).has_value());
			CHECK_REJECTED(prefix, swaps);
		}

		bytes truncated_label = make_header(0x5555, 0x0100);
		truncated_label.insert(truncated_label.end(), {0x07, 'p', 's', '3'});
		CHECK(!parse_dns_a_query(truncated_label.data(), truncated_label.size()).has_value());
		CHECK_REJECTED(truncated_label, swaps);

		bytes missing_qtype_qclass = make_header(0x5556, 0x0100);
		const bytes qname = encode_qname("ps3test.invalid");
		missing_qtype_qclass.insert(missing_qtype_qclass.end(), qname.begin(), qname.end());
		CHECK(!parse_dns_a_query(missing_qtype_qclass.data(), missing_qtype_qclass.size()).has_value());

		bytes missing_qclass = missing_qtype_qclass;
		append_u16(missing_qclass, 1);
		CHECK(!parse_dns_a_query(missing_qclass.data(), missing_qclass.size()).has_value());
		CHECK_REJECTED(missing_qclass, swaps);
	}

	void test_rejects_bad_header_flags_and_counts()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};

		struct bad_header_case
		{
			const char* name;
			std::uint16_t flags;
			std::uint16_t qd_count;
			std::uint16_t an_count;
			std::uint16_t ns_count;
			std::uint16_t ar_count;
		};

		const bad_header_case cases[]{
			{"QR=1", 0x8100, 1, 0, 0, 0},
			{"TC=1", 0x0300, 1, 0, 0, 0},
			{"QDCOUNT=0", 0x0100, 0, 0, 0, 0},
			{"QDCOUNT=2", 0x0100, 2, 0, 0, 0},
			{"ANCOUNT=1", 0x0100, 1, 1, 0, 0},
			{"NSCOUNT=1", 0x0100, 1, 0, 1, 0},
			{"ARCOUNT=1", 0x0100, 1, 0, 0, 1},
		};

		for (const bad_header_case& test_case : cases)
		{
			const bytes query = make_query("ps3test.invalid", 0x6666, test_case.flags, 1, 1,
				test_case.qd_count, test_case.an_count, test_case.ns_count, test_case.ar_count);
			CHECK(!parse_dns_a_query(query.data(), query.size()).has_value());
			CHECK_REJECTED(query, swaps);
			if (parse_dns_a_query(query.data(), query.size()).has_value())
			{
				std::fprintf(stderr, "unexpectedly accepted bad header case: %s\n", test_case.name);
			}
		}

		bytes multi_question = make_header(0x6667, 0x0100, 2);
		append_question(multi_question, "ps3test.invalid");
		append_question(multi_question, "ps3test.invalid");
		CHECK(!parse_dns_a_query(multi_question.data(), multi_question.size()).has_value());
		CHECK_REJECTED(multi_question, swaps);
	}

	void test_rejects_unmatched_name_without_reply()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};
		const bytes query = make_query("other.invalid", 0x7777);

		const auto parsed = parse_dns_a_query(query.data(), query.size());
		CHECK(parsed.has_value());
		if (parsed)
		{
			CHECK(parsed->hostname == "other.invalid");
			CHECK(!find_swap_ip(parsed->hostname, swaps).has_value());
		}

		const bytes original_query = query;
		CHECK_REJECTED(query, swaps);
		CHECK(query == original_query);
		CHECK_REJECTED(make_query("ps3test.invalid"), std::vector<swap_entry>{});

		const std::vector<swap_entry> malformed_pattern{{"[", {127, 0, 0, 1}}};
		CHECK(!matches_swap_pattern("ps3test.invalid", "["));
		CHECK_REJECTED(make_query("ps3test.invalid"), malformed_pattern);
	}

	void test_rejects_malformed_qname_boundaries()
	{
		const std::vector<swap_entry> swaps{{"ps3test.invalid", {127, 0, 0, 1}}};

		bytes compression_pointer = make_header(0x8888, 0x0100);
		compression_pointer.insert(compression_pointer.end(), {0xC0, 0x0C, 0x00, 0x01, 0x00, 0x01});
		CHECK(!parse_dns_a_query(compression_pointer.data(), compression_pointer.size()).has_value());
		CHECK_REJECTED(compression_pointer, swaps);

		bytes reserved_label_length = make_header(0x8889, 0x0100);
		reserved_label_length.insert(reserved_label_length.end(), {0x40, 'a', 0x00, 0x00, 0x01, 0x00, 0x01});
		CHECK(!parse_dns_a_query(reserved_label_length.data(), reserved_label_length.size()).has_value());

		bytes label_exceeds_buffer = make_header(0x888A, 0x0100);
		label_exceeds_buffer.insert(label_exceeds_buffer.end(), {0x3F, 'a'});
		CHECK(!parse_dns_a_query(label_exceeds_buffer.data(), label_exceeds_buffer.size()).has_value());

		bytes missing_terminator = make_header(0x888B, 0x0100);
		missing_terminator.insert(missing_terminator.end(), {0x03, 'a', 'b', 'c'});
		CHECK(!parse_dns_a_query(missing_terminator.data(), missing_terminator.size()).has_value());

		bytes trailing_bytes = make_query("ps3test.invalid", 0x888C);
		trailing_bytes.push_back(0x00);
		CHECK(!parse_dns_a_query(trailing_bytes.data(), trailing_bytes.size()).has_value());
		CHECK_REJECTED(trailing_bytes, swaps);
	}

	void test_name_wire_length_bounds()
	{
		const std::vector<swap_entry> swaps{{"*", {192, 0, 2, 1}}};

		const std::string max_name = std::string(63, 'a') + "." + std::string(63, 'b') + "." + std::string(63, 'c') + "." + std::string(61, 'd');
		const bytes max_query = make_query(max_name, 0x9999);
		const auto max_parsed = parse_dns_a_query(max_query.data(), max_query.size());
		CHECK(max_parsed.has_value());
		if (max_parsed)
		{
			CHECK(max_parsed->hostname == max_name);
			const auto max_match = find_swap_ip(max_parsed->hostname, swaps);
			CHECK(max_match.has_value());
			if (max_match)
			{
				const bytes response = build_dns_a_response(*max_parsed, max_match->ipv4);
				CHECK(response.size() == max_query.size() + 16);
			}
		}

		const std::string overlong_name = std::string(63, 'a') + "." + std::string(63, 'b') + "." + std::string(63, 'c') + "." + std::string(62, 'd');
		const bytes overlong_query = make_query(overlong_name, 0x999A);
		CHECK(!parse_dns_a_query(overlong_query.data(), overlong_query.size()).has_value());
		CHECK_REJECTED(overlong_query, swaps);
	}

	void run_test(const char* name, void (*test_function)())
	{
		const int failures_before = g_failures;
		test_function();
		std::printf("[%s] %s\n", g_failures == failures_before ? "PASS" : "FAIL", name);
	}
} // namespace

int main()
{
	run_test("valid A/IN synthetic name reply preserves ID/question and TTL", test_valid_a_in_synthetic_name_reply);
	run_test("measured EDNS OPT query matches swap and strips OPT from reply", test_edns_opt_query_still_matches_swap_and_response_strips_opt);
	run_test("accepts well-formed additional records and compressed owner names", test_accepts_two_well_formed_additional_records_and_compressed_owner);
	run_test("malformed/truncated additional records and pointers rejected", test_rejects_malformed_additional_records);
	run_test("case-insensitive and wildcard match semantics", test_case_insensitive_and_wildcard_matching);
	run_test("non-A QTYPE (AAAA/CNAME/ANY/0) rejected without reply", test_rejects_non_a_qtype_without_reply);
	run_test("non-IN QCLASS rejected without reply", test_rejects_non_in_qclass_without_reply);
	run_test("truncated header/qname and missing QTYPE/QCLASS rejected", test_rejects_truncated_or_missing_fields);
	run_test("multi-question/TC/QR/AN/NS and truncated ARCOUNT rejected", test_rejects_bad_header_flags_and_counts);
	run_test("unmatched name rejected without reply", test_rejects_unmatched_name_without_reply);
	run_test("malformed qname and trailing bytes rejected", test_rejects_malformed_qname_boundaries);
	run_test("DNS name wire-length 255-byte boundary", test_name_wire_length_bounds);

	if (g_failures != 0)
	{
		std::fprintf(stderr, "%d check(s) failed\n", g_failures);
		return 1;
	}

	std::printf("All DNS hook protocol checks passed.\n");
	return 0;
}
