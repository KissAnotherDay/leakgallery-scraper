# Media Downloader

A command-line script that collects all media (videos and photos) of a given profile from leakgallery them in parallel.

## Features

- Paginated collection of media URLs (All / Videos / Photos)
- Multi-file parallel downloads using a thread pool
- Videos are split into 8 MB pieces and downloaded over multiple connections using HTTP Range requests
- Automatic fallback to a simple download when the server does not support Range
- Resumable runs: existing files are skipped, partial files use a `.part` suffix and are cleaned up on error
- Connection pooling and automatic retries (429 / 5xx) with backoff

## Requirements

- Python 3.9 or newer
- Dependencies listed in `requirements.txt`

## Installation

```bash
python -m venv venv

# Linux / macOS
source venv/bin/activate

# Windows
venv\Scripts\activate

pip install -r requirements.txt
```

## Usage

```bash
python downloader.py
```

The script will ask for:

1. **Model**: the profile name or a full profile URL (e.g. `meganfox`)
2. **Media type**: `1` All, `2` Videos, `3` Photos

Files are saved in a folder named `<model>_<type>` (e.g. `meganfox_videos`) in the current directory.

## Configuration

Settings are defined at the top of the script and inside `download_file`:

| Setting | Location | Default | Description |
|---|---|---|---|
| `WORKERS` | top of script | `8` | Files downloaded at the same time |
| `SEGMENTS` | `download_file` | `8` | Parallel connections per video |
| `PIECE` | `download_file` | `8 MB` | Size of each video piece |
| `MIN_SEGMENTED` | `download_file` | `16 MB` | Files smaller than this use a simple download |

Maximum simultaneous connections is roughly `WORKERS × SEGMENTS`.

## Tuning

- **Errors 429 or connection resets**: lower `SEGMENTS` (e.g. 4) and/or `WORKERS`
- **Bandwidth not saturated**: raise `SEGMENTS` (12-16)
- **Already saturating your line with one connection**: segmenting will not help, the limit is your network

## Troubleshooting

| Problem | Likely cause |
|---|---|
| `Access denied` | Token missing or expired: run the script again to fetch a new one |
| `Non-JSON response` | Token not found in the page or the site changed its markup |
| `Range ignored (HTTP 200)` | The server does not support Range requests for that file |
| Empty token | Check `extract_app_token` against the current site HTML |

## Disclaimer

Use this tool only for content you have the right to access and download, and respect the terms of service of the site and the applicable laws.
