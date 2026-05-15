"""
ComfyUI engine — gọi local ComfyUI server qua HTTP API.
Hỗ trợ IP-Adapter để giữ nhân vật đồng nhất.

Cài:  pip install requests
Run:  ComfyUI đang chạy tại http://127.0.0.1:8188
Docs: https://github.com/comfyanonymous/ComfyUI
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from services.video_gen.base import BaseVideoEngine
from utils.retry import api_retry

logger = logging.getLogger("VideoFactory")


class ComfyUIEngine(BaseVideoEngine):

    def __init__(
        self,
        comfyui_url: str = "http://127.0.0.1:8188",
        workflow_json: Optional[dict] = None,
    ):
        self._url      = comfyui_url.rstrip("/")
        self._workflow = workflow_json or _default_workflow()

    @property
    def name(self) -> str:
        return "comfyui/local"

    @property
    def is_available(self) -> bool:
        import socket
        try:
            host = self._url.split("://")[-1].split(":")[0]
            port_str = self._url.split(":")[-1]
            port = int(port_str) if port_str.isdigit() else 8188
            s = socket.create_connection((host, port), timeout=1)
            s.close()
            return True
        except Exception:
            return False

    @property
    def supports_reference_image(self) -> bool:
        return True

    @api_retry(max_attempts=2, min_wait=3, max_wait=30)
    async def generate(
        self,
        prompt: str,
        output_path: Path,
        reference_image: Optional[str] = None,
        duration: int = 10,
        **kwargs,
    ) -> Optional[Path]:
        import requests

        workflow = json.loads(json.dumps(self._workflow))  # deep copy

        # Inject prompt
        for node in workflow.values():
            if node.get("class_type") in ("CLIPTextEncode",) and node.get("_role") == "positive":
                node["inputs"]["text"] = prompt

        # Upload + inject reference image
        if reference_image and Path(reference_image).exists():
            img_name = await self._upload_image(reference_image)
            if img_name:
                for node in workflow.values():
                    if node.get("class_type") == "LoadImage":
                        node["inputs"]["image"] = img_name

        client_id = str(uuid.uuid4())

        def _submit():
            r = requests.post(f"{self._url}/prompt", json={"prompt": workflow, "client_id": client_id}, timeout=15)
            r.raise_for_status()
            return r.json()

        loop = asyncio.get_event_loop()
        try:
            resp = await loop.run_in_executor(None, _submit)
        except Exception as e:
            logger.error(f"  [ComfyUI] Submit lỗi: {e}")
            raise

        prompt_id = resp.get("prompt_id")
        if not prompt_id:
            logger.error(f"  [ComfyUI] Không có prompt_id: {resp}")
            return None

        logger.info(f"  [ComfyUI] Prompt ID: {prompt_id}")
        return await self._poll(prompt_id, output_path)

    async def _upload_image(self, image_path: str) -> Optional[str]:
        import requests
        try:
            loop = asyncio.get_event_loop()
            def _up():
                with open(image_path, "rb") as f:
                    r = requests.post(
                        f"{self._url}/upload/image",
                        files={"image": (Path(image_path).name, f, "image/jpeg")},
                        timeout=15,
                    )
                    r.raise_for_status()
                    return r.json().get("name", "")
            return await loop.run_in_executor(None, _up)
        except Exception as e:
            logger.warning(f"  [ComfyUI] Upload ảnh lỗi: {e}")
            return None

    async def _poll(self, prompt_id: str, output_path: Path, timeout: int = 300) -> Optional[Path]:
        import requests
        deadline = time.time() + timeout

        while time.time() < deadline:
            await asyncio.sleep(5)
            try:
                loop = asyncio.get_event_loop()
                def _check():
                    r = requests.get(f"{self._url}/history/{prompt_id}", timeout=10)
                    r.raise_for_status()
                    return r.json()
                hist = await loop.run_in_executor(None, _check)
                for node_output in hist.get(prompt_id, {}).get("outputs", {}).values():
                    for media_list in node_output.values():
                        if isinstance(media_list, list):
                            for item in media_list:
                                fname = item.get("filename", "")
                                sub   = item.get("subfolder", "")
                                if fname:
                                    return await self._fetch_output(fname, sub, output_path)
            except Exception as e:
                logger.warning(f"  [ComfyUI] Poll lỗi: {e}")

        logger.error("  [ComfyUI] Timeout")
        return None

    async def _fetch_output(self, filename: str, subfolder: str, output_path: Path) -> Optional[Path]:
        url = f"{self._url}/view?filename={filename}&subfolder={subfolder}&type=output"
        def _dl():
            output_path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, str(output_path))
        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(None, _dl)
            if output_path.exists() and output_path.stat().st_size > 1_000:
                logger.info(f"  [ComfyUI] ✓ {output_path.name}")
                return output_path
        except Exception as e:
            logger.warning(f"  [ComfyUI] Fetch lỗi: {e}")
        return None


def _default_workflow() -> dict:
    """
    Workflow mẫu tối giản (text-to-image).
    Thay bằng workflow thực tế của bạn (export từ ComfyUI → Save API format).
    """
    return {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": "v1-5-pruned-emaonly.ckpt"}},
        "2": {"_role": "positive", "class_type": "CLIPTextEncode",
              "inputs": {"clip": ["1", 1], "text": ""}},
        "3": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["1", 1], "text": "ugly, blurry, nsfw"}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"batch_size": 1, "height": 1920, "width": 1080}},
        "5": {"class_type": "KSampler",
              "inputs": {"cfg": 7, "denoise": 1, "model": ["1", 0],
                         "negative": ["3", 0], "positive": ["2", 0],
                         "sampler_name": "euler", "scheduler": "normal",
                         "seed": -1, "steps": 20, "latent_image": ["4", 0]}},
        "6": {"class_type": "VAEDecode",
              "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage",
              "inputs": {"filename_prefix": "output", "images": ["6", 0]}},
    }
