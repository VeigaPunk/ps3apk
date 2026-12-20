// Pure URL, request and HTTP/1.1 response parsing helpers for the clans HTTP client.
// Standard C++ only so the parser can be unit-tested on the host.

#include "Emu/NP/clans_http.h"

#include <algorithm>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace clan::http
{
	namespace
	{
		unsigned char ascii_lower(unsigned char c)
		{
			return (c >= 'A' && c <= 'Z') ? static_cast<unsigned char>(c + ('a' - 'A')) : c;
		}

		bool ascii_iequals(std::string_view a, std::string_view b)
		{
			if (a.size() != b.size())
				return false;
			for (std::size_t i = 0; i < a.size(); ++i)
			{
				if (ascii_lower(static_cast<unsigned char>(a[i])) != ascii_lower(static_cast<unsigned char>(b[i])))
					return false;
			}
			return true;
		}

		std::string_view trim_ows(std::string_view value)
		{
			while (!value.empty() && (value.front() == ' ' || value.front() == '\t'))
				value.remove_prefix(1);
			while (!value.empty() && (value.back() == ' ' || value.back() == '\t'))
				value.remove_suffix(1);
			return value;
		}

		bool parse_decimal(std::string_view value, std::size_t& out)
		{
			if (value.empty())
				return false;
			std::size_t result = 0;
			for (const char c : value)
			{
				if (c < '0' || c > '9')
					return false;
				const std::size_t digit = static_cast<std::size_t>(c - '0');
				if (result > (static_cast<std::size_t>(-1) - digit) / 10)
					return false;
				result = result * 10 + digit;
			}
			out = result;
			return true;
		}
	}

	bool parse_url(std::string_view input, url_parts& out, std::string& error)
	{
		out = {};
		error.clear();

		if (input.empty())
		{
			error = "URL is empty";
			return false;
		}

		for (const char c : input)
		{
			const unsigned char uc = static_cast<unsigned char>(c);
			if (uc <= 0x20 || uc == 0x7f)
			{
				error = "URL contains whitespace or control characters";
				return false;
			}
		}

		// Fragments are not sent to the server (RFC 3986 section 3.5).
		const std::size_t fragment = input.find('#');
		if (fragment != std::string_view::npos)
			input = input.substr(0, fragment);

		const std::size_t scheme_end = input.find("://");
		if (scheme_end == std::string_view::npos || scheme_end == 0)
		{
			error = "URL is missing a scheme";
			return false;
		}

		std::string scheme;
		scheme.reserve(scheme_end);
		for (std::size_t i = 0; i < scheme_end; ++i)
		{
			const char c = input[i];
			const bool alpha = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
			const bool digit = c >= '0' && c <= '9';
			if ((i == 0 && !alpha) || (!alpha && !digit && c != '+' && c != '-' && c != '.'))
			{
				error = "URL scheme is invalid";
				return false;
			}
			scheme.push_back(static_cast<char>(ascii_lower(static_cast<unsigned char>(c))));
		}

		std::string default_port;
		if (scheme == "http")
		{
			out.tls = false;
			default_port = "80";
		}
		else if (scheme == "https")
		{
			out.tls = true;
			default_port = "443";
		}
		else
		{
			error = "URL scheme is not supported";
			return false;
		}
		out.scheme = scheme;

		const std::string_view rest = input.substr(scheme_end + 3);
		const std::size_t authority_end = rest.find_first_of("/?");
		const std::string_view authority = rest.substr(0, authority_end);
		const std::string_view tail = authority_end == std::string_view::npos ? std::string_view{} : rest.substr(authority_end);

		if (authority.empty())
		{
			error = "URL host is missing";
			return false;
		}
		if (authority.find('@') != std::string_view::npos)
		{
			error = "URL userinfo is not supported";
			return false;
		}

		std::string host;
		std::string host_header;
		std::string_view port_sv;
		bool has_port = false;

		if (authority.front() == '[')
		{
			const std::size_t close = authority.find(']');
			if (close == std::string_view::npos || close == 1)
			{
				error = "URL has a malformed IPv6 literal";
				return false;
			}
			const std::string_view literal = authority.substr(1, close - 1);
			for (const char c : literal)
			{
				const bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
				if (!hex && c != ':' && c != '.')
				{
					error = "URL has a malformed IPv6 literal";
					return false;
				}
			}
			host.assign(literal);
			host_header = "[" + host + "]";
			const std::string_view after = authority.substr(close + 1);
			if (!after.empty())
			{
				if (after.front() != ':')
				{
					error = "URL has an invalid authority";
					return false;
				}
				has_port = true;
				port_sv = after.substr(1);
			}
		}
		else
		{
			const std::size_t colon = authority.find(':');
			if (colon != std::string_view::npos)
			{
				if (authority.find(':', colon + 1) != std::string_view::npos)
				{
					error = "URL has an invalid authority";
					return false;
				}
				host.assign(authority.substr(0, colon));
				has_port = true;
				port_sv = authority.substr(colon + 1);
			}
			else
			{
				host.assign(authority);
			}
			for (const char c : host)
			{
				const bool alpha = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
				const bool digit = c >= '0' && c <= '9';
				if (!alpha && !digit && c != '.' && c != '-' && c != '_')
				{
					error = "URL host is invalid";
					return false;
				}
			}
			host_header = host;
		}

		if (host.empty())
		{
			error = "URL host is missing";
			return false;
		}

		std::string port = default_port;
		if (has_port)
		{
			if (port_sv.empty() || port_sv.size() > 5)
			{
				error = "URL port is invalid";
				return false;
			}
			unsigned value = 0;
			for (const char c : port_sv)
			{
				if (c < '0' || c > '9')
				{
					error = "URL port is invalid";
					return false;
				}
				value = value * 10 + static_cast<unsigned>(c - '0');
			}
			if (value == 0 || value > 65535)
			{
				error = "URL port is out of range";
				return false;
			}
			port.assign(port_sv);
		}

		if (has_port && port != default_port)
			host_header += ":" + port;

		std::string target;
		if (tail.empty())
		{
			target = "/";
		}
		else if (tail.front() == '?')
		{
			target = "/";
			target.append(tail);
		}
		else
		{
			target.assign(tail);
		}

		out.host = std::move(host);
		out.port = std::move(port);
		out.target = std::move(target);
		out.authority = std::move(host_header);
		return true;
	}

	std::string build_request(const url_parts& url, std::string_view body)
	{
		std::string request;
		request.reserve(96 + url.target.size() + url.authority.size() + body.size());
		request.append("POST ");
		request.append(url.target);
		request.append(" HTTP/1.1\r\nHost: ");
		request.append(url.authority);
		request.append("\r\nAccept: */*\r\nContent-Length: ");
		request.append(std::to_string(body.size()));
		request.append("\r\nContent-Type: application/x-www-form-urlencoded\r\n\r\n");
		request.append(body);
		return request;
	}

	namespace
	{
		constexpr std::size_t max_line_size = 16 * 1024;
		constexpr std::size_t max_header_bytes = 256 * 1024;
		constexpr std::size_t max_header_count = 256;
		constexpr std::size_t max_body_size = 64 * 1024 * 1024;
	}

	response_parser::result response_parser::fail(std::string message)
	{
		m_phase = phase::failed;
		m_error = std::move(message);
		return result::error;
	}

	response_parser::result response_parser::handle_line()
	{
		switch (m_phase)
		{
		case phase::status_line:
		{
			if (m_line.empty() || m_line.size() < 12 || m_line.compare(0, 5, "HTTP/") != 0)
				return fail("malformed HTTP status line");

			const std::size_t version_end = m_line.find(' ', 5);
			if (version_end == std::string::npos)
				return fail("malformed HTTP status line");

			const std::string_view version(m_line.data() + 5, version_end - 5);
			if (version != "1.0" && version != "1.1")
				return fail("unsupported HTTP version");

			std::size_t pos = version_end;
			while (pos < m_line.size() && m_line[pos] == ' ')
				++pos;

			if (pos + 3 > m_line.size())
				return fail("malformed HTTP status line");

			int status = 0;
			for (std::size_t i = 0; i < 3; ++i)
			{
				const char c = m_line[pos + i];
				if (c < '0' || c > '9')
					return fail("malformed HTTP status line");
				status = status * 10 + static_cast<int>(c - '0');
			}
			if (pos + 3 < m_line.size() && m_line[pos + 3] != ' ')
				return fail("malformed HTTP status line");
			if (status < 100)
				return fail("malformed HTTP status code");

			m_status = status;
			m_header_bytes = 0;
			m_header_count = 0;
			m_chunked = false;
			m_has_content_length = false;
			m_content_length = 0;
			m_remaining = 0;
			m_interim = status >= 100 && status < 200;
			if (status == 101)
				return fail("unexpected HTTP 101 Switching Protocols");
			m_phase = phase::headers;
			return result::need_more;
		}
		case phase::headers:
		{
			if (m_line.empty())
			{
				if (m_interim)
				{
					m_interim = false;
					m_status = 0;
					m_phase = phase::status_line;
					return result::need_more;
				}
				if (m_status == 204 || m_status == 304)
				{
					m_phase = phase::complete;
					return result::complete;
				}
				if (m_chunked)
				{
					m_phase = phase::chunk_size;
					return result::need_more;
				}
				if (m_has_content_length)
				{
					if (m_content_length == 0)
					{
						m_phase = phase::complete;
						return result::complete;
					}
					m_remaining = m_content_length;
					m_phase = phase::fixed_body;
					return result::need_more;
				}
				m_phase = phase::until_eof;
				return result::need_more;
			}

			if (m_line.front() == ' ' || m_line.front() == '\t')
				return fail("malformed HTTP response header");

			if (++m_header_count > max_header_count)
				return fail("too many HTTP response headers");
			m_header_bytes += m_line.size() + 2;
			if (m_header_bytes > max_header_bytes)
				return fail("HTTP response headers too large");

			const std::size_t colon = m_line.find(':');
			if (colon == std::string::npos || colon == 0)
				return fail("malformed HTTP response header");

			const std::string_view name = trim_ows(std::string_view(m_line).substr(0, colon));
			const std::string_view value = trim_ows(std::string_view(m_line).substr(colon + 1));
			if (name.empty())
				return fail("malformed HTTP response header");

			if (ascii_iequals(name, "Content-Length"))
			{
				std::size_t parsed = 0;
				if (!parse_decimal(value, parsed))
					return fail("invalid Content-Length header");
				if (parsed > max_body_size)
					return fail("HTTP response body too large");
				if (m_has_content_length && m_content_length != parsed)
					return fail("conflicting Content-Length headers");
				m_has_content_length = true;
				m_content_length = parsed;
			}
			else if (ascii_iequals(name, "Transfer-Encoding"))
			{
				std::size_t start = 0;
				for (;;)
				{
					std::size_t comma = value.find(',', start);
					if (comma == std::string_view::npos)
						comma = value.size();
					const std::string_view token = trim_ows(value.substr(start, comma - start));
					if (ascii_iequals(token, "chunked"))
						m_chunked = true;
					if (comma == value.size())
						break;
					start = comma + 1;
				}
			}
			return result::need_more;
		}
		case phase::chunk_size:
		{
			std::string_view line(m_line);
			const std::size_t semicolon = line.find(';');
			if (semicolon != std::string_view::npos)
				line = line.substr(0, semicolon);
			line = trim_ows(line);
			if (line.empty())
				return fail("malformed chunk size");

			std::size_t chunk_size = 0;
			for (const char c : line)
			{
				unsigned digit = 0;
				if (c >= '0' && c <= '9')
					digit = static_cast<unsigned>(c - '0');
				else if (c >= 'a' && c <= 'f')
					digit = static_cast<unsigned>(c - 'a' + 10);
				else if (c >= 'A' && c <= 'F')
					digit = static_cast<unsigned>(c - 'A' + 10);
				else
					return fail("malformed chunk size");

				if (chunk_size > (max_body_size >> 4))
					return fail("HTTP response body too large");
				chunk_size = (chunk_size << 4) | digit;
			}

			if (chunk_size == 0)
			{
				m_phase = phase::chunk_trailers;
				return result::need_more;
			}
			if (chunk_size > max_body_size - m_body.size())
				return fail("HTTP response body too large");
			m_remaining = chunk_size;
			m_phase = phase::chunk_data;
			return result::need_more;
		}
		case phase::chunk_data_crlf:
		{
			if (!m_line.empty())
				return fail("malformed chunk terminator");
			m_phase = phase::chunk_size;
			return result::need_more;
		}
		case phase::chunk_trailers:
		{
			if (m_line.empty())
			{
				m_phase = phase::complete;
				return result::complete;
			}
			if (++m_header_count > max_header_count)
				return fail("too many HTTP response trailers");
			m_header_bytes += m_line.size() + 2;
			if (m_header_bytes > max_header_bytes)
				return fail("HTTP response trailers too large");
			if (m_line.front() == ' ' || m_line.front() == '\t')
				return fail("malformed chunk trailer");
			return result::need_more;
		}
		case phase::fixed_body:
		case phase::chunk_data:
		case phase::until_eof:
		case phase::complete:
		case phase::failed:
			return fail("invalid HTTP response parser state");
		}
		return fail("invalid HTTP response parser state");
	}

	response_parser::result response_parser::feed(const char* data, std::size_t size)
	{
		if (m_phase == phase::complete)
			return result::complete;
		if (m_phase == phase::failed)
			return result::error;
		if (size == 0)
			return result::need_more;

		std::size_t offset = 0;
		while (offset < size && m_phase != phase::complete && m_phase != phase::failed)
		{
			switch (m_phase)
			{
			case phase::status_line:
			case phase::headers:
			case phase::chunk_size:
			case phase::chunk_data_crlf:
			case phase::chunk_trailers:
			{
				const char c = data[offset++];
				if (c == '\n')
				{
					if (!m_line.empty() && m_line.back() == '\r')
						m_line.pop_back();
					const result res = handle_line();
					m_line.clear();
					if (res != result::need_more)
						return res;
				}
				else
				{
					if (m_line.size() >= max_line_size)
						return fail("HTTP response line too long");
					m_line.push_back(c);
				}
				break;
			}
			case phase::fixed_body:
			case phase::chunk_data:
			{
				const std::size_t take = std::min(size - offset, m_remaining);
				if (take > max_body_size - m_body.size())
					return fail("HTTP response body too large");
				m_body.insert(m_body.end(), data + offset, data + offset + take);
				offset += take;
				m_remaining -= take;
				if (m_remaining == 0)
				{
					if (m_phase == phase::fixed_body)
						m_phase = phase::complete;
					else
						m_phase = phase::chunk_data_crlf;
				}
				break;
			}
			case phase::until_eof:
			{
				const std::size_t take = size - offset;
				if (take > max_body_size - m_body.size())
					return fail("HTTP response body too large");
				m_body.insert(m_body.end(), data + offset, data + offset + take);
				offset = size;
				break;
			}
			case phase::complete:
				return result::complete;
			case phase::failed:
				return result::error;
			}
		}

		if (m_phase == phase::failed)
			return result::error;
		if (m_phase == phase::complete)
			return result::complete;
		return result::need_more;
	}

	response_parser::result response_parser::finish()
	{
		switch (m_phase)
		{
		case phase::complete:
			return result::complete;
		case phase::failed:
			return result::error;
		case phase::until_eof:
			m_phase = phase::complete;
			return result::complete;
		case phase::fixed_body:
			return fail("connection closed before Content-Length bytes were received");
		case phase::status_line:
			return fail("empty or truncated HTTP response");
		case phase::headers:
			return fail("connection closed during HTTP response headers");
		case phase::chunk_size:
		case phase::chunk_data:
		case phase::chunk_data_crlf:
		case phase::chunk_trailers:
			return fail("connection closed during chunked response body");
		}
		return fail("invalid HTTP response parser state");
	}
}
