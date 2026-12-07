import json
from datetime import datetime, timezone
from app.extensions import db


class Medicine(db.Model):
    """Prescribed medicine model preserving immutable extraction alongside human verification records."""
    __tablename__ = "medicines"

    id = db.Column(db.Integer, primary_key=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True, index=True)

    # Original AI Extraction (Immutable once extracted — never invent missing fields)
    name = db.Column("medicine_name", db.String(255), nullable=False)
    duration = db.Column(db.String(100), nullable=True)
    strength = db.Column(db.String(100), nullable=True)
    form = db.Column(db.String(100), nullable=True)
    dosage = db.Column(db.String(100), nullable=True)
    frequency = db.Column(db.String(100), nullable=True)

    # Explicit slot counts only; NULL if not documented on source
    morning = db.Column(db.Float, nullable=True)
    afternoon = db.Column(db.Float, nullable=True)
    evening = db.Column(db.Float, nullable=True)
    night = db.Column(db.Float, nullable=True)

    duration_days = db.Column(db.Integer, nullable=True)
    food_instruction = db.Column(db.String(255), nullable=True)
    special_instruction = db.Column(db.Text, nullable=True)
    quantity = db.Column(db.Integer, nullable=True)
    is_in_shopping_list = db.Column(db.Boolean, default=True, nullable=False)
    is_purchased = db.Column(db.Boolean, default=False, nullable=False)
    is_explicitly_discontinued = db.Column(db.Boolean, default=False, nullable=False)
    raw_source_line = db.Column(db.Text, nullable=True)

    # Extraction Confidence & Machine OCR Agreement (Separated from Human Verification)
    confidence = db.Column(db.Float, default=0.0, nullable=False)
    confidence_breakdown_json = db.Column(db.Text, nullable=True)
    verification_status = db.Column(db.String(50), default="review_required", nullable=False)  # legacy compat + 'human_verified', 'ocr_matched', 'review_required', 'unclear'
    ocr_agreement_status = db.Column(db.String(50), default="pending", nullable=False)  # 'ocr_matched', 'ocr_partial', 'ocr_mismatch', 'ocr_unavailable', 'pending'
    ocr_extracted_text = db.Column(db.Text, nullable=True)
    gemini_extracted_text = db.Column(db.Text, nullable=True)
    conflict_details = db.Column(db.Text, nullable=True)
    source_page = db.Column(db.Integer, default=1, nullable=False)

    # Standardized Identity (ABDM Drug Registry & Substance Normalization)
    generic_name = db.Column(db.Text, nullable=True)
    brand_name = db.Column(db.Text, nullable=True)
    abdm_drug_code = db.Column(db.String(64), nullable=True, index=True)
    normalized_ingredients_json = db.Column(db.Text, nullable=True)
    external_intelligence_json = db.Column(db.Text, nullable=True)
    why_taking_this = db.Column(db.Text, nullable=True)
    dietary_guidelines_json = db.Column(db.Text, nullable=True)
    estimated_price_json = db.Column(db.Text, nullable=True)

    # Human-in-the-loop Verification Records (Strictly separate from OCR/AI extraction)
    is_user_verified = db.Column(db.Boolean, default=False, nullable=False)
    human_verification_status = db.Column(db.String(50), default="pending_review", nullable=False)  # 'pending_review', 'transcription_confirmed', 'escalated_to_clinician', 'rejected'
    verifier_role = db.Column(db.String(50), nullable=True)  # 'patient', 'caregiver', 'clinician'
    verified_name = db.Column(db.String(255), nullable=True)
    verified_strength = db.Column(db.String(100), nullable=True)
    verified_form = db.Column(db.String(100), nullable=True)
    verified_dosage = db.Column(db.String(100), nullable=True)
    verified_frequency = db.Column(db.String(100), nullable=True)
    verified_morning = db.Column(db.Float, nullable=True)
    verified_afternoon = db.Column(db.Float, nullable=True)
    verified_evening = db.Column(db.Float, nullable=True)
    verified_night = db.Column(db.Float, nullable=True)
    verified_duration_days = db.Column(db.Integer, nullable=True)
    verified_food_instruction = db.Column(db.String(255), nullable=True)
    verification_notes = db.Column(db.Text, nullable=True)
    verified_at = db.Column(db.DateTime, nullable=True)
    schedule_blocked_reason = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    # Relationships
    schedules = db.relationship("Schedule", backref="medicine", lazy="dynamic", cascade="all, delete-orphan")
    medication_logs = db.relationship("MedicationLog", backref="medicine", lazy="dynamic", cascade="all, delete-orphan")

    @property
    def display_name(self):
        return self.verified_name if (self.is_user_verified and self.verified_name) else self.name

    @property
    def display_strength(self):
        val = self.verified_strength if (self.is_user_verified and self.verified_strength) else self.strength
        return val.strip() if isinstance(val, str) and val.strip() else None

    @property
    def display_form(self):
        val = self.verified_form if (self.is_user_verified and self.verified_form) else self.form
        return val.strip() if isinstance(val, str) and val.strip() else None

    @property
    def effective_morning(self):
        return self.verified_morning if (self.is_user_verified and self.verified_morning is not None) else self.morning

    @property
    def effective_afternoon(self):
        return self.verified_afternoon if (self.is_user_verified and self.verified_afternoon is not None) else self.afternoon

    @property
    def effective_evening(self):
        return self.verified_evening if (self.is_user_verified and self.verified_evening is not None) else self.evening

    @property
    def effective_night(self):
        return self.verified_night if (self.is_user_verified and self.verified_night is not None) else self.night

    @property
    def display_dosage(self):
        """Return confirmed/extracted dosage without inventing defaults if unspecified."""
        if self.is_user_verified and self.verified_dosage:
            return self.verified_dosage.strip()
        if self.dosage and self.dosage.strip():
            return self.dosage.strip()
        m_slots = [v for v in (self.effective_morning, self.effective_afternoon, self.effective_evening, self.effective_night) if v is not None and v > 0]
        if m_slots:
            val = m_slots[0]
            unit = self.display_form or "dose"
            num_str = str(int(val)) if isinstance(val, float) and val.is_integer() else str(val)
            return f"{num_str} {unit}"
        return None

    @property
    def display_frequency(self):
        """Return confirmed/extracted frequency without fabricating default patterns."""
        if self.is_user_verified and self.verified_frequency:
            return self.verified_frequency.strip()
        if self.frequency and self.frequency.strip():
            return self.frequency.strip()
        slots = (self.effective_morning, self.effective_afternoon, self.effective_evening, self.effective_night)
        if any(s is not None and s > 0 for s in slots):
            m = int(slots[0] or 0)
            a = int(slots[1] or 0)
            n = int(slots[3] or 0)
            return f"{m}-{a}-{n}"
        return None

    @property
    def display_duration_days(self):
        """Return confirmed/extracted duration in days or None (never invents 5 days)."""
        if self.is_user_verified and self.verified_duration_days is not None:
            return self.verified_duration_days
        return self.duration_days

    @property
    def display_food_instruction(self):
        """Return confirmed/extracted food timing or None (never guesses before/after food)."""
        if self.is_user_verified and self.verified_food_instruction:
            return self.verified_food_instruction.strip()
        if self.food_instruction and self.food_instruction.strip():
            return self.food_instruction.strip()
        return None

    @property
    def missing_fields(self):
        """List clinically relevant fields that were not documented and require verification."""
        missing = []
        if not self.display_name or self.display_name.lower() in {"unclear", "unknown", "illegible", "unclear medicine"}:
            missing.append("medicine_name")
        if not self.display_strength:
            missing.append("strength")
        if not self.display_dosage and not any(
            s is not None and s > 0 for s in (self.effective_morning, self.effective_afternoon, self.effective_evening, self.effective_night)
        ):
            missing.append("dosage")
        if not self.display_frequency:
            missing.append("frequency")
        if not self.display_duration_days or self.display_duration_days <= 0:
            missing.append("duration_days")
        return missing

    @property
    def schedule_eligibility(self):
        """Evaluate whether this medicine passes the safety gate for reminder schedule generation."""
        reasons = []
        if not self.is_user_verified or self.human_verification_status != "transcription_confirmed":
            reasons.append("Human verification confirmation required before activating schedule")
        if self.is_explicitly_discontinued:
            reasons.append("Medication marked explicitly discontinued")
        if self.human_verification_status == "escalated_to_clinician":
            reasons.append("Escalated for physician/pharmacist clarification")
        for f in self.missing_fields:
            label_map = {
                "medicine_name": "Medicine name is unclear",
                "strength": "Strength not specified",
                "dosage": "Dose quantity not specified",
                "frequency": "Dosing frequency not specified",
                "duration_days": "Duration not specified",
            }
            reasons.append(label_map.get(f, f))
        return {"eligible": len(reasons) == 0, "reasons": reasons}

    @property
    def normalized_ingredients(self):
        if self.normalized_ingredients_json:
            try:
                return json.loads(self.normalized_ingredients_json)
            except Exception:
                pass
        if self.generic_name:
            return [part.strip().lower() for part in str(self.generic_name).replace("+", ",").split(",") if part.strip()]
        return []

    @normalized_ingredients.setter
    def normalized_ingredients(self, val):
        self.normalized_ingredients_json = json.dumps(val or [], default=str) if val else None

    @property
    def confidence_breakdown(self):
        if self.confidence_breakdown_json:
            try:
                return json.loads(self.confidence_breakdown_json)
            except Exception:
                pass
        return {
            "medicine": None,
            "strength": None,
            "dose": None,
            "frequency": None,
            "duration": None,
        }

    @confidence_breakdown.setter
    def confidence_breakdown(self, val):
        self.confidence_breakdown_json = json.dumps(val, default=str) if val else None

    @property
    def external_intelligence(self):
        if self.external_intelligence_json:
            try:
                return json.loads(self.external_intelligence_json)
            except Exception:
                return None
        return None

    @external_intelligence.setter
    def external_intelligence(self, val):
        self.external_intelligence_json = json.dumps(val, default=str) if val else None

    @property
    def dietary_guidelines(self):
        if self.dietary_guidelines_json:
            try:
                return json.loads(self.dietary_guidelines_json)
            except Exception:
                return None
        return None

    @dietary_guidelines.setter
    def dietary_guidelines(self, val):
        self.dietary_guidelines_json = json.dumps(val, default=str) if val else None

    @property
    def estimated_price(self):
        if self.estimated_price_json:
            try:
                return json.loads(self.estimated_price_json)
            except Exception:
                return None
        return None

    @estimated_price.setter
    def estimated_price(self, val):
        self.estimated_price_json = json.dumps(val, default=str) if val else None

    def to_dict(self):
        elig = self.schedule_eligibility
        return {
            "id": self.id,
            "prescription_id": self.prescription_id,
            "profile_id": self.profile_id,
            "name": self.name,
            "generic_name": self.generic_name,
            "brand_name": self.brand_name,
            "abdm_drug_code": self.abdm_drug_code,
            "normalized_ingredients": self.normalized_ingredients,
            "strength": self.strength,
            "form": self.form,
            "dosage": self.dosage,
            "frequency": self.frequency,
            "morning": self.morning,
            "afternoon": self.afternoon,
            "evening": self.evening,
            "night": self.night,
            "duration_days": self.duration_days,
            "food_instruction": self.food_instruction,
            "special_instruction": self.special_instruction,
            "quantity": self.quantity,
            "is_in_shopping_list": self.is_in_shopping_list,
            "is_purchased": self.is_purchased,
            "is_explicitly_discontinued": self.is_explicitly_discontinued,
            "confidence": self.confidence,
            "confidence_breakdown": self.confidence_breakdown,
            "verification_status": self.verification_status,
            "ocr_agreement_status": self.ocr_agreement_status,
            "human_verification_status": self.human_verification_status,
            "verifier_role": self.verifier_role,
            "missing_fields": self.missing_fields,
            "schedule_eligible": elig["eligible"],
            "schedule_blocked_reasons": elig["reasons"],
            "why_taking_this": self.why_taking_this,
            "external_intelligence": self.external_intelligence,
            "estimated_price": self.estimated_price,
            "ocr_extracted_text": self.ocr_extracted_text,
            "gemini_extracted_text": self.gemini_extracted_text,
            "conflict_details": self.conflict_details,
            "source_page": self.source_page,
            "is_user_verified": self.is_user_verified,
            "verified_name": self.verified_name,
            "verified_strength": self.verified_strength,
            "verified_form": self.verified_form,
            "verified_dosage": self.verified_dosage,
            "verified_frequency": self.verified_frequency,
            "verified_morning": self.verified_morning,
            "verified_afternoon": self.verified_afternoon,
            "verified_evening": self.verified_evening,
            "verified_night": self.verified_night,
            "verified_duration_days": self.verified_duration_days,
            "verified_food_instruction": self.verified_food_instruction,
            "verification_notes": self.verification_notes,
            "verified_at": self.verified_at.isoformat() if self.verified_at else None,
            "display_name": self.display_name,
            "display_strength": self.display_strength,
            "display_form": self.display_form,
            "display_dosage": self.display_dosage,
            "display_frequency": self.display_frequency,
            "display_duration_days": self.display_duration_days,
            "display_food_instruction": self.display_food_instruction,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
