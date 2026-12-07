import time
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional
from app.services.pdf.poppler_service import convert_pdf_to_images
from app.services.vision.opencv_service import process_prescription_image
from app.services.ocr.tesseract_service import extract_text_from_image
from app.services.ocr.ocr_validator import validate_ocr_result
from app.services.ai.gemini_service import analyze_prescription_images_with_gemini
from app.utils.json_parser import parse_and_validate_gemini_prescription
from app.services.ai.extraction_validator import cross_validate_prescription
from app.services.ai.safety_engine import run_prescription_safety_checks
from app.services.ai.patient_context import analyze_patient_context_for_medicines
from app.services.drug_registry.abdm_service import resolve_medicine_identity
from app.services.safety.medguard_service import screen_drug_interactions, screen_duplicate_ingredients_and_classes
from app.services.medication.medicine_info_service import fetch_general_medicine_info
from app.services.pricing.price_service import get_estimated_price
from app.utils.logger import get_logger

logger = get_logger()


def analyze_complete_prescription(
    file_path: str,
    file_type: str,
    user_id: int,
    profile_data: Optional[Dict[str, Any]] = None,
    structured_allergies: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    MediLens AI 2.0 AI-Assisted Document Extraction & Safety Screening Pipeline:
    1. Extract page images (Poppler for PDF or image).
    2. OpenCV preprocessing & readability scoring.
    3. Tesseract OCR baseline text extraction.
    4. Gemini Multimodal Vision transcription (no invention of missing values).
    5. Strict JSON parsing & OCR-vs-VLM validation (preserving pending human review).
    6. ABDM Drug Registry active ingredient normalization.
    7. MedGuard Clinical Safety Screening (curated DDIs, active ingredient duplicates, allergy tree).
    8. Patient Context Review & Official PMBI Jan Aushadhi exact strength/form price lookup.
    """
    t0 = time.time()
    path_obj = Path(file_path)
    if not path_obj.exists():
        raise FileNotFoundError(f"Prescription file not found at: {file_path}")

    # Step 1: Obtain Page Images
    page_images: List[Tuple[int, str]] = []
    if file_type == "pdf":
        page_images = convert_pdf_to_images(file_path)
    else:
        page_images = [(1, str(file_path))]

    if not page_images:
        raise ValueError("Could not extract any pages from the uploaded file.")

    # Step 2 & 3: OpenCV Enhancement & Tesseract OCR for each page
    enhanced_image_paths = []
    ocr_texts = []
    total_quality_score = 0
    quality_ratings = []
    all_ocr_metadata = []

    for page_num, img_path in page_images:
        prefix = f"u{user_id}_{path_obj.stem}_p{page_num}"
        cv_result = process_prescription_image(img_path, output_name_prefix=prefix)
        enhanced_image_paths.append(cv_result["enhanced_image_path"])

        quality_report = cv_result["quality_report"]
        total_quality_score += quality_report["score"]
        quality_ratings.append(cv_result["quality_status"])

        ocr_result = extract_text_from_image(cv_result["ocr_binary_path"], page_number=page_num)
        all_ocr_metadata.append(ocr_result)
        if ocr_result.get("text"):
            ocr_texts.append(f"--- Page {page_num} ---\n" + ocr_result["text"])

    combined_ocr_text = "\n\n".join(ocr_texts).strip()

    if "poor" in quality_ratings:
        overall_ocr_quality = "poor"
    elif "fair" in quality_ratings:
        overall_ocr_quality = "fair"
    else:
        overall_ocr_quality = "good"

    # Step 4: OCR Readability Check
    combined_ocr_dict = {
        "text": combined_ocr_text,
        "mean_confidence": total_quality_score / max(1, len(page_images)),
        "word_count": sum(m.get("word_count", 0) for m in all_ocr_metadata),
    }
    is_readable, unreadable_msg = validate_ocr_result(combined_ocr_dict)

    # Step 5: Gemini Multimodal Vision Extraction
    vlm_model_used = "gemini-3-flash-preview"
    try:
        gemini_raw = analyze_prescription_images_with_gemini(
            image_paths=enhanced_image_paths,
            ocr_context=combined_ocr_text,
            model_name=vlm_model_used,
        )
    except Exception as e:
        logger.error(f"Gemini API failure during document analysis: {e}")
        if not is_readable:
            raise ValueError(f"{unreadable_msg} (Vision extraction error: {str(e)})")
        raise RuntimeError(f"Vision extraction unavailable: {str(e)}")

    # Step 6: Strict Parsing & Machine Cross-Validation (NO invented defaults, NO fake human confirmation)
    parsed_prescription = parse_and_validate_gemini_prescription(gemini_raw)
    cross_validate_prescription(parsed_prescription, combined_ocr_text, overall_ocr_quality)

    extracted_medicines = parsed_prescription.get("medicines", [])
    patient_age_cat = profile_data.get("age_category", "adult") if profile_data else "adult"

    # Step 7: ABDM Drug Registry Normalization + Authoritative Knowledge + PMBI Affordability Lookup
    def _enrich_single_medicine(med):
        m_name = med.get("name") or ""
        m_generic = med.get("generic_name")
        m_strength = med.get("strength") or ""
        m_form = med.get("form") or ""

        # ABDM Identity Resolution
        abdm_id = resolve_medicine_identity(m_name, generic_name=m_generic, strength=m_strength, form=m_form)
        med["abdm_drug_code"] = abdm_id.get("abdm_code")
        med["normalized_ingredients"] = abdm_id.get("active_ingredients", [])
        if abdm_id.get("canonical_generic") and not med.get("generic_name"):
            med["generic_name"] = abdm_id["canonical_generic"]
        if abdm_id.get("brand_name") and not med.get("brand_name"):
            med["brand_name"] = abdm_id["brand_name"]

        # OpenFDA / DailyMed / IP Monograph Lookup
        try:
            intel = fetch_general_medicine_info(m_name, patient_age_category=patient_age_cat)
            med["external_intelligence"] = intel
            if intel and intel.get("status") == "success":
                if intel.get("generic_name") and not med.get("generic_name"):
                    med["generic_name"] = str(intel["generic_name"])[:500]
                if intel.get("why_taking_this") and not med.get("why_taking_this"):
                    med["why_taking_this"] = intel["why_taking_this"]
        except Exception as e:
            logger.warning(f"External monograph lookup failed for {m_name}: {e}")
            med["external_intelligence"] = None

        # Non-clinical Dietary / Meal Precautions
        try:
            from app.services.ai.groq_service import generate_dietary_precautions_dual_ai
            med["dietary_guidelines"] = generate_dietary_precautions_dual_ai(
                medicine_name=m_name,
                generic_name=med.get("generic_name"),
                dosage=med.get("dosage"),
                frequency=med.get("frequency"),
            )
        except Exception as e:
            logger.warning(f"Dietary note lookup failed for {m_name}: {e}")
            med["dietary_guidelines"] = None

        # Curated PMBI Jan Aushadhi Strength & Form Exact Pricing (Never fabricated)
        try:
            med["estimated_price"] = get_estimated_price(
                med.get("generic_name") or m_name,
                m_strength,
                dosage_form=m_form,
            )
        except Exception:
            med["estimated_price"] = None

    if extracted_medicines:
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(extracted_medicines))) as executor:
            list(executor.map(_enrich_single_medicine, extracted_medicines))

    # Step 8: Deterministic MedGuard Safety Screening & Patient Context Assessment
    patient_context_assessment = analyze_patient_context_for_medicines(
        profile_data,
        extracted_medicines,
        structured_allergies=structured_allergies,
    )
    interactions = screen_drug_interactions(extracted_medicines)
    duplicates = screen_duplicate_ingredients_and_classes(extracted_medicines)
    safety_alerts = run_prescription_safety_checks(extracted_medicines)

    clinical_safety_summary = {
        "patient_context": patient_context_assessment,
        "interactions": interactions,
        "duplicates": duplicates,
        "general_safety_alerts": safety_alerts,
    }

    latency_ms = int((time.time() - t0) * 1000)
    return {
        "page_count": len(page_images),
        "ocr_quality": overall_ocr_quality,
        "raw_ocr_text": combined_ocr_text,
        "gemini_raw_response": gemini_raw,
        "vlm_model": vlm_model_used,
        "latency_ms": latency_ms,
        "structured_data": parsed_prescription,
        "clinical_safety": clinical_safety_summary,
        "enhanced_images": enhanced_image_paths,
    }
