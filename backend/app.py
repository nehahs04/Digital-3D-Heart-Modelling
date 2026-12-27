import sys
import os
import asyncio
from pathlib import Path
from typing import List, Optional
import json
import shutil
import uuid
import re
import traceback

from fastapi.concurrency import run_in_threadpool

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    UploadFile,
)

from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    from backend.pipeline import analyze_patient, compute_septal_defect_geometry
except ImportError:
    from pipeline import analyze_patient, compute_septal_defect_geometry

try:
    from backend.services.image_volume import create_nifti_from_images
except ImportError:
    from services.image_volume import create_nifti_from_images


# ============================================================
# PATHS
# ============================================================

BACKEND_DIR = Path(__file__).resolve().parent

UPLOADS_DIR = BACKEND_DIR / "uploads"
OUTPUTS_DIR = BACKEND_DIR / "outputs"

# Local HVSMR dataset used by the patient selector.
# Expected MRI files include:
# pat0_cropped.nii.gz ... pat59_cropped.nii.gz
PROJECT_ROOT = BACKEND_DIR.parent
HVSMR_DATASET_DIR = (
    PROJECT_ROOT
    / "dataset"
    / "HVSMR"
    / "cropped"
    / "cropped"
)
BUNDLED_HVSMR_DIR = (
    BACKEND_DIR
    / "hvsmr_data"
    / "cropped"
    / "cropped"
)

UPLOADS_DIR.mkdir(
    parents=True,
    exist_ok=True
)

OUTPUTS_DIR.mkdir(
    parents=True,
    exist_ok=True
)


# ============================================================
# FASTAPI
# ============================================================

app = FastAPI(
    title="Digital 3D Heart Analysis API",
    description=(
        "Backend API for Digital 3D Heart Modelling "
        "for Cardiac Structure and Abnormality Analysis"
    ),
    version="2.0.0",
)


# ============================================================
# CORS
# ============================================================

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "https://digital-3-d-heart-modelling.vercel.app",
        "https://digital-3d-heart-modelling.onrender.com",
    ],
    allow_origin_regex=r"https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# CARDIAC STRUCTURE ORDER
# ============================================================

STRUCTURE_ORDER = {
    "Left Ventricle": 1,
    "Right Ventricle": 2,
    "Left Atrium": 3,
    "Right Atrium": 4,
    "Aorta": 5,
    "Pulmonary Artery": 6,
    "Superior Vena Cava": 7,
    "Inferior Vena Cava": 8,
}


# ============================================================
# ALLOWED 3D MODEL TYPES
# ============================================================

ALLOWED_MODEL_EXTENSIONS = {
    ".stl",
    ".ply",
    ".obj",
    ".glb",
    ".gltf",
}


# ============================================================
# ROOT (SERVE BUILT FRONTEND IF PRESENT, ELSE API STATUS)
# ============================================================

WEBSITE_DIST_DIR = PROJECT_ROOT / "website" / "dist"


@app.get("/")
def root():
    index_file = WEBSITE_DIST_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(str(index_file), media_type="text/html")

    return {
        "status": "running",
        "service": "Digital 3D Heart Analysis API",
        "version": "2.0.0",
    }


# ============================================================
# HEALTH CHECK
# ============================================================

@app.get("/health")
def health():

    return {
        "status": "healthy",
        "service": "Digital 3D Heart Analysis API",
    }


# ============================================================
# SANITIZE PATIENT ID
# ============================================================

def sanitize_patient_id(
    patient_id: str
) -> str:

    patient_id = str(
        patient_id or ""
    ).strip()

    patient_id = Path(
        patient_id
    ).name

    patient_id = re.sub(
        r"[^A-Za-z0-9_-]",
        "_",
        patient_id
    )

    patient_id = patient_id.strip("_")

    if not patient_id:
        patient_id = (
            f"patient_"
            f"{uuid.uuid4().hex[:8]}"
        )

    return patient_id


# ============================================================
# EXTRACT DATASET PATIENT ID FROM FILE NAME
# ============================================================
#
# Examples:
#
# pat9_cropped.nii.gz
#       -> pat9
#
# pat9.nii.gz
#       -> pat9
#
# patient_scan.nii.gz
#       -> generated patient ID
#
# ============================================================

def extract_dataset_patient_id(
    filename: str
):

    name = Path(
        filename
    ).name.lower()

    # Remove NIfTI extensions
    if name.endswith(".nii.gz"):
        name = name[:-7]

    elif name.endswith(".nii"):
        name = name[:-4]

    # Look specifically for HVSMR style IDs.
    #
    # pat0
    # pat1
    # pat9
    # pat59
    #
    match = re.search(
        r"(pat\d+)",
        name,
        re.IGNORECASE
    )

    if match:

        return match.group(1).lower()

    return None


# ============================================================
# SAVE UPLOAD
# ============================================================

def save_upload_file(
    upload_file: UploadFile,
    destination: Path
):

    destination.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with destination.open(
        "wb"
    ) as buffer:

        shutil.copyfileobj(
            upload_file.file,
            buffer
        )


# ============================================================
# GET PATIENT OUTPUT DIRECTORY
# ============================================================

def get_patient_output_dir(
    patient_id: str
) -> Path:

    safe_patient_id = sanitize_patient_id(
        patient_id
    )

    return (
        OUTPUTS_DIR
        / safe_patient_id
    )


# ============================================================
# IDENTIFY CARDIAC STRUCTURE
# ============================================================

def identify_structure(
    filename: str
):

    name = (
        filename
        .lower()
        .replace("-", "_")
        .replace(" ", "_")
    )

    # Specific structures first.

    if "left_ventricle" in name:
        return "Left Ventricle"

    if "right_ventricle" in name:
        return "Right Ventricle"

    if "left_atrium" in name:
        return "Left Atrium"

    if "right_atrium" in name:
        return "Right Atrium"

    if "pulmonary_artery" in name:
        return "Pulmonary Artery"

    if "superior_vena_cava" in name:
        return "Superior Vena Cava"

    if "inferior_vena_cava" in name:
        return "Inferior Vena Cava"

    if "aorta" in name:
        return "Aorta"

    return None


# ============================================================
# FIND GENERATED 3D MODELS
# ============================================================

def collect_patient_models(
    patient_id: str
):

    patient_dir = (
        get_patient_output_dir(
            patient_id
        )
    )

    if not patient_dir.exists():
        return []

    generated_models = []

    for model_path in patient_dir.rglob("*"):

        if not model_path.is_file():
            continue

        extension = (
            model_path.suffix.lower()
        )

        if extension not in ALLOWED_MODEL_EXTENSIONS:
            continue

        structure = identify_structure(
            model_path.name
        )

        if structure is None:
            continue

        generated_models.append({

            "filename":
                model_path.name,

            "structure":
                structure,

            "url":
                (
                    f"/models/"
                    f"{patient_id}/"
                    f"{model_path.name}"
                ),
        })


    # --------------------------------------------------------
    # REMOVE DUPLICATE STRUCTURES
    # --------------------------------------------------------

    unique_models = []

    seen_structures = set()

    for model in generated_models:

        structure = model[
            "structure"
        ]

        if structure in seen_structures:
            continue

        seen_structures.add(
            structure
        )

        unique_models.append(
            model
        )


    # --------------------------------------------------------
    # SORT
    # --------------------------------------------------------

    unique_models.sort(
        key=lambda model:
            STRUCTURE_ORDER.get(
                model["structure"],
                99
            )
    )

    return unique_models


# ============================================================
# FIND RESULT PATIENT DIRECTORY
# ============================================================

def find_existing_patient_output(
    patient_id: str
):

    patient_dir = (
        get_patient_output_dir(
            patient_id
        )
    )

    if patient_dir.exists():
        return patient_dir

    return None


# ============================================================
# DATASET PATIENT SELECTION
# ============================================================

class PatientSelectionRequest(BaseModel):
    patient_id: str
    force: Optional[bool] = False


ANALYSIS_LOCK = asyncio.Lock()


def normalize_dataset_patient_id(patient_id: str) -> str:
    """
    Normalize:
        15 -> pat15
        pat15 -> pat15
        PAT15 -> pat15
    """
    value = str(patient_id or "").strip().lower()

    match = re.fullmatch(r"pat(\d+)", value)
    if match:
        return f"pat{int(match.group(1))}"

    match = re.fullmatch(r"(\d+)", value)
    if match:
        return f"pat{int(match.group(1))}"

    raise HTTPException(
        status_code=400,
        detail=(
            "Invalid patient ID. Use an HVSMR ID such as "
            "pat0, pat15, or pat59."
        ),
    )


def find_dataset_mri(patient_id: str) -> Path:
    """Find the MRI or bundled volume for the selected HVSMR patient."""
    patient_id = normalize_dataset_patient_id(patient_id)

    preferred_names = [
        f"{patient_id}_cropped.nii.gz",
        f"{patient_id}_cropped.nii",
        f"{patient_id}.nii.gz",
        f"{patient_id}.nii",
        f"{patient_id}_cropped_seg.nii.gz",
        f"{patient_id}_cropped_seg.nii",
    ]

    preferred_lower = {name.lower() for name in preferred_names}

    for dataset_root in (HVSMR_DATASET_DIR, BUNDLED_HVSMR_DIR):
        try:
            if not dataset_root.exists():
                continue

            for name in preferred_names:
                candidate = dataset_root / name
                if candidate.is_file():
                    return candidate

            for candidate in sorted(dataset_root.rglob("*")):
                if (
                    candidate.is_file()
                    and candidate.name.lower() in preferred_lower
                ):
                    return candidate
        except Exception as exc:
            print(f"Skipping dataset root {dataset_root}: {exc}")

    raise HTTPException(
        status_code=404,
        detail=(
            f"MRI volume for {patient_id} was not found in "
            f"{HVSMR_DATASET_DIR} or {BUNDLED_HVSMR_DIR}."
        ),
    )


def list_dataset_patients():
    """
    Discover patients from the dataset itself, with fallback to bundled
    HVSMR volumes and pre-analyzed patient directories in backend/outputs.
    """
    patient_ids = set()

    for dataset_root in (HVSMR_DATASET_DIR, BUNDLED_HVSMR_DIR):
        try:
            if dataset_root.exists():
                for path in dataset_root.rglob("*.nii*"):
                    name = path.name.lower()

                    if not (
                        name.endswith("_cropped.nii.gz")
                        or name.endswith("_cropped.nii")
                        or name.endswith("_cropped_seg.nii.gz")
                        or name.endswith("_cropped_seg.nii")
                    ):
                        continue

                    patient_id = extract_dataset_patient_id(path.name)
                    if patient_id:
                        patient_ids.add(patient_id)
        except Exception as exc:
            print(f"Dataset directory discovery skipped ({dataset_root}): {exc}")

    try:
        if OUTPUTS_DIR.exists():
            for folder in OUTPUTS_DIR.iterdir():
                if (
                    folder.is_dir()
                    and re.fullmatch(r"pat\d+", folder.name.lower())
                    and (folder / "result.json").is_file()
                ):
                    patient_ids.add(folder.name.lower())
    except Exception as exc:
        print(f"Output directory discovery skipped: {exc}")

    def patient_number(value):
        match = re.search(r"pat(\d+)$", value)
        return int(match.group(1)) if match else 10**9

    return sorted(patient_ids, key=patient_number)


@app.get("/patients")
def get_available_patients():
    """Return all HVSMR MRI patients actually present in the dataset."""
    patients = list_dataset_patients()

    if not patients:
        raise HTTPException(
            status_code=404,
            detail=(
                "No HVSMR patient MRI volumes were found in "
                f"{HVSMR_DATASET_DIR}."
            ),
        )

    return {
        "count": len(patients),
        "patients": patients,
    }


def enrich_septal_defect_geometry(patient_id: str, result: dict) -> dict:
    """
    Ensure septal_defect_screening contains exact 3D STL millimeter coordinates
    so the frontend 3D Heart Viewer always displays ASD/VSD holes cleanly.
    """
    if not isinstance(result, dict):
        return result

    sd = result.get("septal_defect_screening")
    if not isinstance(sd, dict):
        return result

    needs_vsd = bool(sd.get("vsd", {}).get("detected")) and not sd.get("vsd", {}).get("location")
    needs_asd = bool(sd.get("asd", {}).get("detected")) and not sd.get("asd", {}).get("location")
    if not (needs_vsd or needs_asd):
        return result

    seg_path = get_patient_output_dir(patient_id) / "segmentation.npy"
    spacing = result.get("voxel_spacing_mm") or result.get("3d_reconstruction", {}).get("voxel_spacing")
    if not seg_path.is_file() or not spacing or len(spacing) < 3:
        return result

    try:
        import numpy as np
        prediction = np.load(str(seg_path))
        spacing_arr = np.asarray(spacing[:3], dtype=float)
        if needs_vsd:
            geom = compute_septal_defect_geometry(prediction, spacing_arr, 1, 2)
            if geom:
                sd["vsd"].update(geom)
        if needs_asd:
            geom = compute_septal_defect_geometry(prediction, spacing_arr, 3, 4)
            if geom:
                sd["asd"].update(geom)
    except Exception as exc:
        print(f"Septal geometry enrichment warning for {patient_id}: {exc}")

    return result


@app.post("/analyze-patient")
async def analyze_selected_patient(
    request: PatientSelectionRequest,
):
    """
    Analyze an HVSMR patient selected by ID.

    Example:
        {"patient_id": "pat15"}
    """
    patient_id = normalize_dataset_patient_id(
        request.patient_id
    )

    patient_dir = get_patient_output_dir(patient_id)
    cached_result_file = patient_dir / "result.json"
    cached_models = collect_patient_models(patient_id)

    if not request.force and cached_result_file.is_file() and len(cached_models) > 0:
        try:
            with cached_result_file.open("r", encoding="utf-8") as f:
                cached = json.load(f)
            expected_count = int(cached.get("3d_reconstruction", {}).get("model_count", 0))
            if expected_count > 0 and len(cached_models) >= expected_count:
                cached["patient_id"] = patient_id
                enrich_septal_defect_geometry(patient_id, cached)
                if "3d_reconstruction" not in cached:
                    cached["3d_reconstruction"] = {}
                cached["3d_reconstruction"]["individual_models"] = cached_models
                cached["3d_reconstruction"]["model_count"] = len(cached_models)
                cached["api"] = {
                    "patient_id": patient_id,
                    "result_url": f"/result/{patient_id}",
                    "segmentation_url": f"/segmentation/{patient_id}",
                    "models_url": f"/models/{patient_id}",
                }
                return cached
        except Exception as exc:
            print(f"Cache read fallback for {patient_id}: {exc}")

    try:
        input_path = find_dataset_mri(patient_id)
    except Exception:
        input_path = None

    if input_path is None:
        raise HTTPException(
            status_code=404,
            detail=f"MRI volume for {patient_id} was not found in {HVSMR_DATASET_DIR}.",
        )

    print()
    print("=" * 70)
    print("DATASET PATIENT ANALYSIS")
    print("=" * 70)
    print(f"Selected patient : {patient_id}")
    print(f"MRI volume       : {input_path}")
    print("=" * 70)

    try:
        async with ANALYSIS_LOCK:
            result = await run_in_threadpool(
                analyze_patient,
                str(input_path),
                patient_id=patient_id,
            )
    except Exception as exc:
        print()
        print("Dataset patient analysis failed:")
        traceback.print_exc()

        raise HTTPException(
            status_code=500,
            detail=(
                f"Analysis failed for {patient_id}: "
                f"{str(exc)}"
            ),
        )

    if result is None or not isinstance(result, dict):
        raise HTTPException(
            status_code=500,
            detail="Analysis completed but returned an invalid result.",
        )

    result["patient_id"] = patient_id
    result["input_mri"] = input_path.name
    enrich_septal_defect_geometry(patient_id, result)

    generated_models = collect_patient_models(patient_id)

    if "3d_reconstruction" not in result:
        result["3d_reconstruction"] = {}

    result["3d_reconstruction"]["individual_models"] = generated_models
    result["3d_reconstruction"]["model_count"] = len(generated_models)

    result["api"] = {
        "patient_id": patient_id,
        "result_url": f"/result/{patient_id}",
        "segmentation_url": f"/segmentation/{patient_id}",
        "models_url": f"/models/{patient_id}",
    }

    print()
    print("=" * 70)
    print(f"PATIENT {patient_id} COMPLETE")
    print(f"3D models found: {len(generated_models)}/8")
    print("=" * 70)

    return result


# ============================================================
# ANALYZE NIFTI MRI
# ============================================================

@app.post("/analyze")
async def analyze_mri(
    file: UploadFile = File(...)
):

    # --------------------------------------------------------
    # VALIDATE FILE
    # --------------------------------------------------------

    if not file.filename:

        raise HTTPException(
            status_code=400,
            detail="No MRI file was selected."
        )


    filename = Path(
        file.filename
    ).name

    lower_filename = (
        filename.lower()
    )


    if not (
        lower_filename.endswith(".nii")
        or
        lower_filename.endswith(".nii.gz")
    ):

        raise HTTPException(
            status_code=400,
            detail=(
                "Invalid MRI format. "
                "Please upload a .nii or .nii.gz file."
            )
        )


    # --------------------------------------------------------
    # IMPORTANT PATIENT ID FIX
    # --------------------------------------------------------
    #
    # If user uploads:
    #
    #     pat9_cropped.nii.gz
    #
    # we use:
    #
    #     pat9
    #
    # instead of:
    #
    #     patient_d0796aff
    #
    # This keeps:
    #
    # MRI
    #   ↓
    # pipeline
    #   ↓
    # outputs/pat9
    #   ↓
    # API
    #   ↓
    # React
    #
    # synchronized.
    # --------------------------------------------------------

    dataset_patient_id = (
        extract_dataset_patient_id(
            filename
        )
    )


    if dataset_patient_id:

        patient_id = (
            dataset_patient_id
        )

    else:

        patient_id = (
            f"patient_"
            f"{uuid.uuid4().hex[:8]}"
        )


    patient_id = sanitize_patient_id(
        patient_id
    )


    print()
    print("=" * 70)
    print("MRI UPLOAD")
    print("=" * 70)

    print(
        f"Original filename : {filename}"
    )

    print(
        f"Patient ID        : {patient_id}"
    )

    print("=" * 70)


    # --------------------------------------------------------
    # CREATE UPLOAD DIRECTORY
    # --------------------------------------------------------

    patient_upload_dir = (
        UPLOADS_DIR
        / patient_id
    )

    patient_upload_dir.mkdir(
        parents=True,
        exist_ok=True
    )


    input_path = (
        patient_upload_dir
        / filename
    )


    # --------------------------------------------------------
    # SAVE MRI
    # --------------------------------------------------------

    try:

        save_upload_file(
            file,
            input_path
        )

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Failed to save uploaded MRI: "
                f"{exc}"
            )
        )


    # --------------------------------------------------------
    # RUN COMPLETE PIPELINE
    # --------------------------------------------------------

    try:

        print()
        print("=" * 70)
        print(
            f"STARTING PIPELINE FOR: "
            f"{patient_id}"
        )
        print("=" * 70)

        pipeline_input = input_path
        if dataset_patient_id and "_seg" in input_path.name.lower():
            try:
                real_mri = find_dataset_mri(dataset_patient_id)
                print(
                    f"Uploaded file is a segmentation mask ({input_path.name}). "
                    f"Auto-resolving to paired MRI volume: {real_mri.name}"
                )
                pipeline_input = real_mri
            except Exception:
                pass

        async with ANALYSIS_LOCK:
            result = await run_in_threadpool(
                analyze_patient,
                str(pipeline_input),
                patient_id=patient_id,
            )

    except Exception as exc:

        print()
        print(
            "MRI analysis failed:"
        )

        traceback.print_exc()

        raise HTTPException(
            status_code=500,
            detail=(
                "MRI analysis failed: "
                f"{str(exc)}"
            )
        )


    # --------------------------------------------------------
    # VALIDATE PIPELINE RESULT
    # --------------------------------------------------------

    if result is None:

        raise HTTPException(
            status_code=500,
            detail=(
                "Analysis completed but "
                "returned no result."
            )
        )


    if not isinstance(
        result,
        dict
    ):

        raise HTTPException(
            status_code=500,
            detail=(
                "Analysis returned an "
                "invalid result format."
            )
        )


    # --------------------------------------------------------
    # FIND GENERATED OUTPUT
    # --------------------------------------------------------

    patient_output_dir = (
        get_patient_output_dir(
            patient_id
        )
    )


    # --------------------------------------------------------
    # IMPORTANT FALLBACK
    # --------------------------------------------------------
    #
    # If an older pipeline still created the
    # output under another ID, try to identify
    # the output directory from result paths.
    # --------------------------------------------------------

    if not patient_output_dir.exists():

        print(
            "WARNING: Expected patient "
            "directory was not found:"
        )

        print(
            patient_output_dir
        )

        # Search for a result.json whose
        # parent directory contains models.

        possible_dirs = []

        for candidate in (
            OUTPUTS_DIR.glob("*")
        ):

            if not candidate.is_dir():
                continue

            result_file = (
                candidate
                / "result.json"
            )

            models_dir = (
                candidate
                / "3d_models"
            )

            if (
                result_file.exists()
                and
                models_dir.exists()
            ):

                possible_dirs.append(
                    candidate
                )


        # If exactly one valid candidate
        # exists, use it.

        if len(
            possible_dirs
        ) == 1:

            patient_output_dir = (
                possible_dirs[0]
            )

            patient_id = (
                patient_output_dir.name
            )

            print(
                "Recovered actual "
                "pipeline patient ID:"
            )

            print(
                patient_id
            )


    # --------------------------------------------------------
    # COLLECT 3D MODELS
    # --------------------------------------------------------

    generated_models = (
        collect_patient_models(
            patient_id
        )
    )


    # --------------------------------------------------------
    # CREATE / UPDATE RECONSTRUCTION
    # --------------------------------------------------------

    if (
        "3d_reconstruction"
        not in result
    ):

        result[
            "3d_reconstruction"
        ] = {}


    result[
        "3d_reconstruction"
    ][
        "individual_models"
    ] = generated_models


    result[
        "3d_reconstruction"
    ][
        "model_count"
    ] = len(
        generated_models
    )


    # --------------------------------------------------------
    # API URLS
    # --------------------------------------------------------

    result["api"] = {

        "patient_id":
            patient_id,

        "result_url":
            f"/result/{patient_id}",

        "segmentation_url":
            f"/segmentation/{patient_id}",

        "models_url":
            f"/models/{patient_id}",
    }


    # --------------------------------------------------------
    # ALSO STORE PATIENT ID DIRECTLY
    # --------------------------------------------------------

    result[
        "patient_id"
    ] = patient_id


    # --------------------------------------------------------
    # DEBUG OUTPUT
    # --------------------------------------------------------

    print()
    print("=" * 70)
    print("3D MODEL CHECK")
    print("=" * 70)

    print(
        f"Patient ID: {patient_id}"
    )

    print(
        f"Output directory:"
    )

    print(
        patient_output_dir
    )

    print(
        f"3D models found for "
        f"{patient_id}: "
        f"{len(generated_models)}"
    )


    for model in generated_models:

        print(
            "  - "
            f"{model['structure']}: "
            f"{model['filename']}"
        )


    print("=" * 70)


    # --------------------------------------------------------
    # FINAL RESULT
    # --------------------------------------------------------

    return result


# ============================================================
# ANALYZE IMAGE SLICES
# ============================================================

@app.post("/analyze-images")
async def analyze_images(
    files: List[UploadFile] = File(...)
):
    if not files:
        raise HTTPException(
            status_code=400,
            detail="No MRI image slices were selected."
        )

    patient_id = f"patient_{uuid.uuid4().hex[:8]}"
    patient_upload_dir = UPLOADS_DIR / patient_id / "slices"
    patient_upload_dir.mkdir(parents=True, exist_ok=True)

    saved_image_paths = []
    for file in files:
        safe_name = Path(file.filename).name
        dest = patient_upload_dir / safe_name
        with dest.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        saved_image_paths.append(str(dest))

    nii_path = UPLOADS_DIR / patient_id / f"{patient_id}_volume.nii.gz"
    try:
        create_nifti_from_images(
            image_paths=saved_image_paths,
            pixel_spacing_x=1.0,
            pixel_spacing_y=1.0,
            slice_spacing=1.0,
            output_path=str(nii_path)
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to create 3D volume from image slices: {exc}"
        )

    try:
        async with ANALYSIS_LOCK:
            result = await run_in_threadpool(
                analyze_patient,
                str(nii_path),
                patient_id=patient_id,
            )
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"MRI slice analysis failed: {exc}"
        )

    result["patient_id"] = patient_id
    generated_models = collect_patient_models(patient_id)
    if "3d_reconstruction" not in result:
        result["3d_reconstruction"] = {}
    result["3d_reconstruction"]["individual_models"] = generated_models
    result["3d_reconstruction"]["model_count"] = len(generated_models)

    result["api"] = {
        "patient_id": patient_id,
        "result_url": f"/result/{patient_id}",
        "segmentation_url": f"/segmentation/{patient_id}",
        "models_url": f"/models/{patient_id}",
    }
    return result

# ============================================================
# GET COMPLETE RESULT
# ============================================================

@app.get(
    "/result/{patient_id}"
)
def get_result(
    patient_id: str
):

    patient_id = (
        sanitize_patient_id(
            patient_id
        )
    )

    patient_dir = (
        get_patient_output_dir(
            patient_id
        )
    )

    if not patient_dir.exists():

        raise HTTPException(
            status_code=404,
            detail=(
                f"Patient output "
                f"not found: {patient_id}"
            )
        )


    result_file = (
        patient_dir
        / "result.json"
    )


    if not result_file.exists():

        json_files = list(
            patient_dir.glob(
                "*.json"
            )
        )

        if not json_files:

            raise HTTPException(
                status_code=404,
                detail=(
                    "No analysis "
                    "result was found."
                )
            )

        result_file = (
            json_files[0]
        )


    try:

        with result_file.open(
            "r",
            encoding="utf-8"
        ) as file:

            result = json.load(
                file
            )


        # Ensure patient ID is available
        # even if older result.json does not
        # contain it.

        if isinstance(
            result,
            dict
        ):

            result[
                "patient_id"
            ] = patient_id


        return result


    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=(
                "Unable to read "
                "analysis result: "
                f"{exc}"
            )
        )


# ============================================================
# GET SEGMENTATION
# ============================================================

@app.get(
    "/segmentation/{patient_id}"
)
def get_segmentation(
    patient_id: str
):

    patient_id = (
        sanitize_patient_id(
            patient_id
        )
    )


    patient_dir = (
        get_patient_output_dir(
            patient_id
        )
    )


    if not patient_dir.exists():

        raise HTTPException(
            status_code=404,
            detail=(
                "Patient output "
                "directory not found."
            )
        )


    # --------------------------------------------------------
    # NIFTI
    # --------------------------------------------------------

    nii_files = list(
        patient_dir.rglob(
            "*.nii"
        )
    )

    nii_gz_files = list(
        patient_dir.rglob(
            "*.nii.gz"
        )
    )


    candidates = (
        nii_files
        +
        nii_gz_files
    )


    if candidates:

        preferred = [

            path

            for path in candidates

            if (
                "predicted_segmentation"
                in path.name.lower()
            )
        ]


        segmentation_file = (

            preferred[0]

            if preferred

            else candidates[0]
        )


        return FileResponse(

            path=str(
                segmentation_file
            ),

            media_type=(
                "application/octet-stream"
            ),

            filename=(
                segmentation_file.name
            )
        )


    # --------------------------------------------------------
    # NPY FALLBACK
    # --------------------------------------------------------

    npy_files = list(
        patient_dir.rglob(
            "segmentation.npy"
        )
    )


    if npy_files:

        segmentation_file = (
            npy_files[0]
        )


        return FileResponse(

            path=str(
                segmentation_file
            ),

            media_type=(
                "application/octet-stream"
            ),

            filename="segmentation.npy"
        )


    raise HTTPException(
        status_code=404,
        detail=(
            "Segmentation file "
            "not found."
        )
    )


# ============================================================
# LIST 3D MODELS
# ============================================================

@app.get(
    "/models/{patient_id}"
)
def list_models(
    patient_id: str
):

    patient_id = (
        sanitize_patient_id(
            patient_id
        )
    )


    models = (
        collect_patient_models(
            patient_id
        )
    )


    if not models:

        raise HTTPException(
            status_code=404,
            detail=(
                "No 3D models found "
                f"for patient {patient_id}."
            )
        )


    return {

        "patient_id":
            patient_id,

        "model_count":
            len(models),

        "models":
            models,
    }


# ============================================================
# SERVE INDIVIDUAL 3D MODEL
# ============================================================

@app.get(
    "/models/{patient_id}/{filename}"
)
def get_model(
    patient_id: str,
    filename: str
):

    patient_id = (
        sanitize_patient_id(
            patient_id
        )
    )


    safe_filename = Path(
        filename
    ).name


    models_dir = (
        get_patient_output_dir(
            patient_id
        )
        / "3d_models"
    )


    requested_file = (
        models_dir
        / safe_filename
    )


    # --------------------------------------------------------
    # SECURITY CHECK
    # --------------------------------------------------------

    try:

        requested_file.resolve().relative_to(
            models_dir.resolve()
        )

    except ValueError:

        raise HTTPException(
            status_code=400,
            detail="Invalid file path."
        )


    # --------------------------------------------------------
    # FILE EXISTS
    # --------------------------------------------------------

    if not requested_file.exists():

        raise HTTPException(
            status_code=404,
            detail=(
                "3D model not found: "
                f"{safe_filename}"
            )
        )


    # --------------------------------------------------------
    # EXTENSION
    # --------------------------------------------------------

    extension = (
        requested_file
        .suffix
        .lower()
    )


    if extension not in (
        ALLOWED_MODEL_EXTENSIONS
    ):

        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported 3D "
                "model format."
            )
        )


    # --------------------------------------------------------
    # MEDIA TYPE
    # --------------------------------------------------------

    if extension == ".stl":

        media_type = (
            "application/sla"
        )

    elif extension == ".ply":

        media_type = (
            "application/octet-stream"
        )

    elif extension == ".obj":

        media_type = (
            "text/plain"
        )

    elif extension == ".glb":

        media_type = (
            "model/gltf-binary"
        )

    elif extension == ".gltf":

        media_type = (
            "model/gltf+json"
        )

    else:

        media_type = (
            "application/octet-stream"
        )


    return FileResponse(

        path=str(
            requested_file
        ),

        media_type=media_type,

        filename=(
            requested_file.name
        )
    )


# ============================================================
# DEBUG: CHECK PATIENT MODELS
# ============================================================

@app.get(
    "/debug/models/{patient_id}"
)
def debug_models(
    patient_id: str
):

    patient_id = (
        sanitize_patient_id(
            patient_id
        )
    )


    patient_dir = (
        get_patient_output_dir(
            patient_id
        )
    )


    models_dir = (
        patient_dir
        / "3d_models"
    )


    models = []


    if models_dir.exists():

        for path in sorted(
            models_dir.iterdir()
        ):

            if not path.is_file():
                continue

            models.append({
                "filename":
                    path.name,

                "extension":
                    path.suffix.lower(),

                "exists":
                    path.exists(),

                "url":
                    (
                        f"/models/"
                        f"{patient_id}/"
                        f"{path.name}"
                    ),
            })


    return {

        "patient_id":
            patient_id,

        "patient_directory":
            str(patient_dir),

        "patient_directory_exists":
            patient_dir.exists(),

        "models_directory":
            str(models_dir),

        "models_directory_exists":
            models_dir.exists(),

        "model_count":
            len(models),

        "models":
            models,
    }


# ============================================================
# STATIC WEBSITE ASSETS (SINGLE-ORIGIN DEPLOYMENT)
# ============================================================

if (WEBSITE_DIST_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(WEBSITE_DIST_DIR / "assets")),
        name="frontend-assets",
    )


@app.get("/favicon.svg")
def favicon():
    icon_file = WEBSITE_DIST_DIR / "favicon.svg"
    if icon_file.is_file():
        return FileResponse(str(icon_file), media_type="image/svg+xml")
    raise HTTPException(status_code=404, detail="Favicon not found.")


# ============================================================
# RUN DIRECTLY
# ============================================================

if __name__ == "__main__":

    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(
        "backend.app:app",
        host="0.0.0.0",
        port=port,
        reload=False
    )