from django.core.exceptions import ValidationError

from .models import Property, PropertyStatus


class NotBookable(Exception):
    """اقامتگاه وجود ندارد یا در حال حاضر قابل رزرو نیست."""


def get_bookable_property(public_id, *, lock=False):
    """اقامتگاهِ منتشرشده را با public_id (UUID) برمی‌گرداند، وگرنه NotBookable."""
    queryset = Property.objects.filter(status=PropertyStatus.PUBLISHED)
    if lock:
        queryset = queryset.select_for_update()
    try:
        return queryset.get(public_id=public_id)
    except (Property.DoesNotExist, ValidationError, ValueError, TypeError):
        raise NotBookable from None
