from rest_framework.routers import DefaultRouter

from .views import (
    AccommodationTypeViewSet,
    AdminPropertyViewSet,
    AmenityViewSet,
    CategoryViewSet,
    CityViewSet,
    CountryViewSet,
    CountyViewSet,
    DistrictViewSet,
    MyCancellationPolicyViewSet,
    MyPropertyImageViewSet,
    MyPropertyViewSet,
    MyRentalUnitViewSet,
    PropertyViewSet,
    ProvinceViewSet,
    RentalUnitTypeViewSet,
    RuralDistrictViewSet,
)

router = DefaultRouter()

# ---------- Reference data (public, read-only) ----------
router.register("countries", CountryViewSet, basename="country")
router.register("provinces", ProvinceViewSet, basename="province")
router.register("counties", CountyViewSet, basename="county")
router.register("districts", DistrictViewSet, basename="district")
router.register("rural-districts", RuralDistrictViewSet, basename="rural-district")
router.register("cities", CityViewSet, basename="city")
router.register("categories", CategoryViewSet, basename="category")
router.register("amenities", AmenityViewSet, basename="amenity")
router.register("rental-unit-types", RentalUnitTypeViewSet, basename="rental-unit-type")
router.register(
    "accommodation-types", AccommodationTypeViewSet, basename="accommodation-type"
)

# ---------- Owner (private) ----------
# پیشوند "my" باید بعد از زیرمنابعش (my/units, ...) ثبت شود تا الگوی جزئیاتش آن‌ها را نبلعد
router.register("my/units", MyRentalUnitViewSet, basename="my-unit")
router.register("my/images", MyPropertyImageViewSet, basename="my-image")
router.register(
    "my/cancellation-policies",
    MyCancellationPolicyViewSet,
    basename="my-cancellation-policy",
)
router.register("my", MyPropertyViewSet, basename="my-property")

# ---------- Admin (private) ----------
router.register("admin", AdminPropertyViewSet, basename="admin-property")

# ---------- Public properties (must stay last: empty prefix) ----------
router.register("", PropertyViewSet, basename="property")

urlpatterns = router.urls
