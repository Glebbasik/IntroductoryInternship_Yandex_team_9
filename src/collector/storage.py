import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def _raw_file_path(company_id, url, source="official_website"):
    key = f"{source}:{url}".encode("utf-8")
    url_hash = hashlib.sha256(key).hexdigest()
    filename = f"{company_id}_{url_hash}.json"
    return Path("data/raw") / filename


def save_raw_response(company_id, source, result):
    url = result["url"]
    file_path = _raw_file_path(company_id, url, source)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    raw_data = {
        "company_id": company_id,
        "source": source,
        "url": url,
        "final_url": result.get("final_url"),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "http_status": result["http_status"],
        "raw_content": result["raw_content"],
    }
    if "json_data" in result:
        raw_data["json_data"] = result["json_data"]

    temp_path = file_path.with_suffix(".tmp")

    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(raw_data, file, ensure_ascii=False, indent=4)

    temp_path.replace(file_path)
    return file_path


def is_url_saved(company_id, url, source="official_website"):
    file_path = _raw_file_path(company_id, url, source)

    if not file_path.exists():
        return False

    try:
        with open(file_path, "r", encoding="utf-8") as file:
            data = json.load(file)

        required_fields = [
            "company_id",
            "source",
            "url",
            "fetched_at",
            "http_status",
            "raw_content",
        ]

        for field in required_fields:
            if field not in data:
                return False

        if data["company_id"] != company_id or data["url"] != url:
            return False

        status = data["http_status"]
        return isinstance(status, int) and 200 <= status < 300 and data["raw_content"] is not None

    except (json.JSONDecodeError, OSError, TypeError):
        return False


def log_error(company_id, url, error, http_status=None, source="official_website"):
    log_path = Path("data/search_log.csv")
    log_path.parent.mkdir(parents=True, exist_ok=True)

    file_exists = log_path.exists()

    with open(log_path, "a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "company_id",
                "source",
                "url",
                "attempted_at",
                "error",
                "http_status",
            ],
        )

        if not file_exists or log_path.stat().st_size == 0:
            writer.writeheader()

        writer.writerow({
            "company_id": company_id,
            "source": source,
            "url": url,
            "attempted_at": datetime.now(timezone.utc).isoformat(),
            "error": error,
            "http_status": http_status,
        })
