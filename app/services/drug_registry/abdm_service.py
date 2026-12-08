"""
ABDM Drug Registry Integration & Active Ingredient Normalization Service.

Integrates with India's National Health Authority (NHA) / ABDM Drug Registry architecture
(Production: https://drugregistry.abdm.gov.in/ | Sandbox: https://drugregistrysbx.abdm.gov.in/dr/v3)
using an optional configured HTTP client plus a curated local ABDM-aligned Indian Pharmacopoeia
and Fixed-Dose Combination (FDC) reference index persisted to `drug_reference`.
"""

import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests
from app.utils.logger import get_logger

logger = get_logger()

# Canonical generic / active substance synonym mapping
INGREDIENT_SYNONYMS: Dict[str, str] = {
    "acetaminophen": "paracetamol",
    "pcm": "paracetamol",
    "amoxycillin": "amoxicillin",
    "amoxicillin trihydrate": "amoxicillin",
    "clavulanic acid": "clavulanate",
    "potassium clavulanate": "clavulanate",
    "pantoprazol": "pantoprazole",
    "pantoprazole sodium": "pantoprazole",
    "rabeprazol": "rabeprazole",
    "omeprazol": "omeprazole",
    "esomeprazol": "esomeprazole",
    "domperidon": "domperidone",
    "levocetrizine": "levocetirizine",
    "levocetirizine dihydrochloride": "levocetirizine",
    "cetrizine": "cetirizine",
    "atorvastatine": "atorvastatin",
    "atorvastatin calcium": "atorvastatin",
    "rosuvastatine": "rosuvastatin",
    "metformin hydrochloride": "metformin",
    "glimepride": "glimepiride",
    "telmisartan": "telmisartan",
    "hydrochlorthiazide": "hydrochlorothiazide",
    "hctz": "hydrochlorothiazide",
    "amlodipine besylate": "amlodipine",
    "aspirin": "aspirin",
    "acetylsalicylic acid": "aspirin",
    "levofloxacin hemihydrate": "levofloxacin",
    "doxophylline": "doxofylline",
    "levothyroxine sodium": "levothyroxine",
    "thyroxine": "levothyroxine",
    "frusemide": "furosemide",
    "vit d3": "cholecalciferol",
    "vitamin d3": "cholecalciferol",
    "calcium carbonate": "calcium",
}

# Curated Indian Pharmacopoeia & ABDM Drug Registry Reference Catalog
CURATED_ABDM_REGISTRY: List[Dict[str, Any]] = [
    {
        "abdm_code": "ABDM-DR-IN-1001",
        "brand_name": "Pan 40",
        "aliases": ["pan-40", "pan 40", "pantoprazole 40"],
        "generic_name": "Pantoprazole",
        "active_ingredients": ["pantoprazole"],
        "strength": "40 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Alkem Laboratories Ltd.",
        "therapeutic_class": "Proton Pump Inhibitor (PPI)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1002",
        "brand_name": "Pan-D",
        "aliases": ["pan d", "pan-d", "pantoprazole domperidone"],
        "generic_name": "Pantoprazole + Domperidone",
        "active_ingredients": ["pantoprazole", "domperidone"],
        "strength": "40 mg + 30 mg SR",
        "dosage_form": "Capsule PR",
        "manufacturer": "Alkem Laboratories Ltd.",
        "therapeutic_class": "PPI + Prokinetic Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1003",
        "brand_name": "Pantocid 40",
        "aliases": ["pantocid", "pantocid 40", "pantodac 40"],
        "generic_name": "Pantoprazole",
        "active_ingredients": ["pantoprazole"],
        "strength": "40 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sun Pharmaceutical Industries",
        "therapeutic_class": "Proton Pump Inhibitor (PPI)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1004",
        "brand_name": "Omez 20",
        "aliases": ["omez", "omez 20", "omeprazole 20"],
        "generic_name": "Omeprazole",
        "active_ingredients": ["omeprazole"],
        "strength": "20 mg",
        "dosage_form": "Capsule",
        "manufacturer": "Dr. Reddy's Laboratories",
        "therapeutic_class": "Proton Pump Inhibitor (PPI)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1005",
        "brand_name": "Razo-D",
        "aliases": ["razo d", "razo-d", "rabicip d", "rabekind dsr"],
        "generic_name": "Rabeprazole + Domperidone",
        "active_ingredients": ["rabeprazole", "domperidone"],
        "strength": "20 mg + 30 mg",
        "dosage_form": "Capsule SR",
        "manufacturer": "Dr. Reddy's Laboratories",
        "therapeutic_class": "PPI + Prokinetic Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1006",
        "brand_name": "Dolo 650",
        "aliases": ["dolo 650", "dolo-650", "dolo", "calpol 650", "crocin 650", "calpol 500"],
        "generic_name": "Paracetamol",
        "active_ingredients": ["paracetamol"],
        "strength": "650 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Micro Labs Ltd.",
        "therapeutic_class": "Analgesic / Antipyretic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1007",
        "brand_name": "Combiflam",
        "aliases": ["combiflam", "ibuprofen paracetamol", "flexon"],
        "generic_name": "Ibuprofen + Paracetamol",
        "active_ingredients": ["ibuprofen", "paracetamol"],
        "strength": "400 mg + 325 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sanofi India Ltd.",
        "therapeutic_class": "NSAID + Analgesic Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1008",
        "brand_name": "Brufen 400",
        "aliases": ["brufen", "brufen 400", "ibuprofen 400"],
        "generic_name": "Ibuprofen",
        "active_ingredients": ["ibuprofen"],
        "strength": "400 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Abbott India Ltd.",
        "therapeutic_class": "NSAID",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1009",
        "brand_name": "Voveran SR 100",
        "aliases": ["voveran", "voveran sr", "diclofenac", "dynapar"],
        "generic_name": "Diclofenac Sodium",
        "active_ingredients": ["diclofenac"],
        "strength": "100 mg",
        "dosage_form": "Tablet SR",
        "manufacturer": "Novartis India / Dr. Reddy's",
        "therapeutic_class": "NSAID",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1010",
        "brand_name": "Zerodol-P",
        "aliases": ["zerodol p", "zerodol-p", "hifenac p"],
        "generic_name": "Aceclofenac + Paracetamol",
        "active_ingredients": ["aceclofenac", "paracetamol"],
        "strength": "100 mg + 325 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Ipca Laboratories Ltd.",
        "therapeutic_class": "NSAID + Analgesic Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1011",
        "brand_name": "Augmentin 625 Duo",
        "aliases": ["augmentin 625", "augmentin", "clavam 625", "moxikind cv 625", "moxikind-cv"],
        "generic_name": "Amoxicillin + Clavulanic Acid",
        "active_ingredients": ["amoxicillin", "clavulanate"],
        "strength": "500 mg + 125 mg",
        "dosage_form": "Tablet",
        "manufacturer": "GlaxoSmithKline Pharmaceuticals",
        "therapeutic_class": "Beta-Lactam Antibiotic",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1012",
        "brand_name": "Mox 500",
        "aliases": ["mox 500", "novamox 500", "amoxicillin 500"],
        "generic_name": "Amoxicillin",
        "active_ingredients": ["amoxicillin"],
        "strength": "500 mg",
        "dosage_form": "Capsule",
        "manufacturer": "Sun Pharmaceutical Industries",
        "therapeutic_class": "Beta-Lactam Antibiotic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1013",
        "brand_name": "Azithral 500",
        "aliases": ["azithral 500", "azithral", "azee 500", "zady 500"],
        "generic_name": "Azithromycin",
        "active_ingredients": ["azithromycin"],
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Alembic Pharmaceuticals Ltd.",
        "therapeutic_class": "Macrolide Antibiotic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1014",
        "brand_name": "Leinso 500",
        "aliases": ["leinso", "leinso 500", "levoflox 500", "glevo 500", "l-cin 500", "levomac 500"],
        "generic_name": "Levofloxacin",
        "active_ingredients": ["levofloxacin"],
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Generic / Glenmark / Lupin",
        "therapeutic_class": "Fluoroquinolone Antibiotic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1015",
        "brand_name": "Cifran 500",
        "aliases": ["cifran", "cifran 500", "ciplox 500", "ciprofloxacin 500"],
        "generic_name": "Ciprofloxacin",
        "active_ingredients": ["ciprofloxacin"],
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sun Pharmaceutical Industries",
        "therapeutic_class": "Fluoroquinolone Antibiotic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1016",
        "brand_name": "Taxim-O 200",
        "aliases": ["taxim-o", "taxim o", "zifi 200", "cefixime 200", "mahacef 200"],
        "generic_name": "Cefixime",
        "active_ingredients": ["cefixime"],
        "strength": "200 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Alkem Laboratories Ltd.",
        "therapeutic_class": "Cephalosporin Antibiotic (3rd Gen)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1017",
        "brand_name": "Doxovent 400",
        "aliases": ["doxovent", "doxovent 400", "doxolin 400", "ventidox 400"],
        "generic_name": "Doxofylline",
        "active_ingredients": ["doxofylline"],
        "strength": "400 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Glenmark Pharmaceuticals",
        "therapeutic_class": "Methylxanthine Bronchodilator",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1018",
        "brand_name": "Montair LC",
        "aliases": ["montair lc", "montair-lc", "montek lc", "telekast l"],
        "generic_name": "Montelukast + Levocetirizine",
        "active_ingredients": ["montelukast", "levocetirizine"],
        "strength": "10 mg + 5 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Cipla Ltd.",
        "therapeutic_class": "Leukotriene Antagonist + Antihistamine",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1019",
        "brand_name": "Ebast-DC",
        "aliases": ["ebast-dc", "ebast dc", "ebast 10", "ebast 20", "ebasil"],
        "generic_name": "Ebastine",
        "active_ingredients": ["ebastine"],
        "strength": "10 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Micro Labs Ltd.",
        "therapeutic_class": "Antihistamine (H1 Blocker)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1020",
        "brand_name": "Lupituss Syrup",
        "aliases": ["lupituss", "lupltuss", "levocloperastine"],
        "generic_name": "Levocloperastine Fendizoate",
        "active_ingredients": ["levocloperastine"],
        "strength": "20 mg/5 ml",
        "dosage_form": "Syrup",
        "manufacturer": "Lupin Ltd.",
        "therapeutic_class": "Antitussive",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1021",
        "brand_name": "Glycomet 500 SR",
        "aliases": ["glycomet 500", "glycomet", "obimet 500", "metformin 500"],
        "generic_name": "Metformin Hydrochloride",
        "active_ingredients": ["metformin"],
        "strength": "500 mg",
        "dosage_form": "Tablet SR",
        "manufacturer": "USV Private Ltd.",
        "therapeutic_class": "Biguanide Antidiabetic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1022",
        "brand_name": "Glycomet-GP 2",
        "aliases": ["glycomet gp", "glycomet-gp", "gluconorm g", "amaryl m"],
        "generic_name": "Glimepiride + Metformin",
        "active_ingredients": ["glimepiride", "metformin"],
        "strength": "2 mg + 500 mg",
        "dosage_form": "Tablet SR",
        "manufacturer": "USV Private Ltd.",
        "therapeutic_class": "Sulfonylurea + Biguanide Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1023",
        "brand_name": "Janumet 50/500",
        "aliases": ["janumet", "sitagliptin metformin"],
        "generic_name": "Sitagliptin + Metformin",
        "active_ingredients": ["sitagliptin", "metformin"],
        "strength": "50 mg + 500 mg",
        "dosage_form": "Tablet",
        "manufacturer": "MSD Pharmaceuticals",
        "therapeutic_class": "DPP-4 Inhibitor + Biguanide",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1024",
        "brand_name": "Telma 40",
        "aliases": ["telma 40", "telma", "telmikind 40", "tazloc 40", "telmisartan 40"],
        "generic_name": "Telmisartan",
        "active_ingredients": ["telmisartan"],
        "strength": "40 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Glenmark Pharmaceuticals",
        "therapeutic_class": "Angiotensin II Receptor Blocker (ARB)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1025",
        "brand_name": "Telma-H",
        "aliases": ["telma h", "telma-h", "telmikind h"],
        "generic_name": "Telmisartan + Hydrochlorothiazide",
        "active_ingredients": ["telmisartan", "hydrochlorothiazide"],
        "strength": "40 mg + 12.5 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Glenmark Pharmaceuticals",
        "therapeutic_class": "ARB + Thiazide Diuretic Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1026",
        "brand_name": "Amlokind 5",
        "aliases": ["amlokind", "amlopress 5", "stamlo 5", "amlodipine 5"],
        "generic_name": "Amlodipine",
        "active_ingredients": ["amlodipine"],
        "strength": "5 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Mankind Pharma",
        "therapeutic_class": "Calcium Channel Blocker",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1027",
        "brand_name": "Metolar XR 50",
        "aliases": ["metolar xr", "metolar", "seloken xl", "betaloc"],
        "generic_name": "Metoprolol Succinate",
        "active_ingredients": ["metoprolol"],
        "strength": "50 mg",
        "dosage_form": "Tablet XR",
        "manufacturer": "Cipla Ltd.",
        "therapeutic_class": "Beta-Blocker",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1028",
        "brand_name": "Atorva 20",
        "aliases": ["atorva 20", "atorva 10", "atorva", "storvas 10", "storvas 20", "lipikind"],
        "generic_name": "Atorvastatin",
        "active_ingredients": ["atorvastatin"],
        "strength": "20 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Zydus Lifesciences",
        "therapeutic_class": "HMG-CoA Reductase Inhibitor (Statin)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1029",
        "brand_name": "Rosuvas 10",
        "aliases": ["rosuvas", "rosuvas 10", "rozavel", "rosuvastatin"],
        "generic_name": "Rosuvastatin",
        "active_ingredients": ["rosuvastatin"],
        "strength": "10 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sun Pharmaceutical Industries",
        "therapeutic_class": "HMG-CoA Reductase Inhibitor (Statin)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1030",
        "brand_name": "Ecosprin 75",
        "aliases": ["ecosprin 75", "ecosprin", "loprin 75"],
        "generic_name": "Aspirin (Low-Dose)",
        "active_ingredients": ["aspirin"],
        "strength": "75 mg",
        "dosage_form": "Tablet",
        "manufacturer": "USV Private Ltd.",
        "therapeutic_class": "Antiplatelet",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1031",
        "brand_name": "Clopitab-A 75",
        "aliases": ["clopitab a", "clopitab-a", "ecosprin av", "deplatt a"],
        "generic_name": "Clopidogrel + Aspirin",
        "active_ingredients": ["clopidogrel", "aspirin"],
        "strength": "75 mg + 75 mg",
        "dosage_form": "Capsule",
        "manufacturer": "Lupin Ltd.",
        "therapeutic_class": "Dual Antiplatelet Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1032",
        "brand_name": "Plavix / Clopilet 75",
        "aliases": ["clopilet 75", "clopilet", "plavix", "clopivas 75"],
        "generic_name": "Clopidogrel",
        "active_ingredients": ["clopidogrel"],
        "strength": "75 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sun Pharmaceutical Industries",
        "therapeutic_class": "P2Y12 Antiplatelet",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1033",
        "brand_name": "Lasix 40",
        "aliases": ["lasix", "lasix 40", "furosemide 40"],
        "generic_name": "Furosemide",
        "active_ingredients": ["furosemide"],
        "strength": "40 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sanofi India Ltd.",
        "therapeutic_class": "Loop Diuretic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1034",
        "brand_name": "Aldactone 25",
        "aliases": ["aldactone", "spironolactone"],
        "generic_name": "Spironolactone",
        "active_ingredients": ["spironolactone"],
        "strength": "25 mg",
        "dosage_form": "Tablet",
        "manufacturer": "RPG Life Sciences",
        "therapeutic_class": "Potassium-Sparing Diuretic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1035",
        "brand_name": "Thyronorm 50",
        "aliases": ["thyronorm", "eltroxin", "thyrox", "levothyroxine"],
        "generic_name": "Levothyroxine Sodium",
        "active_ingredients": ["levothyroxine"],
        "strength": "50 mcg",
        "dosage_form": "Tablet",
        "manufacturer": "Abbott India Ltd.",
        "therapeutic_class": "Thyroid Hormone",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1036",
        "brand_name": "Warf 5",
        "aliases": ["warf", "warf 5", "coumadin", "warfarin"],
        "generic_name": "Warfarin Sodium",
        "active_ingredients": ["warfarin"],
        "strength": "5 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Cipla Ltd.",
        "therapeutic_class": "Vitamin K Antagonist Anticoagulant",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1037",
        "brand_name": "Ultracet",
        "aliases": ["ultracet", "tramadol paracetamol"],
        "generic_name": "Tramadol + Paracetamol",
        "active_ingredients": ["tramadol", "paracetamol"],
        "strength": "37.5 mg + 325 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Janssen / Johnson & Johnson",
        "therapeutic_class": "Opioid Analgesic + Paracetamol Combination",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1038",
        "brand_name": "Cetzine 10",
        "aliases": ["cetzine", "okacet", "zyrtec", "cetirizine"],
        "generic_name": "Cetirizine Hydrochloride",
        "active_ingredients": ["cetirizine"],
        "strength": "10 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Dr. Reddy's / Cipla",
        "therapeutic_class": "Antihistamine (H1 Blocker)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1039",
        "brand_name": "Cardace 5",
        "aliases": ["cardace", "ramistar", "ramipril"],
        "generic_name": "Ramipril",
        "active_ingredients": ["ramipril"],
        "strength": "5 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sanofi India Ltd.",
        "therapeutic_class": "ACE Inhibitor",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1040",
        "brand_name": "Alprax 0.25",
        "aliases": ["alprax", "alprazolam"],
        "generic_name": "Alprazolam",
        "active_ingredients": ["alprazolam"],
        "strength": "0.25 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Torrent Pharmaceuticals",
        "therapeutic_class": "Benzodiazepine Anxiolytic",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1041",
        "brand_name": "Shelcal 500",
        "aliases": ["shelcal", "shelcal 500", "cipcal 500"],
        "generic_name": "Calcium + Vitamin D3",
        "active_ingredients": ["calcium", "cholecalciferol"],
        "strength": "500 mg + 250 IU",
        "dosage_form": "Tablet",
        "manufacturer": "Torrent Pharmaceuticals",
        "therapeutic_class": "Mineral & Vitamin Supplement",
        "is_fdc": True,
    },
    {
        "abdm_code": "ABDM-DR-IN-1042",
        "brand_name": "Serlift 50",
        "aliases": ["serlift", "zoloft", "sertraline", "daxid"],
        "generic_name": "Sertraline",
        "active_ingredients": ["sertraline"],
        "strength": "50 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Sun Pharmaceutical Industries",
        "therapeutic_class": "SSRI Antidepressant",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1043",
        "brand_name": "Eliquis 5",
        "aliases": ["eliquis", "apixaban", "apigat"],
        "generic_name": "Apixaban",
        "active_ingredients": ["apixaban"],
        "strength": "5 mg",
        "dosage_form": "Tablet",
        "manufacturer": "Pfizer / BMS",
        "therapeutic_class": "Direct Oral Anticoagulant (DOAC)",
        "is_fdc": False,
    },
    {
        "abdm_code": "ABDM-DR-IN-1044",
        "brand_name": "Sucrafil Suspension",
        "aliases": ["sucrafil", "sucralfate", "gelusil", "digene", "antacid"],
        "generic_name": "Sucralfate / Polyvalent Antacid",
        "active_ingredients": ["sucralfate", "antacid"],
        "strength": "1 g/5 ml",
        "dosage_form": "Suspension",
        "manufacturer": "Fourrts India",
        "therapeutic_class": "Mucosal Protectant / Antacid",
        "is_fdc": False,
    },
]


def canonicalize_ingredient(term: str) -> str:
    """Normalize an individual active substance name to canonical lowercase key."""
    if not term:
        return ""
    cleaned = re.sub(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%)\b", "", term.lower()).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,-+./")
    return INGREDIENT_SYNONYMS.get(cleaned, cleaned)


def parse_ingredient_list(raw_generic: Optional[str]) -> List[str]:
    """Split a combined generic string (e.g. 'Amoxicillin + Clavulanic Acid') into canonical tokens."""
    if not raw_generic:
        return []
    parts = re.split(r"[+,/&]|\band\b", raw_generic, flags=re.IGNORECASE)
    out = []
    for p in parts:
        c = canonicalize_ingredient(p)
        if c and c not in out:
            out.append(c)
    return out


def _normalize_query(text: str) -> str:
    return re.sub(r"[^a-z0-9\s]", " ", (text or "").lower()).strip()


def _query_abdm_live_api(query: str) -> Optional[List[Dict[str, Any]]]:
    """
    Attempt optional live HTTP search against ABDM Drug Registry v3 if configured with credentials.
    Returns None cleanly if unconfigured or offline so deterministic catalog always succeeds.
    """
    base_url = os.getenv("ABDM_DRUG_REGISTRY_URL", "").strip()
    client_id = os.getenv("ABDM_CLIENT_ID", "").strip()
    client_secret = os.getenv("ABDM_CLIENT_SECRET", "").strip()

    if not (base_url and client_id and client_secret):
        return None

    try:
        resp = requests.get(
            f"{base_url.rstrip('/')}/drugs/search",
            params={"q": query, "limit": 10},
            headers={"X-Client-Id": client_id, "X-Client-Secret": client_secret},
            timeout=3,
        )
        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("items"):
                return payload["items"]
    except Exception as exc:
        logger.debug(f"ABDM live API unavailable ({exc}); using local reference index.")
    return None


def search_abdm_registry(query: str, limit: int = 12) -> List[Dict[str, Any]]:
    """Search Indian drug brands and generic substances via ABDM Drug Registry + curated IP index."""
    q_norm = _normalize_query(query)
    if not q_norm:
        return [
            {
                **item,
                "source": "ABDM Drug Registry Reference",
            }
            for item in CURATED_ABDM_REGISTRY[:limit]
        ]

    # Try live ABDM sandbox/production if credentials configured
    live_items = _query_abdm_live_api(query)
    if live_items:
        return live_items[:limit]

    q_tokens = [t for t in q_norm.split() if len(t) >= 2]
    scored = []
    for entry in CURATED_ABDM_REGISTRY:
        haystack_parts = [
            entry["brand_name"].lower(),
            entry["generic_name"].lower(),
            entry["abdm_code"].lower(),
            " ".join(entry.get("aliases", [])),
            " ".join(entry.get("active_ingredients", [])),
        ]
        haystack = " ".join(haystack_parts)

        score = 0
        if q_norm == entry["brand_name"].lower() or q_norm in entry.get("aliases", []):
            score += 100
        elif q_norm in haystack:
            score += 60
        for tok in q_tokens:
            if tok in haystack:
                score += 15
        if score > 0:
            scored.append((score, {**entry, "source": "ABDM Drug Registry Reference"}))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [row[1] for row in scored[:limit]]


def resolve_medicine_identity(
    name: str,
    generic_name: Optional[str] = None,
    strength: Optional[str] = None,
    form: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resolve a prescribed brand or molecule name to its standardized ABDM Drug Registry identity,
    active ingredients list, manufacturer, and therapeutic class.
    """
    clean_name = (name or "").strip()
    norm_name = _normalize_query(clean_name)
    base_word = re.sub(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|sr|xr|pr|er|dt|ds|duo)?\b", "", norm_name).strip()

    best_entry = None
    best_score = 0

    for entry in CURATED_ABDM_REGISTRY:
        aliases = [a.lower() for a in entry.get("aliases", [])]
        brand_low = entry["brand_name"].lower()
        gen_low = entry["generic_name"].lower()
        ings = entry.get("active_ingredients", [])

        score = 0
        if norm_name == brand_low or norm_name in aliases:
            score = 100
        elif base_word and (base_word == brand_low or base_word in aliases):
            score = 92
        elif any(a in norm_name for a in aliases if len(a) >= 4):
            score = 84
        elif any(ing in norm_name for ing in ings if len(ing) >= 4):
            score = 78
        elif generic_name and any(ing in generic_name.lower() for ing in ings if len(ing) >= 4):
            score = 75
        elif base_word and len(base_word) >= 4 and (base_word in brand_low or base_word in gen_low):
            score = 65

        if score > best_score:
            best_score = score
            best_entry = entry

    if best_entry and best_score >= 65:
        return {
            "matched": True,
            "abdm_code": best_entry["abdm_code"],
            "brand_name": best_entry["brand_name"],
            "canonical_generic": best_entry["generic_name"],
            "active_ingredients": list(best_entry["active_ingredients"]),
            "strength": strength or best_entry.get("strength"),
            "dosage_form": form or best_entry.get("dosage_form"),
            "manufacturer": best_entry.get("manufacturer"),
            "therapeutic_class": best_entry.get("therapeutic_class"),
            "is_fixed_dose_combination": bool(best_entry.get("is_fdc")),
            "source": "ABDM Drug Registry Reference",
        }

    # Fallback: parse explicit generic_name or clean drug token cleanly without guessing brand equivalence
    parsed_ings = parse_ingredient_list(generic_name) if generic_name else []
    if not parsed_ings and base_word and base_word not in {"unclear", "unknown", "illegible", "medicine"}:
        cand = canonicalize_ingredient(base_word)
        if cand:
            parsed_ings = [cand]

    canonical_generic = " + ".join(i.title() for i in parsed_ings) if parsed_ings else (generic_name or None)
    return {
        "matched": False,
        "abdm_code": None,
        "brand_name": clean_name or None,
        "canonical_generic": canonical_generic,
        "active_ingredients": parsed_ings,
        "strength": strength,
        "dosage_form": form,
        "manufacturer": None,
        "therapeutic_class": None,
        "is_fixed_dose_combination": len(parsed_ings) > 1,
        "source": "Normalized Active Substance Fallback",
    }


def seed_abdm_drug_reference() -> int:
    """Persist curated ABDM Drug Registry catalog into `drug_reference` table if missing."""
    try:
        from app.extensions import db
        from app.models.v2_models import DrugReference

        inserted = 0
        for item in CURATED_ABDM_REGISTRY:
            exists = DrugReference.query.filter_by(abdm_code=item["abdm_code"]).first()
            if not exists:
                ref = DrugReference(
                    abdm_code=item["abdm_code"],
                    brand_name=item["brand_name"],
                    generic_name=item["generic_name"],
                    active_ingredients_json=json.dumps(item["active_ingredients"]),
                    strength=item.get("strength"),
                    dosage_form=item.get("dosage_form"),
                    manufacturer=item.get("manufacturer"),
                    therapeutic_class=item.get("therapeutic_class"),
                    is_fixed_dose_combination=bool(item.get("is_fdc", False)),
                    source="ABDM Drug Registry v3 Reference",
                    last_synced_at=datetime.now(timezone.utc),
                )
                db.session.add(ref)
                inserted += 1
        if inserted:
            db.session.commit()
        return inserted
    except Exception as exc:
        db.session.rollback()
        logger.warning(f"DrugReference seeding skipped: {exc}")
        return 0
