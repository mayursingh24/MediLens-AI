"""
MediLens AI 2.0 — Smart Medication Reconciliation Engine (Flagship Engine).

Compares an older medication list / baseline prescription against a new hospital discharge
summary or follow-up prescription using standardized ABDM active ingredients, strength,
and dosage form (never fragile brand-name substring matching).

Enforces clinical reconciliation semantics:
1. `explicitly_discontinued` — ONLY when document explicitly states STOP / D/C / HOLD / DISCONTINUE.
2. `newly_prescribed` — present in new document, absent in baseline list.
3. `dose_changed` — matched active ingredient(s) with modified strength, dose, frequency, duration, form, or food rule.
4. `unchanged` — matched active ingredient(s) with identical dosing instructions.
5. `not_mentioned_review_required` — present in baseline document, missing from new document WITHOUT an explicit STOP order (WHO ~20% discharge omission safeguard).
6. `conflicting_instructions` — duplicate or conflicting dosing orders for the same active ingredient across documents.
"""

import json
import re
from typing import Any, Dict, List, Optional, Tuple
from app.services.drug_registry.abdm_service import resolve_medicine_identity
from app.services.safety.medguard_service import run_medguard_screening


def _norm_val(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip().lower()


def _normalize_med_order(med: Any, source_doc: str = "document") -> Dict[str, Any]:
    """Normalize a Medicine ORM instance or dict into canonical reconciliation record."""
    if isinstance(med, dict):
        name = (med.get("display_name") or med.get("name") or "").strip()
        generic = med.get("generic_name")
        strength = med.get("display_strength") or med.get("strength")
        form = med.get("display_form") or med.get("form")
        dosage = med.get("display_dosage") or med.get("dosage")
        frequency = med.get("display_frequency") or med.get("frequency")
        duration = med.get("display_duration_days") if med.get("display_duration_days") is not None else med.get("duration_days")
        food = med.get("display_food_instruction") or med.get("food_instruction")
        special = med.get("special_instruction") or ""
        is_disc = bool(med.get("is_explicitly_discontinued", False))
        med_id = med.get("id")
    else:
        name = (med.display_name or med.name or "").strip()
        generic = med.generic_name
        strength = med.display_strength
        form = med.display_form
        dosage = med.display_dosage
        frequency = med.display_frequency
        duration = med.display_duration_days
        food = med.display_food_instruction
        special = med.special_instruction or ""
        is_disc = bool(getattr(med, "is_explicitly_discontinued", False))
        med_id = med.id

    if not is_disc and special:
        if re.search(r"\b(?:stop|discontinue|discontinued|hold|omit|d/c)\b", special.lower()):
            is_disc = True

    identity = resolve_medicine_identity(name, generic_name=generic, strength=strength, form=form)
    ingredients = sorted(set(i.lower() for i in identity.get("active_ingredients", []) if i))
    if not ingredients and name:
        ingredients = [_norm_val(name)]

    signature = "+".join(ingredients)

    summary_parts = [name]
    if strength:
        summary_parts.append(str(strength))
    if frequency:
        summary_parts.append(f"Freq: {frequency}")
    elif dosage:
        summary_parts.append(f"Dose: {dosage}")
    if duration:
        summary_parts.append(f"{duration}d")
    summary_text = " · ".join(summary_parts)

    return {
        "medicine_id": med_id,
        "name": name,
        "brand_name": identity.get("brand_name") or name,
        "canonical_generic": identity.get("canonical_generic") or generic or name,
        "abdm_code": identity.get("abdm_code"),
        "ingredients": ingredients,
        "signature": signature,
        "strength": strength,
        "form": form,
        "dosage": dosage,
        "frequency": frequency,
        "duration_days": duration,
        "food_instruction": food,
        "special_instruction": special,
        "is_explicitly_discontinued": is_disc,
        "summary": summary_text,
        "source_doc": source_doc,
        "raw": med,
    }


def _signatures_match(sig_a: str, ings_a: List[str], sig_b: str, ings_b: List[str]) -> bool:
    """Determine if two normalized medication entries share identical active ingredient composition."""
    if not sig_a or not sig_b:
        return False
    if sig_a == sig_b:
        return True
    set_a, set_b = set(ings_a), set(ings_b)
    if set_a and set_b and set_a == set_b:
        return True
    return False


def reconcile_medication_lists(
    old_medicines: List[Any],
    new_medicines: List[Any],
    profile_data: Optional[Dict[str, Any]] = None,
    structured_allergies: Optional[List[Dict[str, Any]]] = None,
    old_doc_meta: Optional[Dict[str, Any]] = None,
    new_doc_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Core MediLens 2.0 cross-document reconciliation workflow.
    Classifies every medication cleanly and runs MedGuard safety screening over
    the combined reconciled active regimen (catching old + new interaction hazards).
    """
    old_orders = [_normalize_med_order(m, "prior_document") for m in old_medicines]
    new_orders = [_normalize_med_order(m, "new_document") for m in new_medicines]

    # Pre-check within new_orders for multiple/conflicting instructions sharing the same canonical ingredient
    new_by_sig: Dict[str, List[int]] = {}
    for idx, ord_item in enumerate(new_orders):
        new_by_sig.setdefault(ord_item["signature"], []).append(idx)

    matched_old_indices = set()
    matched_new_indices = set()

    results = {
        "explicitly_discontinued": [],
        "newly_prescribed": [],
        "dose_changed": [],
        "unchanged": [],
        "not_mentioned_review_required": [],
        "conflicting_instructions": [],
    }
    all_items: List[Dict[str, Any]] = []

    # 1. Detect intra-document conflicting instructions in new_orders first
    conflict_sigs = set()
    for sig, idx_list in new_by_sig.items():
        if len(idx_list) > 1:
            entries = [new_orders[i] for i in idx_list]
            # If they aren't explicitly one active + one discontinued or differ in strength/freq/dose
            distinct_profiles = {
                (_norm_val(e["strength"]), _norm_val(e["frequency"]), _norm_val(e["dosage"]), e["is_explicitly_discontinued"])
                for e in entries
            }
            if len(distinct_profiles) > 1:
                conflict_sigs.add(sig)
                for idx in idx_list:
                    matched_new_indices.add(idx)

                # Also link any matching old order so it isn't orphaned
                matched_old = None
                for oi, o_ord in enumerate(old_orders):
                    if oi not in matched_old_indices and _signatures_match(sig, entries[0]["ingredients"], o_ord["signature"], o_ord["ingredients"]):
                        matched_old = o_ord
                        matched_old_indices.add(oi)
                        break

                diffs = [
                    {
                        "field": "Document Order Conflict",
                        "old": f"{entries[0]['name']}: {entries[0]['strength'] or 'unspecified'} ({entries[0]['frequency'] or 'freq unspecified'})",
                        "new": f"{entries[1]['name']}: {entries[1]['strength'] or 'unspecified'} ({entries[1]['frequency'] or 'freq unspecified'})",
                    }
                ]
                item = {
                    "canonical_ingredient": entries[0]["canonical_generic"],
                    "medicine_name": " vs ".join(dict.fromkeys(e["name"] for e in entries)),
                    "classification": "conflicting_instructions",
                    "old_medicine_id": matched_old["medicine_id"] if matched_old else None,
                    "new_medicine_id": entries[0]["medicine_id"],
                    "old_summary": matched_old["summary"] if matched_old else entries[0]["summary"],
                    "new_summary": " | ".join(e["summary"] for e in entries),
                    "diffs": diffs,
                    "reason": "Conflicting instructions detected across overlapping orders for the same active ingredient. Clinician clarification required.",
                    "requires_review": True,
                }
                results["conflicting_instructions"].append(item)
                all_items.append(item)

    # 2. Match remaining new_orders against baseline old_orders using canonical ingredients
    for ni, n_ord in enumerate(new_orders):
        if ni in matched_new_indices:
            continue

        matched_oi = None
        for oi, o_ord in enumerate(old_orders):
            if oi in matched_old_indices:
                continue
            if _signatures_match(n_ord["signature"], n_ord["ingredients"], o_ord["signature"], o_ord["ingredients"]):
                matched_oi = oi
                break

        if matched_oi is not None:
            matched_old_indices.add(matched_oi)
            matched_new_indices.add(ni)
            o_ord = old_orders[matched_oi]

            # Explicit discontinuation inside discharge / newer document
            if n_ord["is_explicitly_discontinued"]:
                item = {
                    "canonical_ingredient": n_ord["canonical_generic"],
                    "medicine_name": n_ord["name"],
                    "old_brand_name": o_ord["name"],
                    "classification": "explicitly_discontinued",
                    "old_medicine_id": o_ord["medicine_id"],
                    "new_medicine_id": n_ord["medicine_id"],
                    "old_summary": o_ord["summary"],
                    "new_summary": n_ord["special_instruction"] or "Explicitly stopped / discontinued on new document",
                    "diffs": [{"field": "Status", "old": "Active", "new": "Explicitly Discontinued"}],
                    "reason": "Document explicitly directs stopping/discontinuing this medication.",
                    "requires_review": False,
                }
                results["explicitly_discontinued"].append(item)
                all_items.append(item)
                continue

            # Compare standardized attributes (Strength, Form, Dosage, Frequency, Duration, Food)
            diffs = []
            checks = [
                ("Strength", o_ord["strength"], n_ord["strength"]),
                ("Dosage Form", o_ord["form"], n_ord["form"]),
                ("Dose Amount", o_ord["dosage"], n_ord["dosage"]),
                ("Frequency", o_ord["frequency"], n_ord["frequency"]),
                ("Food Timing", o_ord["food_instruction"], n_ord["food_instruction"]),
            ]
            for label, old_v, new_v in checks:
                if _norm_val(old_v) and _norm_val(new_v) and _norm_val(old_v) != _norm_val(new_v):
                    diffs.append({"field": label, "old": old_v, "new": new_v})
                elif (_norm_val(old_v) and not _norm_val(new_v)) or (not _norm_val(old_v) and _norm_val(new_v)):
                    if label in {"Strength", "Frequency", "Dose Amount"}:
                        diffs.append({
                            "field": label,
                            "old": old_v or "Not specified",
                            "new": new_v or "Not specified",
                        })

            if o_ord["duration_days"] and n_ord["duration_days"] and o_ord["duration_days"] != n_ord["duration_days"]:
                diffs.append({
                    "field": "Duration",
                    "old": f"{o_ord['duration_days']} days",
                    "new": f"{n_ord['duration_days']} days",
                })

            if diffs:
                item = {
                    "canonical_ingredient": n_ord["canonical_generic"],
                    "medicine_name": n_ord["name"],
                    "old_brand_name": o_ord["name"],
                    "classification": "dose_changed",
                    "old_medicine_id": o_ord["medicine_id"],
                    "new_medicine_id": n_ord["medicine_id"],
                    "old_summary": o_ord["summary"],
                    "new_summary": n_ord["summary"],
                    "diffs": diffs,
                    "reason": (
                        f"Matched active ingredient ({n_ord['canonical_generic']}) across documents with "
                        f"{len(diffs)} regimen change(s): {', '.join(d['field'] for d in diffs)}."
                    ),
                    "requires_review": True,
                }
                results["dose_changed"].append(item)
                all_items.append(item)
            else:
                item = {
                    "canonical_ingredient": n_ord["canonical_generic"],
                    "medicine_name": n_ord["name"],
                    "old_brand_name": o_ord["name"],
                    "classification": "unchanged",
                    "old_medicine_id": o_ord["medicine_id"],
                    "new_medicine_id": n_ord["medicine_id"],
                    "old_summary": o_ord["summary"],
                    "new_summary": n_ord["summary"],
                    "diffs": [],
                    "reason": f"Consistent active ingredient ({n_ord['canonical_generic']}) and dosing across documents.",
                    "requires_review": False,
                }
                results["unchanged"].append(item)
                all_items.append(item)
        else:
            # New medicine not present on baseline list
            matched_new_indices.add(ni)
            if n_ord["is_explicitly_discontinued"]:
                item = {
                    "canonical_ingredient": n_ord["canonical_generic"],
                    "medicine_name": n_ord["name"],
                    "classification": "explicitly_discontinued",
                    "old_medicine_id": None,
                    "new_medicine_id": n_ord["medicine_id"],
                    "old_summary": "Prior document not matched",
                    "new_summary": n_ord["special_instruction"] or "Explicitly discontinued on new document",
                    "diffs": [{"field": "Status", "old": "Unspecified", "new": "Explicitly Discontinued"}],
                    "reason": "Explicit STOP/Discontinue directive on new document.",
                    "requires_review": False,
                }
                results["explicitly_discontinued"].append(item)
                all_items.append(item)
            else:
                item = {
                    "canonical_ingredient": n_ord["canonical_generic"],
                    "medicine_name": n_ord["name"],
                    "classification": "newly_prescribed",
                    "old_medicine_id": None,
                    "new_medicine_id": n_ord["medicine_id"],
                    "old_summary": "Not on baseline medication list",
                    "new_summary": n_ord["summary"],
                    "diffs": [],
                    "strength": n_ord["strength"],
                    "dosage": n_ord["dosage"],
                    "frequency": n_ord["frequency"],
                    "duration_days": n_ord["duration_days"],
                    "reason": f"Newly added active ingredient ({n_ord['canonical_generic']}).",
                    "requires_review": True if not (n_ord["strength"] and n_ord["frequency"]) else False,
                }
                results["newly_prescribed"].append(item)
                all_items.append(item)

    # 3. Baseline orders NOT mentioned in newer document (NEVER label as discontinued!)
    for oi, o_ord in enumerate(old_orders):
        if oi in matched_old_indices:
            continue
        item = {
            "canonical_ingredient": o_ord["canonical_generic"],
            "medicine_name": o_ord["name"],
            "classification": "not_mentioned_review_required",
            "old_medicine_id": o_ord["medicine_id"],
            "new_medicine_id": None,
            "old_summary": o_ord["summary"],
            "new_summary": "Not mentioned in newer document (no STOP instruction found)",
            "diffs": [],
            "strength": o_ord["strength"],
            "frequency": o_ord["frequency"],
            "reason": (
                "Present in prior medication list but omitted from the newer document without an explicit STOP order. "
                "Do NOT assume discontinued — verify with physician/pharmacist to prevent unintended omission."
            ),
            "requires_review": True,
        }
        results["not_mentioned_review_required"].append(item)
        all_items.append(item)

    # 4. Run MedGuard across combined post-discharge active candidate pool
    # Include newly_prescribed, dose_changed, unchanged, AND unconfirmed not_mentioned_review_required!
    combined_candidate_orders = []
    for n_ord in new_orders:
        if not n_ord["is_explicitly_discontinued"]:
            combined_candidate_orders.append({
                "name": n_ord["name"],
                "generic_name": n_ord["canonical_generic"],
                "normalized_ingredients": n_ord["ingredients"],
                "strength": n_ord["strength"],
                "form": n_ord["form"],
                "dosage": n_ord["dosage"],
                "frequency": n_ord["frequency"],
                "duration_days": n_ord["duration_days"],
                "verification_status": "review_required",
                "human_verification_status": "pending_review",
            })
    for oi, o_ord in enumerate(old_orders):
        if oi not in matched_old_indices:
            combined_candidate_orders.append({
                "name": f"{o_ord['name']} (Prior list — unreviewed omission)",
                "generic_name": o_ord["canonical_generic"],
                "normalized_ingredients": o_ord["ingredients"],
                "strength": o_ord["strength"],
                "form": o_ord["form"],
                "dosage": o_ord["dosage"],
                "frequency": o_ord["frequency"],
                "duration_days": o_ord["duration_days"],
                "verification_status": "review_required",
                "human_verification_status": "pending_review",
            })

    combined_safety = run_medguard_screening(
        combined_candidate_orders,
        profile_data=profile_data,
        structured_allergies=structured_allergies,
    )

    counts = {k: len(v) for k, v in results.items()}
    summary_parts = []
    if counts["newly_prescribed"]:
        summary_parts.append(f"{counts['newly_prescribed']} newly prescribed")
    if counts["dose_changed"]:
        summary_parts.append(f"{counts['dose_changed']} changed")
    if counts["unchanged"]:
        summary_parts.append(f"{counts['unchanged']} unchanged")
    if counts["explicitly_discontinued"]:
        summary_parts.append(f"{counts['explicitly_discontinued']} explicitly discontinued")
    if counts["not_mentioned_review_required"]:
        summary_parts.append(f"{counts['not_mentioned_review_required']} omitted — reconciliation required")
    if counts["conflicting_instructions"]:
        summary_parts.append(f"{counts['conflicting_instructions']} conflicting instruction(s)")

    return {
        "has_previous": bool(old_orders),
        "old_document": old_doc_meta or {},
        "new_document": new_doc_meta or {},
        "counts": counts,
        "summary": " · ".join(summary_parts) if summary_parts else "No medication changes detected.",
        "categories": results,
        "all_items": all_items,
        "combined_safety": combined_safety,
        "omission_warning": (
            f"{counts['not_mentioned_review_required']} prior medicine(s) were not listed on the newer document "
            "and require clinician verification before stopping."
            if counts["not_mentioned_review_required"] > 0
            else None
        ),
    }
