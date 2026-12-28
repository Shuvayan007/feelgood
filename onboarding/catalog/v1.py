"""Questionnaire v1.

Released definitions are immutable (see docs/profile-contract.md): a change to ids,
types, bounds, requirement, sensitivity or units means a new catalog version.
Wording of ``question``/``why`` and option labels may be edited freely.

Required questions are limited to eligibility plus the minimum non-sensitive
information a useful profile needs. Everything sensitive is optional.
"""
from __future__ import annotations

from .schema import Catalog, Field, Requirement as R, Section, Sensitivity as S
from .types import (
    Boolean, Choice, GoalRefs, InjuryList, Integer, LanguageTag, MultiChoice, Number,
    TagList, Text, TimeOfDay, Timezone, WeeklyAvailability,
)

VERSION = 1

SECTIONS = (
    Section('about_you', 'About you',
            'Confirm you are an adult and tell us how you like to be addressed and reached.'),
    Section('goals', 'Goals and motivation',
            'What you want to work toward and what keeps you going.'),
    Section('schedule_environment', 'Schedule and environment',
            'When and where you can be active.'),
    Section('activity', 'Activity baseline',
            'Where you are starting from. No judgement, just a starting point.'),
    Section('food', 'Food context',
            'How you eat and what is practical for you.'),
    Section('health_safety', 'Health and safety',
            'Optional. Share only what you are comfortable with so suggestions can stay safe for you.'),
    Section('habits_barriers', 'Habits and barriers',
            'What already helps and what tends to get in the way.'),
)

SAFETY_TOPICS = {
    'food_allergies': 'Food allergies and intolerances the user reported.',
    'injuries': 'Injuries and movement limitations the user reported.',
    'health_conditions': 'Health conditions and medication categories the user reported.',
    'clinician_guidance': 'Exercise or food advice the user says a clinician gave them.',
    'pregnancy': 'Pregnancy-related considerations the user volunteered.',
}

ACTIVITIES = {
    'walking': 'Walking', 'running': 'Running', 'cycling': 'Cycling', 'swimming': 'Swimming',
    'strength_training': 'Strength training', 'bodyweight_exercises': 'Bodyweight exercises',
    'yoga': 'Yoga', 'pilates': 'Pilates', 'hiit': 'High-intensity intervals', 'dance': 'Dance',
    'team_sports': 'Team sports', 'racket_sports': 'Racket sports', 'hiking': 'Hiking',
    'martial_arts': 'Martial arts', 'stretching_mobility': 'Stretching and mobility',
}

MOBILITY = {
    'limited_knee_mobility': 'Knees', 'limited_hip_mobility': 'Hips',
    'limited_back_mobility': 'Back', 'limited_neck_or_shoulder_mobility': 'Neck or shoulders',
    'limited_wrist_or_hand_use': 'Wrists or hands', 'limited_ankle_or_foot_mobility': 'Ankles or feet',
    'balance_difficulty': 'Balance', 'uses_mobility_aid': 'I use a mobility aid',
    'prefers_seated_exercise': 'I prefer seated exercise',
}

INJURY_AREAS = {
    'neck': 'Neck', 'shoulder': 'Shoulder', 'elbow': 'Elbow', 'wrist_or_hand': 'Wrist or hand',
    'upper_back': 'Upper back', 'lower_back': 'Lower back', 'hip': 'Hip', 'knee': 'Knee',
    'ankle_or_foot': 'Ankle or foot', 'other': 'Somewhere else',
}
INJURY_STATUSES = {
    'current': 'Current', 'recovering': 'Recovering', 'recurring': 'Comes and goes', 'past': 'In the past',
}

FIELDS = (
    # ── about_you ────────────────────────────────────────────────
    Field(
        'eligibility.adult_confirmed', 'about_you', Boolean(),
        'Are you 18 or older?', R.REQUIRED,
        why="Feel Good's wellness onboarding is designed for adults, so we need this confirmation to continue.",
    ),
    Field(
        'communication.preferred_name', 'about_you', Text(max_length=100),
        'What would you like me to call you?', R.OPTIONAL,
        why='Used to address you in conversations.', projection='display_name',
    ),
    Field(
        'communication.timezone', 'about_you', Timezone(),
        'Which timezone are you in?', R.REQUIRED,
        why='So daily suggestions line up with your day.', refresh_after_days=365,
        projection='timezone',
    ),
    Field(
        'communication.language', 'about_you', LanguageTag(),
        'Which language would you like to use with me?', R.OPTIONAL,
        why='Used to pick the language of conversations as more languages are supported.',
    ),
    Field(
        'communication.style', 'about_you',
        Choice({
            'brief_and_direct': 'Brief and direct',
            'friendly_and_encouraging': 'Friendly and encouraging',
            'detailed_and_explanatory': 'Detailed and explanatory',
        }),
        'How would you like me to communicate with you?', R.OPTIONAL,
        why='Shapes the tone and length of my replies.',
    ),
    Field(
        'communication.check_in_frequency', 'about_you',
        Choice({
            'daily': 'Daily', 'few_times_a_week': 'A few times a week', 'weekly': 'Weekly',
            'only_when_i_ask': 'Only when I ask',
        }),
        'How often would you like check-ins?', R.OPTIONAL,
        why='Sets how often we reach out. You can change it any time.',
    ),
    Field(
        'communication.unit_system', 'about_you',
        Choice({'metric': 'Metric (kg, cm)', 'imperial': 'Imperial (lb, feet and inches)'}),
        'Which measurement units do you prefer?', R.OPTIONAL,
        why='Used when we talk about weight and height. Values are stored in metric either way.',
    ),
    Field(
        'body.age_range', 'about_you',
        Choice({'18-24': '18-24', '25-34': '25-34', '35-44': '35-44', '45-54': '45-54', '55+': '55 or over'}),
        'Which age range are you in?', R.OPTIONAL,
        why='Helps keep suggestions age-appropriate. A range is enough.',
        refresh_after_days=730, projection='age_range',
    ),

    # ── goals ────────────────────────────────────────────────────
    Field(
        'goals.focus_areas', 'goals',
        MultiChoice({
            'lose_body_fat': 'Reduce body fat', 'build_muscle': 'Build muscle',
            'get_stronger': 'Get stronger', 'improve_endurance': 'Improve endurance',
            'improve_mobility': 'Improve mobility and flexibility',
            'general_fitness': 'Improve general fitness', 'eat_healthier': 'Eat more healthily',
            'more_energy': 'Have more energy', 'sport_performance': 'Perform better in a sport',
            'build_routine': 'Build a consistent routine',
            'healthy_weight_gain': 'Gain weight in a healthy way',
        }, min_items=1, max_items=3, ordered=True),
        'What would you like to focus on? Pick up to three, most important first.', R.REQUIRED,
        why='Sets the direction of your suggestions. No particular outcome is promised.',
        refresh_after_days=180,
    ),
    Field(
        'goals.desired_outcome', 'goals', Text(max_length=280),
        'In your own words, what would success look like for you?', R.OPTIONAL,
        why='Keeps suggestions personal. Please leave health details out of this one.',
    ),
    Field(
        'goals.motivation', 'goals',
        MultiChoice({
            'feel_better': 'Feeling better day to day', 'more_energy': 'More energy',
            'strength_and_capability': 'Strength and capability', 'confidence': 'Confidence',
            'long_term_health': 'Long-term health', 'stress_relief': 'Stress relief',
            'social': 'Doing it with others', 'event': 'A specific upcoming event',
        }, max_items=3),
        'What motivates you most?', R.OPTIONAL,
        why='Lets suggestions speak to what matters to you.', refresh_after_days=180,
    ),
    Field(
        'goals.target_horizon', 'goals',
        Choice({
            'short': 'A few weeks', 'medium': '1-3 months', 'long': '3-12 months',
            'ongoing': 'Ongoing, no end date',
        }),
        'Over what time frame do you want to work on this?', R.OPTIONAL,
        why='Matches the pace of suggestions to your time frame.', refresh_after_days=180,
    ),
    Field(
        'goals.approach_preferences', 'goals',
        MultiChoice({
            'small_steady_steps': 'Small, steady steps', 'clear_structure': 'A clear, structured plan',
            'flexibility': 'Flexible options', 'variety': 'Variety',
            'numbers_tracking': 'Tracking numbers and progress', 'low_pressure': 'Low pressure',
        }, max_items=4),
        'Which approaches suit you best?', R.OPTIONAL,
        why='Shapes how suggestions are framed.', refresh_after_days=180,
    ),
    Field(
        'goals.linked_goal_ids', 'goals', GoalRefs(max_items=5),
        'Do any of your existing goals relate to this? We will link them instead of creating duplicates.',
        R.VOLUNTEERED,
        why='Goals stay in one place; your profile only points to them. Offered only when you already have goals.',
    ),

    # ── schedule_environment ─────────────────────────────────────
    Field(
        'schedule.weekly_availability', 'schedule_environment', WeeklyAvailability(),
        'How many minutes can you set aside on each day of the week? Use 0 for days you cannot.',
        R.REQUIRED,
        why='Used to fit suggestions to the time you actually have.', refresh_after_days=180,
    ),
    Field(
        'schedule.preferred_times', 'schedule_environment',
        MultiChoice({
            'early_morning': 'Early morning', 'morning': 'Morning', 'midday': 'Midday',
            'afternoon': 'Afternoon', 'evening': 'Evening', 'late_evening': 'Late evening',
            'flexible': 'No preference',
        }, min_items=1),
        'What time of day suits you best for being active?', R.OPTIONAL,
        why='Used to time suggestions and reminders.', refresh_after_days=180,
    ),
    Field(
        'schedule.work_pattern', 'schedule_environment',
        Choice({
            'fixed': 'Fixed hours', 'flexible': 'Flexible hours', 'shift': 'Shift work',
            'freelance': 'Freelance or variable', 'student': 'Student',
            'caregiver': 'Caring for others', 'retired': 'Retired',
            'not_working': 'Not currently working', 'other': 'Something else',
        }),
        'How would you describe your work or daily routine?', R.OPTIONAL,
        why='Helps plan around your day.', refresh_after_days=365, projection='schedule_type',
    ),
    Field(
        'schedule.wake_time', 'schedule_environment', TimeOfDay(),
        'What time do you usually wake up?', R.OPTIONAL,
        why='Used to time reminders and suggestions.', refresh_after_days=365,
        differs_from=('schedule.bedtime',),
    ),
    Field(
        'schedule.bedtime', 'schedule_environment', TimeOfDay(),
        'What time do you usually go to bed?', R.OPTIONAL,
        why='Used to time reminders and suggestions.', refresh_after_days=365,
        differs_from=('schedule.wake_time',),
    ),
    Field(
        'schedule.weekly_hours_budget', 'schedule_environment',
        Number(minimum=0, maximum=168, unit='hours_per_week', decimals=1),
        'Roughly how many hours a week can you set aside for all your goals combined?', R.OPTIONAL,
        why='Used by goal planning so plans do not overbook you.', refresh_after_days=180,
        projection='available_hours_per_week',
    ),
    Field(
        'environment.locations', 'schedule_environment',
        MultiChoice({
            'home': 'At home', 'gym': 'A gym', 'outdoors': 'Outdoors', 'workplace': 'At work',
            'studio_or_classes': 'A studio or classes', 'pool': 'A pool',
        }, min_items=1),
        'Where can you be active?', R.OPTIONAL,
        why='Suggestions should fit where you really train.', refresh_after_days=180,
    ),
    Field(
        'environment.equipment', 'schedule_environment',
        MultiChoice({
            'dumbbells': 'Dumbbells', 'kettlebells': 'Kettlebells', 'barbell_and_plates': 'Barbell and plates',
            'resistance_bands': 'Resistance bands', 'pull_up_bar': 'Pull-up bar', 'bench': 'Bench',
            'cardio_machine': 'Treadmill, bike or similar', 'yoga_mat': 'Yoga mat',
            'gym_machines': 'Gym machines', 'swimming_pool': 'Swimming pool',
            'park_or_track': 'Park or running track', 'sports_court_or_field': 'Sports court or field',
        }),
        'What equipment or facilities can you use? Say none if you have none.', R.OPTIONAL,
        why='Avoids suggesting things you cannot do.', refresh_after_days=180,
    ),
    Field(
        'environment.practical_constraints', 'schedule_environment',
        MultiChoice({
            'limited_space': 'Limited space', 'need_quiet': 'Need to keep noise down',
            'shared_space': 'Shared space', 'travel_often': 'Travel often',
            'limited_budget': 'Limited budget', 'no_transport': 'No easy transport',
            'caregiving_duties': 'Caregiving duties', 'unpredictable_schedule': 'Unpredictable schedule',
        }),
        'Is anything practical likely to get in the way? Say none if not.', R.OPTIONAL,
        why='So suggestions work in your real life.', refresh_after_days=180,
    ),

    # ── activity ─────────────────────────────────────────────────
    Field(
        'activity.current_level', 'activity',
        Choice({
            'sedentary': 'Mostly sitting, little exercise', 'lightly_active': 'Lightly active',
            'moderately_active': 'Moderately active', 'very_active': 'Very active',
        }),
        'How active are you right now?', R.REQUIRED,
        why='Sets a sensible starting point.', refresh_after_days=180,
    ),
    Field(
        'activity.sessions_per_week_now', 'activity',
        Integer(minimum=0, maximum=21, unit='sessions_per_week'),
        'How many workouts do you do in a typical week at the moment?', R.OPTIONAL,
        why='Helps avoid doing too much too soon.', refresh_after_days=180,
    ),
    Field(
        'activity.training_history', 'activity',
        Choice({
            'new_to_exercise': 'New to regular exercise',
            'returning_after_a_break': 'Returning after a break',
            'some_experience': 'Some experience', 'experienced': 'Experienced',
        }),
        'How would you describe your exercise experience?', R.OPTIONAL,
        why='Sets how complex suggestions start out.', refresh_after_days=365,
    ),
    Field(
        'activity.preferred_activities', 'activity', MultiChoice(ACTIVITIES),
        'Which activities do you enjoy or want to try? Say none if nothing in particular.', R.OPTIONAL,
        why='People stick with what they enjoy.', disjoint_with=('activity.disliked_activities',),
    ),
    Field(
        'activity.disliked_activities', 'activity', MultiChoice(ACTIVITIES),
        'Are there activities you would rather avoid? Say none if not.', R.OPTIONAL,
        why='So they do not show up in suggestions.', disjoint_with=('activity.preferred_activities',),
    ),
    Field(
        'activity.mobility_limitations', 'activity', MultiChoice(MOBILITY),
        'Is there any movement you find difficult or want to avoid? Only share what you are comfortable with.',
        R.VOLUNTEERED, S.SENSITIVE,
        why='Only used to keep suggestions comfortable and safe.', refresh_after_days=180,
        safety_topic='injuries',
    ),
    Field(
        'activity.rest_days_per_week', 'activity',
        Integer(minimum=0, maximum=7, unit='days_per_week'),
        'How many full rest days do you usually take in a week?', R.OPTIONAL,
        why='Helps balance activity and recovery.', refresh_after_days=180,
    ),
    Field(
        'activity.recovery', 'activity',
        Choice({
            'usually_recovered': 'I usually feel recovered', 'sometimes_tired': 'Sometimes sore or tired',
            'often_tired': 'Often sore or tired', 'not_sure': 'Not sure',
        }),
        'How do you usually feel between workouts?', R.OPTIONAL,
        why='Helps pace training.', refresh_after_days=180,
    ),

    # ── food ─────────────────────────────────────────────────────
    Field(
        'food.dietary_pattern', 'food',
        Choice({
            'omnivore': 'I eat most foods', 'vegetarian': 'Vegetarian',
            'eggetarian': 'Vegetarian plus eggs', 'vegan': 'Vegan', 'pescatarian': 'Pescatarian',
            'flexitarian': 'Mostly vegetarian, sometimes not', 'other': 'Something else',
        }),
        'How would you describe the way you eat?', R.REQUIRED,
        why='Meal ideas follow your eating pattern.', refresh_after_days=365,
    ),
    Field(
        'food.liked_foods', 'food', TagList(max_items=15),
        'Which foods do you enjoy most?', R.OPTIONAL,
        why='So suggestions include things you like.', disjoint_with=('food.disliked_foods',),
    ),
    Field(
        'food.disliked_foods', 'food', TagList(max_items=15),
        'Are there foods you dislike or avoid? Say none if not.', R.OPTIONAL,
        why='So they do not show up in suggestions.', disjoint_with=('food.liked_foods',),
    ),
    Field(
        'food.allergies', 'food', TagList(max_items=12),
        'Do you have any food allergies? Say none if you do not.', R.OPTIONAL, S.SENSITIVE,
        why='Allergens must never appear in suggestions. We only record what you tell us and cannot check it.',
        refresh_after_days=365, safety_topic='food_allergies',
    ),
    Field(
        'food.intolerances', 'food', TagList(max_items=12),
        'Any food intolerances or sensitivities? Say none if you have none.', R.OPTIONAL, S.SENSITIVE,
        why='Helps keep meal ideas comfortable for you.', refresh_after_days=365,
        safety_topic='food_allergies',
    ),
    Field(
        'food.cultural_preferences', 'food',
        MultiChoice({
            'halal': 'Halal', 'kosher': 'Kosher', 'no_pork': 'No pork', 'no_beef': 'No beef',
            'no_alcohol': 'No alcohol', 'no_onion_or_garlic': 'No onion or garlic',
            'fasting_days': 'Regular fasting days', 'other': 'Something else',
        }),
        'Do you follow any cultural, religious or personal food practices we should respect? Say none if not.',
        R.OPTIONAL, S.SENSITIVE,
        why='Only used to keep meal ideas suitable for you.', refresh_after_days=365,
    ),
    Field(
        'food.meal_slots', 'food',
        MultiChoice({
            'breakfast': 'Breakfast', 'mid_morning_snack': 'Mid-morning snack', 'lunch': 'Lunch',
            'afternoon_snack': 'Afternoon snack', 'dinner': 'Dinner', 'evening_snack': 'Evening snack',
        }, min_items=1),
        'Which meals and snacks do you usually have?', R.OPTIONAL,
        why='Helps time meal ideas.', refresh_after_days=180,
    ),
    Field(
        'food.cooking_resources', 'food',
        MultiChoice({
            'full_kitchen': 'A full kitchen', 'stovetop': 'Stovetop', 'oven': 'Oven',
            'microwave': 'Microwave', 'pressure_or_rice_cooker': 'Pressure or rice cooker',
            'air_fryer': 'Air fryer', 'blender': 'Blender', 'no_cooking_facilities': 'No cooking facilities',
        }),
        'What can you cook with? Say none if you cannot cook.', R.OPTIONAL,
        why='Keeps meal ideas realistic.', refresh_after_days=365,
    ),
    Field(
        'food.cooking_time', 'food',
        Choice({
            'under_15_min': 'Under 15 minutes', '15_to_30_min': '15-30 minutes',
            '30_to_60_min': '30-60 minutes', 'over_60_min': 'Over an hour',
        }),
        'How long can you usually spend cooking a meal?', R.OPTIONAL,
        why='Keeps meal ideas realistic.', refresh_after_days=365,
    ),
    Field(
        'food.access', 'food',
        MultiChoice({
            'supermarket': 'Supermarket', 'local_market': 'Local market', 'online_grocery': 'Online grocery',
            'canteen_or_mess': 'Canteen or mess', 'restaurants_or_delivery': 'Restaurants or delivery',
            'limited_variety': 'Limited variety nearby',
        }, min_items=1),
        'Where do you usually get your food?', R.OPTIONAL,
        why='Suggestions should use food you can actually get.', refresh_after_days=365,
    ),
    Field(
        'food.budget', 'food',
        Choice({'tight': 'Tight', 'moderate': 'Moderate', 'flexible': 'Flexible'}),
        'How would you describe your food budget?', R.OPTIONAL,
        why='Helps keep meal ideas affordable.', refresh_after_days=180,
    ),

    # ── health_safety (optional, sensitive) ──────────────────────
    Field(
        'health.injuries', 'health_safety',
        InjuryList(INJURY_AREAS, INJURY_STATUSES, max_items=8),
        'Do you have any injuries we should work around? Say none if you do not.', R.OPTIONAL, S.SENSITIVE,
        why='Used to avoid movements that could aggravate them. This is not medical advice.',
        refresh_after_days=90, safety_topic='injuries',
    ),
    Field(
        'health.conditions', 'health_safety',
        MultiChoice({
            'heart_or_circulatory': 'Heart or circulation', 'high_blood_pressure': 'High blood pressure',
            'diabetes_or_blood_sugar': 'Diabetes or blood sugar', 'breathing_or_asthma': 'Breathing or asthma',
            'bone_or_joint': 'Bone or joint', 'digestive': 'Digestive', 'kidney': 'Kidney',
            'thyroid_or_hormonal': 'Thyroid or hormonal',
            'disordered_eating_history': 'History of disordered eating', 'other': 'Something else',
        }),
        'Is there a health condition you would like us to keep in mind? Say none if not, or skip.',
        R.OPTIONAL, S.SENSITIVE,
        why='Only what you choose to share. We do not diagnose or assess anything.',
        refresh_after_days=365, safety_topic='health_conditions',
    ),
    Field(
        'health.medication_categories', 'health_safety',
        MultiChoice({
            'blood_pressure': 'Blood pressure', 'blood_thinners': 'Blood thinners',
            'diabetes_or_insulin': 'Diabetes or insulin', 'heart': 'Heart',
            'asthma_or_inhaler': 'Asthma or inhaler', 'other': 'Something else',
        }),
        'Do you take regular medication in any of these categories? We only ask for the category, never names.',
        R.OPTIONAL, S.SENSITIVE,
        why='Some medicines affect exercise or food choices.', refresh_after_days=180,
        safety_topic='health_conditions',
    ),
    Field(
        'health.clinician_activity_advice', 'health_safety',
        MultiChoice({
            'avoid_high_impact': 'Avoid high-impact exercise', 'avoid_heavy_lifting': 'Avoid heavy lifting',
            'low_intensity_only': 'Low intensity only', 'supervised_only': 'Only with supervision',
            'heart_rate_limit': 'Keep heart rate below a limit', 'avoid_heat': 'Avoid exercising in heat',
            'other_restriction': 'Another restriction',
        }),
        'Has a doctor or other clinician given you advice about exercise? Say none if not.',
        R.OPTIONAL, S.SENSITIVE,
        why='We treat your clinician\'s advice as the limit. We cannot verify it.',
        refresh_after_days=180, safety_topic='clinician_guidance',
    ),
    Field(
        'health.clinician_dietary_advice', 'health_safety',
        MultiChoice({
            'low_sodium': 'Low sodium', 'low_sugar': 'Low sugar', 'low_fat': 'Low fat',
            'carbohydrate_controlled': 'Carbohydrate controlled', 'high_protein': 'High protein',
            'low_fodmap': 'Low FODMAP', 'gluten_free': 'Gluten free', 'dairy_free': 'Dairy free',
            'renal_diet': 'Kidney-friendly diet', 'other_restriction': 'Another restriction',
        }),
        'Has a doctor, dietitian or other clinician given you advice about food? Say none if not.',
        R.OPTIONAL, S.SENSITIVE,
        why='We treat your clinician\'s advice as the limit. We cannot verify it.',
        refresh_after_days=180, safety_topic='clinician_guidance',
    ),
    Field(
        'health.pregnancy_considerations', 'health_safety',
        Choice({
            'not_applicable': 'Not applicable', 'pregnant': 'Pregnant',
            'postpartum': 'Recently gave birth', 'breastfeeding': 'Breastfeeding',
        }, none_choice='not_applicable'),
        'If it is relevant to you, are pregnancy, a recent birth or breastfeeding something to take into account?',
        R.VOLUNTEERED, S.SENSITIVE,
        why='Only raised when relevant. Exercise and nutrition needs can change.',
        refresh_after_days=90, safety_topic='pregnancy',
    ),
    Field(
        'body.height_cm', 'health_safety',
        Number(minimum=100, maximum=250, unit='cm', decimals=1, input_units={'m': 100.0, 'in': 2.54}),
        'What is your height? You can use cm, m or inches.', R.OPTIONAL, S.SENSITIVE,
        why='Optional. Only used where a measurement genuinely helps.', refresh_after_days=730,
    ),
    Field(
        'body.weight_kg', 'health_safety',
        Number(minimum=25, maximum=400, unit='kg', decimals=1, input_units={'lb': 0.45359237}),
        'What is your weight? You can use kg or lb. Skip this if you would rather not say.',
        R.OPTIONAL, S.SENSITIVE,
        why='Optional. Only used where a measurement genuinely helps.', refresh_after_days=90,
    ),

    # ── habits_barriers ──────────────────────────────────────────
    Field(
        'habits.sleep_quality', 'habits_barriers',
        Choice({'poor': 'Poor', 'fair': 'Fair', 'good': 'Good', 'very_good': 'Very good'}),
        'How would you describe your sleep lately?', R.OPTIONAL,
        why='Sleep affects how much activity is sensible.', refresh_after_days=90,
    ),
    Field(
        'habits.stress_level', 'habits_barriers',
        Choice({'low': 'Low', 'moderate': 'Moderate', 'high': 'High', 'very_high': 'Very high'}),
        'How stressed do you feel day to day?', R.OPTIONAL, S.SENSITIVE,
        why='Helps pace suggestions. This is not an assessment.', refresh_after_days=90,
    ),
    Field(
        'habits.support', 'habits_barriers',
        MultiChoice({
            'family': 'Family', 'friends': 'Friends', 'workout_partner': 'A workout partner',
            'online_community': 'An online community', 'coach_or_trainer': 'A coach or trainer',
        }),
        'Who supports you in staying active or eating well? Say none if no one.', R.OPTIONAL,
        why='Support makes habits easier to keep.', refresh_after_days=180,
    ),
    Field(
        'habits.current_routines', 'habits_barriers',
        MultiChoice({
            'regular_exercise': 'Regular exercise', 'daily_walks': 'Daily walks',
            'meal_planning': 'Planning meals', 'food_tracking': 'Tracking food', 'stretching': 'Stretching',
            'consistent_sleep': 'A consistent sleep schedule', 'mindfulness': 'Mindfulness or relaxation',
        }),
        'Which healthy routines do you already have? Say none if none yet.', R.OPTIONAL,
        why='Builds on what already works for you.', refresh_after_days=180,
    ),
    Field(
        'habits.barriers', 'habits_barriers',
        MultiChoice({
            'lack_of_time': 'Lack of time', 'low_energy': 'Low energy', 'low_motivation': 'Low motivation',
            'unsure_what_to_do': 'Not sure what to do', 'pain_or_injury': 'Pain or injury', 'cost': 'Cost',
            'facility_access': 'Access to facilities', 'family_or_work_demands': 'Family or work demands',
            'travel': 'Travel', 'food_environment': 'The food around me', 'stress': 'Stress',
        }),
        'What tends to get in the way? Say none if nothing does.', R.OPTIONAL,
        why='So suggestions can plan around real obstacles.', refresh_after_days=90,
    ),
    Field(
        'habits.readiness', 'habits_barriers',
        Choice({
            'exploring': 'Just exploring', 'getting_ready': 'Getting ready',
            'ready_to_start': 'Ready to start', 'already_started': 'Already started',
        }),
        'Where are you on your journey right now?', R.OPTIONAL,
        why='Sets how ambitious early suggestions should be.', refresh_after_days=90,
    ),
)

CATALOG = Catalog(version=VERSION, sections=SECTIONS, fields=FIELDS, safety_topics=SAFETY_TOPICS)
