from rest_framework import serializers
from .models import User, UserProfile


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'email', 'date_joined']
        read_only_fields = ['id', 'date_joined']


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)
    password_confirm = serializers.CharField(write_only=True)

    def validate_email(self, value):
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError('An account with this email already exists.')
        return value

    def validate(self, data):
        if data['password'] != data['password_confirm']:
            raise serializers.ValidationError({'password_confirm': 'Passwords do not match.'})
        return data

    def create(self, validated_data):
        validated_data.pop('password_confirm')
        return User.objects.create_user(**validated_data)


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class ProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source='user.email', read_only=True)
    # Derived by the canonical service from the live answers. Never writable: completion
    # is server-controlled.
    onboarding_completed = serializers.SerializerMethodField()
    eligibility = serializers.SerializerMethodField()

    class Meta:
        model = UserProfile
        fields = [
            'email', 'display_name', 'age_range', 'timezone',
            'schedule_type', 'available_hours_per_week',
            'onboarding_completed', 'eligibility', 'profile_data', 'privacy_settings',
            'created_at', 'updated_at',
        ]
        # profile_data / privacy_settings are unvalidated legacy JSON, kept for review only.
        read_only_fields = ['profile_data', 'privacy_settings', 'created_at', 'updated_at']

    def get_onboarding_completed(self, obj):
        return self._snapshot(obj).onboarded

    def get_eligibility(self, obj):
        return self._snapshot(obj).eligibility

    def _snapshot(self, obj):
        from onboarding.services import ProfileService

        cache = self.__dict__.setdefault('_snapshots', {})
        if obj.pk not in cache:
            cache[obj.pk] = ProfileService(obj.user).snapshot()
        return cache[obj.pk]
