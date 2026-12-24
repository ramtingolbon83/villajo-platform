from django.db import transaction
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from .models import (
    Amenity,
    Property,
    PropertyImage,
    PropertyPriceHistory,
    PropertyRule,
    RentalUnit,
)


@receiver(post_delete, sender=PropertyImage)
def delete_image_file_after_commit(sender, instance, **kwargs):
    
    name, storage = instance.image.name, instance.image.storage
    if name:
        transaction.on_commit(lambda: storage.delete(name), robust=True)


@receiver(pre_delete, sender=Property)
@receiver(pre_delete, sender=RentalUnit)
def delete_exclusive_children_first(sender, instance, **kwargs):
    
    if sender is Property:
        PropertyImage.objects.filter(property_obj=instance).delete()
        PropertyPriceHistory.objects.filter(property=instance).delete()
    else:
        PropertyImage.objects.filter(rental_unit=instance).delete()
        PropertyPriceHistory.objects.filter(rental_unit=instance).delete()


@receiver(pre_delete, sender=Amenity)
def delete_amenity_rules_first(sender, instance, **kwargs):
    
    PropertyRule.objects.filter(amenity=instance).delete()