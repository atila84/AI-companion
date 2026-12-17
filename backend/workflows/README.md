# ComfyUI workflows

Workflow graphs exported from ComfyUI, used by
`src/services/video_providers/comfyui_provider.py` and
`src/services/image_providers/comfyui_image_provider.py` (pictures, S8.7).

## The picture workflows (checked in)

`sdxl-lustify.json` and `sdxl-lustify-face.json` back the `comfyui/sdxl-face` image entry. They name model files only, so
they are shared. ComfyUI needs, under `~/ComfyUI/models/` (links are fine):

| Folder | File | From |
|---|---|---|
| `checkpoints` | `lustify_v9_finalsdxl_.safetensors` | Civitai model 573152, version ZENITH (V9), 6.46 GB, login needed |
| `loras` | `dmd2_sdxl_4step_lora_fp16.safetensors` | Hugging Face `tianweiy/DMD2`, 394 MB |
| `ipadapter` | `ip-adapter-plus-face_sdxl_vit-h.safetensors` | Hugging Face `h94/IP-Adapter`, `sdxl_models/`, 848 MB |
| `clip_vision` | `CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors` | Hugging Face `h94/IP-Adapter`, `models/image_encoder/model.safetensors`, 2.5 GB |

and the custom node `cubiq/ComfyUI_IPAdapter_plus` in `custom_nodes/`. Placeholders: `{prompt}`, `{negative_prompt}`
(required: the youth safeguard is sent through it) and, in the face one, `{face}` (the uploaded crop of her portrait).
Licences are not yet checked for commercial use (S8.10).

`sdxl-lustify-lora.json` (S8.16) is the plain workflow plus her own trained face: a `{lora}` placeholder in a
`LoraLoaderModelOnly` after the speed add-on. It runs when `assets/faces/<key>.lora.json` names a LoRA
(`{"lora": "mara_face.safetensors", "trigger": "m4ra woman", "weight": 0.9}`); the file itself goes in `models/loras`
(trained locally with kohya sd-scripts, not checked in: it is large and derived from Lustify, so the same S8.10 question).
A missing manifest means the face crop and IP-Adapter, as before.

A video catalog entry's `model` names the file stem here — e.g.
`comfyui/ltx-video` loads `ltx-video.json`.

## Why these aren't checked in

An exported graph embeds absolute model paths and settings tuned to one
machine's VRAM, so it is not portable. `*.json` in this directory is
gitignored; each developer exports their own.

## Exporting one

1. Build a text-to-video workflow in ComfyUI and **confirm it generates in the
   GUI first**. If it can't render there, nothing in this app can help.
2. Set the positive prompt node's text to exactly `{prompt}`.
3. Workflow -> **Export (API)** — not the plain "Export", which saves the
   editor format the `/prompt` endpoint does not accept.
4. Save it here as `<name>.json` and make sure a catalog entry in
   `src/config.py::_default_video_catalog()` points at that stem.

Seeds need no placeholder — ComfyUI's seed widgets are numeric, so one cannot
be typed in. The provider randomises every `seed`/`noise_seed` input instead,
which matters because ComfyUI caches by graph hash and would otherwise replay
the previous video for a repeated prompt.

Beyond the prompt, the provider is agnostic to model, workflow and ComfyUI
version — any graph ending in a save node works.
