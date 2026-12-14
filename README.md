# ModelDocker

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/PySide6-6.6+-green.svg)](https://doc.qt.io/qtforpython-6/)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D4.svg)](#quick-start)

> A Windows desktop AI chat client for OpenRouter — manage conversations, browse models, and work with streaming chat completions in a clean, distraction-free interface.

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Quick Start](#quick-start)
- [Usage](#usage)
- [Camera Studio](#camera-studio)
- [Project Structure](#project-structure)
- [Tech Stack](#tech-stack)
- [Building from Source](#building-from-source)
- [Contributing](#contributing)
- [License](#license)

---

## Overview

ModelDocker is a native Windows desktop application that provides a polished interface for chatting with AI models hosted on [OpenRouter](https://openrouter.ai). It handles streaming completions, multi-session conversation management, model browsing with capability hints, and theme customization — all stored locally with no cloud dependency.

![ModelDocker banner](Modeldocker.jpg)

## Key Features

- **OpenRouter desktop client** with streaming chat completions
- **Model browser** with search, capability hints, pricing, and context information
- **Multi-session history** — conversations can be reopened, renamed, or deleted
- **Power-user composer** with model filters, temperature control, attachments, image actions, and video actions where supported
- **Camera Studio** with 65 camera moves, local ComfyUI renders, workflow export and optional OpenRouter video directions
- **Dark and light themes** with settings saved locally
- **Local conversation storage** under `%USERPROFILE%\.modeldocker\`
- **Role and memory management** for persistent context across sessions

## Quick Start

### Option 1: Download the Executable

For Camera Studio, run the source on this branch or rebuild the app. The existing executable in `dist/` predates this feature.

1. Download **[ModelDocker.exe](dist/ModelDocker.exe)**.
2. Double-click the executable.
3. Paste your [OpenRouter API key](https://openrouter.ai/keys) when prompted.
4. Pick a model and start chatting.

### Option 2: Run from Source

```powershell
git clone https://github.com/Skynet-Pro-Plus/modeldocker.git
cd modeldocker
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

## Usage

1. Launch ModelDocker.
2. Enter your OpenRouter API key (stored securely via `keyring`) or choose **Continue offline** for Camera Studio.
3. Browse available models using the model browser — filter by capabilities and pricing.
4. Start a new conversation, choose a model, and send a message.
5. Use the session panel to manage conversation history.

## Camera Studio

Open the **Studio** tab next to **Chat**, or launch with `python main.py --camera-studio` to skip OpenRouter sign-in and saved-key validation. A rebuilt Windows executable accepts the same flag. To bring a draft and the first attached image into Studio, click **Use draft in Studio** under the chat input. Switching tabs preserves your shot and your chat draft.

Search the gallery or filter by move type. Hover over a tile for a sample and click it to select the primary move. The center monitor switches between **Motion**, **First frame** and **Result**. Drop a local image on the monitor or use **Browse**. After a local render you can play and scrub the result here or reopen it from the chat.

The offline samples use a 3D lighthouse and show the primary move at its default strength. Ten moves keep a fixed camera. The gallery and **Prompt builder** work without a ComfyUI server. To rebuild the samples after editing trajectories, run `python scripts/build_camera_gallery.py` in an environment with NumPy and Pillow with WebP support.

Select **Save workflow** to export a JSON graph even without a running server. Drag the JSON into ComfyUI and choose the starting image in the Load Image node for Wan. The graph includes the scene and image filename, without the image bytes or its full path.

| Mode | What it does | Requirements |
| --- | --- | --- |
| Image to video | Turn one image into a short clip. Eight directions have direct mappings, 40 combine a related movement with text, and 17 rely on prompting with a fixed camera. | ComfyUI with Wan camera support and the four files below |
| Camera mixer | Combine two moves, set their strengths and choose an easing curve. | Same Wan files plus Camera Study nodes |
| 3D preview | Render both moves against a lighthouse at up to 512 pixels on the long edge. Prompt-only effects can appear static. | ComfyUI plus Camera Study nodes, no model weights |
| Prompt builder | Combine scene text and up to two camera directions. Copy the prompt or choose **Use in chat** to prepare a draft without sending it. | No server or API key |
| Video edits | Swap a subject, transfer motion or restyle a clip using [20 editable examples](examples/genjutsu/). | Local Wan VACE or a paid Genjutsu API account |

These recipes approximate cinematic movements. They do not require a Higgsfield account or access its private models.

### Try a local preview

1. Choose **Export nodes** and extract the ZIP into `ComfyUI/custom_nodes/`. Check that `ComfyUI/custom_nodes/camera_study/__init__.py` exists. Restart ComfyUI. The nodes use the Python environment supplied with ComfyUI.
2. In Camera Studio choose **3D preview**, **Dolly In** and **Crane Up**. Leave the port at 8188 unless your local server uses another port.
3. Click **Render preview**. ModelDocker checks the local server and saves the completed MP4 in `%USERPROFILE%\.modeldocker\generated_videos\`. Use **Open video** or reopen it in chat. Local video entries are excluded from subsequent OpenRouter message history.

Local rendering connects only to `127.0.0.1`. A Wan job sends the selected media to that ComfyUI instance after checking node and model availability. ComfyUI keeps its own input and output files. **Stop waiting** leaves the queued render running in ComfyUI.

### Wan image-to-video setup

Download the files from [Comfy Org's Wan 2.1 repository](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/tree/main/split_files) or use the links in the exported graph. Place each file directly under the indicated subfolder of `ComfyUI/models/` and refresh ComfyUI.

| Subfolder | File |
| --- | --- |
| `diffusion_models` | `wan2.1_fun_camera_v1.1_1.3B_bf16.safetensors` |
| `text_encoders` | `umt5_xxl_fp8_e4m3fn_scaled.safetensors` |
| `clip_vision` | `clip_vision_h.safetensors` |
| `vae` | `wan_2.1_vae.safetensors` |

Choose a Wan mode, browse to an image and describe what the subject does. Try **512 x 288** and **49 frames** first. Keep the seed fixed to compare moves. The camera graph runs at 16 fps. Actual movement and subject consistency depend on the model and input image.

### Video edits

Go to **Studio → Video edits** and choose an MP4 or MOV. Select **Choose a Genjutsu example** and click **Apply setup** to load a mode and an editable prompt. **View example** opens public links for comparison. Applying a setup leaves your source, references and backend in place. Check each before rendering. A successful job adds the new clip to the **Result** tab and chat.

The [20 example graphs and source links](examples/genjutsu/) cover 12 gallery groups, five named comparisons and three style ideas. ModelDocker supplies the prompts and sampling settings. The public examples do not provide the original production graphs.

- **Object Swap** replaces a character, object or outfit. For local runs, select a region using one of the methods below.
- **Motion Transfer** uses a reference for the new subject or scene. Locally, Canny edges from the source guide the movement.
- **Restyle** uses a visual description and an optional character reference locally. In cloud mode click **Load styles from Higgsfield** and select a current style. The catalog request sends no media.

For the two full-frame modes, **Preview edges** shows the local guide before loading model weights. The new scene can drift from the source or retain unwanted outlines. Use Object Swap with a mask when you need to protect the background.

**Local · Wan VACE** is selected by default. Use a current version of [ComfyUI with VACE support](https://docs.comfy.org/tutorials/video/wan/vace). For Object Swap, there are three ways to select the area to change.

- Pause on a frame and drag a box on the original. The box keeps the same position throughout the clip.
- Choose **Load mask** for a black and white PNG or a mask video aligned to the source dimensions, frame rate and timing. White marks the area to change. Supply a moving mask when a box would miss the subject.
- Choose **Detect by name** and name an object in the original, such as “red backpack”. This requires [SAM 3.1](https://huggingface.co/Comfy-Org/sam3.1/tree/main/checkpoints) in `ComfyUI/models/checkpoints/sam3.1_multiplex_fp16.safetensors`. The detector may select multiple matching subjects.

**Check mask** renders a purple overlay to review the selection over time. A drawn box or supplied mask needs no model weights or replacement image for this check. The overlay is a preview, and selecting by name still needs SAM. Local output uses the first 17, 33, 49 or 81 frames at the input frame rate, up to 120 fps. The long edge is 512 pixels and the other dimension is rounded to a multiple of 16.

For **Render locally**, install [wan2.1_vace_1.3B_fp16.safetensors](https://huggingface.co/Comfy-Org/Wan-2.1/tree/main/split_files/diffusion_models) under `ComfyUI/models/diffusion_models/` plus the UMT5 and VAE files above. Local Object Swap and Motion Transfer require one reference image. Object Swap composites the generated region over the resized original. Identity and movement can vary. **Export API graph** saves a ComfyUI API prompt with input filenames. When you draw a box, it also writes a mask PNG next to the JSON. Copy the input files to ComfyUI's input directory for external use.

**Cloud · Genjutsu** uses Higgsfield's paid [Object Swap](https://open.higgsfield.ai/models/higgsfield/genjutsu/object-swap/v1.0/api-reference), [Motion Transfer](https://open.higgsfield.ai/models/higgsfield/genjutsu/motion-transfer/v1.0/api-reference) and [Restyle](https://open.higgsfield.ai/models/higgsfield/genjutsu/restyle/v1.0/api-reference) APIs. For source builds install the optional SDK in the same Python environment with `python -m pip install higgsfield-client`. Set the private environment variable `HF_KEY` to your Higgsfield key ID and secret separated by a colon, then restart the app. Keep this credential out of source control, prompts and screenshots.

Cloud inputs require at least 4 seconds. Object Swap also requires at least 409,600 pixels per frame. The provider trims clips to 30 seconds. ModelDocker accepts up to 200 MiB of video and PNG, JPEG or WebP images up to 20 MiB each. Add 1–8 images for Object Swap or Motion Transfer, or 0–5 character images for Restyle. Pick 480p, 720p or 1080p and describe the target in the prompt. The confirmation dialog lists the video, reference count and resolution. Confirming uploads this media and the instructions to Higgsfield and can spend API credits. Local masks stay on the computer. Stopping the wait does not cancel the provider job. Check provider history before retrying an uncertain submission.

### OpenRouter video

For a video-capable OpenRouter model, use the composer's **Video** menu. Selecting a camera direction enables video for the next **Send** and appends the direction to your prompt. This option sends the prompt and supported inputs to the provider and may incur charges. It does not run the local ComfyUI graph. The direction resets after the request.

Run the offline tests with `python -m unittest discover`. Cloud tests use mocked requests.

## Project Structure

```
modeldocker/
├── main.py                 # Application entry point
├── launch.pyw              # Windowed launcher
├── openrouter_client.py    # OpenRouter API client
├── memory_store.py         # Conversation memory storage
├── role_store.py           # Role/prompt template management
├── requirements.txt        # Runtime dependencies
├── requirements-build.txt  # Build dependencies (PyInstaller)
├── ModelDocker.spec        # PyInstaller spec file
├── build_onefile.ps1       # Build script for single-file EXE
├── resources/              # Icons, fonts, and static assets
└── dist/                   # Built executables
```

## Tech Stack

- **Language:** Python 3.10+
- **GUI Framework:** PySide6 (Qt 6)
- **HTTP Client:** httpx
- **Credential Storage:** keyring
- **Packaging:** PyInstaller (single-file Windows EXE)

## Building from Source

```powershell
# Install build dependencies
pip install -r requirements-build.txt

# Build single-file executable
.\build_onefile.ps1

# Output
# dist/ModelDocker.exe
```

## Contributing

1. Fork the repository.
2. Create a feature branch (`git checkout -b feature/your-feature`).
3. Commit your changes (`git commit -m 'Add your feature'`).
4. Push to the branch (`git push origin feature/your-feature`).
5. Open a Pull Request.

See [CONTRIBUTING.md](./CONTRIBUTING.md) for additional guidelines.

## License

This project is licensed under the [MIT License](LICENSE).
