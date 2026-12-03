# Wan Local Studio (Windows 11)

A small local web interface for submitting Wan2.2 TI2V-5B API workflows to a ComfyUI instance on the same PC. It does not call a paid generation API. The UI binds to localhost only.

## Requirements

- Windows 11
- Python 3.10 or newer
- ComfyUI installed and running locally at http://127.0.0.1:8188
- Wan2.2 TI2V-5B workflow and model files installed in ComfyUI
- NVIDIA driver compatible with your GPU

The RTX 4070 SUPER has 12 GB VRAM. The official Wan2.2 Python inference command documents a 24 GB baseline for TI2V-5B, so use ComfyUI's memory/offloading workflow rather than assuming the official script fits. Performance depends heavily on system RAM, workflow settings and model precision. Start with low resolution and short duration.

## Start

1. Start ComfyUI using its normal Windows launcher. Confirm it opens at http://127.0.0.1:8188.
2. In the repository folder, double-click launch_wan_studio.bat.
3. On first run, the launcher creates a virtual environment and installs the small UI dependencies.
4. The Studio opens at http://127.0.0.1:7861.

## Connect a Wan workflow

1. In ComfyUI, open the Wan2.2 TI2V-5B Text-to-Video template and make sure its model nodes are configured.
2. Use ComfyUI's Export (API) / Save (API Format) command to save the API-format JSON. Do not upload the normal workflow JSON; it must be API format.
3. In Wan Local Studio, upload that JSON.
4. Select the CLIPTextEncode node containing the positive prompt. The interface lists detected text-encoding nodes; it cannot reliably infer which one is positive versus negative.
5. Enter your prompt and press Generate.

The interface submits the exported graph to ComfyUI's local /prompt API and polls /history. ComfyUI writes generated media to its configured output directory. If the workflow uses a different prompt node or nonstandard text encoder, adjust the workflow in ComfyUI and export it again.

## Security and limitations

- The server binds to 127.0.0.1; do not change this to 0.0.0.0 or expose it to the internet.
- Generation runs in ComfyUI. The Studio is only a local control panel.
- The current starter UI supports text-to-video workflows whose positive prompt is a standard CLIPTextEncode node. It does not yet upload a source image for image-to-video.
- Resolution controls only update standard EmptyImage / EmptyLatentImage nodes. Wan templates may use different node types; configure those values in ComfyUI if necessary.
- The interface reports output filenames; generated files remain in ComfyUI's output folder.
- No model weights are bundled. Download model files separately from trusted model repositories.

## Troubleshooting

- ComfyUI disconnected: start ComfyUI and confirm http://127.0.0.1:8188 loads.
- No text nodes found: export with API format, not the normal workflow format.
- Out of memory: lower width/height and frame count in the ComfyUI workflow, use its low-VRAM/offloading options, and close GPU-heavy applications.
- Generation accepted but no video listed: inspect the ComfyUI queue and output folder. Some workflows expose output through video nodes not included in the basic history summary.
