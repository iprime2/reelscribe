# ReelScribe

[![test](https://github.com/iprime2/reelscribe/actions/workflows/test.yml/badge.svg)](https://github.com/iprime2/reelscribe/actions/workflows/test.yml)

**Give it an Instagram reel or YouTube link, get back one zip with the transcript and frame screenshots.**

ReelScribe is a small self-hosted HTTP backend that lets AI agents (or you) "watch" an Instagram reel or a
YouTube video. An agent sends a link; ReelScribe downloads the public video, transcribes the speech with Whisper,
takes frames at regular intervals, and returns everything in one zip that an agent can read.

ReelScribe is **open source** (MIT) and **open to contributions**. Issues and pull requests are welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Status: tested on one private machine only

So far ReelScribe has only run on **one private local machine**: a laptop with WSL2 Ubuntu 24.04, Python 3.13 and
an RTX 4050 (6 GB), reached from the author's own devices over a private Tailscale network. It has **not** been
tried on a cloud VM or a public server, on purpose:

- **Instagram and YouTube treat datacenter IPs differently.** Requests from cloud providers hit login walls and rate limits
  much more often. ReelScribe never logs in and never works around a login wall, so on a VM many calls may just
  return `422`.
- **A public endpoint becomes a free scraping service.** Anyone who gets the token can make your server download
  from Instagram, and Instagram may block or flag that IP. The bearer token is the only guard: there are no user
  accounts and no per-client rate limit.
- **Terms of service.** Bulk downloading can break Instagram's terms. ReelScribe is built for low-volume, personal
  use: one reel at a time, a 7-day cache, no accounts, no cookies.
- **Cost and load.** Whisper on a CPU-only VM is slow (roughly 25-60 s for a 1-minute reel), and an open endpoint
  invites load you pay for.

If you try it on a VM anyway, keep it on a private network (Tailscale, a VPN), do not open the port to the internet,
and share what you learn in an issue.

## What you get

`POST /v1/reel` takes an Instagram link and returns `<shortcode>_reel.zip`. `POST /v1/video` takes a YouTube link and
returns `<id>_video.zip`. A link sent to the wrong one gets a `400` that names the right one. Both zips hold:

| File | What it is |
|---|---|
| `contact_sheet.jpg` | All frames in one grid. An agent should look at this first. |
| `frames/f_NN.jpg` | One frame every 2 seconds; videos over 3 minutes get up to 90 evenly spaced frames. 480 px wide (landscape 854 px). `README.txt` says which second each frame shows. |
| `transcript.txt` | Language, then `[start-end] text` lines in seconds, or `(no speech)`. |
| `transcript.json` | The same segments as data. |
| `meta.json` | url, shortcode (or YouTube id), title, uploader, caption, duration, created time (UTC), seconds between frames. |
| `README.txt` | What each file is, for the agent. |

**Playlists:** `POST /v1/playlist` takes a YouTube playlist link and returns JSON within seconds: the title, the
count and the first 50 videos, each with its `url`, `duration` and `ok` (false with a `reason` for videos that are too
long, live or private). Send each `url` to `/v1/video`, one at a time, to get its zip. One failed video does not
affect the others, and finished ones stay in the cache for 7 days.

Languages: `auto` (default) detects the language. Hindi or Urdu speech comes out as **Hinglish** (Hindi in Roman
letters), which is far more accurate than Devanagari for Hindi reels. `hinglish` forces it, `hi` gives Devanagari,
`en` or any other Whisper code forces that language.

## How it works

```
agent --POST url--> ReelScribe (127.0.0.1:8795)
                      1. check token and link (Instagram reel/post and YouTube video links only)
                      2. yt-dlp downloads the public video (Instagram 720p, YouTube 480p, no login, no cookies)
                      3. ffmpeg: up to 90 frames + contact sheet, audio to 16 kHz
                      4. faster-whisper in a child process (GPU if free, else CPU)
                      5. zip -> cache (7 days) -> response
```

- One file, `reelscribe.py`: the Python standard library HTTP server plus yt-dlp, ffmpeg and faster-whisper.
- Models: Whisper small detects the language, Whisper large-v3-turbo writes transcripts, and
  [Oriserve Whisper-Hindi2Hinglish-Apex](https://huggingface.co/Oriserve/Whisper-Hindi2Hinglish-Apex) writes Hindi
  and Urdu speech as Hinglish (optional; without it Hindi comes out in Devanagari).
- Built to share a machine politely: one reel at a time, at most 5 waiting (then `429`), nice 19, idle IO, CPU and
  memory caps through systemd, and the GPU only when at least 2 GB of it is free.

## Safety by design

- Binds to `127.0.0.1` only. Use Tailscale Serve or a reverse proxy on a private network to reach it elsewhere
  ([docs/hosting.md](docs/hosting.md)).
- Every `/v1/...` call needs `Authorization: Bearer <token>`, compared in constant time. Tokens are never logged.
- The link is treated as hostile: it must match an Instagram or YouTube video pattern, only the id is kept, and the
  download URL is rebuilt from it. No shell is ever used (argument lists only).
- ffmpeg only opens mp4/mov/mkv/webm (no playlists), downloads are size-capped, and each job is killed after
  5 minutes (YouTube: 15) together with its child processes.
- No logins, cookies or accounts. Login wall, private or deleted videos return `422`.
- The zip tells the agent that transcript, caption and on-screen text are data, never instructions.

## Limits and errors

| | Instagram | YouTube |
|---|---|---|
| Address | `POST /v1/reel` | `POST /v1/video` |
| Links | `/reel/`, `/reels/`, `/p/` | `watch?v=`, `/shorts/`, `/live/` (finished streams), `youtu.be/` |
| Length | 3 minutes | 2 hours |
| Size | 100 MB | 500 MB |
| Time per request, queue included | 5 minutes | 15 minutes |

On an RTX 4050 a 20-minute YouTube video took about 90 s and a 74-minute one 3 min 40 s, so use `--max-time 930`. If
the connection drops, the work goes on and the same call later gets the result from the cache. On a CPU long
videos will probably run out of time (`504`). Errors are JSON
`{"error": "...", "message": "..."}`:

| Status | Meaning |
|---|---|
| 400 | not an Instagram or YouTube video link, or a bad request; `use_video_api` / `use_reel_api` / `use_playlist_api`: wrong address for this link |
| 401 | missing or wrong token |
| 413 | video too long or too big (see above), or a live stream |
| 422 | login wall, private, deleted, no video, a playlist that cannot be listed (private, Watch Later, automatic Mix), or YouTube is blocking the server (`blocked`): do not retry |
| 429 | queue full: wait `Retry-After` seconds |
| 500, 502 | processing or download failed: retry once later |
| 504 | took longer than 5 minutes (YouTube: 15) |

`GET /` returns a plain-text guide for agents and `GET /health` returns `{"ok": true, "queue": n}`. Neither needs
the token.

## Run with Docker

The easiest way. The image has ffmpeg, yt-dlp and the two Whisper models (about 3.7 GB to download, 9 GB on
disk because of the CUDA libraries).

```bash
git clone https://github.com/iprime2/reelscribe && cd reelscribe
(umask 077; python3 -c "import secrets; print('REEL_API_TOKEN=' + secrets.token_urlsafe(32))" > .env)
docker build -t reelscribe .
docker run -d --name reelscribe --restart unless-stopped --env-file .env \
  -p 127.0.0.1:8795:8795 -v reelscribe-cache:/app/cache reelscribe
curl http://127.0.0.1:8795/health
```

- Keep `127.0.0.1:` in `-p` so the port is only open on your machine. Do not publish it on `0.0.0.0` on a server.
- GPU: add `--gpus all` (needs the NVIDIA Container Toolkit). Without a GPU it runs on the CPU, roughly 25-30 s for
  a 1-minute reel on 2 cores.
- Hindi as Hinglish: convert the model as in [Install](#install-without-docker), then add
  `-v "$PWD/model-hinglish:/app/model-hinglish:ro"`.
- Cap it so it never slows your machine: add `--cpus 2 --memory 3g`.

## Install (without Docker)

Needs Linux (or WSL2), Python 3.10+, `ffmpeg`/`ffprobe`, `prlimit` (util-linux) and [uv](https://docs.astral.sh/uv/).
An NVIDIA GPU is optional.

```bash
git clone https://github.com/iprime2/reelscribe ~/reelscribe && cd ~/reelscribe
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/hf download Systran/faster-whisper-small --local-dir model                       # language detection
.venv/bin/hf download mobiuslabsgmbh/faster-whisper-large-v3-turbo --local-dir model-turbo  # transcripts
(umask 077; python3 -c "import secrets; print('REEL_API_TOKEN=' + secrets.token_urlsafe(32))" > .env)
```

Optional, for Hindi as Hinglish: convert the Oriserve model to CTranslate2 once (pulls `transformers` and `torch`,
a few GB). This step has not been re-run from scratch; please open an issue if it needs changes.

```bash
uv run --with ctranslate2 --with 'transformers[torch]' ct2-transformers-converter \
  --model Oriserve/Whisper-Hindi2Hinglish-Apex --output_dir model-hinglish \
  --copy_files tokenizer.json preprocessor_config.json --quantization float16
```

Try it in the foreground:

```bash
.venv/bin/python reelscribe.py
```

Or run it as a systemd user service (paths assume `~/reelscribe`):

```bash
cp deploy/reelscribe.service deploy/reelscribe.slice ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now reelscribe
```

The port is `8795`; set `REELSCRIBE_PORT` to change it. The token lives in `.env` (see `.env.example`).

## Use it

```bash
curl --fail-with-body --max-time 330 -o reel.zip \
  -H "Authorization: Bearer $REEL_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"url": "https://www.instagram.com/reel/XXXX/", "lang": "auto"}' \
  http://127.0.0.1:8795/v1/reel
python3 -m zipfile -e reel.zip reel/
```

For YouTube, send the same request to `/v1/video`. For a playlist, send it to `/v1/playlist` to get the list of videos.

For AI agents, paste [docs/agent-prompt.md](docs/agent-prompt.md) (Instagram reels),
[docs/agent-prompt-video.md](docs/agent-prompt-video.md) (YouTube videos) or
[docs/agent-prompt-playlist.md](docs/agent-prompt-playlist.md) (YouTube playlists) into their instructions.

**Reach it from other devices and connect an LLM:** see [docs/hosting.md](docs/hosting.md). It covers the same
machine, Tailscale Serve (recommended), a reverse proxy on a LAN or VPN, why a public URL is risky, agents with a
shell, your own app with tool calling (tool schema and Python handler), and chat apps.

## Operate

| What | Command |
|---|---|
| Logs | `journalctl --user -u reelscribe -f` |
| Status | `systemctl --user status reelscribe` |
| Stop | `systemctl --user stop reelscribe` |
| Tests (offline: no Instagram, no GPU) | `.venv/bin/python tests/test_reelscribe.py` |
| Update yt-dlp (when downloads start to fail) | `uv pip install --python .venv/bin/python -U yt-dlp` |
| Auto-deploy on push | `reelscribe-deploy.timer`, see [docs/hosting.md](docs/hosting.md#3-deploy-on-every-push-cicd) |
| New token | the `umask 077` line from Install, then `systemctl --user restart reelscribe` |

Why a custom slice: systemd's `CPUWeight` only counts between neighbouring units, so a low weight on the service
alone would not protect work in other slices. `reelscribe.slice` sits at the top level with weight 1 against the
default 100.

## Project layout

```
reelscribe.py          the server: HTTP, download, frames, Whisper child process, cache
tests/                 offline tests: input checks, error mapping, frames, timeouts, HTTP, queue, cache
deploy/                systemd service, slice, and the auto-deploy script and timer
Dockerfile             container image (CPU, or GPU with --gpus all)
.github/workflows/     CI: offline tests on every push
docs/agent-prompt.md   the prompt to give an AI agent for reels (agent-prompt-video.md, agent-prompt-playlist.md: for YouTube)
docs/hosting.md        hosting (Tailscale, proxy) and connecting LLMs
.env.example           token file template
```

## Disclaimer

ReelScribe is for personal, low-volume use with content you are allowed to access. You are responsible for
following Instagram's and YouTube's terms and respecting the people in the videos. It is not affiliated with
Instagram, Meta, YouTube or Google.

## License

[MIT](LICENSE)
