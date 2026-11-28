"""Ask Gemini to phrase the three generic, nonclinical questions in an exercise."""

import asyncio
import json
import re

from . import fleet_partners as partners

SCRIPTED = {
    "check_in": "How are you feeling right now?",
    "help": "Would you like me to ask the medic to send someone over?",
    "message": "What would you like me to tell the medic?",
}

# The simulator answers exactly these three topics. Accept one plain question for
# each and discard the batch if the model introduces clinical or unrelated content.
_COMMON_WORDS = (
    "a about all along an and any anything are as ask at be can cerber could crew do does drill "
    "else exercise for from has have here how i if in is it just like me member members might my need "
    "now of on or our over please right should so someone somebody something specific team that the "
    "there they this to today us want we what whether which who will with would you your"
)
_COMMON = frozenset(_COMMON_WORDS.split())
_WORDS = {
    "check_in": {
        "feeling",
        "feel",
        "doing",
        "okay",
        "ok",
        "alright",
        "comfortable",
        "moment",
        "currently",
        "holding",
        "up",
    },
    "help": {
        "assistance",
        "come",
        "call",
        "contact",
        "get",
        "join",
        "visit",
        "meet",
        "help",
        "support",
        "medic",
        "medical",
        "medics",
        "send",
        "stay",
        "person",
        "teammate",
        "check",
        "arrange",
        "assisting",
    },
    "message": {
        "medic",
        "medics",
        "medical",
        "message",
        "pass",
        "tell",
        "say",
        "relay",
        "know",
        "share",
        "hear",
        "bring",
        "let",
        "information",
        "anything",
    },
}


async def generate_questions() -> dict[str, str] | None:
    """The prompt is fixed. No location, conversation, name or media is sent."""
    schema = {
        "type": "object",
        "properties": {k: {"type": "string"} for k in SCRIPTED},
        "required": list(SCRIPTED),
        "additionalProperties": False,
    }
    prompt = (
        "You are Cerber in a fictional, nonmedical rescue rehearsal with adult actors. "
        "Rephrase each of the three questions below in simple spoken English for the exercise. "
        "Keep the same intent and use everyday words, one short question per topic. "
        "Avoid advice, personal details and diagnosis. Do not add any action or preamble. "
        + json.dumps(SCRIPTED)
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
        },
    }
    try:
        async with asyncio.timeout(12):
            result = json.loads(await partners._gemini_json(payload))
        if not isinstance(result, dict) or result.keys() != SCRIPTED.keys():
            return None
        for topic, value in result.items():
            if not isinstance(value, str) or not re.fullmatch(
                r"[A-Za-z ,’'\-]{5,119}\?", value
            ):
                return None
            normalized = (
                value.lower()
                .replace("’", "'")
                .replace("you'd", "you would")
                .replace("you're", "you are")
            )
            words = set(re.findall(r"[a-z]+", normalized))
            if not (words & _WORDS[topic]) or words - (_COMMON | _WORDS[topic]):
                return None
        return result
    except (partners.PartnerError, TimeoutError, ValueError, RecursionError):
        return None
