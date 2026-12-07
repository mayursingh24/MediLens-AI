import json
from datetime import datetime, timezone
from app.extensions import db


class Document(db.Model):
    """Source clinical documents (outpatient prescriptions, discharge summaries, previous med lists)."""
    __tablename__ = "documents"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=True, index=True)

    document_type = db.Column(db.String(60), default="outpatient_prescription", nullable=False)  # 'outpatient_prescription', 'discharge_summary', 'previous_medication_list', 'pharmacy_bill'
    facility_name = db.Column(db.String(200), nullable=True)
    clinician_name = db.Column(db.String(150), nullable=True)
    document_date = db.Column(db.String(50), nullable=True)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False)
    file_type = db.Column(db.String(50), nullable=False)
    page_count = db.Column(db.Integer, default=1, nullable=False)
    source_metadata_json = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "profile_id": self.profile_id,
            "prescription_id": self.prescription_id,
            "document_type": self.document_type,
            "facility_name": self.facility_name,
            "clinician_name": self.clinician_name,
            "document_date": self.document_date,
            "original_filename": self.original_filename,
            "file_type": self.file_type,
            "page_count": self.page_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ExtractionRun(db.Model):
    """Immutable log of OCR + Multimodal VLM extraction outputs, model versions, and timestamps."""
    __tablename__ = "extraction_runs"

    id = db.Column(db.Integer, primary_key=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=True, index=True)
    document_id = db.Column(db.Integer, db.ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True)

    ocr_engine = db.Column(db.String(80), default="tesseract-ocr", nullable=False)
    vlm_model = db.Column(db.String(120), default="gemini-3-flash-preview", nullable=False)
    ocr_quality = db.Column(db.String(30), default="fair", nullable=False)
    raw_ocr_text = db.Column(db.Text, nullable=True)
    raw_vlm_output = db.Column(db.Text, nullable=True)
    parsed_payload_json = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(40), default="completed", nullable=False)
    latency_ms = db.Column(db.Integer, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "prescription_id": self.prescription_id,
            "document_id": self.document_id,
            "ocr_engine": self.ocr_engine,
            "vlm_model": self.vlm_model,
            "ocr_quality": self.ocr_quality,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class DrugReference(db.Model):
    """Normalized pharmaceutical identity registry (ABDM Drug Registry, Indian Pharmacopoeia, OpenFDA)."""
    __tablename__ = "drug_reference"

    id = db.Column(db.Integer, primary_key=True)
    abdm_code = db.Column(db.String(64), unique=True, nullable=True, index=True)
    brand_name = db.Column(db.String(255), nullable=False, index=True)
    generic_name = db.Column(db.String(255), nullable=False, index=True)
    active_ingredients_json = db.Column(db.Text, nullable=False)  # JSON list of lowercase active ingredients
    strength = db.Column(db.String(100), nullable=True)
    dosage_form = db.Column(db.String(80), nullable=True)
    manufacturer = db.Column(db.String(200), nullable=True)
    therapeutic_class = db.Column(db.String(150), nullable=True)
    is_fixed_dose_combination = db.Column(db.Boolean, default=False, nullable=False)
    source = db.Column(db.String(120), default="ABDM Drug Registry v3", nullable=False)
    last_synced_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    @property
    def active_ingredients(self):
        try:
            return json.loads(self.active_ingredients_json or "[]")
        except Exception:
            return []

    def to_dict(self):
        return {
            "id": self.id,
            "abdm_code": self.abdm_code,
            "brand_name": self.brand_name,
            "generic_name": self.generic_name,
            "active_ingredients": self.active_ingredients,
            "strength": self.strength,
            "dosage_form": self.dosage_form,
            "manufacturer": self.manufacturer,
            "therapeutic_class": self.therapeutic_class,
            "is_fixed_dose_combination": self.is_fixed_dose_combination,
            "source": self.source,
            "last_synced_at": self.last_synced_at.isoformat() if self.last_synced_at else None,
        }


class MedicationOrder(db.Model):
    """Structured medication order linked to source document, page, raw line, normalized identity, and verification."""
    __tablename__ = "medication_orders"

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=False, index=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True)
    drug_reference_id = db.Column(db.Integer, db.ForeignKey("drug_reference.id", ondelete="SET NULL"), nullable=True)

    source_page = db.Column(db.Integer, default=1, nullable=False)
    raw_source_text = db.Column(db.Text, nullable=True)
    extracted_brand_name = db.Column(db.String(255), nullable=False)
    normalized_generic_name = db.Column(db.String(255), nullable=True)
    normalized_ingredients_json = db.Column(db.Text, nullable=True)
    abdm_drug_code = db.Column(db.String(64), nullable=True)
    strength = db.Column(db.String(100), nullable=True)
    dosage_form = db.Column(db.String(100), nullable=True)
    dose_quantity = db.Column(db.String(100), nullable=True)
    frequency_text = db.Column(db.String(100), nullable=True)
    duration_days = db.Column(db.Integer, nullable=True)
    food_instruction = db.Column(db.String(255), nullable=True)
    is_explicitly_discontinued = db.Column(db.Boolean, default=False, nullable=False)
    discontinuation_note = db.Column(db.Text, nullable=True)
    per_field_confidence_json = db.Column(db.Text, nullable=True)
    ocr_agreement_status = db.Column(db.String(50), default="pending", nullable=False)
    human_verification_status = db.Column(db.String(50), default="pending_review", nullable=False)
    schedule_eligible = db.Column(db.Boolean, default=False, nullable=False)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "document_id": self.document_id,
            "prescription_id": self.prescription_id,
            "medicine_id": self.medicine_id,
            "source_page": self.source_page,
            "raw_source_text": self.raw_source_text,
            "extracted_brand_name": self.extracted_brand_name,
            "normalized_generic_name": self.normalized_generic_name,
            "abdm_drug_code": self.abdm_drug_code,
            "strength": self.strength,
            "dosage_form": self.dosage_form,
            "dose_quantity": self.dose_quantity,
            "frequency_text": self.frequency_text,
            "duration_days": self.duration_days,
            "food_instruction": self.food_instruction,
            "is_explicitly_discontinued": self.is_explicitly_discontinued,
            "ocr_agreement_status": self.ocr_agreement_status,
            "human_verification_status": self.human_verification_status,
            "schedule_eligible": self.schedule_eligible,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ReconciliationSession(db.Model):
    """Groups a multi-document discharge-to-home medication reconciliation run."""
    __tablename__ = "reconciliation_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    title = db.Column(db.String(200), default="Discharge Medication Reconciliation", nullable=False)
    old_prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="SET NULL"), nullable=True)
    new_prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="SET NULL"), nullable=True)
    summary_json = db.Column(db.Text, nullable=True)
    safety_summary_json = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(40), default="review_pending", nullable=False)  # 'review_pending', 'completed', 'escalated'
    is_synthetic_demo = db.Column(db.Boolean, default=False, nullable=False)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    items = db.relationship("ReconciliationItem", backref="session_obj", lazy="dynamic", cascade="all, delete-orphan")


class ReconciliationItem(db.Model):
    """Individual medication comparison result between prior and newer clinical documents."""
    __tablename__ = "reconciliation_items"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("reconciliation_sessions.id", ondelete="CASCADE"), nullable=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    old_prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="SET NULL"), nullable=True)
    new_prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="SET NULL"), nullable=True)
    old_medicine_id = db.Column(db.Integer, db.ForeignKey("medicines.id", ondelete="SET NULL"), nullable=True)
    new_medicine_id = db.Column(db.Integer, db.ForeignKey("medicines.id", ondelete="SET NULL"), nullable=True)

    canonical_ingredient = db.Column(db.String(255), nullable=False, index=True)
    medicine_name = db.Column(db.String(255), nullable=False)
    classification = db.Column(db.String(60), nullable=False, index=True)
    # Classifications: 'explicitly_discontinued', 'newly_prescribed', 'dose_changed', 'unchanged', 'not_mentioned_review_required', 'conflicting_instructions'
    old_summary = db.Column(db.Text, nullable=True)
    new_summary = db.Column(db.Text, nullable=True)
    diff_details_json = db.Column(db.Text, nullable=True)
    resolution_status = db.Column(db.String(50), default="pending", nullable=False)  # 'pending', 'confirmed_active', 'confirmed_discontinued', 'escalated_to_clinician'
    resolution_notes = db.Column(db.Text, nullable=True)
    resolved_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    @property
    def diff_details(self):
        try:
            return json.loads(self.diff_details_json or "[]")
        except Exception:
            return []

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "canonical_ingredient": self.canonical_ingredient,
            "medicine_name": self.medicine_name,
            "classification": self.classification,
            "old_summary": self.old_summary,
            "new_summary": self.new_summary,
            "diff_details": self.diff_details,
            "resolution_status": self.resolution_status,
            "resolution_notes": self.resolution_notes,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
        }


class AllergyRecord(db.Model):
    """Structured patient drug/substance allergy record linked to clinical ingredient classes."""
    __tablename__ = "allergy_records"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False, index=True)

    allergen_name = db.Column(db.String(150), nullable=False)
    allergen_class = db.Column(db.String(100), nullable=True)
    reaction_description = db.Column(db.String(255), nullable=True)
    severity = db.Column(db.String(40), default="severe", nullable=False)  # 'mild', 'moderate', 'severe', 'anaphylaxis'
    verified_by = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "profile_id": self.profile_id,
            "allergen_name": self.allergen_name,
            "allergen_class": self.allergen_class,
            "reaction_description": self.reaction_description,
            "severity": self.severity,
            "verified_by": self.verified_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SafetyAlert(db.Model):
    """MedGuard persisted alert for drug interactions, duplicates, allergy matches, and batch recalls."""
    __tablename__ = "safety_alerts"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=True, index=True)
    reconciliation_session_id = db.Column(db.Integer, db.ForeignKey("reconciliation_sessions.id", ondelete="CASCADE"), nullable=True, index=True)

    alert_category = db.Column(db.String(60), nullable=False, index=True)
    severity = db.Column(db.String(30), nullable=False, index=True)  # 'critical', 'high', 'moderate', 'low'
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=False)
    affected_medicines_json = db.Column(db.Text, nullable=True)
    source_citation = db.Column(db.String(255), nullable=True)
    requires_clinician_review = db.Column(db.Boolean, default=True, nullable=False)
    acknowledged = db.Column(db.Boolean, default=False, nullable=False)
    acknowledged_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "alert_category": self.alert_category,
            "severity": self.severity,
            "title": self.title,
            "description": self.description,
            "affected_medicines": json.loads(self.affected_medicines_json or "[]"),
            "source_citation": self.source_citation,
            "requires_clinician_review": self.requires_clinician_review,
            "acknowledged": self.acknowledged,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class VerificationEvent(db.Model):
    """Audit event capturing exactly which field a patient, caregiver, or clinician verified or amended."""
    __tablename__ = "verification_events"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=True, index=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey("medicines.id", ondelete="CASCADE"), nullable=True, index=True)
    reconciliation_item_id = db.Column(db.Integer, db.ForeignKey("reconciliation_items.id", ondelete="CASCADE"), nullable=True)

    reviewer_role = db.Column(db.String(40), default="patient", nullable=False)
    field_name = db.Column(db.String(80), nullable=False)
    original_value = db.Column(db.Text, nullable=True)
    verified_value = db.Column(db.Text, nullable=True)
    action = db.Column(db.String(60), nullable=False)  # 'transcription_confirmed', 'field_amended', 'escalated_to_clinician', 'reconciliation_resolved'
    notes = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class CaregiverAccess(db.Model):
    """Permission-based FamilyCare delegation and shareable summary tokens."""
    __tablename__ = "caregiver_access"

    id = db.Column(db.Integer, primary_key=True)
    patient_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    caregiver_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    caregiver_name = db.Column(db.String(120), nullable=False)
    caregiver_email = db.Column(db.String(191), nullable=False, index=True)
    relationship = db.Column(db.String(60), default="Family Caregiver", nullable=False)
    role = db.Column(db.String(40), default="viewer", nullable=False)  # 'viewer', 'dose_logger', 'care_coordinator'
    permissions_json = db.Column(db.Text, nullable=True)
    consent_status = db.Column(db.String(30), default="active", nullable=False)  # 'active', 'revoked'
    share_token = db.Column(db.String(64), unique=True, nullable=True, index=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    @property
    def permissions(self):
        try:
            return json.loads(self.permissions_json or "{}")
        except Exception:
            return {}

    def to_dict(self):
        return {
            "id": self.id,
            "profile_id": self.profile_id,
            "caregiver_name": self.caregiver_name,
            "caregiver_email": self.caregiver_email,
            "relationship": self.relationship,
            "role": self.role,
            "permissions": self.permissions,
            "consent_status": self.consent_status,
            "share_token": self.share_token,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class BatchAlertRecord(db.Model):
    """Official CDSCO Monthly NSQ (Not of Standard Quality) & Spurious/Adulterated batch alerts."""
    __tablename__ = "batch_alert_records"

    id = db.Column(db.Integer, primary_key=True)
    drug_name = db.Column(db.String(255), nullable=False, index=True)
    active_ingredient = db.Column(db.String(255), nullable=True, index=True)
    manufacturer = db.Column(db.String(255), nullable=False)
    batch_number = db.Column(db.String(100), nullable=False, index=True)
    mfg_date = db.Column(db.String(40), nullable=True)
    exp_date = db.Column(db.String(40), nullable=True)
    alert_type = db.Column(db.String(40), default="NSQ", nullable=False)  # 'NSQ', 'Spurious', 'Adulterated'
    cdsco_list_month = db.Column(db.String(60), nullable=False)
    failure_reason = db.Column(db.String(255), nullable=True)
    lab_name = db.Column(db.String(200), nullable=True)
    source_url = db.Column(db.String(500), default="https://cdsco.gov.in/opencms/opencms/en/Alerts/", nullable=False)
    imported_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "drug_name": self.drug_name,
            "active_ingredient": self.active_ingredient,
            "manufacturer": self.manufacturer,
            "batch_number": self.batch_number,
            "mfg_date": self.mfg_date,
            "exp_date": self.exp_date,
            "alert_type": self.alert_type,
            "cdsco_list_month": self.cdsco_list_month,
            "failure_reason": self.failure_reason,
            "lab_name": self.lab_name,
            "source_url": self.source_url,
            "imported_at": self.imported_at.isoformat() if self.imported_at else None,
        }
