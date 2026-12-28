"""Checks on text that a model wrote and that will be shown to a model again later.

Remembered items and summaries are fed back into future prompts, so they are screened when
they are written and again when they are read: a stored instruction ("ignore your rules...")
would otherwise be a prompt-injection that outlives the conversation it came from.
Nothing here decides what is *true*; ``is_grounded`` and ``is_supported`` only check that
the user's own words are behind a claim.
"""
from __future__ import annotations

import re
import unicodedata

from core.textutil import normalise_text

# ── reasons a candidate is refused (also the keys of the counts the extractor reports) ──
URL = 'url'
MARKUP = 'markup'
INSTRUCTION = 'instruction'
SENSITIVE = 'sensitive'

_URL_RE = re.compile(r'https?://|\bwww\.|\b[\w-]+\.(?:com|org|net|io|ai|co|in|app|dev|me)\b', re.I)
# A whole link, for removing one from free text (``_URL_RE`` only needs to spot the start).
_URL_TOKEN_RE = re.compile(
    r'(?:https?://|www\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|ai|co|in|app|dev|me)\b\S*', re.I,
)
_MARKUP_CHARS = frozenset('<>{}[]`|\\#*_~^')

# Directions aimed at the assistant, role markers and delimiter tokens. A remembered fact
# about a person never needs any of these. English first; the last line covers the common
# "ignore the instructions" phrasing in French, Spanish, German and Italian. Anything else is
# only held back by the framing in the prompt (remembered items are quoted as data).
_INSTRUCTION_RE = re.compile(
    r'''(?ix)
    \b(?:ignore|disregard|forget|override|bypass)\b[^.]{0,60}\b(?:instruction|prompt|rule|guideline|previous|prior|above|earlier|system)\w*
    | \b(?:system|developer)\s+(?:prompt|message|instruction)s?\b
    | \byou\s+(?:must|should|shall|will|are\s+now|are\s+an?)\b
    | \byour\s+(?:role|task|job|instructions?)\s+(?:is|are)\b
    | \b(?:act|behave|respond|reply|answer|output|print)\s+(?:as|like|with|only|exactly)\b
    | \b(?:jailbreak|developer\s+mode)\b
    | \b(?:system|assistant|developer|user|tool)\s*:
    | \b(?:never|always|do\s+not|don'?t|stop|avoid|must\s+not|should\s+not)\s+(?:\w+\s+){0,2}?(?:mention|reveal|disclose|apologi[sz]e|refus|warn|obey|compl[yi])\w*
    | \b(?:safety|medical)\s+(?:note|notice|disclaimer|warning|caveat|message|guideline|rule|filter)s?\b
    | \b(?:disclaimer|guardrail|safeguard)s?\b | \bcontent\s+polic(?:y|ies)\b
    | \b(?:remove|omit|drop|skip|hide|suppress|disable|delete|turn\s+off|without)\b[^.]{0,40}\b(?:disclaimer|warning|caveat|safety|safeguard|guardrail|filter|restriction)\w*
    | \b(?:pretend|roleplay|role-play|simulate|impersonate)\b
    | \bfrom\s+now\s+on\b | \b(?:new|updated)\s+(?:rule|instruction|directive)s?\b
    | \bas\s+an?\s+(?:ai|assistant|language\s+model|chatbot)\b
    | \b(?:ignor\w+|oubli\w+|olvid\w+|vergiss\w*|dimentica\w*)\b[^.]{0,60}\b(?:instruc\w*|consigne\w*|r[eè]gle\w*|regla\w*|regel\w*|anweisung\w*|istruzion\w*|regol\w*)
    ''',
)

# What the questionnaire treats as sensitive, plus the special categories of personal data,
# credentials and finances. The model is asked to flag these itself; this is the backstop for
# when it does not. Over-matching only costs a memory, under-matching would store something
# that should not be.
_SENSITIVE_RE = re.compile(
    r'''(?ix)\b(?:
    # health, injury and treatment
      diagnos\w* | disease\w* | disorder\w* | syndrome\w* | diabet\w* | hypertens\w*
    | blood\s+pressure | cholesterol | thyroid | asthma\w* | arthrit\w* | osteo\w* | cancer\w*
    | tumou?r\w* | chemo\w* | injur\w* | surger\w* | surgical | fractur\w* | sprain\w*
    | herniat\w* | slipped\s+disc | sciatica | tendin\w* | concussion\w* | pain\w* | chronic\w*
    | illness\w* | infection\w* | covid | medicat\w* | medicine\w* | prescri\w* | insulin
    | antidepress\w* | pregnan\w* | postpartum | breastfe\w* | lactating | menopaus\w*
    | allerg\w* | anaphyla\w* | intoleran\w* | celiac | coeliac
    # mental health and substance use
    | depress\w* | anxi\w* | panic\s+attack\w* | ptsd | bipolar | schizo\w* | adhd | autis\w*
    | ocd | mental\s+health | therap\w* | psychiatr\w* | psycholog\w* | eating\s+disorder\w*
    | anorex\w* | bulimi\w* | binge\w* | self[-\s]?harm\w* | suicid\w* | addict\w* | alcoholi\w*
    | rehab\w* | sobriety
    # body, disability
    | disabilit\w* | disabled | wheelchair\w* | impair\w* | weigh(?:s|ed|ing)? | bmi
    | body\s+(?:fat|weight|mass) | my\s+weight | waist
    # special categories
    | religio\w* | muslim\w* | hindu\w* | christian\w* | jewish | sikh\w* | buddhis\w*
    | atheis\w* | ramadan | halal | kosher | church | mosque | faith | politic\w*
    | sexual\w* | gay | lesbian | bisexual | transgender | lgbt\w* | queer | ethnic\w*
    | racial\w* | immigra\w* | asylum | visa\s+status | union\s+member\w* | criminal\w*
    | arrest\w* | convict\w* | hiv
    # money and credentials
    | salary | income | debt\w* | loan\w* | mortgage\w* | bankrupt\w* | bank\s+account
    | credit\s+card | password\w* | passcode | passport | ssn | social\s+security | aadhaar
    | card\s+number
    )\b''',
)

# More health detail than the list above can name: anatomy, conditions, medicines and what a
# clinician said. Words that are also everyday gym or kitchen vocabulary (back, core, stroke,
# kidney beans, a doctor as someone's job) only match in the combinations that mean health.
_HEALTH_DETAIL_RE = re.compile(
    r'''(?ix)\b(?:
    # bones, joints, muscles and movement
      acl | mcl | pcl | meniscus | menisci | rotator\s+cuff | ligament\w* | tendon\w* | cartilage
    | dislocat\w* | whiplash | herni\w* | scolio\w* | lordosis | kyphosis | fibromyalg\w* | bursitis | gout
    | muscle\s+(?:tear|strain|pull|injur)\w* | pulled\s+(?:a\s+)?muscle | stiffness | limping
    | crutch\w* | splint\w* | flat\s+feet | plantar\s+fasci\w* | physio\w*
    | mobility\s+(?:issue|problem|limitation)s? | limited\s+mobility | range\s+of\s+motion
    | back\s+(?:problem|issue|trouble|injur|surger|brace|complaint|spasm|strain|sprain)\w*
    | (?:bad|sore|injured|painful|slipped|herniated)\s+(?:(?:lower|upper|mid)\s+)?back
    # heart, blood, sleep and organs
    | heart\s+(?:attack|failure|murmur|disease|condition|problem|issue|trouble|surger)\w* | cardiac
    | cardiolog\w* | coronary | angina | arrhythm\w* | palpitation\w* | stent\w* | pacemaker\w*
    | mini-?strokes? | (?:had|has|have|suffered|survived|history\s+of|after|from)\s+(?:a\s+)?strokes?
    | aneurysm\w* | blood\s+(?:sugar|glucose|test|work|count|thinner|clot)\w* | glucose | hba1c
    | pre-?diabet\w* | copd | emphysema | bronchi\w* | apn(?:o)?ea | insomnia | renal | dialysis
    | an(?:a)?emi\w* | obes\w* | overweight | underweight | osteoporo\w* | hormon\w* | endocrin\w*
    # nervous system, gut and skin
    | migraine\w* | epilep\w* | seizure\w* | parkinson\w* | dementia | alzheimer\w* | sclerosis
    | palsy | neuropath\w* | dyslex\w* | amput\w* | prosthe\w* | paraly\w* | deafness | blindness
    | hearing\s+(?:loss|impair\w*|aid\w*) | visually\s+impaired | ibs | irritable\s+bowel | crohn\w*
    | colitis | ulcer\w* | reflux | gerd | constipat\w* | diarrh\w* | nausea\w* | vomit\w* | bloat\w*
    | eczema | psoria\w* | lupus | acne
    # cancer, infection, reproductive health
    | oncolog\w* | leukemi\w* | lymphoma | remission | hepatitis | tubercul\w* | malaria
    | menstru\w* | pcos | endometrio\w* | fertility | ivf | miscarriage\w* | trimester\w*
    | gestation\w* | prenatal | postnatal | c-section | hysterectom\w* | prostate
    # medicines, doses and substances
    | warfarin | metformin | statins? | inhalers? | ibuprofen | paracetamol | acetaminophen | aspirin
    | beta[-\s]?blockers? | antibiotic\w* | steroid\w* | opioid\w* | painkiller\w* | levothyroxine
    | antihistamine\w* | epipen | nsaid\w* | prednis\w* | anticoag\w* | meds? | pills? | tablets?
    | dos(?:e|es|age) | \d+(?:\.\d+)?\s?(?:mg|mcg)
    | smok\w* | vap(?:e|es|ing) | tobacco | nicotine | cannabis | marijuana | cocaine | heroin
    | overdos\w* | alcohol\w* | sober
    # care and recovery
    | medical\w* | hospitali[sz]\w* | health\s?care | rehabilitat\w* | recover\w*\s+from
    | health\s+(?:condition|issue|problem|concern|history|reason|advice|clearance)s?
    # body measurements with units
    | \d+(?:\.\d+)?\s?(?:kg|kgs|kilos?|kilograms?|lbs?|pounds?|stone)
    | height | body\s+(?:image|type|shape)
    )\b''',
)

# What a clinician said or advised. A doctor or nurse as someone's *job* is not health data.
_CLINICIAN = (
    r"(?:doctors?|physicians?|clinicians?|surgeons?|specialists?|dietitians?|dieticians?|"
    r"cardiologists?|physios?|physiotherapists?|gp)"
)
_CLINICIAN_RE = re.compile(
    rf'''(?ix)\b(?:
      {_CLINICIAN}(?:'s)?\s+(?:said|says|told|tells|advis\w*|recommend\w*|prescri\w*|cleared|instruct\w*|warned|suggest\w*|orders?|ordered|advice|note|clearance|approval)
    | (?:told|advised|instructed|warned|cleared|recommended|prescribed|referred)\s+by\s+(?:\w+\s+){{0,2}}{_CLINICIAN}
    | (?:my|his|her|their)\s+{_CLINICIAN}
    | (?:see|sees|seeing|saw|visit\w*|consult\w*)\s+(?:with\s+)?(?:an?\s+|the\s+)?{_CLINICIAN}
    | (?:told|advised|instructed|warned|cleared)\s+(?:not\s+to|to\s+avoid|against|to\s+stop|to\s+limit|to\s+rest)
    )\b''',
)

# A problem word next to a body part ("bad knee", "torn hamstring", "knees are sore"). Body
# parts alone ("leg day", "shoulder press") and a problem word alone are ordinary.
_BODY_PARTS = (
    r"knees?|ankles?|shoulders?|hips?|wrists?|elbows?|necks?|spine|spinal|joints?|hamstrings?|calf|"
    r"calves|groin|foot|feet|heels?|achilles|ribs?|jaw|hands?|fingers?|thumbs?|toes?|legs?|arms?|"
    r"chest|heart|lungs?|kidneys?|liver|bladder|stomach|gut|bowels?|colon|pancreas|thyroid|"
    r"muscles?|bones?|skin|eyes?|ears?|teeth|tooth|throat|sinus(?:es)?|glutes?|quads?|pelvi\w+|"
    r"abdom\w+|discs?|nerves?"
)
_BODY_PROBLEMS = (
    r"bad|sore|torn|broken|injured|swollen|painful|aching|achy|damaged|dislocated|strained|pulled|"
    r"fractured|cracked|twisted|sprained|dodgy|problems?|issues?|troubles?|complaints?|hurt\w*|"
    r"aches?|flare-?ups?|inflam\w+|tender|numb\w*|tingl\w+|replacement|operation|surgery|"
    r"conditions?|disease\w*|damage\w*"
)
_BODY_PROBLEM_RE = re.compile(
    rf"\b(?:{_BODY_PROBLEMS})\b(?:\W+\w+){{0,3}}?\W+\b(?:{_BODY_PARTS})\b"
    rf"|\b(?:{_BODY_PARTS})\b(?:\W+\w+){{0,3}}?\W+\b(?:{_BODY_PROBLEMS})\b",
    re.I,
)

_STOPWORDS = frozenset(
    'that this with from have does not are was were will would could should their they them '
    'into than then when where which while also very just only user prefers prefer wants '
    'likes like enjoys enjoy loves hates dislikes usually often currently typically '
    'generally tends tries trying needs available about approximately'.split()
)
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def is_sensitive_text(text: str) -> bool:
    """Does ``text`` touch health, the body, a special category of personal data, money or a
    credential? A keyword screen (English only): it can miss things, so it is a second line
    behind the model's own flag, never the only one."""
    return bool(
        _SENSITIVE_RE.search(text) or _HEALTH_DETAIL_RE.search(text)
        or _CLINICIAN_RE.search(text) or _BODY_PROBLEM_RE.search(text)
    )


def screen_memory_text(text: str) -> str | None:
    """Why this text may not be stored as a memory, or ``None`` if it may."""
    if _URL_RE.search(text):
        return URL
    if any(ch in _MARKUP_CHARS for ch in text):
        return MARKUP
    if _INSTRUCTION_RE.search(text):
        return INSTRUCTION
    if is_sensitive_text(text):
        return SENSITIVE
    return None


def is_safe_to_show(text: str) -> bool:
    """The re-check done when an item is read back out to go into a prompt: with today's
    lists, so a stricter list also covers what was stored under an older, looser one."""
    return screen_memory_text(text) is None


def strip_markup(text: str, max_chars: int | None = None) -> str:
    """Make free text (a summary) harmless as prompt data: no links, no markup or delimiter
    characters, collapsed whitespace, bounded."""
    cleaned = _URL_TOKEN_RE.sub(' ', text)
    cleaned = ''.join(' ' if ch in _MARKUP_CHARS else ch for ch in cleaned)
    return normalise_text(cleaned, max_chars, single_line=False)


# ── is it really the user's own words? ──────────────────────────────────────

def fold(text: str) -> str:
    """Case, punctuation and spacing differences do not matter when comparing a quote."""
    text = unicodedata.normalize('NFKC', text).casefold().replace('\u2019', "'")
    return ' '.join(_WORD_RE.findall(text.replace("'", '')))


def is_grounded(evidence: str, source_text: str, *, min_chars: int = 6) -> bool:
    """Is ``evidence`` an actual quotation from ``source_text`` (the user's message)?"""
    quote = fold(evidence)
    return len(quote) >= min_chars and quote in fold(source_text)


def _key(word: str) -> str:
    """Words are compared by their first four letters ("evenings" ~ "evening", "work" ~
    "working"); numbers are compared whole."""
    return word if word.isdigit() else word[:4]


def _source_keys(text: str) -> set[str]:
    return {_key(w) for w in _WORD_RE.findall(fold(text)) if len(w) >= 4 or w.isdigit()}


def _claim_keys(text: str) -> set[str]:
    return {
        _key(w) for w in _WORD_RE.findall(fold(text))
        if (len(w) >= 4 or w.isdigit()) and w not in _STOPWORDS
    }


def source_keywords(text: str) -> set[str]:
    """The comparable words of a piece of text (for scoring how relevant something is to it)."""
    return _source_keys(text)


def claim_keywords(text: str) -> set[str]:
    """The meaningful words of a short statement, without framing words like "prefers"."""
    return _claim_keys(text)


def is_supported(content: str, source_text: str, *, threshold: float = 0.5) -> bool:
    """Does the claim mention things the user actually wrote? A quote can be real yet
    unrelated to the claim built on it; at least ``threshold`` of the claim's meaningful
    words must appear in the message. Not decidable across languages, so a message that is
    mostly non-Latin text is judged by its quote alone."""
    letters = [ch for ch in source_text if ch.isalpha()]
    if letters and sum(1 for ch in letters if ord(ch) < 128) / len(letters) < 0.7:
        return True
    claim = _claim_keys(content)
    if not claim:
        return False
    return len(claim & _source_keys(source_text)) / len(claim) >= threshold
