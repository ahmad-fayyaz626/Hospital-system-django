import logging

from django.conf import settings
from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)


def cloudinary_uploader():
    if not settings.CLOUDINARY_ENABLED:
        raise ValidationError("Doctor photo storage is unavailable. Contact the clinic administrator.")
    import cloudinary
    import cloudinary.uploader

    cloudinary.config(**settings.CLOUDINARY_CONFIG, secure=True)
    return cloudinary.uploader


def upload_photo(photo):
    """Upload a form-validated portrait and return the HTTPS delivery URL and public ID."""
    try:
        data = cloudinary_uploader().upload(
            photo, folder="carepulse/doctors", resource_type="image",
            allowed_formats=["jpg", "png", "webp"], timeout=15,
        )
        return data["secure_url"], data["public_id"]
    except ValidationError:
        raise
    except Exception as error:
        logger.warning("CarePulse could not upload a doctor photo")
        raise ValidationError("The photo could not be uploaded. Please try again.") from error


def delete_photo(public_id):
    """Remove the old remote portrait after the new profile has committed."""
    if public_id:
        try:
            cloudinary_uploader().destroy(public_id, invalidate=True, timeout=15)
        except Exception:
            logger.warning("CarePulse could not remove an old doctor photo")
