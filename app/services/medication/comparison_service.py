from typing import Dict, Any, Optional
from app.models.prescription import Prescription
from app.services.medication.reconciliation_service import reconcile_medication_lists


def compare_prescriptions(current_prescription: Prescription, previous_prescription: Optional[Prescription]) -> Dict[str, Any]:
    """
    Reconcile newly uploaded prescription against the patient's prior prescription record.
    Safety Fix (Problem 03):
    - Matches via standardized ABDM active ingredients instead of brand-name substrings.
    - Never labels omitted medicines from a previous prescription as discontinued.
    - Classifies into:
      explicitly_discontinued, newly_prescribed, dose_changed, unchanged,
      not_mentioned_review_required, conflicting_instructions.
    """
    if not previous_prescription:
        return {
            "has_previous": False,
            "is_first_prescription": True,
            "message": "Baseline prescription recorded for this patient. Future uploads or discharge summaries will run cross-document reconciliation.",
            "summary": "Baseline prescription recorded.",
            "summary_sentence": "Baseline prescription recorded for this patient. Upload a hospital discharge summary or follow-up slip to reconcile changes.",
            "counts": {
                "explicitly_discontinued": 0,
                "newly_prescribed": 0,
                "dose_changed": 0,
                "unchanged": 0,
                "not_mentioned_review_required": 0,
                "conflicting_instructions": 0,
            },
            "explicitly_discontinued": [],
            "newly_prescribed": [],
            "dose_changed": [],
            "unchanged": [],
            "not_mentioned_review_required": [],
            "conflicting_instructions": [],
            # Backwards-compatible empty keys so old template loops don't crash
            "added": [],
            "removed": [],
            "changed": [],
            "discontinued": [],
            "duration_changed": [],
        }

    curr_meds = (
        current_prescription.medicines.all()
        if hasattr(current_prescription.medicines, "all")
        else list(current_prescription.medicines or [])
    )
    prev_meds = (
        previous_prescription.medicines.all()
        if hasattr(previous_prescription.medicines, "all")
        else list(previous_prescription.medicines or [])
    )

    rec = reconcile_medication_lists(
        old_medicines=prev_meds,
        new_medicines=curr_meds,
        old_doc_meta={
            "id": previous_prescription.id,
            "filename": previous_prescription.original_filename,
        },
        new_doc_meta={
            "id": current_prescription.id,
            "filename": current_prescription.original_filename,
        },
    )

    cats = rec["categories"]
    prev_date = ""
    if previous_prescription.prescription_date:
        prev_date = (
            previous_prescription.prescription_date.isoformat()
            if hasattr(previous_prescription.prescription_date, "isoformat")
            else str(previous_prescription.prescription_date)
        )
    elif previous_prescription.created_at:
        prev_date = previous_prescription.created_at.strftime("%d %b %Y")

    return {
        "has_previous": True,
        "is_first_prescription": False,
        "previous_prescription_id": previous_prescription.id,
        "previous_prescription_filename": previous_prescription.original_filename,
        "previous_prescription_date": prev_date,
        "summary": rec["summary"],
        "summary_sentence": rec["summary"],
        "counts": rec["counts"],
        "explicitly_discontinued": cats["explicitly_discontinued"],
        "newly_prescribed": cats["newly_prescribed"],
        "dose_changed": cats["dose_changed"],
        "unchanged": cats["unchanged"],
        "not_mentioned_review_required": cats["not_mentioned_review_required"],
        "conflicting_instructions": cats["conflicting_instructions"],
        "omission_warning": rec["omission_warning"],
        "combined_safety": rec["combined_safety"],
        # Clean aligned keys without calling missing medicines "discontinued"
        "added": cats["newly_prescribed"],
        "changed": cats["dose_changed"],
    }
