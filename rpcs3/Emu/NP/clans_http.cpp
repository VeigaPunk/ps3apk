// Clean-room HTTP/1.1 client for the clans manager on Android.
// Uses POSIX sockets and wolfSSL only; no third-party HTTP library.

#include "Emu/NP/clans_http.h"

#include <cerrno>
#include <chrono>
#include <new>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

#ifdef __clang__
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wold-style-cast"
#endif

#include <arpa/inet.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

#ifdef __clang__
#pragma clang diagnostic pop
#endif

#ifdef __clang__
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wold-style-cast"
#pragma clang diagnostic ignored "-Wextern-c-compat"
#pragma clang diagnostic ignored "-Wunsafe-buffer-usage"
#endif

#include <wolfssl/ssl.h>

#ifdef __clang__
#pragma clang diagnostic pop
#endif

namespace
{
	constexpr int connect_timeout_ms = 10000;
	constexpr int io_timeout_ms = 30000;
	constexpr std::size_t recv_buffer_size = 16 * 1024;

	using clock_type = std::chrono::steady_clock;

	int remaining_ms(clock_type::time_point deadline)
	{
		const auto now = clock_type::now();
		if (now >= deadline)
			return 0;
		const auto diff = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now).count();
		if (diff > 0x7fffffff)
			return 0x7fffffff;
		return static_cast<int>(diff);
	}

	std::string errno_message(int error, std::string_view prefix)
	{
		std::string out(prefix);
		if (!out.empty())
			out += ": ";
		out += std::generic_category().message(error);
		return out;
	}

	std::string wolfssl_error_string(int code)
	{
		char buffer[WOLFSSL_MAX_ERROR_SZ]{};
		wolfSSL_ERR_error_string(static_cast<unsigned long>(code), buffer);
		std::string out(buffer);
		if (out.empty())
			out = "wolfSSL error " + std::to_string(code);
		return out;
	}

	bool is_ip_literal(const std::string& host)
	{
		in_addr v4{};
		in6_addr v6{};
		return ::inet_pton(AF_INET, host.c_str(), &v4) == 1 || ::inet_pton(AF_INET6, host.c_str(), &v6) == 1;
	}

	bool poll_fd(int fd, short events, clock_type::time_point deadline, std::string& error)
	{
		for (;;)
		{
			const int timeout = remaining_ms(deadline);
			if (timeout <= 0)
			{
				error = "timed out";
				return false;
			}

			pollfd pfd{};
			pfd.fd = fd;
			pfd.events = events;

			const int res = ::poll(&pfd, 1, timeout);
			if (res > 0)
				return true;
			if (res == 0)
			{
				error = "timed out";
				return false;
			}
			if (errno == EINTR)
				continue;
			error = errno_message(errno, "poll failed");
			return false;
		}
	}

	struct fd_guard
	{
		int fd = -1;

		fd_guard() = default;
		fd_guard(const fd_guard&) = delete;
		fd_guard& operator=(const fd_guard&) = delete;
		~fd_guard()
		{
			if (fd >= 0)
				::close(fd);
		}
	};

	struct addrinfo_guard
	{
		addrinfo* info = nullptr;

		explicit addrinfo_guard(addrinfo* value) : info(value) {}
		addrinfo_guard(const addrinfo_guard&) = delete;
		addrinfo_guard& operator=(const addrinfo_guard&) = delete;
		~addrinfo_guard()
		{
			if (info)
				::freeaddrinfo(info);
		}
	};

	struct ssl_ctx_guard
	{
		WOLFSSL_CTX* ctx = nullptr;

		ssl_ctx_guard() = default;
		ssl_ctx_guard(const ssl_ctx_guard&) = delete;
		ssl_ctx_guard& operator=(const ssl_ctx_guard&) = delete;
		~ssl_ctx_guard()
		{
			if (ctx)
				wolfSSL_CTX_free(ctx);
		}
	};

	struct ssl_guard
	{
		WOLFSSL* ssl = nullptr;

		ssl_guard() = default;
		ssl_guard(const ssl_guard&) = delete;
		ssl_guard& operator=(const ssl_guard&) = delete;
		~ssl_guard()
		{
			if (ssl)
				wolfSSL_free(ssl);
		}
	};

	bool connect_with_timeout(int fd, const sockaddr* addr, socklen_t addr_len, clock_type::time_point deadline, std::string& error)
	{
		if (::connect(fd, addr, addr_len) == 0)
			return true;
		if (errno != EINPROGRESS)
		{
			error = errno_message(errno, "connect failed");
			return false;
		}

		for (;;)
		{
			const int timeout = remaining_ms(deadline);
			if (timeout <= 0)
			{
				error = "connect timed out";
				return false;
			}

			pollfd pfd{};
			pfd.fd = fd;
			pfd.events = POLLOUT;

			const int res = ::poll(&pfd, 1, timeout);
			if (res > 0)
				break;
			if (res == 0)
			{
				error = "connect timed out";
				return false;
			}
			if (errno == EINTR)
				continue;
			error = errno_message(errno, "poll failed");
			return false;
		}

		int so_error = 0;
		socklen_t so_error_len = static_cast<socklen_t>(sizeof(so_error));
		if (::getsockopt(fd, SOL_SOCKET, SO_ERROR, static_cast<void*>(&so_error), &so_error_len) != 0)
		{
			error = errno_message(errno, "getsockopt failed");
			return false;
		}
		if (so_error != 0)
		{
			error = errno_message(so_error, "connect failed");
			return false;
		}
		return true;
	}

	bool plain_write_all(int fd, std::string_view data, clock_type::time_point deadline, std::string& error)
	{
#ifdef MSG_NOSIGNAL
		constexpr int send_flags = MSG_NOSIGNAL;
#else
		constexpr int send_flags = 0;
#endif
		std::size_t sent = 0;
		while (sent < data.size())
		{
			const ssize_t res = ::send(fd, data.data() + sent, data.size() - sent, send_flags);
			if (res > 0)
			{
				sent += static_cast<std::size_t>(res);
				continue;
			}
			if (res < 0 && errno == EINTR)
				continue;
			if (res < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
			{
				if (!poll_fd(fd, POLLOUT, deadline, error))
					return false;
				continue;
			}
			error = errno_message(errno, "send failed");
			return false;
		}
		return true;
	}

	bool plain_read_some(int fd, char* buffer, std::size_t capacity, clock_type::time_point deadline, int& nread, std::string& error)
	{
		for (;;)
		{
			const ssize_t res = ::recv(fd, buffer, capacity, 0);
			if (res > 0)
			{
				nread = static_cast<int>(res);
				return true;
			}
			if (res == 0)
			{
				nread = 0;
				return true;
			}
			if (errno == EINTR)
				continue;
			if (errno == EAGAIN || errno == EWOULDBLOCK)
			{
				if (!poll_fd(fd, POLLIN, deadline, error))
				{
					error = "response timed out";
					return false;
				}
				continue;
			}
			error = errno_message(errno, "recv failed");
			return false;
		}
	}

	bool tls_write_all(WOLFSSL* ssl, int fd, std::string_view data, clock_type::time_point deadline, std::string& error)
	{
		std::size_t sent = 0;
		while (sent < data.size())
		{
			const std::size_t remaining = data.size() - sent;
			const int chunk = remaining > 0x7fffffff ? 0x7fffffff : static_cast<int>(remaining);
			const int res = wolfSSL_write(ssl, data.data() + sent, chunk);
			if (res > 0)
			{
				sent += static_cast<std::size_t>(res);
				continue;
			}
			const int wssl_err = wolfSSL_get_error(ssl, res);
			if (wssl_err == WOLFSSL_ERROR_WANT_READ || wssl_err == WOLFSSL_ERROR_WANT_WRITE)
			{
				const short events = wssl_err == WOLFSSL_ERROR_WANT_READ ? POLLIN : POLLOUT;
				if (!poll_fd(fd, events, deadline, error))
					return false;
				continue;
			}
			error = wolfssl_error_string(wssl_err);
			return false;
		}
		return true;
	}

	bool tls_read_some(WOLFSSL* ssl, int fd, char* buffer, std::size_t capacity, clock_type::time_point deadline, int& nread, std::string& error)
	{
		for (;;)
		{
			errno = 0;
			const int res = wolfSSL_read(ssl, buffer, static_cast<int>(capacity));
			if (res > 0)
			{
				nread = res;
				return true;
			}
			const int wssl_err = wolfSSL_get_error(ssl, res);
			if (wssl_err == WOLFSSL_ERROR_WANT_READ || wssl_err == WOLFSSL_ERROR_WANT_WRITE)
			{
				const short events = wssl_err == WOLFSSL_ERROR_WANT_READ ? POLLIN : POLLOUT;
				if (!poll_fd(fd, events, deadline, error))
				{
					error = "response timed out";
					return false;
				}
				continue;
			}
			if (wssl_err == WOLFSSL_ERROR_ZERO_RETURN || res == 0)
			{
				nread = 0;
				return true;
			}
			// Peer closed the TCP connection without close_notify.
			if (wssl_err == WOLFSSL_ERROR_SYSCALL && errno == 0)
			{
				nread = 0;
				return true;
			}
			error = wolfssl_error_string(wssl_err);
			return false;
		}
	}
}

namespace clan::http
{
	struct client
	{
	};

	client* create_client(std::string& error)
	{
		error.clear();
		if (wolfSSL_Init() != WOLFSSL_SUCCESS)
		{
			error = "wolfSSL_Init failed";
			return nullptr;
		}

		client* handle = new (std::nothrow) client();
		if (!handle)
		{
			wolfSSL_Cleanup();
			error = "out of memory";
			return nullptr;
		}
		return handle;
	}

	void destroy_client(client* handle)
	{
		if (!handle)
			return;
		delete handle;
		wolfSSL_Cleanup();
	}

	post_result post(client* handle, std::string_view url_text, std::string_view body, std::vector<char>& response)
	{
		post_result result;

		if (!handle)
		{
			result.error = "HTTP client is not initialized";
			return result;
		}

		url_parts url;
		std::string parse_error;
		if (!parse_url(url_text, url, parse_error))
		{
			result.error = "invalid URL";
			result.detail = std::move(parse_error);
			return result;
		}

		const std::string request = build_request(url, body);

		addrinfo hints{};
		hints.ai_family = AF_UNSPEC;
		hints.ai_socktype = SOCK_STREAM;
		hints.ai_protocol = IPPROTO_TCP;

		addrinfo* raw_info = nullptr;
		const int gai = ::getaddrinfo(url.host.c_str(), url.port.c_str(), &hints, &raw_info);
		if (gai != 0 || !raw_info)
		{
			result.error = "getaddrinfo failed";
			result.detail = gai != 0 ? ::gai_strerror(gai) : "no addresses returned";
			return result;
		}
		addrinfo_guard info(raw_info);

		fd_guard sock;
		std::string connect_error = "no addresses to try";
		const auto connect_deadline = clock_type::now() + std::chrono::milliseconds(connect_timeout_ms);

		for (addrinfo* ai = raw_info; ai; ai = ai->ai_next)
		{
			fd_guard candidate;
			candidate.fd = ::socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
			if (candidate.fd < 0)
			{
				connect_error = errno_message(errno, "socket failed");
				continue;
			}

			if (::fcntl(candidate.fd, F_SETFD, FD_CLOEXEC) != 0)
			{
				connect_error = errno_message(errno, "fcntl(FD_CLOEXEC) failed");
				continue;
			}

			const int flags = ::fcntl(candidate.fd, F_GETFL, 0);
			if (flags < 0 || ::fcntl(candidate.fd, F_SETFL, flags | O_NONBLOCK) != 0)
			{
				connect_error = errno_message(errno, "fcntl(O_NONBLOCK) failed");
				continue;
			}

			if (!connect_with_timeout(candidate.fd, ai->ai_addr, ai->ai_addrlen, connect_deadline, connect_error))
				continue;

			sock.fd = candidate.fd;
			candidate.fd = -1;
			break;
		}

		if (sock.fd < 0)
		{
			result.error = "connection failed";
			result.detail = std::move(connect_error);
			return result;
		}

		const auto io_deadline = clock_type::now() + std::chrono::milliseconds(io_timeout_ms);

		ssl_ctx_guard tls_ctx;
		ssl_guard tls;

		if (url.tls)
		{
			tls_ctx.ctx = wolfSSL_CTX_new(wolfSSLv23_client_method());
			if (!tls_ctx.ctx)
			{
				result.error = "failed to create TLS context";
				return result;
			}

			wolfSSL_CTX_set_verify(tls_ctx.ctx, SSL_VERIFY_PEER, nullptr);
			if (wolfSSL_CTX_set_default_verify_paths(tls_ctx.ctx) != WOLFSSL_SUCCESS &&
				wolfSSL_CTX_load_system_CA_certs(tls_ctx.ctx) != WOLFSSL_SUCCESS)
			{
				result.error = "failed to load system CA certificates";
				result.detail = "wolfSSL_CTX_set_default_verify_paths and wolfSSL_CTX_load_system_CA_certs both failed";
				return result;
			}

			tls.ssl = wolfSSL_new(tls_ctx.ctx);
			if (!tls.ssl)
			{
				result.error = "failed to create TLS session";
				return result;
			}

			// IP literals have no DNS host name to verify; wolfSSL in this build
			// does not enable WOLFSSL_IP_ALT_NAME, so only the trust chain is checked.
			if (!is_ip_literal(url.host))
			{
				if (url.host.size() > 0xffff)
				{
					result.error = "host name is too long";
					return result;
				}
				if (wolfSSL_UseSNI(tls.ssl, WOLFSSL_SNI_HOST_NAME, url.host.data(), static_cast<unsigned short>(url.host.size())) != WOLFSSL_SUCCESS)
				{
					result.error = "failed to set TLS SNI";
					return result;
				}
				if (wolfSSL_check_domain_name(tls.ssl, url.host.c_str()) != WOLFSSL_SUCCESS)
				{
					result.error = "failed to configure TLS host name verification";
					return result;
				}
			}

			if (wolfSSL_set_fd(tls.ssl, sock.fd) != WOLFSSL_SUCCESS)
			{
				result.error = "failed to attach TLS session to the socket";
				return result;
			}

			for (;;)
			{
				const int ret = wolfSSL_connect(tls.ssl);
				if (ret == WOLFSSL_SUCCESS)
					break;
				const int wssl_err = wolfSSL_get_error(tls.ssl, ret);
				if (wssl_err == WOLFSSL_ERROR_WANT_READ || wssl_err == WOLFSSL_ERROR_WANT_WRITE)
				{
					const short events = wssl_err == WOLFSSL_ERROR_WANT_READ ? POLLIN : POLLOUT;
					if (!poll_fd(sock.fd, events, io_deadline, result.detail))
					{
						result.error = "TLS handshake failed";
						return result;
					}
					continue;
				}
				result.error = "TLS handshake failed";
				result.detail = wolfssl_error_string(wssl_err);
				return result;
			}
		}

		std::string write_error;
		const bool written = url.tls
			? tls_write_all(tls.ssl, sock.fd, request, io_deadline, write_error)
			: plain_write_all(sock.fd, request, io_deadline, write_error);
		if (!written)
		{
			result.error = "failed to send HTTP request";
			result.detail = std::move(write_error);
			return result;
		}

		response_parser parser;
		std::vector<char> read_buffer(recv_buffer_size);
		response_parser::result state = response_parser::result::need_more;

		while (state == response_parser::result::need_more)
		{
			int nread = 0;
			std::string read_error;
			const bool read_ok = url.tls
				? tls_read_some(tls.ssl, sock.fd, read_buffer.data(), read_buffer.size(), io_deadline, nread, read_error)
				: plain_read_some(sock.fd, read_buffer.data(), read_buffer.size(), io_deadline, nread, read_error);

			if (!read_ok)
			{
				result.error = "failed to read HTTP response";
				result.detail = std::move(read_error);
				return result;
			}

			if (nread == 0)
			{
				state = parser.finish();
				break;
			}

			state = parser.feed(read_buffer.data(), static_cast<std::size_t>(nread));
		}

		if (state == response_parser::result::error)
		{
			result.error = "malformed HTTP response";
			result.detail = parser.error();
			return result;
		}

		response = parser.take_body();
		result.ok = true;
		return result;
	}
}
