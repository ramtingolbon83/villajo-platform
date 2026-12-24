from rest_framework.permissions import SAFE_METHODS, BasePermission

from accounts.models import Account

from .validation import LOCKED_STATUSES


# ---------- helpers ----------
def is_admin(user):
    return bool(
        user
        and user.is_authenticated
        and (user.is_superuser or getattr(user, "role", None) == "ADMIN")
    )


def get_property(obj):
    """اقامتگاه مرتبط با هر شیء: Property، واحد، تصویر (اقامتگاه/واحد)، قانون، سیاست لغو، قانون لغو، تایید."""
    if hasattr(obj, "owner_id"):  # خود Property
        return obj
    for attr in ("property_obj", "property"):
        parent = getattr(obj, attr, None)
        if parent is not None:
            return parent
    unit = getattr(obj, "rental_unit", None)  # PropertyImage مربوط به واحد
    if unit is not None:
        return unit.property
    policy = getattr(obj, "policy", None)  # CancellationRule
    if policy is not None:
        return policy.property_obj
    return None


# ---------- global (بدون شیء) ----------
class IsAdminOrReadOnly(BasePermission):
    """داده‌های پایه (امکانات، دسته‌بندی، نوع‌ها، مکان‌ها): همه می‌خوانند، فقط ادمین می‌نویسد."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and getattr(user, "role", None) == Account.Role.OWNER
        )


# ---------- object-level ----------
class IsPropertyOwner(BasePermission):
    """سخت‌گیرانه (حتی برای خواندن): endpointهای «اقامتگاه‌های من» و زیرمجموعه‌هایشان."""

    message = "شما مالک این اقامتگاه نیستید."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        prop = get_property(obj)
        return prop is not None and prop.owner_id == request.user.id


class IsPropertyEditable(BasePermission):
    """نوشتن روی اقامتگاه‌های suspended/archived ممنوع است (ادمین مستثنی)."""

    message = "ویرایش اقامتگاه در وضعیت فعلی مجاز نیست."

class IsAdmin(BasePermission):
    message = "دسترسی فقط برای مدیران سایت مجاز است."

    def has_permission(self, request, view):
        return is_admin(request.user)


class IsOwnerRole(BasePermission):
    """کاربر واردشده با نقش مالک؛ برای همه‌ی endpointهای «بخش مالک»."""

    message = "فقط مالکان اقامتگاه به این بخش دسترسی دارند."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and getattr(user, "role", None) == Account.Role.OWNER
        )


class IsAuthenticatedOwner(BasePermission):
    """کاربر واردشده؛ برای ساخت اقامتگاه و لیست «اقامتگاه‌های من»."""

    message = "ابتدا وارد حساب کاربری شوید."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)


# ---------- object-level ----------
class IsPropertyOwnerOrReadOnly(BasePermission):
    """
    خواندن: آزاد (دیده شدن عمومی را IsPublishedOrOwnerOrAdmin تعیین می‌کند).
    نوشتن: مالک اقامتگاه (یا زیرمجموعه‌اش) یا ادمین.
    """

    message = "شما مالک این اقامتگاه نیستید."

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS or is_admin(request.user):
            return True
        prop = get_property(obj)
        return prop is not None and prop.owner_id == request.user.id


class IsPropertyOwner(BasePermission):
    """سخت‌گیرانه (حتی برای خواندن): endpointهای «اقامتگاه‌های من» و پیش‌نویس‌ها."""

    message = "شما مالک این اقامتگاه نیستید."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        prop = get_property(obj)
        return prop is not None and prop.owner_id == request.user.id


class IsPropertyEditable(BasePermission):
    """نوشتن روی اقامتگاه‌های suspended/archived ممنوع است (ادمین مستثنی)."""

    message = "ویرایش اقامتگاه در وضعیت فعلی مجاز نیست."

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS or is_admin(request.user):
            return True
        prop = get_property(obj)
        return prop is not None and prop.status not in LOCKED_STATUSES


class IsPublishedOrOwnerOrAdmin(BasePermission):
    """
    صفحه‌ی جزئیات: عموم فقط اقامتگاه published و فعال را می‌بینند؛
    مالک و ادمین هر وضعیتی را.
    """

    message = "این اقامتگاه در دسترس نیست."

    def has_object_permission(self, request, view, obj):
        prop = get_property(obj)
        if prop is None:
            return False
        if prop.status == "published":
            return True
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and (is_admin(user) or prop.owner_id == user.id)
        )
