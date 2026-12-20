#include "stdafx.h"
#include "Emu/NP/clans_http.h"

#include <curl/curl.h>

LOG_CHANNEL(clan_log, "clans");

namespace clan::http
{
	struct client
	{
		CURL* curl = nullptr;
	};

	namespace
	{
		size_t curl_write_callback(void* data, size_t size, size_t nmemb, void* clientp)
		{
			const size_t realsize = size * nmemb;
			std::vector<char>* mem = static_cast<std::vector<char>*>(clientp);

			const size_t old_size = mem->size();
			mem->resize(old_size + realsize);
			memcpy(mem->data() + old_size, data, realsize);

			return realsize;
		}
	}

	client* create_client(std::string& error)
	{
		client* handle = new (std::nothrow) client();

		if (!handle)
		{
			error = "failed to allocate client";
			return nullptr;
		}

		handle->curl = curl_easy_init();

		if (!handle->curl)
		{
			clan_log.error("curl_easy_init failed");
			error = "curl_easy_init failed";
			delete handle;
			return nullptr;
		}

		const CURLcode err = curl_easy_setopt(handle->curl, CURLOPT_SSL_OPTIONS, CURLSSLOPT_NATIVE_CA);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_SSL_OPTIONS): %s", curl_easy_strerror(err));

		return handle;
	}

	void destroy_client(client* handle)
	{
		if (!handle)
			return;

		if (handle->curl)
		{
			curl_easy_cleanup(handle->curl);
			handle->curl = nullptr;
		}

		delete handle;
	}

	post_result post(client* handle, std::string_view url, std::string_view body, std::vector<char>& response)
	{
		if (!handle || !handle->curl)
			return {false, "curl handle is null", {}};

		CURL* curl = handle->curl;

		const std::string url_str(url);
		const std::string body_str(body);

		char err_buf[CURL_ERROR_SIZE];
		err_buf[0] = '\0';

		CURLcode err = curl_easy_setopt(curl, CURLOPT_URL, url_str.c_str());
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_URL): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_write_callback);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_WRITEFUNCTION): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_WRITEDATA, &response);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_WRITEDATA): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_ERRORBUFFER, err_buf);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_ERRORBUFFER): %s", curl_easy_strerror(err));

		// WARN: This disables certificate verification!
		err = curl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 0L);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_SSL_VERIFYHOST): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 0L);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_SSL_VERIFYPEER): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_POST, 1);
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_POST): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body_str.c_str());
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_POSTFIELDS): %s", curl_easy_strerror(err));

		err = curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, body_str.size());
		if (err != CURLE_OK) clan_log.error("curl_easy_setopt(CURLOPT_POSTFIELDSIZE): %s", curl_easy_strerror(err));

		err = curl_easy_perform(curl);

		if (err != CURLE_OK)
			return {false, curl_easy_strerror(err), err_buf};

		return {true, {}, {}};
	}
}
