r"""
Standalone offline image-to-prompt helper for Lumira.
Supports:
  - joycaption (default): heavlav/llama-joycaption-beta-one-hf-llava-4bit (~5.5 GB, uncensored)
  - florence:             microsoft/Florence-2-large (~2.9 GB, lighter fallback)

Supports both one-shot mode (--image) and persistent warm mode (--serve)
where JSON commands {"image": "..."} are read from stdin and RESULT: lines written to stdout.
"""
import argparse
import json
import os
import sys
from pathlib import Path


def pick_device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def load_joycaption(hub_dir: Path, model_id: str):
    import torch
    from transformers import AutoProcessor, LlavaForConditionalGeneration

    print("STATUS: Loading JoyCaption Beta One 4-bit...", flush=True)
    try:
        processor = AutoProcessor.from_pretrained(model_id, cache_dir=str(hub_dir))
        model = LlavaForConditionalGeneration.from_pretrained(
            model_id,
            torch_dtype=torch.bfloat16,
            device_map="auto",
            cache_dir=str(hub_dir),
        )
    except Exception as exc:
        if getattr(torch.version, "hip", None):
            raise RuntimeError(
                f"JoyCaption 4-bit failed to load on AMD ROCm ({exc}). "
                "Switch the Offline Image-to-Prompt Engine to 'Florence-2-large' in Settings."
            ) from exc
        raise
    model.eval()
    # hevlav's 4-bit export quantized SigLIP's unused pooling head's MultiheadAttention
    # out_proj to uint8 (Byte), which breaks F.multi_head_attention_forward in transformers 5.x.
    # LLaVA uses vision_feature_layer = -2 and never needs the pooling head output.
    for mod in model.modules():
        if hasattr(mod, "use_head"):
            mod.use_head = False
    return processor, model


_SCENE_BLUEPRINT_PROMPT = (
    "Write ONE single, continuous, exhaustive paragraph (NO headings, NO bullet points, NO bold text, NO line breaks) "
    "describing every minute visual detail of this image so another completely different person can be drawn into this "
    "exact situation. Refer to the person generically as 'the subject'. Cover every detail of: the exact camera angle, "
    "height, tilt, shot distance, framing, and lens perspective; the exact body posture, torso orientation, shoulder angles, "
    "head tilt, gaze direction, leg/foot stance, and exact left and right arm, wrist, hand, and finger positions; the facial "
    "expression only (never eye color); every single garment, suit, strap, buckle, zipper, seam, fabric, material, color, "
    "pattern, fit, and accessory worn; every held item, foreground object, or prop, its exact shape, size, color, material, "
    "texture, and how the subject holds or interacts with it; and the light source direction, softness, highlights, shadows, "
    "color palette, background environment, and photographic style. "
    "STRICTLY OMIT permanent identity traits: DO NOT mention eye color, hair color, hairstyle, hair length, facial hair, "
    "skin tone, freckles, tattoos, scars, birthmarks, age, gender, ethnicity, facial bone structure, or body weight. "
    "Output only that single dense paragraph."
)

MODE_INSTRUCTIONS = {
    "general": (
        "Write a detailed, straightforward descriptive prompt for this image suitable for "
        "reproducing it in a text-to-image model. Include subject, pose, expression, clothing, "
        "setting, lighting, camera angle, colors, and style. Output only the prompt."
    ),
    "character": (
        "Describe ONLY the person's permanent physical appearance for character consistency: "
        "face shape, eyes, eyebrows, nose, lips, skin tone, hair color, hairstyle, length, "
        "facial hair, build, and distinctive features like freckles or tattoos. "
        "DO NOT mention their pose, camera angle, phone, held objects, mirror, clothing, "
        "background, room, or lighting. Output only the concise character description."
    ),
    "scene": _SCENE_BLUEPRINT_PROMPT,
    "scene_blueprint": _SCENE_BLUEPRINT_PROMPT,
    "clothing": (
        "Describe ONLY the clothing, outfit, fabrics, colors, patterns, fit, accessories, and footwear. "
        "DO NOT describe the person wearing it, their face, body, hair, pose, or the background. "
        "Output only the outfit description."
    ),
    "item": (
        "Describe ONLY the main object, prop, or item: its shape, material, colors, textures, "
        "size, and distinctive details. DO NOT describe any person, hands, or background. "
        "Output only the item description."
    ),
    "environment": (
        "Describe ONLY the background environment, location, architecture, scenery, weather, "
        "time of day, lighting, and atmosphere. DO NOT describe any person or foreground character. "
        "Output only the environment description."
    ),
}


def infer_joycaption(processor, model, image_path: str, mode: str = "general") -> str:
    import torch
    from PIL import Image

    print("STATUS: Analyzing image with JoyCaption...", flush=True)
    image = Image.open(image_path).convert("RGB")
    instruction = MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS["general"])
    convo = [
        {"role": "system", "content": "You are a helpful image captioner."},
        {"role": "user", "content": instruction},
    ]
    convo_string = processor.apply_chat_template(convo, tokenize=False, add_generation_prompt=True)
    device = pick_device()
    inputs = processor(text=[convo_string], images=[image], return_tensors="pt").to(device)
    if "pixel_values" in inputs:
        inputs["pixel_values"] = inputs["pixel_values"].to(torch.bfloat16)

    max_tokens = 560 if mode in ("scene", "scene_blueprint") else 320
    with torch.inference_mode():
        gen_ids = model.generate(**inputs, max_new_tokens=max_tokens, do_sample=True, temperature=0.45, top_p=0.9)[0]
    gen_ids = gen_ids[inputs["input_ids"].shape[1]:]
    return processor.tokenizer.decode(gen_ids, skip_special_tokens=True, clean_up_tokenization_spaces=False).strip()


def load_florence(hub_dir: Path, model_id: str):
    import torch
    from transformers import AutoModelForCausalLM, AutoProcessor

    device = pick_device()
    dtype = torch.float16 if device != "cpu" else torch.float32
    print("STATUS: Loading Florence-2-large...", flush=True)
    processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=True, cache_dir=str(hub_dir))
    model = AutoModelForCausalLM.from_pretrained(
        model_id, trust_remote_code=True, torch_dtype=dtype, attn_implementation="eager", cache_dir=str(hub_dir)
    ).to(device)
    return processor, model, device, dtype


def infer_florence(bundle, image_path: str, task: str = "<MORE_DETAILED_CAPTION>") -> str:
    import torch
    from PIL import Image

    processor, model, device, dtype = bundle
    print("STATUS: Analyzing image with Florence-2-large...", flush=True)
    image = Image.open(image_path).convert("RGB")
    inputs = processor(text=task, images=image, return_tensors="pt").to(device, dtype)
    with torch.inference_mode():
        generated_ids = model.generate(input_ids=inputs["input_ids"], pixel_values=inputs["pixel_values"], max_new_tokens=512, num_beams=3, do_sample=False)
    generated_text = processor.batch_decode(generated_ids, skip_special_tokens=False)[0]
    parsed = processor.post_process_generation(generated_text, task=task, image_size=(image.width, image.height))
    return str(parsed.get(task, "") if isinstance(parsed, dict) else parsed).strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="")
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--engine", default="joycaption", choices=["joycaption", "florence"])
    parser.add_argument("--mode", default="general", choices=["general", "character", "scene", "scene_blueprint", "clothing", "item", "environment"])
    parser.add_argument("--serve", action="store_true", help="Keep model warm in VRAM reading JSON requests from stdin")
    args = parser.parse_args()

    cache_dir = Path(args.cache_dir).resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    hub_dir = cache_dir / "hub"
    os.environ["HF_HOME"] = str(cache_dir)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(hub_dir)
    os.environ["HF_HUB_CACHE"] = str(hub_dir)

    try:
        if args.engine == "florence":
            bundle = load_florence(hub_dir, "microsoft/Florence-2-large")
            run_fn = lambda img, mode="general": infer_florence(bundle, img)
        else:
            proc, mod = load_joycaption(hub_dir, "heavlav/llama-joycaption-beta-one-hf-llava-4bit")
            run_fn = lambda img, mode="general": infer_joycaption(proc, mod, img, mode=mode)

        if args.serve:
            print("READY", flush=True)
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                if line == "QUIT":
                    break
                try:
                    req = json.loads(line)
                    cap = " ".join(run_fn(req["image"], req.get("mode", "general")).split())
                    print(f"RESULT:{json.dumps({'ok': True, 'prompt': cap})}", flush=True)
                except Exception as exc:
                    print(f"RESULT:{json.dumps({'ok': False, 'error': str(exc)})}", flush=True)
        else:
            cap = " ".join(run_fn(args.image, args.mode).split())
            print(f"RESULT:{cap}", flush=True)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
