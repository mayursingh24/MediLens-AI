import os
import json
import re
from typing import Dict, Any, Optional
import requests
from flask import current_app
from app.utils.logger import get_logger

logger = get_logger()

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]


def get_groq_api_key() -> Optional[str]:
    """Retrieve Groq API key from application config or environment."""
    key = (current_app.config.get("GROQ_API_KEY") if current_app else None) or os.getenv("GROQ_API_KEY")
    if not key:
        from dotenv import load_dotenv
        from config import BASE_DIR
        load_dotenv(BASE_DIR / ".env", override=True)
        key = os.getenv("GROQ_API_KEY")
        if current_app and key:
            current_app.config["GROQ_API_KEY"] = key
    return key


def generate_with_groq(
    prompt: str,
    system_instruction: str = "You are a helpful medical documentation simplification assistant for MediLens AI.",
    temperature: float = 0.2,
    max_tokens: int = 1024
) -> Optional[str]:
    """Generate completion using Groq Cloud with automatic model failover."""
    api_key = get_groq_api_key()
    if not api_key:
        logger.warning("GROQ_API_KEY is not configured.")
        return None

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": prompt},
    ]

    for model in GROQ_MODELS:
        try:
            payload = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            res = requests.post(GROQ_ENDPOINT, headers=headers, json=payload, timeout=7)
            if res.status_code == 200:
                data = res.json()
                choices = data.get("choices", [])
                if choices:
                    content = choices[0].get("message", {}).get("content", "").strip()
                    if content:
                        return content
            else:
                logger.warning(f"Groq model '{model}' returned status {res.status_code}: {res.text[:200]}")
        except Exception as e:
            logger.warning(f"Groq model '{model}' call failed: {e}. Trying fallback model...")

    return None


def generate_dietary_precautions_dual_ai(
    medicine_name: str,
    generic_name: Optional[str] = None,
    dosage: Optional[str] = None,
    frequency: Optional[str] = None
) -> Dict[str, Any]:
    """
    Generate plain-language English & Hindi drug-food spacing notes using Groq + Gemini 3.8 fallback.
    Used purely for patient language simplification — never modifies prescribed clinical rules.
    """
    target_name = generic_name or medicine_name

    prompt = (
        f"Provide plain-language patient reference guidance on established food/beverage precautions "
        f"for the medication '{medicine_name}' (active substance: '{target_name}').\n"
        f"Write foods_to_eat, foods_to_avoid, substances_warning, and timing_guidance strictly in clear English. "
        f"Write ONLY hindi_summary in Devanagari Hindi.\n"
        f"Answer strictly in JSON with exact keys:\n"
        f"{{\n"
        f'  "foods_to_eat": ["2-3 gentle, supportive food items if relevant"],\n'
        f'  "foods_to_avoid": ["Known documented food/beverage interactions, e.g. alcohol, grapefruit, dairy spacing if applicable"],\n'
        f'  "substances_warning": "Brief established warning about alcohol or interacting substances",\n'
        f'  "timing_guidance": "General reference note advising adherence to written prescription timing",\n'
        f'  "hindi_summary": "1-2 simple Hindi sentences summarizing food and water precautions without altering prescribed timings."\n'
        f"}}\n"
        f"Return ONLY valid JSON."
    )

    raw_response = generate_with_groq(
        prompt=prompt,
        system_instruction="Provide factual reference pharmacology food-interaction notes in JSON."
    )

    if not raw_response:
        try:
            from app.services.ai.gemini_service import generate_gemini_text
            raw_response = generate_gemini_text(
                prompt=prompt,
                system_instruction="Provide factual reference pharmacology food-interaction notes in JSON.",
            )
        except Exception as e:
            logger.warning(f"Gemini fallback for dietary precautions failed: {e}")

    if raw_response:
        try:
            from app.utils.json_parser import extract_first_json_object
            parsed = extract_first_json_object(raw_response)
            if parsed:
                return {
                    "status": "success",
                    "foods_to_eat": parsed.get("foods_to_eat", []),
                    "foods_to_avoid": parsed.get("foods_to_avoid", []),
                    "substances_warning": parsed.get("substances_warning", "Confirm alcohol and supplement compatibility with your pharmacist."),
                    "timing_guidance": parsed.get("timing_guidance", "Follow meal and timing directions written on your verified prescription."),
                    "hindi_summary": parsed.get("hindi_summary", "दवा को डॉक्टर की पर्ची पर लिखे समय और भोजन निर्देश के अनुसार ही लें।"),
                }
        except Exception as e:
            logger.warning(f"Failed to parse dietary JSON: {e}")

    return {
        "status": "unavailable",
        "foods_to_eat": ["Light home-cooked meals as tolerated"],
        "foods_to_avoid": ["Alcohol (unless cleared by clinician)"],
        "substances_warning": "Avoid alcohol and disclose herbal/OTC products to your pharmacist.",
        "timing_guidance": "Follow exact meal timing specified by your prescribing physician.",
        "hindi_summary": "कृपया दवा डॉक्टर की पर्ची में लिखे निर्देशों के अनुसार लें और किसी भी नए परहेज के लिए फार्मासिस्ट से पूछें।",
    }
