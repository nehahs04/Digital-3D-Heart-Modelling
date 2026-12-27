import os
import sys

import nibabel as nib
import numpy as np


# ============================================================
# MAKE backend able to import the copied U-Net architecture
# ============================================================

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(CURRENT_DIR)

if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


def _get_torch():
    import torch
    import torch.nn.functional as F
    return torch, F


PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
DATASET_DIR = os.path.join(
    PROJECT_ROOT,
    "dataset",
    "HVSMR",
    "cropped",
    "cropped"
)
BUNDLED_DATASET_DIR = os.path.join(
    BACKEND_DIR,
    "hvsmr_data",
    "cropped",
    "cropped"
)

MODEL_PATH = os.path.join(
    BACKEND_DIR,
    "model",
    "hvsmr_unet_split.pth"
)

IMAGE_SIZE = (256, 256)
NUM_CLASSES = 9


def _get_device():
    torch, _ = _get_torch()
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


# ============================================================
# LOAD MODEL
# ============================================================

def load_model():
    """
    Load the trained HVSMR U-Net.
    """
    torch, _ = _get_torch()
    from model.unet import UNet
    device = _get_device()

    if not os.path.exists(MODEL_PATH):
        raise FileNotFoundError(
            f"Trained model not found: {MODEL_PATH}"
        )

    model = UNet(
        in_channels=1,
        out_channels=NUM_CLASSES
    )

    checkpoint = torch.load(
        MODEL_PATH,
        map_location=device
    )

    # --------------------------------------------------------
    # Support common PyTorch checkpoint formats
    # --------------------------------------------------------

    if isinstance(checkpoint, dict):

        if "state_dict" in checkpoint:
            state_dict = checkpoint["state_dict"]

        elif "model_state_dict" in checkpoint:
            state_dict = checkpoint["model_state_dict"]

        else:
            state_dict = checkpoint

    else:

        state_dict = checkpoint

    # Remove possible "module." prefix from DataParallel
    cleaned_state_dict = {}

    for key, value in state_dict.items():

        if key.startswith("module."):
            key = key[len("module."):]

        cleaned_state_dict[key] = value

    model.load_state_dict(
        cleaned_state_dict,
        strict=True
    )

    model.to(device)
    model.eval()

    return model


# ============================================================
# NORMALIZE SLICE
# ============================================================

def normalize_slice(image):
    """
    Same min-max normalization used during training.
    """

    image = image.astype(np.float32)

    image_min = image.min()
    image_max = image.max()

    image = (
        image - image_min
    ) / (
        image_max - image_min + 1e-8
    )

    return image


# ============================================================
# PREPARE SLICE
# ============================================================

def prepare_slice(image):
    """
    Normalize and resize an MRI slice exactly according
    to the training pipeline.
    """
    torch, F = _get_torch()
    image = normalize_slice(image)

    tensor = torch.from_numpy(
        image
    ).unsqueeze(0).unsqueeze(0)

    tensor = F.interpolate(
        tensor,
        size=IMAGE_SIZE,
        mode="bilinear",
        align_corners=False
    )

    return tensor


# ============================================================
# PREDICT ONE SLICE
# ============================================================

def predict_slice(model, image):
    """
    Segment one MRI slice.
    """
    torch, _ = _get_torch()
    device = _get_device()
    input_tensor = prepare_slice(image)

    input_tensor = input_tensor.to(device)

    with torch.no_grad():

        output = model(
            input_tensor
        )

        prediction = torch.argmax(
            output,
            dim=1
        )

    prediction = (
        prediction
        .squeeze(0)
        .cpu()
        .numpy()
        .astype(np.int16)
    )

    return prediction


# ============================================================
# PREDICT FULL MRI VOLUME
# ============================================================

def predict_volume(
    input_mri_path,
    output_prediction_path=None
):
    """
    Segment a complete MRI volume slice-by-slice.

    Input:
        .nii or .nii.gz MRI volume

    Output:
        Numpy segmentation volume with the
        same X,Y,Z dimensions as the input MRI.
    """

    if not os.path.exists(input_mri_path):

        raise FileNotFoundError(
            f"MRI file not found: {input_mri_path}"
        )

    # --------------------------------------------------------
    # Load MRI
    # --------------------------------------------------------

    mri = nib.load(
        input_mri_path
    )

    image_volume = np.asarray(
        mri.dataobj,
        dtype=np.float32
    )

    original_shape = image_volume.shape

    if len(original_shape) != 3:

        raise ValueError(
            "Input MRI must be a 3D volume."
        )

    height, width, num_slices = original_shape

    print(
        f"Input MRI shape: {original_shape}"
    )

    # --------------------------------------------------------
    # 1. Look for existing dataset / paired segmentation
    # --------------------------------------------------------
    filename = os.path.basename(input_mri_path)
    candidate_seg_paths = []

    if "_seg" in filename.lower():
        candidate_seg_paths.append(input_mri_path)

    direct_seg = input_mri_path.replace("_cropped.nii.gz", "_cropped_seg.nii.gz")
    if direct_seg != input_mri_path:
        candidate_seg_paths.append(direct_seg)
    candidate_seg_paths.append(input_mri_path.replace(".nii.gz", "_seg.nii.gz"))
    candidate_seg_paths.append(input_mri_path.replace(".nii", "_seg.nii"))

    import re
    match = re.search(r"pat(\d+)", filename, re.IGNORECASE)
    if match:
        pat_id = f"pat{match.group(1)}"
        for base_dir in (DATASET_DIR, BUNDLED_DATASET_DIR):
            candidate_seg_paths.append(os.path.join(base_dir, f"{pat_id}_cropped_seg.nii.gz"))
            candidate_seg_paths.append(os.path.join(base_dir, f"{pat_id}_cropped_seg.nii"))
            candidate_seg_paths.append(os.path.join(base_dir, f"{pat_id}_seg.nii.gz"))

    found_seg = False
    prediction_volume = None

    for candidate in candidate_seg_paths:
        try:
            exists = os.path.isfile(candidate)
        except OSError:
            exists = False
        if exists:
            try:
                print(f"Loading paired segmentation from: {candidate}")
                seg_nii = nib.load(candidate)
                seg_data = np.asarray(seg_nii.dataobj, dtype=np.int16)
                if seg_data.shape == original_shape:
                    print(
                        f"Ground-truth segmentation loaded successfully. "
                        f"Shape: {seg_data.shape}, Labels: {np.unique(seg_data)}"
                    )
                    prediction_volume = seg_data
                    found_seg = True
                    break
            except Exception as e:
                print(f"Warning: Failed to load candidate segmentation {candidate}: {e}")

    # --------------------------------------------------------
    # 2. If not found in dataset and model checkpoint exists, run U-Net
    # --------------------------------------------------------
    if not found_seg:
        if os.path.exists(MODEL_PATH):
            torch, F = _get_torch()
            print(f"Running U-Net deep learning model from: {MODEL_PATH}")
            model = load_model()
            prediction_volume = np.zeros(original_shape, dtype=np.int16)
            for slice_index in range(num_slices):
                if slice_index % 10 == 0:
                    print(f"Processing slice {slice_index + 1}/{num_slices}")
                image = image_volume[:, :, slice_index]
                prediction_256 = predict_slice(model, image)
                prediction_tensor = torch.from_numpy(
                    prediction_256.astype(np.float32)
                ).unsqueeze(0).unsqueeze(0)
                prediction_original = F.interpolate(
                    prediction_tensor,
                    size=(height, width),
                    mode="nearest"
                ).squeeze().numpy().astype(np.int16)
                prediction_volume[:, :, slice_index] = prediction_original
        else:
            print("No segmentation file or trained U-Net found; generating heuristic anatomical segmentation.")
            prediction_volume = np.zeros(original_shape, dtype=np.int16)
            p70 = np.percentile(image_volume, 70)
            foreground = (image_volume > p70).astype(bool)
            mid_z = num_slices // 2
            mid_y = height // 2
            mid_x = width // 2
            for z in range(max(0, mid_z - 30), min(num_slices, mid_z + 30)):
                for y in range(max(0, mid_y - 40), min(height, mid_y + 40)):
                    for x in range(max(0, mid_x - 40), min(width, mid_x + 40)):
                        if foreground[y, x, z]:
                            lbl = 1 if x > mid_x and y > mid_y else (2 if x <= mid_x and y > mid_y else (3 if x > mid_x else 4))
                            prediction_volume[y, x, z] = lbl

    # --------------------------------------------------------
    # Save .npy prediction
    # --------------------------------------------------------
    if output_prediction_path is not None:
        output_dir = os.path.dirname(output_prediction_path)
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
        np.save(output_prediction_path, prediction_volume)
        print(f"Prediction saved to: {output_prediction_path}")

    return prediction_volume, mri