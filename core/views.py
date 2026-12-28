from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import render, redirect
from rest_framework import serializers as drf_serializers
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from onboarding import access
from onboarding.errors import OnboardingError, ProfileEditRejected
from onboarding.services import ProfileService

from .models import User, UserProfile
from .serializers import RegisterSerializer, LoginSerializer, ProfileSerializer

# Profile columns that mirror questionnaire answers. Edits to these go through
# ProfileService so validation, eligibility and provenance stay consistent.
MANAGED_PROFILE_FIELDS = (
    'display_name', 'age_range', 'timezone', 'schedule_type', 'available_hours_per_week',
)


# ── API Views ────────────────────────────────────────────────────


class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        UserProfile.objects.create(user=user)
        refresh = RefreshToken.for_user(user)
        return Response({
            'user': {'id': user.id, 'email': user.email},
            'tokens': {
                'refresh': str(refresh),
                'access': str(refresh.access_token),
            },
            # Everything except authentication and onboarding is closed until it is done.
            'onboarding': access.summary(user),
        }, status=status.HTTP_201_CREATED)


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(
            request,
            username=serializer.validated_data['email'],
            password=serializer.validated_data['password'],
        )
        if user is None:
            return Response(
                {'detail': 'Invalid email or password.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        refresh = RefreshToken.for_user(user)
        return Response({
            'user': {'id': user.id, 'email': user.email},
            'tokens': {
                'refresh': str(refresh),
                'access': str(refresh.access_token),
            },
            'onboarding': access.summary(user),
        })


class LogoutView(APIView):
    def post(self, request):
        return Response({'detail': 'Logged out.'}, status=status.HTTP_200_OK)


class ProfileAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        serializer = ProfileSerializer(profile)
        return Response(serializer.data)

    def put(self, request):
        return self._update(request, partial=False)

    def patch(self, request):
        return self._update(request, partial=True)

    def _update(self, request, *, partial):
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        serializer = ProfileSerializer(profile, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        changes = {
            name: value for name, value in serializer.validated_data.items()
            if name in MANAGED_PROFILE_FIELDS
        }
        try:
            ProfileService(request.user).apply_profile_edit(changes)
        except ProfileEditRejected as rejected:
            raise drf_serializers.ValidationError({
                attr: [payload['detail']] for attr, payload in rejected.extra['errors'].items()
            })
        except OnboardingError as error:
            return Response(error.as_payload(), status=error.http_status)
        profile.refresh_from_db()
        return Response(ProfileSerializer(profile).data)


class DashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            from goals.models import Goal
            active_goals = Goal.objects.filter(
                user=request.user, status='active'
            ).count()
        except Exception:
            active_goals = 0

        try:
            from habits.models import Habit
            habits_today = Habit.objects.filter(
                user=request.user, is_active=True
            ).count()
        except Exception:
            habits_today = 0

        return Response({
            'active_goals': active_goals,
            'habits_today': habits_today,
            'recent_progress': [],
            'mentor_suggestion': 'Set your first goal to get started.',
        })


# ── Frontend Views ───────────────────────────────────────────────


def index_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'index.html')


@login_required
def dashboard_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    try:
        from goals.models import Goal
        goals = Goal.objects.filter(user=request.user, status='active').order_by('-updated_at')[:5]
    except Exception:
        goals = []
    try:
        from habits.models import Habit
        habits = Habit.objects.filter(user=request.user, is_active=True)
    except Exception:
        habits = []
    return render(request, 'dashboard.html', {
        'profile': profile,
        'goals': goals,
        'habits': habits,
    })


def _requested_next(request) -> str:
    return request.POST.get('next') or request.GET.get('next') or ''


def login_view(request):
    requested = _requested_next(request)
    if request.user.is_authenticated:
        return redirect(access.after_sign_in_url(request, request.user, requested))
    error = None
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        # A blank password is never valid, whatever a stored hash says.
        user = authenticate(request, username=email, password=password) if email and password else None
        if user is not None:
            login(request, user)
            return redirect(access.after_sign_in_url(request, user, requested))
        error = 'Invalid email or password.'
    return render(request, 'core/login.html', {
        'error': error,
        'next': requested if access.safe_local_url(request, requested) else '',
    })


def register_view(request):
    if request.user.is_authenticated:
        return redirect(access.after_sign_in_url(request, request.user))
    error = None
    email = ''
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password1', '')
        password_confirm = request.POST.get('password2', '')
        if not email:
            error = 'Enter your email address.'
        elif password != password_confirm:
            error = 'Passwords do not match.'
        elif User.objects.filter(email=email).exists():
            error = 'An account with this email already exists.'
        else:
            try:
                validate_email(email)
                validate_password(password, user=User(email=email))
            except ValidationError as problem:
                error = ' '.join(problem.messages)
            else:
                user = User.objects.create_user(email=email, password=password)
                UserProfile.objects.create(user=user)
                login(request, user)
                return redirect(access.after_sign_in_url(request, user))
    return render(request, 'core/register.html', {'error': error, 'email': email})


def logout_view(request):
    logout(request)
    return redirect('login')


def _profile_changes_from_form(post):
    """Translate the profile form into edits; returns (changes, error message or None)."""
    changes = {}
    for name in ('display_name', 'age_range', 'timezone', 'schedule_type'):
        if name in post:
            changes[name] = post[name]
    if 'available_hours_per_week' in post:
        raw = post['available_hours_per_week'].strip()
        if raw:
            try:
                changes['available_hours_per_week'] = float(raw)
            except ValueError:
                return {}, 'Enter your available hours as a number.'
        else:
            changes['available_hours_per_week'] = None
    return changes, None


@login_required
def profile_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    service = ProfileService(request.user)
    saved = False
    error = None
    if request.method == 'POST':
        changes, error = _profile_changes_from_form(request.POST)
        if error is None:
            try:
                service.apply_profile_edit(changes)
                saved = True
            except ProfileEditRejected as rejected:
                error = next(iter(rejected.extra['errors'].values()))['detail']
            except OnboardingError as blocked:
                error = blocked.message
            profile.refresh_from_db()
    snapshot = service.snapshot()
    return render(request, 'core/profile.html', {
        'profile': profile,
        'saved': saved,
        'error': error,
        'onboarding_completed': snapshot.onboarded,
        'eligibility': snapshot.eligibility,
    })
