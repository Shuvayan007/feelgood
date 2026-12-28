from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('Email is required')
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    class Meta:
        db_table = 'users'

    def __str__(self):
        return self.email


class UserProfile(models.Model):
    """Identity-level profile record, one per user.

    The questionnaire answers are canonical in ``onboarding.ProfileAnswer``. The
    columns ``display_name``, ``age_range``, ``timezone``, ``schedule_type`` and
    ``available_hours_per_week`` are read-optimised mirrors of those answers: they
    are written only by ``onboarding.services.ProfileService`` and must not be
    assigned directly. Onboarding completion is derived by that service, never
    stored here.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    display_name = models.CharField(max_length=100, blank=True)
    age_range = models.CharField(max_length=20, blank=True)
    timezone = models.CharField(max_length=50, default='UTC')
    schedule_type = models.CharField(max_length=20, blank=True)
    available_hours_per_week = models.DecimalField(
        max_digits=4, decimal_places=1, null=True, blank=True
    )
    legacy_onboarding_completed = models.BooleanField(
        default=False, editable=False,
        help_text='Completion flag from before the questionnaire existed. '
                  'Kept for review only; it is never used to grant access.',
    )
    profile_data = models.JSONField(default=dict, blank=True)
    privacy_settings = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'user_profiles'

    def __str__(self):
        return f'{self.user.email} profile'
