import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup
import requests

import shutil, threading
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

SITE_URL = "https://leakgallery.com/"
API_BASE = "https://api.leakgallery.com/profile"
CDN_BASE = "https://cdn.leakgallery.com"

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

#MAX SIM CONNECTION
WORKERS = 8


def ask_model() -> str:
    while True:
        value = input("Model (e.g. meganfox): ").strip().strip("/")
        if not value:
            continue

        if value.startswith(("http://", "https://")):
            parts = [p for p in urlparse(value).path.split("/") if p]
            for i, part in enumerate(parts):
                if part.lower() in {"all", "videos", "photos"} and i > 0:
                    return parts[i - 1]
            return parts[-1] if parts else value

        return value


def ask_media_type() -> str:
    while True:
        choice = input("Download what? [1] All [2] Videos [3] Photos: ").strip().lower()
        if choice in {"1", "a", "all"}:
            return "All"
        if choice in {"2", "v", "video", "videos"}:
            return "Videos"
        if choice in {"3", "f", "p", "photo", "photos"}:
            return "Photos"
        print("Enter 1 for All 2 for Videos or 3 for Photos.")

    print()


def ask_value(env_name: str, prompt: str, default: str = "") -> str:
    env_val = os.environ.get(env_name, "").strip()
    if env_val:
        return env_val
    val = input(prompt).strip()
    return val or default


#TOKEN EXTRACT LOGIC
def find_key_in_json(obj, target: str = "APP_TOKEN") -> list[str]:
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == target and v:
                found.append(str(v))
            found.extend(find_key_in_json(v, target))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(find_key_in_json(item, target))
    return found


def extract_app_token(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    # 1. Check #ng-state JSON
    ng_state_tag = soup.find("script", id="ng-state")
    if ng_state_tag and ng_state_tag.string:
        try:
            data = json.loads(ng_state_tag.string)
            matches = find_key_in_json(data, "APP_TOKEN")
            if matches:
                return matches[0]
        except json.JSONDecodeError:
            pass

    # 2. Check HTML attributes
    for tag in soup.find_all(True):
        for attr, val in tag.attrs.items():
            if "app_token" in attr.lower() or "app-token" in attr.lower():
                if val:
                    return str(val)

    # 3. Fallback regex on raw HTML/scripts
    matches = re.findall(r'["\']?APP_TOKEN["\']?\s*[:=]\s*["\']([^"\']+)', html)
    if matches:
        return matches[0]

    return ""


def create_session() -> tuple[requests.Session, str]:
    session = requests.Session()
    session.headers.update(
        {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://leakgallery.com",
            "Referer": SITE_URL,
            "User-Agent": DEFAULT_UA,
        }
    )

    warmup_headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": SITE_URL,
    }
    response = session.get(SITE_URL, headers=warmup_headers, timeout=20)
    token = extract_app_token(response.text) if response.ok else ""
    session.headers["X-App-Token"] = token

    return session


def collect_media(session: requests.Session, model: str, media_type: str) -> list[str]:

    seen_urls = set()
    urls = []

    page=1
    while True:
        url = f"{API_BASE}/{model}/{page}"
        params = {"type":media_type, "sort":"MostRecent", "tag":0}

        response = session.get(url, params=params, timeout=20)
        if response.status_code in (401, 403):
            raise RuntimeError(f"Access denied")
        if response.status_code == 404:
            break
        response.raise_for_status()

        content_type = response.headers.get("Content-Type", "")
        if "application/json" not in content_type:
            raise RuntimeError(f"Non-JSON response ({content_type}): update token.")

        data = response.json()
        medias = data.get("medias") or []
        if not medias:
            break

        added_on_page = 0
        for item in medias:
            if not isinstance(item, dict):
                continue

            file_path = (item.get("file_path") or "").lstrip("/")
            if not file_path:
                continue

            cdn_url = f"{CDN_BASE}/{file_path}"
            if cdn_url not in seen_urls:
                seen_urls.add(cdn_url)
                urls.append(cdn_url)
                added_on_page += 1

        print(f"[PAGE {page}] +{added_on_page} files (total {len(urls)})")

        if added_on_page == 0 and page > 1:
            break

        page+=1

    return urls


def download_file(session: requests.Session, url: str, folder: str) -> str:

    SEGMENTS = 8
    PIECE = 8 * 1024 * 1024
    MIN_SEGMENTED = 16 * 1024 * 1024
    CHUNK = 1024 * 1024
    HDR = {"Accept": "*/*", "Accept-Encoding": "identity"}
    VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v")

    # One-time setup: larger connection pool + retries
    lock = download_file.__dict__.setdefault("_lock", threading.Lock())
    with lock:
        if not getattr(session, "_dl_ready", False):
            adapter = HTTPAdapter(
                pool_connections=100,
                pool_maxsize=100,
                max_retries=Retry(
                    total=3,
                    backoff_factor=0.5,
                    status_forcelist=(429, 500, 502, 503, 504),
                    allowed_methods=("GET", "HEAD"),
                ),
            )
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            session._dl_ready = True

    filename = os.path.basename(unquote(urlparse(url).path)) or "file.bin"
    destination = os.path.join(folder, filename)
    temp_path = destination + ".part"

    if os.path.exists(destination) and os.path.getsize(destination) > 0:
        return f"[SKIP] {filename}"

    try:
        # Videos: parallel ranged download
        if filename.lower().endswith(VIDEO_EXT):
            size, ranges_ok = 0, False
            with session.get(url, headers={**HDR, "Range": "bytes=0-0"},
                             stream=True, timeout=10) as r:
                if r.status_code == 206:
                    total = r.headers.get("Content-Range", "").split("/")[-1]
                    if total.isdigit():
                        size, ranges_ok = int(total), True

            if ranges_ok and size >= MIN_SEGMENTED:
                with open(temp_path, "wb") as f:
                    f.truncate(size)  # preallocate

                pieces = [(s, min(s + PIECE, size) - 1) for s in range(0, size, PIECE)]

                def fetch(start: int, end: int) -> None:
                    for attempt in range(3):  # retry only the failed piece
                        try:
                            with session.get(
                                url,
                                headers={**HDR, "Range": f"bytes={start}-{end}"},
                                stream=True,
                                timeout=(5, 30),
                            ) as r:
                                if r.status_code != 206:
                                    raise RuntimeError(f"Range ignored (HTTP {r.status_code})")
                                with open(temp_path, "r+b") as f:
                                    f.seek(start)
                                    for chunk in r.iter_content(CHUNK):
                                        f.write(chunk)
                            return
                        except Exception:
                            if attempt == 2:
                                raise

                with ThreadPoolExecutor(max_workers=min(SEGMENTS, len(pieces))) as pool:
                    for fut in [pool.submit(fetch, s, e) for s, e in pieces]:
                        fut.result()

                os.replace(temp_path, destination)
                return f"[OK]   {filename}"

        # Photos / no Range support: simple download
        with session.get(url, headers=HDR, stream=True, timeout=(5, 30)) as r:
            r.raise_for_status()
            with open(temp_path, "wb", buffering=CHUNK) as f:
                shutil.copyfileobj(r.raw, f, length=CHUNK)
        os.replace(temp_path, destination)
        return f"[OK]   {filename}"

    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


def main() -> None:
    model = ask_model()
    media_type = ask_media_type()

    session = create_session()

    folder = f"{model}_{media_type.lower()}"
    os.makedirs(folder, exist_ok=True)

    urls = collect_media(session, model, media_type)
    print()
    print(f"Total files to download: {len(urls)}")
    print()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(download_file, session, url, folder) for url in urls]
        for future in as_completed(futures):
            try:
                print(future.result())
            except Exception as exc:
                print(f"[ERR] {exc}")


if __name__ == "__main__":
    main()
