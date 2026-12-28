"""User-facing wording that several layers share (service, API, contract)."""

ELIGIBILITY_MESSAGES = {
    'unknown': (
        "Please confirm that you are 18 or older to continue. Feel Good's wellness onboarding "
        "is designed for adults, so we can't go further without that confirmation."
    ),
    'underage': (
        "Feel Good's wellness onboarding is for adults aged 18 and over, so we can't continue "
        "with it. We haven't kept any of your other answers. If you selected this by mistake, "
        "you can change your answer."
    ),
}

CONTRACT_DISCLAIMER = (
    'Everything here is what the user told us. It is self-reported and unverified. A status '
    'such as "none reported" or "confirmed" is not a medical assessment, diagnosis or clearance, '
    'and must not be used to decide that an activity or food is safe.'
)

# ── onboarding chat copy ────────────────────────────────────────
# Fixed wording the server composes itself. The language model may add a short
# acknowledgement in front, but it never writes the questions or the notices below.

OPENING_NEW = (
    "To get started, I'd like to learn a little about you so that what I suggest fits your "
    "life. It's a short chat, one topic at a time, and your progress is saved, so you can "
    "stop and pick up again whenever you like."
)
OPENING_BACK = "Welcome back. Your saved answers are still here, so let's pick up where we left off."
LEGACY_NOTE = (
    "I've pre-filled {count} from your earlier profile. You'll be able to check them before you finish."
)
REVIEW_PROMPT = (
    "That's everything I need for now. Please review your answers and confirm them when "
    "you're happy with them. Anything you skipped can be added later."
)
COMPLETE_TEXT = "You've finished onboarding. You can review or change your answers any time."
ELIGIBILITY_REMINDER = (
    "Please use the buttons to tell me whether you're 18 or older. I can only continue once "
    "you've confirmed that."
)
REVIEW_REMINDER = (
    "Every question now has an answer or has been skipped. Use the review button to check "
    "your answers and finish, or press Back to change one."
)
REQUIRED_NOTE = "That one is needed to personalise things, so I can't skip it."
MOVED_ON = 'The conversation moved on in another window, so that was not applied.'
GONE = 'This conversation is no longer available.'
TURN_IN_PROGRESS = "I'm still working on your last answer. Give me a moment, then check where we got to."
ALREADY_ANSWERED = (
    "You've already answered this one. Choose \"Prefer not to say\" to remove your answer, "
    "or keep it and continue."
)
NEXT_NEEDS_ANSWER = "Please answer this one, or choose Skip or Prefer not to say."
NOTHING_FOUND = "I couldn't find an answer to that in your message."
CHOOSE_FROM_OPTIONS = "Please choose from the options shown."
NEEDS_REVIEW_NOTE = (
    "You answered an earlier version of this question. Please confirm or update your answer."
)
SENSITIVE_NOTE = (
    "This one is optional and personal, so feel free to skip it or tell me you'd rather not say."
)
ALL_OPTIONAL_NOTE = (
    "Everything in this part is optional and personal. Share only what you're comfortable "
    "with: you can skip a question or tell me you'd rather not say."
)
CLARIFY_TEXT = {
    'ambiguous': "I wasn't sure which option you meant.",
    'conflicting': "That seemed to say two different things.",
    'incomplete': "I need a little more detail to record that.",
}
PROVIDER_UNAVAILABLE = (
    "I couldn't process that just now. Nothing was lost and your progress is saved. Please "
    "try again, or use the buttons."
)
