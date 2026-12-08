import requests


def fetch_page(url):
    try:
        response = requests.get(
            url,
            timeout=15,
            allow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                )
            },
        )

        if response.apparent_encoding:
            response.encoding = response.apparent_encoding

        return {
            "url": url,
            "final_url": response.url,
            "http_status": response.status_code,
            "raw_content": response.text,
            "error": None,
        }

    except requests.RequestException as error:
        return {
            "url": url,
            "final_url": None,
            "http_status": None,
            "raw_content": None,
            "error": str(error),
        }