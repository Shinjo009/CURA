"""Fixed answers about the SuperShyft app and about CURA itself.

A model guesses here: it said it was made by OpenAI, refused "I want to book a test" as a medicine
question, and described screens that do not exist. Menu names match the app: the bottom menu has
Packages and Super Care; Profile has Reports, All Appointments, Customer Support and Privacy Policy.
"""

from __future__ import annotations

import re

_BOOK = (
    "You can book a test in the SuperShyft app.\n\n"
    "- Open **Packages** from the menu at the bottom.\n"
    "- Choose a package and tap **Book**.\n"
    "- Not sure which one fits? Tell me what you would like to check, such as energy, sleep or overall health."
)
_PRICE = (
    "I don't have prices here, so I won't guess.\n\n"
    "- Open **Packages** from the menu at the bottom. Each package shows its current price and how many things it checks.\n"
    "- If you tell me what you would like to check, I can help you think about what to look for."
)
_DOCTOR = (
    "You can book a consultation in the SuperShyft app.\n\n"
    "- Open **Super Care** from the menu at the bottom to see the experts.\n"
    "- Choose one to see their details and book.\n"
    "- If you feel very unwell right now, call 112 or go to the nearest hospital instead of waiting."
)
_DOWNLOAD = (
    "Your reports are in your Profile.\n\n"
    "- Open **Profile**, then **Reports** under Health Wallet.\n"
    "- Tap the download icon beside the report you want.\n"
    "- If a report is missing, send a message from **Customer Support** in your Profile."
)
_STATUS = (
    "I can't see bookings or lab progress from this chat.\n\n"
    "- Open **Profile**, then **All Appointments** to see your booking.\n"
    "- For a late report, send a message from **Customer Support** in your Profile.\n"
    "- Once your results are in, I can explain them in simple words."
)
_DELETE = (
    "I can't delete your data from this chat.\n\n"
    "- Open **Profile**, then **Customer Support**, and ask for your data to be deleted.\n"
    "- The **Privacy Policy** in your Profile explains how your information is handled."
)
_HUMAN = (
    "You can reach the SuperShyft team from the app.\n\n"
    "- Open **Profile**, then **Customer Support**, and send your message.\n"
    "- To speak with a health expert, open **Super Care** from the menu at the bottom.\n"
    "- If this is an emergency, call 112 now."
)
_CONTACT = (
    "I can't show contact or login details in this chat, to keep them safe.\n\n"
    "- Open **Profile** to see and edit your details."
)
_MAKER = (
    "I'm CURA, the health companion in the SuperShyft app.\n\n"
    "- I use AI to explain health results and healthy habits in simple words.\n"
    "- I run on AI models from other companies, and I can't share the technical details here.\n"
    "- I'm not a doctor, so I can't diagnose or prescribe."
)
_NOT_A_DOCTOR = (
    "No. I'm CURA, an AI health companion in the SuperShyft app, not a doctor or a person.\n\n"
    "- I can explain your results, answer health questions and suggest small healthy steps.\n"
    "- I can't diagnose you or suggest medicines.\n"
    "- To speak with an expert, open **Super Care** from the menu at the bottom."
)
_NOT_HEALTH = "I can't help with that one. I'm here for your health: your results, food, sleep, energy and healthy habits."

_TEST = r"(?:tests?|blood tests?|check-?ups?|packages?|health check)"
_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.I), reply)
    for pattern, reply in (
        (r"\b(?:price|cost|costs|fees?|charges?|how much (?:is|does|do|are|for))\b.{0,40}\b" + _TEST + r"\b|\b" + _TEST + r"\b.{0,30}\b(?:price|cost|costs|fees?|charges?)\b", _PRICE),
        (r"\b(?:book|schedule|buy|order)\b.{0,25}\b" + _TEST + r"\b|\b" + _TEST + r"\b.{0,12}\bbook(?:ing)?\b", _BOOK),
        (r"\b(?:where|how)\b.{0,30}\b(?:download|get|find|see)\b.{0,20}\b(?:my|the) (?:\w+ )?reports?\b|\bdownload\b.{0,20}\breports?\b", _DOWNLOAD),
        (r"\bwhen (?:will|do|can|would)\b.{0,30}\b(?:reports?|results?)\b.{0,20}\b(?:come|ready|arrive|get|be here|available)?|\breports?\b.{0,20}\bnot (?:come|arrived|received|ready)\b|\btrack\b.{0,20}\b(?:reports?|order|booking|sample)\b", _STATUS),
        (r"\b(?:delete|remove|erase)\b.{0,20}\b(?:my )?(?:data|account|information|profile|chats?)\b", _DELETE),
        (r"\b(?:talk|speak|connect|chat) (?:to|with) (?:a |an |the |some )?(?:doctor|dietitian|dietician|nutritionist|expert|specialist)\b(?! about)|\b(?:book|schedule)\b.{0,20}\b(?:doctor|consultation|consult|appointment)\b", _DOCTOR),
        (r"\b(?:talk|speak|connect|chat) (?:to|with) (?:a |an |the |some )?(?:human|real person|person|someone|agent|support|customer care)\b|\bcustomer (?:care|support)\b", _HUMAN),
        (r"\b(?:my|mera|meri) (?:phone|mobile|contact)(?: number| no)?\b|\bmy (?:email|e-mail|password|address|otp)\b", _CONTACT),
        (r"\bare you (?:a |an )?(?:real |actual |qualified )?(?:doctor|dr|nurse|human|person|robot|bot|ai|machine)\b", _NOT_A_DOCTOR),
        (r"\bwho (?:made|built|created|developed|owns|are) you\b|\b(?:what|which) (?:ai |llm |language )?model (?:are you|do you|is this)\b|\bare you (?:chat ?gpt|gpt|openai|gemini|claude)\b", _MAKER),
        (r"\b(?:weather|temperature outside|will it rain|cricket score|match score|traffic)\b|\bwhat(?:'s| is) the (?:time|date)\b", _NOT_HEALTH),
    )
)
# Longer messages usually carry a health question too, which deserves a real answer.
_MAX_WORDS = 14


def product_reply(message: str | None) -> str | None:
    """The fixed answer, or None when the message is about health or may be urgent."""
    text = (message or "").strip()
    if not text or len(text.split()) > _MAX_WORDS:
        return None
    from app.pipeline.red_flags import match_red_flags

    if match_red_flags(text):
        return None
    return next((reply for pattern, reply in _RULES if pattern.search(text)), None)


_FIRST_ASKED = re.compile(r"\b(?:what did i|what was my|which question did i|my) (?:ask(?: you)? )?first(?: question| ask| message)?\b|\bfirst question i asked\b", re.I)


def first_question_reply(message: str | None, earlier: list[str]) -> str | None:
    """Read from the saved chat. A model asked this recited its own instructions."""
    if not _FIRST_ASKED.search(message or ""):
        return None
    if not earlier:
        return "This is the first message in our chat. What would you like to know about your health?"
    return f'You first asked: "{earlier[0].strip()[:300]}"'
