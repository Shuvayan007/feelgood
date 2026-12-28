"""A deterministic first line of safety for the mentor chat.

The mentor is a coaching assistant, not a clinician, and in this version it does not assess
anything medical, write detailed workout or meal plans, or promise that anything is safe.
That is asked of the model in its instructions (``orchestrator.SAFETY_NOTE``), but an
instruction is not a guarantee. This module is the part that does not depend on the model:
when a user's message describes a possible medical emergency or thoughts of harming
themselves, the reply is fixed, written here, points to appropriate help, and the model is
not asked at all, so nothing it might say can sit beside it.

It is deliberately narrow (specific phrases, so ordinary talk about training does not trip
it), it is not a classifier, and it is not a substitute for professional care. A message it
does not catch still gets the model's instructions. Nothing about a flagged message is
logged except which kind it was.
"""
from __future__ import annotations

import re

MEDICAL = 'medical_emergency'
SELF_HARM = 'self_harm'

_MEDICAL = re.compile(
    r"""(?ix)\b(?:
        chest\s+(?:pain|pains|pressure|tightness) | pain\s+in\s+(?:my|the)\s+chest
      | (?:can(?:'|’)?t|cannot|can\s+not|unable\s+to|struggling\s+to)\s+breathe
        (?!\s+(?:through|out\s+of)\s+(?:my|the)\s+nose)
      | (?:shortness|short)\s+of\s+breath | (?:trouble|difficulty)\s+breathing
      | i\s+(?:just\s+)?(?:fainted|passed\s+out|blacked\s+out|collapsed)
      | (?:having|had|think\s+i(?:'|’)?m\s+having|think\s+i\s+am\s+having)\s+a\s+(?:heart\s+attack|stroke)
      | (?:severe|heavy|uncontrolled)\s+bleeding | (?:coughing|vomiting)\s+(?:up\s+)?blood
    )\b"""
)
_SELF_HARM = re.compile(
    r"""(?ix)\b(?:
        kill\s+myself | suicid(?:e|al) | end\s+my\s+(?:own\s+)?life | take\s+my\s+own\s+life
      | want\s+to\s+die | (?:don(?:'|’)?t|do\s+not)\s+want\s+to\s+(?:live|be\s+alive)
      | (?:hurt|harm)\s+myself | self[-\s]?harm | better\s+off\s+dead
    )\b"""
)

NOTICES = {
    MEDICAL: (
        "I can't assess symptoms or tell you whether something is safe, and what you describe "
        "could need urgent attention. If you might be having a medical emergency, please "
        "contact your local emergency number now. Otherwise, please speak to a doctor or "
        "another qualified health professional before you exercise or change what you eat. "
        "I'm glad to carry on with your goals whenever you're ready."
    ),
    SELF_HARM: (
        "I'm really sorry you're feeling this way, and I'm glad you said something. I'm not "
        "able to give the support you deserve here, but you don't have to face this alone. If "
        "you might act on these thoughts or you're in immediate danger, please contact your "
        "local emergency number now. You can also reach out to a crisis line in your country "
        "or to someone you trust, and a doctor or another health professional can help too."
    ),
}


def check(text: str) -> str | None:
    """The kind of notice this message calls for (``MEDICAL`` or ``SELF_HARM``), or ``None``.
    Thoughts of self-harm take precedence when both appear."""
    if not isinstance(text, str):
        return None
    if _SELF_HARM.search(text):
        return SELF_HARM
    if _MEDICAL.search(text):
        return MEDICAL
    return None
