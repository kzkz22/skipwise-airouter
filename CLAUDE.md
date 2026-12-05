# dwyt-airouter

The **dwyt** AI router for an always-on machine: LiteLLM (stable names, cloud fallback; optional) in front of
llama-swap, which alone owns the GPU queue and starts/stops the GPU host's containers. Starters: local Docker,
Docker over SSH, Unraid API (port of the old `unraid-container.sh`); optional Wake-on-LAN step. One `models.yaml`
generates the LiteLLM and llama-swap configs and the GPU host's download list.

Lessons to keep from the old setup: a Whisper job is ONE long streamed request through llama-swap (so the GPU
is not swapped away mid-job); llama-swap selectors never retry, which is why LiteLLM stays for fallback.

Status: round 2 implemented; verified locally with the real llama-swap v262 binary, a fake `docker` and the
real (faked-ML) Whisper worker; not yet run against a real GPU host. Source of truth: `dwyt-docs`. License: MIT.

## Layout

| Path | Role |
| --- | --- |
| `dwyt_airouter/config.py` | `models.yaml` reader with strict validation (Hungarian errors naming the key); `extra_containers[].models` = names served by that container (e.g. vLLM), 0.5 |
| `dwyt_airouter/generate.py` | llama-swap.yaml, litellm.yaml (each name with `model_info.dwyt` = `describe()`: what runs behind it, for dwyt's Runners page; local names carry `gpu` = `gpu_host.gpu`, a label for the step list, 0.4), models.ini (llama-server router presets), downloads.json, ports.env |
| `dwyt_airouter/starters.py` | Docker (local / `-H ssh://`) and Unraid GraphQL: state/start/stop of existing containers |
| `dwyt_airouter/container.py` | llama-swap `cmd`/`cmdStop`: wake, stop other GPU containers, start, stay alive while running |
| `dwyt_airouter/wake.py` | Wake-on-LAN magic packet, wait until reachable |
| `deploy/` | systemd units (`dwyt-llama-swap`, `dwyt-litellm`, user `airouter`), env examples |

GGUF files live on the GPU host under `gguf/<owner>/<repo>/<path>` (downloads.json version 2; repos often share
file names such as `mmproj-F16.gguf`); models.ini points there. `chat-template-kwargs` is a JSON object string.

Pinned: llama-swap v266 (docs, CI `-validate`; v262 → v266 checked: same config, aliases, swaps, a 300 MB /upstream body still passes — /upstream has no body cap), LiteLLM 1.106.2 (checked against the generated config: names, model_info.dwyt, streaming, fallbacks). `llama-swap.yaml` keeps `${PID}` literal for
llama-swap's macro. Without LiteLLM, stable names become llama-server presets (no fallback). A container model
(`extra_containers[].models`) is an alias of its container's entry and a LiteLLM name; the container's server must
answer to that name; without LiteLLM no stable name may point at it. `thinking_budget` (0.6.1) → LiteLLM `extra_body.thinking_token_budget` (vLLM ends the thinking there). `foreign_scripts: block` (0.6.2, decision 19.44) → LiteLLM `extra_body.structured_outputs.regex` = `generate.FOREIGN_SCRIPTS_REGEX` (no Cyrillic, Hebrew, Arabic, Indic, Thai, Hangul, CJK or full-width forms in the answer; the thinking is free); vLLM takes one structured-output constraint, so a request with `response_format` gets HTTP 400 on such a name (the runner then asks again without JSON mode). `whisper.device: cpu` (0.6): the worker is
not a GPU container (not stopped by, and does not stop, the GPU ones); llama-swap gets `routing` groups: `gpu`
(swap, exclusive) and `cpu` (persistent), so loading a GPU model never cuts a Whisper job off.

Repository: kzkz22/skipwise-airouter (renamed from dwyt-airouter, decision 19.19). Only the repository name and links
changed: commands, package names, folders, services, containers and images keep their dwyt names, because the
owner's LXCs run them by those names. Never rename them without a migration.

## Conventions

- The owner writes in Hungarian. User-facing docs (`README.md`, `docs/`) and any UI are Hungarian;
  code, comments and this file are English.
- The plan and the decision log live in `dwyt-docs` (`docs/terv.md`, section 21). Read the relevant
  sections before changing anything; when a decision changes, update it there in the same piece of work.
- The central–runner protocol is specified in `dwyt-docs/docs/protokoll.md`; both sides follow it.
- Never commit tokens or keys (API keys, OAuth secrets, runner/MCP tokens). Secrets live in env files or
  the runner's local store, never in the repo.
- Add a test for every behaviour change.
- The old system (`yt-transcribe`, `yt-transcribe-webui`) stays separate and unchanged; code may be
  ported from it, but nothing here may depend on it at runtime.
