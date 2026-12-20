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
	run_test("case-insensitive and wildcard match semantics", test_case_insensitive_and_wildcard_matching);
	run_test("non-A QTYPE (AAAA/CNAME/ANY/0) rejected without reply", test_rejects_non_a_qtype_without_reply);
	run_test("non-IN QCLASS rejected without reply", test_rejects_non_in_qclass_without_reply);
	run_test("truncated header/qname and missing QTYPE/QCLASS rejected", test_rejects_truncated_or_missing_fields);
	run_test("multi-question/TC/QR/AN/NS/AR header counts rejected", test_rejects_bad_header_flags_and_counts);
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
