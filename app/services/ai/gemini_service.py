import os
import base64
from pathlib import Path
from typing import List, Any, Optional
from flask import current_app
from google import genai
from google.genai import types
from app.utils.logger import get_logger

logger = get_logger()


def get_gemini_client() -> Optional[genai.Client]:
    """Initialize and return a Google GenAI client using the configured API key."""
    api_key = (current_app.config.get("GEMINI_API_KEY") if current_app else None) or os.getenv("GEMINI_API_KEY")
    if not api_key:
        from dotenv import load_dotenv
        from config import BASE_DIR
        load_dotenv(BASE_DIR / ".env", override=True)
        api_key = os.getenv("GEMINI_API_KEY")
        if current_app and api_key:
            current_app.config["GEMINI_API_KEY"] = api_key

    if not api_key:
        logger.warning("GEMINI_API_KEY is not configured.")
        return None
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=35000))


def _extract_response_text(resp: Any) -> Optional[str]:
    """Safely extract text across both Interactions API and generate_content responses."""
    if not resp:
        return None
    text = getattr(resp, "output_text", None)
    if text:
        return str(text).strip()
    steps = getattr(resp, "steps", None)
    if steps:
        collected = []
        for step in steps:
            for item in getattr(step, "content", None) or []:
                t = getattr(item, "text", None)
                if t:
                    collected.append(t)
        if collected:
            return "\n".join(collected).strip()
    gen_text = getattr(resp, "text", None)
    if gen_text:
        return str(gen_text).strip()
    return None


_FAST_SKIP_ERROR_MARKERS = (
    "429",
    "RESOURCE_EXHAUSTED",
    "503",
    "UNAVAILABLE",
    "504",
    "DEADLINE_EXCEEDED",
    "404",
    "NOT_FOUND",
    "timed out",
    "Timeout",
)


def _supports_thinking_budget(model_id: str) -> bool:
    """Return False for lite/legacy variants that reject thinking_budget=0 on generate_content."""
    low = (model_id or "").lower()
    return "flash-lite-latest" not in low and "2.0" not in low


def _call_generate_content(
    client: genai.Client,
    model_id: str,
    contents: Any,
    system_instruction: str = "",
    json_mode: bool = False,
) -> Optional[str]:
    """Call models.generate_content cleanly, retrying without thinking_config on 400 INVALID_ARGUMENT."""
    cfg_kwargs: dict[str, Any] = {}
    if system_instruction:
        cfg_kwargs["system_instruction"] = system_instruction
    if json_mode:
        cfg_kwargs["response_mime_type"] = "application/json"
    if _supports_thinking_budget(model_id):
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)

    try:
        resp = client.models.generate_content(
            model=model_id,
            contents=contents,
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
        return _extract_response_text(resp)
    except Exception as exc:
        err_s = str(exc)
        if "thinking_config" in cfg_kwargs and ("400" in err_s or "INVALID_ARGUMENT" in err_s):
            cfg_kwargs.pop("thinking_config", None)
            resp = client.models.generate_content(
                model=model_id,
                contents=contents,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            return _extract_response_text(resp)
        raise


def generate_gemini_text(
    prompt: str,
    system_instruction: str = "",
    models: Optional[List[str]] = None,
) -> Optional[str]:
    """Unified text call prioritizing low-latency generate_content before Interactions API."""
    client = get_gemini_client()
    if not client:
        return None

    target_models = models or ["gemini-3-flash-preview", "gemini-flash-lite-latest", "gemini-flash-latest", "gemini-3.1-flash-lite"]
    for model_id in target_models:
        try:
            txt = _call_generate_content(client, model_id, prompt, system_instruction=system_instruction, json_mode=False)
            if txt:
                return txt
        except Exception as e_gen:
            err_s = str(e_gen)
            logger.debug(f"generate_content fallback for {model_id}: {err_s[:160]}")
            if any(code in err_s for code in _FAST_SKIP_ERROR_MARKERS):
                continue
            try:
                interaction = client.interactions.create(
                    model=model_id,
                    input=prompt,
                    system_instruction=system_instruction or None,
                    generation_config={"thinking_level": "minimal"},
                    store=False,
                )
                txt = _extract_response_text(interaction)
                if txt:
                    return txt
            except Exception as e_inter:
                logger.warning(f"Gemini call failed for '{model_id}': {e_inter}")
    return None


def analyze_prescription_images_with_gemini(
    image_paths: List[str],
    ocr_context: str = "",
    model_name: str = "gemini-3-flash-preview"
):
    """
    Call Gemini Multimodal Vision API on prescription or hospital discharge document image(s).
    Strict extraction rules:
    - Never guess illegible names or fabricate missing strength/dose/frequency/duration/food rules.
    - Return null for omitted fields so the verification gate can flag them safely.
    - Explicitly detect STOP / DISCONTINUE instructions in discharge summaries.
    """
    client = get_gemini_client()
    if not client:
        raise ValueError("Google Gemini API key is missing or not configured in environment (GEMINI_API_KEY).")

    system_instruction = (
        "You are an expert medical document transcription assistant for MediLens AI 2.0.\n"
        "Your responsibility is strict, traceable extraction from handwritten prescriptions and hospital discharge summaries.\n\n"
        "CRITICAL SAFETY RULES:\n"
        "1. NEVER INVENT OR GUESS missing fields. If strength, dosage, frequency, duration_days, or food_instruction is NOT written "
        "on the document, output null for that field. Do NOT assume 5 days, 1 tablet, or after food.\n"
        "2. DO NOT GUESS illegible drug names. If handwriting is unclear, output verification_status: 'unclear' and explain in unclear_items.\n"
        "3. Detect explicit discontinuation orders on discharge summaries (STOP, DISCONTINUE, HOLD, OMIT, D/C) by setting is_explicitly_discontinued: true.\n"
        "4. Parse unambiguous schedule notation cleanly (1-0-1 / BD => morning=1, afternoon=0, evening=0, night=1; TDS => 1-1-0-1; HS => 0-0-0-1; OD => 1-0-0-0). Leave null if unstated.\n"
        "5. Output ONLY valid JSON matching the requested schema."
    )

    prompt = (
        "Transcribe all clinically visible fields from the attached prescription or discharge document(s) into JSON.\n"
        "Use null whenever a field is omitted or illegible.\n\n"
        "Required JSON schema:\n"
        "{\n"
        '  "document_type": "outpatient_prescription | discharge_summary | previous_medication_list",\n'
        '  "facility_name": "Hospital/clinic name or null",\n'
        '  "patient_name": "Patient name or null",\n'
        '  "doctor_name": "Prescriber name or null",\n'
        '  "prescription_date": "YYYY-MM-DD or null",\n'
        '  "medicines": [\n'
        "    {\n"
        '      "name": "Drug name as written on document",\n'
        '      "brand_name": "Brand name if written, else null",\n'
        '      "generic_name": "Active chemical molecule if identifiable, else null",\n'
        '      "strength": "Exact written strength e.g. 500 mg, or null if omitted",\n'
        '      "form": "Tablet | Capsule | Syrup | Injection | Inhaler | Drops | Ointment | null",\n'
        '      "dosage": "Written per-dose quantity e.g. 1 tablet or 5 ml, or null if omitted",\n'
        '      "frequency": "Written frequency e.g. 1-0-1, BD, TDS, HS, or null if omitted",\n'
        '      "morning": null,\n'
        '      "afternoon": null,\n'
        '      "evening": null,\n'
        '      "night": null,\n'
        '      "duration_days": null,\n'
        '      "food_instruction": "Explicit food instruction if written, else null",\n'
        '      "special_instruction": "Any extra written note e.g. STOP / Hold / With water, else null",\n'
        '      "raw_source_line": "Exact line verbatim from image",\n'
        '      "is_explicitly_discontinued": false,\n'
        '      "quantity": null,\n'
        '      "confidence": 0,\n'
        '      "confidence_breakdown": {\n'
        '        "medicine": 0,\n'
        '        "strength": 0,\n'
        '        "dose": 0,\n'
        '        "frequency": 0,\n'
        '        "duration": 0\n'
        '      },\n'
        '      "why_taking_this": "Concise neutral therapeutic class description without diagnosing the patient, or null",\n'
        '      "verification_status": "review_required | unclear",\n'
        '      "source_page": 1\n'
        "    }\n"
        "  ],\n"
        '  "general_instructions": [],\n'
        '  "unclear_items": []\n'
        "}\n\n"
    )

    if ocr_context:
        prompt += f"OCR baseline text context:\n\"\"\"\n{ocr_context[:3000]}\n\"\"\"\n\n"

    prompt += "Return ONLY the raw JSON object."

    # Build inputs for both Interactions API (base64 dict) and generate_content fallback (types.Part)
    interaction_input: List[Any] = [{"type": "text", "text": prompt}]
    legacy_contents: List[Any] = [prompt]

    for img_path in image_paths:
        p = Path(img_path)
        if not p.exists():
            continue
        ext = p.suffix.lower()
        mime_type = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        with open(p, "rb") as f:
            img_bytes = f.read()
        b64_data = base64.b64encode(img_bytes).decode("ascii")
        interaction_input.append({"type": "image", "data": b64_data, "mime_type": mime_type})
        legacy_contents.append(types.Part.from_bytes(data=img_bytes, mime_type=mime_type))

    models_to_try = [model_name]
    for alt in ["gemini-3-flash-preview", "gemini-flash-lite-latest", "gemini-flash-latest", "gemini-3.1-flash-lite"]:
        if alt not in models_to_try:
            models_to_try.append(alt)

    last_error = None
    for target_model in models_to_try:
        # 1. Low-latency multimodal generate_content (prevents high-thinking Gunicorn worker timeouts)
        try:
            logger.info(f"Invoking Gemini generate_content '{target_model}' on {len(image_paths)} image(s)...")
            txt = _call_generate_content(
                client,
                target_model,
                legacy_contents,
                system_instruction=system_instruction,
                json_mode=True,
            )
            if txt:
                return txt
        except Exception as e_gen:
            err_str = str(e_gen)
            logger.warning(f"Gemini generate_content '{target_model}' error: {err_str[:160]}")
            last_error = e_gen
            if any(code in err_str for code in _FAST_SKIP_ERROR_MARKERS):
                continue

        # 2. Modern Interactions API fallback with minimal thinking
        try:
            logger.info(f"Invoking Gemini Interactions API '{target_model}' on {len(image_paths)} image(s)...")
            interaction = client.interactions.create(
                model=target_model,
                input=interaction_input,
                system_instruction=system_instruction,
                generation_config={"thinking_level": "minimal"},
                store=False,
            )
            txt = _extract_response_text(interaction)
            if txt:
                return txt
        except Exception as e_inter:
            logger.warning(f"Gemini call with '{target_model}' failed: {e_inter}")
            last_error = e_inter

    logger.error(f"All Gemini Vision attempts failed. Last error: {last_error}")
    raise RuntimeError(f"Gemini API error: {str(last_error)}")
