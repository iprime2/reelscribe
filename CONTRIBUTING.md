# Contributing to ReelScribe

Thanks for helping. Issues, ideas and pull requests are all welcome.

## Good first contributions

- Reports from other setups: a cloud VM, macOS, a different GPU, CPU only. What worked, what broke, how fast.
- Better transcripts for other languages and mixed-language reels.
- Packaging: an install script, a smaller CPU-only image, a pre-converted Hinglish model download.
- Clearer errors when Instagram changes something (also try updating yt-dlp first).

## How to work on it

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python tests/test_reelscribe.py   # offline: no Instagram, no GPU, needs ffmpeg
```

Please keep these:

- **Small and readable.** One server file, the standard library where it does the job, few dependencies.
- **Tests pass**, and new logic comes with a check in `tests/test_reelscribe.py`.
- **Safety rules stay.** Localhost bind, bearer token in constant time, the link treated as hostile, no shell,
  size and time limits, no secrets in logs.
- **No Instagram or YouTube login, cookies, accounts, proxies or tricks around login walls and rate limits.** Pull requests
  that add them will not be merged.

## Security problems

Please do not open a public issue for a security hole. Use GitHub's "Report a vulnerability" (Security tab) instead.
