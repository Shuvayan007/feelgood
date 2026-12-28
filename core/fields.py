"""Serializer fields that keep references inside one user's own data."""
from rest_framework import serializers


class OwnedPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    """A reference to one of the signed-in user's own records.

    A plain ``PrimaryKeyRelatedField`` accepts the id of *anyone's* record, which lets one
    user attach their data to another's (and, where the serialiser echoes a related value,
    read it back) and tells them which ids exist. Here someone else's id is refused exactly
    like an id that does not exist: ``Invalid pk "N" - object does not exist.``
    """

    owner_field = 'user'

    def get_queryset(self):
        queryset = super().get_queryset()
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated:
            return queryset.none()
        return queryset.filter(**{self.owner_field: user})
