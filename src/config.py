"""Central application configuration."""

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT_DIR / "assets"
DATA_DIR = Path(os.getenv("CATFISH_DATA_DIR", ROOT_DIR / "data"))
SQLITE_DATABASE_PATH = DATA_DIR / "catfish.db"
PRIVATE_IMAGE_DIR = DATA_DIR / "private_images"
LOGO_PATH = ASSETS_DIR / "logo.jpeg"
ARTIFACT_DIR = Path(
    os.getenv(
        "CATFISH_ARTIFACT_DIR",
        ROOT_DIR / "artifacts" / "efficientnetb0_multitask",
    )
)
MODEL_PATH = ARTIFACT_DIR / "model.keras"
CLASS_NAMES_PATH = ARTIFACT_DIR / "class_names.json"
SCALERS_PATH = ARTIFACT_DIR / "biometric_scalers.json"
PREPROCESSING_PATH = ARTIFACT_DIR / "preprocessing.json"
MANIFEST_PATH = ARTIFACT_DIR / "manifest.json"

APP_TITLE = "Catfish Attribute Estimator"
MODEL_INPUT_SIZE = (224, 224)
# The verified training artefacts record 0=Fingerling, 1=Juvenile, 2=Adult.
# The loader rejects any bundle whose class map differs from this contract.
CLASS_NAMES = ("fingerling", "juvenile", "adult")

SUPPORTED_FORMATS = {"JPEG", "PNG"}
MAX_FILE_BYTES = 10 * 1024 * 1024
MIN_IMAGE_WIDTH = 160
MIN_IMAGE_HEIGHT = 160
MIN_MEAN_BRIGHTNESS = 8.0
MAX_MEAN_BRIGHTNESS = 247.0
MIN_PIXEL_STDDEV = 4.0
MIN_EDGE_SCORE = 18.0

VALIDATOR_INPUT_SIZE = (224, 224)
VALIDATOR_TOP_K = 10
MODEL_CACHE_DIR = Path(os.getenv("CATFISH_MODEL_CACHE_DIR", Path.home() / ".keras"))
MOBILENET_V2_WEIGHTS_FILENAME = "mobilenet_v2_weights_tf_dim_ordering_tf_kernels_1.0_224.h5"
# Official Keras MobileNetV2 ImageNet top-classifier checkpoint used by TF 2.16.
MOBILENET_V2_WEIGHTS_SHA256 = "3e195a2857356cfc092cbbb460beb2a5bce279015d7792598b8d3d9e451902e3"
MOBILENET_V2_WEIGHTS_ORIGIN = (
    "https://storage.googleapis.com/tensorflow/keras-applications/mobilenet_v2/"
    + MOBILENET_V2_WEIGHTS_FILENAME
)
MOBILENET_V2_WEIGHTS_PATH_CONFIGURED = bool(os.getenv("CATFISH_MOBILENET_WEIGHTS_PATH"))
MOBILENET_V2_WEIGHTS_PATH = Path(
    os.getenv(
        "CATFISH_MOBILENET_WEIGHTS_PATH",
        MODEL_CACHE_DIR / "models" / MOBILENET_V2_WEIGHTS_FILENAME,
    )
)
IMAGENET_CLASS_INDEX_FILENAME = "imagenet_class_index.json"
IMAGENET_CLASS_INDEX_SHA256 = "a1e7a966a1f601d39e4b43e119b3e7dd4a2ad3ea08cf69847cbaf021013767bc"
IMAGENET_CLASS_INDEX_ORIGIN = "https://storage.googleapis.com/download.tensorflow.org/data/imagenet_class_index.json"
IMAGENET_CLASS_INDEX_PATH_CONFIGURED = bool(os.getenv("CATFISH_IMAGENET_CLASS_INDEX_PATH"))
IMAGENET_CLASS_INDEX_PATH = Path(
    os.getenv(
        "CATFISH_IMAGENET_CLASS_INDEX_PATH",
        MODEL_CACHE_DIR / "models" / IMAGENET_CLASS_INDEX_FILENAME,
    )
)
MIN_FISH_TOP_CONFIDENCE = 0.08
MIN_FISH_TOTAL_CONFIDENCE = 0.12
CONFIDENT_NON_FISH_THRESHOLD = 0.30
