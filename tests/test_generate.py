import json
import re

import pytest
import yaml
from conftest import BASE, ROOT, write_config

from dwyt_airouter import cli, generate
from dwyt_airouter.config import ConfigError, load


def test_example_config_is_valid(tmp_path):
    assert cli.main(["--config", str(ROOT / "models.example.yaml"), "generate", "--out", str(tmp_path)]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {"llama-swap.yaml", "litellm.yaml", "models.ini",
                                                    "downloads.json", "ports.env"}


def test_generated_configs(tmp_path):
    cfg = load(write_config(tmp_path, BASE))
    swap = generate.llama_swap(cfg)
    llama, whisper = swap["models"]["llama-server"], swap["models"]["whisper"]
    assert llama["aliases"] == ["Qwen-Gnrl", "Qwen-Code"]
    assert llama["proxy"] == "http://127.0.0.1:8001"
    assert llama["cmd"].endswith(f"--config {cfg.path} container run llama-server")
    assert llama["cmdStop"].endswith("container stop llama-server ${PID}")
    assert whisper["unlisted"] is True and whisper["ttl"] == 600 and whisper["proxy"].endswith(":8766")

    lite = generate.litellm(cfg)
    by_name = {e["model_name"]: e for e in lite["model_list"]}
    assert by_name["Qwen-Code"]["litellm_params"]["api_base"] == "http://127.0.0.1:8080/v1"
    assert by_name["osszefoglalo"]["litellm_params"]["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert "extra_body" not in by_name["auto"]["litellm_params"]
    assert by_name["cloud/flash-gyors"]["litellm_params"]["extra_body"] == {"reasoning": {"enabled": False}}
    assert by_name["cloud/flash"]["litellm_params"]["api_key"] == "os.environ/OPENROUTER_API_KEY"
    assert lite["router_settings"]["fallbacks"] == [{"auto": ["cloud/flash"]}, {"osszefoglalo": ["cloud/flash-gyors"]}]
    assert "osszefoglalo-helyi" not in json.dumps(lite["router_settings"])  # own recordings never go to the cloud

    ini = generate.models_ini(cfg)
    assert ("[Qwen-Code]\nmodel = /models/gguf/org/Qwen-GGUF/Qwen-Q4.gguf\n"
            "mmproj = /models/gguf/org/Qwen-GGUF/mmproj-F16.gguf") in ini
    assert "temp = 0.7" in ini and "[osszefoglalo]" not in ini

    dl = generate.downloads(cfg)
    assert dl["version"] == 2  # each repo in its own folder (dwyt-gpu download)
    assert dl["files"] == [{"repo": "org/Qwen-GGUF", "path": "Qwen-Q4.gguf"},
                           {"repo": "org/Qwen-GGUF", "path": "mmproj-F16.gguf"}]
    assert [s["repo"] for s in dl["snapshots"]] == ["Systran/faster-whisper-large-v3",
                                                    "pyannote/speaker-diarization-community-1"]


def test_without_litellm_stable_names_become_presets(tmp_path):
    text = BASE.split("cloud:")[0] + """
names:
  - {name: osszefoglalo-helyi, model: Qwen-Gnrl, thinking: false}
litellm: {enabled: false}
"""
    cfg = load(write_config(tmp_path, text))
    assert generate.llama_swap(cfg)["models"]["llama-server"]["aliases"] == ["Qwen-Gnrl", "Qwen-Code",
                                                                            "osszefoglalo-helyi"]
    ini = generate.models_ini(cfg)
    assert '[osszefoglalo-helyi]\nmodel = /models/gguf/org/Qwen-GGUF/Qwen-Q4.gguf\nctx-size = 32768\ntemp = 0.7\n' \
           'chat-template-kwargs = {"enable_thinking": false}' in ini
    assert "litellm.yaml" not in generate.outputs(cfg)


def test_write_reports_only_changes(tmp_path):
    cfg = load(write_config(tmp_path, BASE))
    out = tmp_path / "out"
    assert len(generate.write(cfg, out)) == 5
    assert generate.write(cfg, out) == []
    yaml.safe_load((out / "llama-swap.yaml").read_text())
    assert "SWAP_LISTEN=0.0.0.0:8080" in (out / "ports.env").read_text()


@pytest.mark.parametrize("change, message", [
    (("starter: docker", "starter: podman"), "starter"),
    (("model: Qwen-Code, fallback", "model: Nope, fallback"), "ismeretlen modellre"),
    (("file: org/Qwen-GGUF/Qwen-Q4.gguf\n    args", "file: org/Qwen-GGUF/../x.gguf\n    args"), "fájl alakja"),
    (("args: {ctx-size: 32768", "args: {port: 1, ctx-size: 32768"), "kapcsolót"),
    (("models: [large-v3]", "models: [tiny]"), "Whisper-modell"),
    (("name: Qwen-Code", "name: Qwen-Gnrl"), "kétszer"),
    (("version: 1", "version: 1\nunknown: 3"), "ismeretlen kulcs"),
    (("container: dwyt-whisper", "container: dwyt-llama"), "ugyanazt a konténert"),
])
def test_config_errors(tmp_path, change, message):
    old, new = change
    with pytest.raises(ConfigError, match=message):
        load(write_config(tmp_path, BASE.replace(old, new, 1)))


def test_fallback_and_cloud_need_litellm(tmp_path):
    with pytest.raises(ConfigError, match="LiteLLM"):
        load(write_config(tmp_path, BASE + "litellm: {enabled: false}\n"))


def test_starter_specific_settings(tmp_path):
    with pytest.raises(ConfigError, match="ssh"):
        load(write_config(tmp_path, BASE.replace("starter: docker", "starter: docker-ssh\n  address: 10.0.0.2")))
    with pytest.raises(ConfigError, match="unraid_url"):
        load(write_config(tmp_path, BASE.replace("starter: docker", "starter: unraid\n  address: 10.0.0.2")))
    with pytest.raises(ConfigError, match="wake"):
        load(write_config(tmp_path, BASE.replace("starter: docker", "starter: docker\n  wake: {mac: 'aa:bb:cc:dd:ee:ff'}")))
    cfg = load(write_config(tmp_path, BASE.replace(
        "starter: docker", "starter: docker-ssh\n  address: 10.0.0.2\n  ssh: root@10.0.0.2\n"
        "  wake: {mac: 'aa:bb:cc:dd:ee:ff', wait_s: 100}")))
    assert generate.llama_swap(cfg)["healthCheckTimeout"] == 280


def test_cli_reports_config_errors(tmp_path, capsys):
    assert cli.main(["--config", str(tmp_path / "missing.yaml"), "generate", "--out", str(tmp_path)]) == 2
    assert "nem olvasható" in capsys.readouterr().err


@pytest.mark.skipif(not __import__("os").environ.get("LLAMA_SWAP_BIN"), reason="LLAMA_SWAP_BIN not set")
def test_llama_swap_accepts_the_generated_config(tmp_path):
    import os
    import subprocess
    cli.main(["--config", str(ROOT / "models.example.yaml"), "generate", "--out", str(tmp_path)])
    proc = subprocess.run([os.environ["LLAMA_SWAP_BIN"], "--config", str(tmp_path / "llama-swap.yaml"), "-validate"],
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_template_switches_are_checked_and_kept_when_a_name_turns_thinking_off(tmp_path):
    text = BASE.split("cloud:")[0].replace(
        "args: {ctx-size: 32768, temp: 0.7}",
        "args: {ctx-size: 32768, temp: 0.7, chat-template-kwargs: '{\"preserve_thinking\": true}'}") + """
names:
  - {name: osszefoglalo-helyi, model: Qwen-Gnrl, thinking: false}
litellm: {enabled: false}
"""
    ini = generate.models_ini(load(write_config(tmp_path, text)))
    assert 'chat-template-kwargs = {"preserve_thinking": true, "enable_thinking": false}' in ini
    assert '[Qwen-Gnrl]\nmodel = /models/gguf/org/Qwen-GGUF/Qwen-Q4.gguf\nctx-size = 32768\ntemp = 0.7\n' \
           'chat-template-kwargs = {"preserve_thinking": true}' in ini
    with pytest.raises(ConfigError, match="JSON-objektum"):
        load(write_config(tmp_path, text.replace('\'{"preserve_thinking": true}\'', "'preserve_thinking'")))


def test_every_name_says_what_runs_behind_it(tmp_path):
    text = BASE.replace("args: {ctx-size: 32768, temp: 0.7}",
                        "args: {ctx-size: 32768, temp: 0.7, reasoning-budget: 2048}").replace(
        "  - {name: osszefoglalo-helyi, model: Qwen-Gnrl, thinking: false}",
        "  - {name: osszefoglalo-helyi, model: Qwen-Gnrl, thinking: false}\n"
        "  - {name: kerdes, model: Qwen-Gnrl, thinking: true, fallback: cloud/flash, description: Saját leírás}")
    cfg = load(write_config(tmp_path, text))
    info = {e["model_name"]: e["model_info"]["dwyt"] for e in generate.litellm(cfg)["model_list"]}
    assert info["Qwen-Gnrl"] == {"where": "local", "target": "Qwen-Gnrl", "target_label": "Qwen, általános beállítás",
                                 "context": 32768, "vision": False, "description": "Általános feladatok",
                                 "thinking": True, "thinking_budget": 2048, "fallback": []}
    assert info["osszefoglalo"]["thinking"] is False and "thinking_budget" not in info["osszefoglalo"]
    assert info["osszefoglalo"]["description"] == "Nyilvános videók összefoglalója és fordítása"
    assert info["osszefoglalo"]["fallback"] == [{"target": "openrouter/qwen/flash", "target_label": "qwen/flash",
                                                 "where": "cloud", "provider": "OpenRouter", "thinking": False,
                                                 "name": "cloud/flash-gyors"}]
    assert info["osszefoglalo-helyi"]["fallback"] == [] and "csak helyi" in info["osszefoglalo-helyi"]["description"]
    assert info["kerdes"]["description"] == "Saját leírás" and info["kerdes"]["thinking_budget"] == 2048
    assert info["cloud/flash"]["where"] == "cloud" and info["cloud/flash"]["provider"] == "OpenRouter"
    with pytest.raises(ConfigError, match="200 karakter"):
        load(write_config(tmp_path, text.replace("Saját leírás", "x" * 201)))
    assert "gpu" not in info["Qwen-Gnrl"]  # no card named: no label
    # the GPU host's card, for Skipwise's step list ("GPU-gép · RTX 3090")
    cfg = load(write_config(tmp_path, text.replace("  starter: docker\n", "  starter: docker\n  gpu: ' RTX  3090 '\n")))
    info = {e["model_name"]: e["model_info"]["dwyt"] for e in generate.litellm(cfg)["model_list"]}
    assert info["Qwen-Gnrl"]["gpu"] == "RTX 3090" and info["kerdes"]["gpu"] == "RTX 3090"
    assert "gpu" not in info["cloud/flash"] and "gpu" not in info["kerdes"]["fallback"][0]


def test_the_version_is_the_same_everywhere():
    import re
    from pathlib import Path

    from dwyt_airouter import __version__
    pyproject = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1) == __version__


VLLM = """
extra_containers:
  - entry: vllm-27b
    container: vllm-27b
    port: 8000
    ttl: 0
    unlisted: false
    models:
      - name: Qwen-FP8
        max_input_tokens: 262144
        max_output_tokens: 32768
        vision: true
        thinking: true
        chat-template-kwargs: '{"preserve_thinking": true, "reasoning_effort": "medium"}'
"""


def test_extra_container_models_get_aliases_and_litellm_names(tmp_path):
    text = BASE + VLLM + """  - entry: helper
    container: helper
    port: 9000
"""
    text = text.replace("names:\n", "names:\n  - {name: kod, model: Qwen-FP8, fallback: cloud/flash}\n"
                                    "  - {name: kod-gyors, model: Qwen-FP8, thinking: false}\n", 1)
    cfg = load(write_config(tmp_path, text))
    swap = generate.llama_swap(cfg)["models"]
    assert swap["vllm-27b"]["aliases"] == ["Qwen-FP8"] and swap["vllm-27b"]["proxy"].endswith(":8000")
    assert "ttl" not in swap["vllm-27b"] and "unlisted" not in swap["vllm-27b"]
    assert "aliases" not in swap["helper"]  # a container without models stays as it was
    assert swap["llama-server"]["aliases"] == ["Qwen-Gnrl", "Qwen-Code"]

    lite = generate.litellm(cfg)
    by_name = {e["model_name"]: e for e in lite["model_list"]}
    p = by_name["Qwen-FP8"]["litellm_params"]
    assert p["model"] == "openai/Qwen-FP8" and p["api_base"] == "http://127.0.0.1:8080/v1"
    assert p["extra_body"] == {"chat_template_kwargs": {"preserve_thinking": True, "reasoning_effort": "medium"}}
    assert by_name["Qwen-FP8"]["model_info"]["max_input_tokens"] == 262144
    # a stable name switching thinking off keeps the model's own template switches
    assert by_name["kod-gyors"]["litellm_params"]["extra_body"] == {"chat_template_kwargs": {
        "preserve_thinking": True, "reasoning_effort": "medium", "enable_thinking": False}}
    assert by_name["kod"]["litellm_params"]["extra_body"] == p["extra_body"]
    assert {"kod": ["cloud/flash"]} in lite["router_settings"]["fallbacks"]

    info = by_name["Qwen-FP8"]["model_info"]["dwyt"]
    assert info == {"where": "local", "target": "Qwen-FP8", "target_label": "Qwen-FP8", "context": 262144,
                    "vision": True, "description": "Helyi modell", "thinking": True, "fallback": []}
    assert by_name["kod-gyors"]["model_info"]["dwyt"]["thinking"] is False
    assert by_name["kod"]["model_info"]["dwyt"]["fallback"][0]["name"] == "cloud/flash"
    # nothing for llama-server or the GPU host's downloads
    assert "Qwen-FP8" not in generate.models_ini(cfg)
    assert "Qwen-FP8" not in json.dumps(generate.downloads(cfg))


@pytest.mark.parametrize("change, message", [
    (("name: Qwen-FP8", "name: Qwen-Code"), "kétszer"),
    (("chat-template-kwargs: '{\"preserve_thinking\": true, \"reasoning_effort\": \"medium\"}'",
      "chat-template-kwargs: 'medium'"), "JSON-objektum"),
    (("vision: true\n        thinking", "speed: 3\n        thinking"), "ismeretlen kulcs"),
])
def test_extra_container_model_errors(tmp_path, change, message):
    old, new = change
    with pytest.raises(ConfigError, match=message):
        load(write_config(tmp_path, (BASE + VLLM).replace(old, new, 1)))


def test_stable_names_on_container_models_need_litellm(tmp_path):
    text = BASE.split("cloud:")[0] + VLLM + """
names:
  - {name: kod, model: Qwen-FP8}
litellm: {enabled: false}
"""
    with pytest.raises(ConfigError, match="konténer-modellre"):
        load(write_config(tmp_path, text))
    cfg = load(write_config(tmp_path, text.split("names:")[0] + "litellm: {enabled: false}\n"))
    assert generate.llama_swap(cfg)["models"]["vllm-27b"]["aliases"] == ["Qwen-FP8"]


def test_whisper_on_cpu_gets_its_own_persistent_group(tmp_path):
    cfg = load(write_config(tmp_path, BASE + VLLM.replace("models:", "models:", 1)))
    assert "routing" not in generate.llama_swap(cfg)   # all on the GPU: llama-swap's default, one at a time
    cfg = load(write_config(tmp_path, (BASE + VLLM).replace("whisper:\n", "whisper:\n  device: cpu\n", 1)))
    swap = generate.llama_swap(cfg)
    assert swap["models"]["whisper"]["name"] == "Whisper CPU worker (dwyt-whisper)"
    assert swap["routing"] == {"router": {"use": "group", "settings": {"groups": {
        "gpu": {"swap": True, "exclusive": True, "members": ["llama-server", "vllm-27b"]},
        "cpu": {"swap": False, "exclusive": False, "persistent": True, "members": ["whisper"]}}}}}
    with pytest.raises(ConfigError, match="whisper.device"):
        load(write_config(tmp_path, BASE.replace("whisper:\n", "whisper:\n  device: npu\n", 1)))


def test_container_model_thinking_budget_rides_in_extra_body(tmp_path):
    text = (BASE + VLLM).replace("        thinking: true\n", "        thinking: true\n        thinking_budget: 16384\n", 1)
    text = text.replace("names:\n", "names:\n  - {name: kod-gyors, model: Qwen-FP8, thinking: false}\n", 1)
    cfg = load(write_config(tmp_path, text))
    by_name = {e["model_name"]: e for e in generate.litellm(cfg)["model_list"]}
    body = by_name["Qwen-FP8"]["litellm_params"]["extra_body"]
    assert body["thinking_token_budget"] == 16384 and body["chat_template_kwargs"]["reasoning_effort"] == "medium"
    fast = by_name["kod-gyors"]["litellm_params"]["extra_body"]  # a stable name keeps it next to its switch
    assert fast["thinking_token_budget"] == 16384 and fast["chat_template_kwargs"]["enable_thinking"] is False
    with pytest.raises(ConfigError, match="thinking_budget"):
        load(write_config(tmp_path, text.replace("thinking_budget: 16384", "thinking_budget: 0")))


def test_container_model_foreign_scripts_block_rides_in_extra_body(tmp_path):
    text = (BASE + VLLM).replace("        thinking: true\n", "        thinking: true\n        foreign_scripts: block\n", 1)
    text = text.replace("names:\n", "names:\n  - {name: kod-gyors, model: Qwen-FP8, thinking: false}\n", 1)
    cfg = load(write_config(tmp_path, text))
    by_name = {e["model_name"]: e for e in generate.litellm(cfg)["model_list"]}
    body = by_name["Qwen-FP8"]["litellm_params"]["extra_body"]
    assert body["structured_outputs"] == {"regex": generate.FOREIGN_SCRIPTS_REGEX}
    assert body["chat_template_kwargs"]["reasoning_effort"] == "medium"
    fast = by_name["kod-gyors"]["litellm_params"]["extra_body"]  # a stable name keeps it next to its thinking switch
    assert fast["structured_outputs"] == body["structured_outputs"] and fast["chat_template_kwargs"]["enable_thinking"] is False
    # the written litellm.yaml gives the same regex back
    written = yaml.safe_load(generate.outputs(cfg)["litellm.yaml"])
    assert {e["model_name"]: e for e in written["model_list"]}["Qwen-FP8"]["litellm_params"]["extra_body"][
        "structured_outputs"]["regex"] == generate.FOREIGN_SCRIPTS_REGEX
    # Hungarian text, code and symbols pass; Cyrillic look-alikes, CJK, Arabic, Hangul, full-width forms do not
    rx = re.compile(generate.FOREIGN_SCRIPTS_REGEX)
    assert rx.fullmatch("Árvíztűrő tükörfúrógép – „idézet” … → ≤ λ π µ ✓ 🙂 ┌─┐ def f(x): return {'a': 1}\n")
    for bad in ("kategoriа", "早上好", "、", "صباحًا", "한", "שלום", "สวัสดี", "नमस्ते", "！"):
        assert not rx.fullmatch(bad), bad
    plain = {e["model_name"]: e for e in generate.litellm(load(write_config(tmp_path, BASE + VLLM)))["model_list"]}
    assert "structured_outputs" not in plain["Qwen-FP8"]["litellm_params"]["extra_body"]   # default: allow
    with pytest.raises(ConfigError, match="foreign_scripts"):
        load(write_config(tmp_path, text.replace("foreign_scripts: block", "foreign_scripts: latin")))
