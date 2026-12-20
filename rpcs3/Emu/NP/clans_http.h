#pragma once

#include <cstddef>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace clan::http
{
	// Minimal HTTP/1.1 POST client used by the clan manager.
	// Transport implementation:
	//   Android: clans_http.cpp (POSIX sockets + wolfSSL, system CA verification)
	//   desktop: separate transport preserving the previous behaviour

	struct post_result
	{
		bool ok = false;
		std::string error;
		std::string detail;
	};

	struct client;

	client* create_client(std::string& error);
	void destroy_client(client* handle);
	post_result post(client* handle, std::string_view url, std::string_view body, std::vector<char>& response);

	// Pure helpers, also exercised by a standalone host unit test.

	struct url_parts
	{
		std::string scheme;
		std::string host;
		std::string port;
		std::string target;
		std::string authority;
		bool tls = false;
	};

	// Parses scheme://host[:port][/path][?query][#fragment] for http and https.
	// Rejects userinfo, whitespace/control characters and out-of-range ports.
	bool parse_url(std::string_view url, url_parts& out, std::string& error);

	// Builds the HTTP/1.1 request previously sent by the clan POST path:
	// POST <target> HTTP/1.1 / Host / Accept: */* / Content-Length / Content-Type / body.
	std::string build_request(const url_parts& url, std::string_view body);

	// Incremental HTTP/1.1 response parser: status line, headers, Content-Length,
	// Transfer-Encoding: chunked, and close-delimited bodies.
	class response_parser
	{
	public:
		enum class result
		{
			need_more,
			complete,
			error,
		};

		result feed(const char* data, std::size_t size);
		result finish();

		int http_status() const { return m_status; }
		const std::string& error() const { return m_error; }
		const std::vector<char>& body() const { return m_body; }
		std::vector<char> take_body() { return std::move(m_body); }

	private:
		enum class phase
		{
			status_line,
			headers,
			fixed_body,
			chunk_size,
			chunk_data,
			chunk_data_crlf,
			chunk_trailers,
			until_eof,
			complete,
			failed,
		};

		result fail(std::string message);
		result handle_line();

		phase m_phase = phase::status_line;
		std::string m_line;
		std::vector<char> m_body;
		std::string m_error;
		std::size_t m_remaining = 0;
		std::size_t m_content_length = 0;
		std::size_t m_header_bytes = 0;
		std::size_t m_header_count = 0;
		int m_status = 0;
		bool m_chunked = false;
		bool m_has_content_length = false;
		bool m_interim = false;
	};
}
