"""
Faz deploy dos arquivos do Tati_AI Voice Service (Gradio SDK + FastAPI)
para o Hugging Face Space privado `caio007/audio`.

Uso:
    python services/hf_space_tts/deploy_space.py
"""

from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import HfApi


def _load_hf_token() -> str:
    token = (os.getenv("HF_TOKEN") or "").strip()
    if token:
        return token
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if line.startswith("HF_TOKEN="):
                val = line.split("=", 1)[1].strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                if val:
                    return val
    raise SystemExit("HF_TOKEN não encontrado no ambiente nem no arquivo .env.")


def main() -> None:
    hf_token = _load_hf_token()
    api = HfApi(token=hf_token)
    user = api.whoami()["name"]

    space_name = os.getenv("HF_VOICE_SPACE_NAME", "audio").strip()
    space_repo = f"{user}/{space_name}"
    dataset_repo = f"{user}/tati-voice-profiles"

    api.create_repo(repo_id=dataset_repo, repo_type="dataset", private=True, exist_ok=True)
    api.add_space_secret(repo_id=space_repo, key="HF_TOKEN", value=hf_token)
    api.add_space_variable(repo_id=space_repo, key="HF_PROFILES_REPO", value=dataset_repo)

    folder_dir = Path(__file__).resolve().parent
    readme_content = (
        "---\n"
        "title: Tati AI Voice Service\n"
        "emoji: 🎙️\n"
        "colorFrom: purple\n"
        "colorTo: pink\n"
        "sdk: gradio\n"
        "sdk_version: 6.8.0\n"
        "python_version: '3.12'\n"
        "app_file: app.py\n"
        "pinned: false\n"
        "---\n\n"
        "Private Chatterbox-Turbo ZeroGPU Voice Cloning API for Taty's English Class.\n"
    )
    api.upload_file(
        path_or_fileobj=readme_content.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=space_repo,
        repo_type="space",
        commit_message="Pin sdk_version 6.8.0 for chatterbox-tts 0.1.7 compatibility",
    )
    for fname in ("app.py", "requirements.txt", "packages.txt"):
        api.upload_file(
            path_or_fileobj=str(folder_dir / fname),
            path_in_repo=fname,
            repo_id=space_repo,
            repo_type="space",
            commit_message=f"Deploy {fname} for Tati_AI Voice Service",
        )

    rt = api.get_space_runtime(repo_id=space_repo)
    space_host = f"https://{user.lower().replace('_', '-')}-{space_name.lower().replace('_', '-')}.hf.space/gradio_api"
    print(f"SPACE_REPO: {space_repo}")
    print(f"SPACE_PAGE: https://huggingface.co/spaces/{space_repo}")
    print(f"SPACE_URL:  {space_host}")
    print(f"DATASET:    {dataset_repo} (private)")
    print(f"RUNTIME:    stage={rt.stage} hardware={rt.hardware}")


if __name__ == "__main__":
    main()
