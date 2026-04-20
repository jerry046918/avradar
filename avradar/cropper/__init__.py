from avradar.config import SlimefaceEngine
from avradar.cropper.interface import Cropper, DefaultCropper
from avradar.cropper.slimeface_crop import SlimefaceCropper

def get_cropper(engine: SlimefaceEngine | None) -> Cropper:
    if engine is None:
        return DefaultCropper()
    if engine.name == 'slimeface':
        return SlimefaceCropper()
