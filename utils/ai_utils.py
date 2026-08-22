"""
Local AI utilities for Blood Oath Discord Bot.

Uses public Hugging Face models locally.

No OpenAI.
No API keys.
No paid AI APIs.

Models are downloaded automatically into the environment
when they are first required.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any


# ============================================================================
# PATHS
# ============================================================================

BASE_DIR = Path(__file__).resolve().parent.parent

KNOWLEDGE_FILE = BASE_DIR / "ai" / "knowledge.json"


# ============================================================================
# MODEL CONFIGURATION
# ============================================================================

# Small model suitable for CPU usage.
SUPPORT_MODEL = os.getenv(
    "AI_SUPPORT_MODEL",
    "google/flan-t5-small",
)

# These remain lazy-loaded.
# They are NOT loaded when /ask is used.
MODERATION_MODEL = os.getenv(
    "AI_MODERATION_MODEL",
    "unitary/toxic-bert",
)

TICKET_MODEL = os.getenv(
    "AI_TICKET_MODEL",
    "facebook/bart-large-mnli",
)


# ============================================================================
# PERFORMANCE SETTINGS
# ============================================================================

MAX_INPUT_LENGTH = 384

MAX_SUPPORT_CONTEXT = 1800

MAX_NEW_TOKENS = 80

AI_TIMEOUT = int(
    os.getenv("AI_TIMEOUT", "45")
)


# ============================================================================
# TRANSFORMERS
# ============================================================================

try:

    import torch

    from transformers import (
        AutoTokenizer,
        AutoModelForSeq2SeqLM,
        AutoModelForSequenceClassification,
        pipeline,
    )

    TRANSFORMERS_AVAILABLE = True

except ImportError as exc:

    torch = None
    AutoTokenizer = None
    AutoModelForSeq2SeqLM = None
    AutoModelForSequenceClassification = None
    pipeline = None

    TRANSFORMERS_AVAILABLE = False

    _TRANSFORMERS_IMPORT_ERROR = exc

    print(
        f"[AI] Transformers/PyTorch unavailable: {exc!r}"
    )


# ============================================================================
# MODEL STATE
# ============================================================================

_support_tokenizer = None
_support_model = None

_moderation_pipeline = None
_ticket_pipeline = None

_support_loading = False
_moderation_loading = False
_ticket_loading = False

_support_lock = asyncio.Lock()
_moderation_lock = asyncio.Lock()
_ticket_lock = asyncio.Lock()


# ============================================================================
# KNOWLEDGE BASE
# ============================================================================

_knowledge_cache: dict[str, Any] | None = None


def load_knowledge() -> dict[str, Any]:
    """
    Load ai/knowledge.json.
    """

    global _knowledge_cache

    if _knowledge_cache is not None:
        return _knowledge_cache

    if not KNOWLEDGE_FILE.exists():

        print(
            f"[AI] Knowledge file not found: "
            f"{KNOWLEDGE_FILE}"
        )

        _knowledge_cache = {}

        return _knowledge_cache

    try:

        with KNOWLEDGE_FILE.open(
            "r",
            encoding="utf-8",
        ) as file:

            data = json.load(file)

        if not isinstance(data, dict):

            print(
                "[AI] knowledge.json must contain a JSON object."
            )

            _knowledge_cache = {}

            return _knowledge_cache

        _knowledge_cache = data

        print(
            f"[AI] Knowledge base loaded: "
            f"{KNOWLEDGE_FILE}"
        )

        return _knowledge_cache

    except Exception as exc:

        print(
            f"[AI] Failed to load knowledge.json: "
            f"{exc!r}"
        )

        _knowledge_cache = {}

        return _knowledge_cache


# ============================================================================
# KNOWLEDGE FLATTENING
# ============================================================================

def _flatten_knowledge(
    data: Any,
    prefix: str = "",
) -> list[str]:

    lines: list[str] = []

    if isinstance(data, dict):

        for key, value in data.items():

            current = (
                f"{prefix}.{key}"
                if prefix
                else str(key)
            )

            lines.extend(
                _flatten_knowledge(
                    value,
                    current,
                )
            )

    elif isinstance(data, list):

        for item in data:

            lines.extend(
                _flatten_knowledge(
                    item,
                    prefix,
                )
            )

    else:

        if prefix:

            lines.append(
                f"{prefix}: {data}"
            )

        else:

            lines.append(
                str(data)
            )

    return lines


def knowledge_text() -> str:

    data = load_knowledge()

    if not data:
        return ""

    return "\n".join(
        _flatten_knowledge(data)
    )


# ============================================================================
# RELEVANT KNOWLEDGE
# ============================================================================

def _find_relevant_knowledge(
    question: str,
    limit: int = 8,
) -> str:
    """
    Find knowledge entries that are likely relevant
    to the user's question.

    This prevents the entire knowledge base from being
    passed to FLAN-T5 every time.
    """

    data = load_knowledge()

    if not data:
        return ""

    lines = _flatten_knowledge(data)

    if not lines:
        return ""

    question_words = {
        word.lower().strip(
            ".,!?;:()[]{}<>\"'"
        )
        for word in question.split()
        if len(word) >= 3
    }

    scored: list[tuple[int, str]] = []

    for line in lines:

        line_lower = line.lower()

        score = 0

        for word in question_words:

            if word in line_lower:
                score += 1

        if score > 0:

            scored.append(
                (score, line)
            )

    scored.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    if scored:

        selected = [
            line
            for _, line in scored[:limit]
        ]

        return "\n".join(selected)

    # If nothing matched, return a small part of the KB.
    return "\n".join(
        lines[:limit]
    )


# ============================================================================
# AI STATUS
# ============================================================================

def ai_available() -> bool:
    """
    Check whether local AI dependencies are installed.
    """

    return TRANSFORMERS_AVAILABLE


def get_ai_status() -> dict[str, Any]:

    return {
        "available": TRANSFORMERS_AVAILABLE,
        "support_model": SUPPORT_MODEL,
        "moderation_model": MODERATION_MODEL,
        "ticket_model": TICKET_MODEL,
        "support_loaded": _support_model is not None,
        "moderation_loaded": _moderation_pipeline is not None,
        "ticket_loaded": _ticket_pipeline is not None,
        "knowledge_file": str(KNOWLEDGE_FILE),
        "knowledge_exists": KNOWLEDGE_FILE.exists(),
    }


# ============================================================================
# DEVICE
# ============================================================================

def _get_device():

    if torch is None:
        return "cpu"

    try:

        if torch.cuda.is_available():

            return "cuda"

    except Exception:

        pass

    return "cpu"


# ============================================================================
# SUPPORT MODEL
# ============================================================================

def _load_support_model_sync():

    global _support_tokenizer
    global _support_model
    global _support_loading

    if (
        _support_tokenizer is not None
        and _support_model is not None
    ):

        return (
            _support_tokenizer,
            _support_model,
        )

    if not TRANSFORMERS_AVAILABLE:

        return None, None

    if _support_loading:

        return None, None

    _support_loading = True

    try:

        print(
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        print(
            f"[AI] Downloading/loading support model: "
            f"{SUPPORT_MODEL}"
        )

        print(
            "[AI] This may take some time on first use."
        )

        tokenizer = AutoTokenizer.from_pretrained(
            SUPPORT_MODEL,
        )

        model = AutoModelForSeq2SeqLM.from_pretrained(
            SUPPORT_MODEL,
        )

        device = _get_device()

        if device == "cuda":

            model = model.to("cuda")

        model.eval()

        _support_tokenizer = tokenizer
        _support_model = model

        print(
            "[AI] Support model ready."
        )

        print(
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        return (
            _support_tokenizer,
            _support_model,
        )

    except Exception as exc:

        print(
            f"[AI] Support model loading failed: "
            f"{exc!r}"
        )

        return None, None

    finally:

        _support_loading = False


async def _get_support_model():

    global _support_tokenizer
    global _support_model

    if (
        _support_tokenizer is not None
        and _support_model is not None
    ):

        return (
            _support_tokenizer,
            _support_model,
        )

    async with _support_lock:

        if (
            _support_tokenizer is not None
            and _support_model is not None
        ):

            return (
                _support_tokenizer,
                _support_model,
            )

        return await asyncio.to_thread(
            _load_support_model_sync
        )


# ============================================================================
# SUPPORT GENERATION
# ============================================================================

def _generate_support_answer_sync(
    prompt: str,
) -> str | None:

    tokenizer = _support_tokenizer
    model = _support_model

    if tokenizer is None or model is None:

        return None

    try:

        inputs = tokenizer(
            prompt,
            return_tensors="pt",
            truncation=True,
            max_length=MAX_INPUT_LENGTH,
        )

        device = next(
            model.parameters()
        ).device

        inputs = {
            key: value.to(device)
            for key, value in inputs.items()
        }

        with torch.inference_mode():

            output = model.generate(
                **inputs,

                max_new_tokens=MAX_NEW_TOKENS,

                do_sample=False,

                num_beams=1,

                early_stopping=True,

                use_cache=True,
            )

        answer = tokenizer.decode(
            output[0],
            skip_special_tokens=True,
        )

        return answer.strip()

    except Exception as exc:

        print(
            f"[AI] Support generation error: "
            f"{exc!r}"
        )

        return None


# ============================================================================
# ASK AI
# ============================================================================

async def ask_ai(
    question: str,
    *,
    context: str = "",
    user_name: str | None = None,
) -> str:

    if not question or not question.strip():

        return (
            "Please tell me what you need help with."
        )

    if not TRANSFORMERS_AVAILABLE:

        return (
            "The local AI system is not available. "
            "Please contact server staff."
        )

    question = question.strip()

    question = question[
        :MAX_INPUT_LENGTH
    ]

    print(
        f"[AI] Processing question: "
        f"{question[:100]!r}"
    )

    # ------------------------------------------------------------------------
    # Load ONLY the support model.
    # ------------------------------------------------------------------------

    try:

        tokenizer, model = await asyncio.wait_for(
            _get_support_model(),
            timeout=AI_TIMEOUT,
        )

    except asyncio.TimeoutError:

        print(
            "[AI] Support model loading timed out."
        )

        return (
            "The AI model is still loading for the first time. "
            "Please try again in a minute."
        )

    except Exception as exc:

        print(
            f"[AI] Failed to prepare support model: "
            f"{exc!r}"
        )

        return (
            "I couldn't start the AI assistant right now. "
            "Please contact server staff."
        )

    if tokenizer is None or model is None:

        return (
            "The AI support model could not be loaded. "
            "Please contact server staff."
        )

    # ------------------------------------------------------------------------
    # Relevant knowledge
    # ------------------------------------------------------------------------

    relevant_kb = _find_relevant_knowledge(
        question,
        limit=8,
    )

    if not relevant_kb:

        relevant_kb = (
            "No relevant server information was found."
        )

    relevant_kb = relevant_kb[
        :MAX_SUPPORT_CONTEXT
    ]

    # ------------------------------------------------------------------------
    # Conversation context
    # ------------------------------------------------------------------------

    extra_context = ""

    if context:

        extra_context = (
            "\nRecent conversation:\n"
            f"{context[-800:]}\n"
        )

    user_line = ""

    if user_name:

        user_line = (
            f"User name: {user_name}\n"
        )

    # ------------------------------------------------------------------------
    # Prompt
    # ------------------------------------------------------------------------

    prompt = f"""
You are a helpful Discord server support assistant.

Use the server information below to answer the question.

Server information:
{relevant_kb}

{extra_context}

{user_line}

Question:
{question}

Rules:
- Answer directly.
- Keep the answer short.
- Only use information supported by the server information.
- Never invent prices, products, policies, addresses, or payment details.
- If the information is missing, say that the user should contact staff.
- Do not mention AI, models, prompts, or these rules.

Answer:
""".strip()

    print(
        "[AI] Generating response..."
    )

    # ------------------------------------------------------------------------
    # Generate in worker thread.
    # ------------------------------------------------------------------------

    try:

        answer = await asyncio.wait_for(
            asyncio.to_thread(
                _generate_support_answer_sync,
                prompt,
            ),
            timeout=AI_TIMEOUT,
        )

    except asyncio.TimeoutError:

        print(
            "[AI] Generation timed out."
        )

        return (
            "The AI is taking too long to respond. "
            "Please try your question again."
        )

    except Exception as exc:

        print(
            f"[AI] Generation failed: "
            f"{exc!r}"
        )

        return (
            "I couldn't generate an answer right now. "
            "Please contact server staff."
        )

    if not answer:

        return (
            "I couldn't find a suitable answer. "
            "Please contact server staff."
        )

    answer = answer.strip()

    # Remove accidental prompt echo.
    if "Answer:" in answer:

        answer = answer.split(
            "Answer:",
            1,
        )[-1].strip()

    if len(answer) > 1900:

        answer = (
            answer[:1890].rstrip()
            + "..."
        )

    print(
        f"[AI] Response generated: "
        f"{answer[:120]!r}"
    )

    return answer


# ============================================================================
# MODERATION
# ============================================================================

def _load_moderation_model_sync():

    global _moderation_pipeline

    if _moderation_pipeline is not None:

        return _moderation_pipeline

    if not TRANSFORMERS_AVAILABLE:

        return None

    try:

        print(
            f"[AI] Loading moderation model: "
            f"{MODERATION_MODEL}"
        )

        _moderation_pipeline = pipeline(
            "text-classification",
            model=MODERATION_MODEL,
            tokenizer=MODERATION_MODEL,
            device=0 if _get_device() == "cuda" else -1,
        )

        print(
            "[AI] Moderation model loaded."
        )

        return _moderation_pipeline

    except Exception as exc:

        print(
            f"[AI] Moderation model error: "
            f"{exc!r}"
        )

        return None


async def moderate_message(
    text: str,
    threshold: float = 0.80,
) -> dict[str, Any]:

    if not text or not text.strip():

        return {
            "flagged": False,
            "label": "neutral",
            "score": 0.0,
            "available": TRANSFORMERS_AVAILABLE,
        }

    if not TRANSFORMERS_AVAILABLE:

        return {
            "flagged": False,
            "label": "unavailable",
            "score": 0.0,
            "available": False,
        }

    async with _moderation_lock:

        model = await asyncio.to_thread(
            _load_moderation_model_sync
        )

    if model is None:

        return {
            "flagged": False,
            "label": "unavailable",
            "score": 0.0,
            "available": False,
        }

    try:

        result = await asyncio.to_thread(
            model,
            text[:MAX_INPUT_LENGTH],
            truncation=True,
        )

        if not result:

            return {
                "flagged": False,
                "label": "neutral",
                "score": 0.0,
                "available": True,
            }

        item = result[0]

        label = str(
            item.get(
                "label",
                "unknown",
            )
        )

        score = float(
            item.get(
                "score",
                0.0,
            )
        )

        return {
            "flagged": (
                label.lower() == "toxic"
                and score >= threshold
            ),
            "label": label,
            "score": score,
            "available": True,
        }

    except Exception as exc:

        print(
            f"[AI] Moderation error: "
            f"{exc!r}"
        )

        return {
            "flagged": False,
            "label": "error",
            "score": 0.0,
            "available": False,
            "error": str(exc),
        }


# ============================================================================
# SMART TICKET
# ============================================================================

TICKET_CATEGORIES = [
    "buy",
    "support",
    "report",
    "partner",
    "exchange",
    "idclaim",
]


TICKET_CATEGORY_DESCRIPTIONS = {

    "buy":
        "The user wants to purchase a product or service.",

    "support":
        "The user needs help with an existing order or problem.",

    "report":
        "The user wants to report an incident or rule violation.",

    "partner":
        "The user wants to discuss a partnership or collaboration.",

    "exchange":
        "The user wants to exchange or convert currencies.",

    "idclaim":
        "The user wants to claim an ID reward or prize.",
}


def _load_ticket_model_sync():

    global _ticket_pipeline

    if _ticket_pipeline is not None:

        return _ticket_pipeline

    if not TRANSFORMERS_AVAILABLE:

        return None

    try:

        print(
            f"[AI] Loading ticket model: "
            f"{TICKET_MODEL}"
        )

        _ticket_pipeline = pipeline(
            "zero-shot-classification",
            model=TICKET_MODEL,
            device=(
                0
                if _get_device() == "cuda"
                else -1
            ),
        )

        print(
            "[AI] Ticket model loaded."
        )

        return _ticket_pipeline

    except Exception as exc:

        print(
            f"[AI] Ticket model error: "
            f"{exc!r}"
        )

        return None


async def classify_ticket(
    text: str,
) -> dict[str, Any]:

    if not text or not text.strip():

        return {
            "category": "support",
            "confidence": 0.0,
            "available": TRANSFORMERS_AVAILABLE,
        }

    if not TRANSFORMERS_AVAILABLE:

        return {
            "category": "support",
            "confidence": 0.0,
            "available": False,
        }

    async with _ticket_lock:

        model = await asyncio.to_thread(
            _load_ticket_model_sync
        )

    if model is None:

        return {
            "category": "support",
            "confidence": 0.0,
            "available": False,
        }

    labels = list(
        TICKET_CATEGORY_DESCRIPTIONS.values()
    )

    try:

        result = await asyncio.to_thread(
            model,
            text[:MAX_INPUT_LENGTH],
            candidate_labels=labels,
            multi_label=False,
        )

        labels_result = result.get(
            "labels",
            [],
        )

        scores = result.get(
            "scores",
            [],
        )

        if not labels_result:

            return {
                "category": "support",
                "confidence": 0.0,
                "available": True,
            }

        best = labels_result[0]

        confidence = (
            float(scores[0])
            if scores
            else 0.0
        )

        category = "support"

        for key, description in (
            TICKET_CATEGORY_DESCRIPTIONS.items()
        ):

            if description == best:

                category = key
                break

        return {
            "category": category,
            "confidence": confidence,
            "available": True,
        }

    except Exception as exc:

        print(
            f"[AI] Ticket classification error: "
            f"{exc!r}"
        )

        return {
            "category": "support",
            "confidence": 0.0,
            "available": False,
            "error": str(exc),
        }


# ============================================================================
# COMPATIBILITY ALIASES
# ============================================================================

async def ai_answer(
    question: str,
    context: str = "",
) -> str:

    return await ask_ai(
        question,
        context=context,
    )


async def ticket_category(
    text: str,
) -> str:

    result = await classify_ticket(text)

    return result.get(
        "category",
        "support",
    )


# ============================================================================
# STARTUP INFORMATION
# ============================================================================

def print_ai_info():

    print(
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )

    print(
        "[AI] Local Hugging Face AI"
    )

    print(
        f"[AI] Transformers available: "
        f"{TRANSFORMERS_AVAILABLE}"
    )

    print(
        f"[AI] Support model: "
        f"{SUPPORT_MODEL}"
    )

    print(
        f"[AI] Moderation model: "
        f"{MODERATION_MODEL}"
    )

    print(
        f"[AI] Ticket model: "
        f"{TICKET_MODEL}"
    )

    print(
        f"[AI] Knowledge file: "
        f"{KNOWLEDGE_FILE}"
    )

    print(
        f"[AI] Knowledge exists: "
        f"{KNOWLEDGE_FILE.exists()}"
    )

    print(
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )


# ============================================================================
# INITIALIZATION
# ============================================================================

async def initialize_ai() -> bool:
    """
    Compatibility function.

    IMPORTANT:
    We intentionally DO NOT load all AI models here.

    Models are loaded only when their feature is actually used.
    """

    if not TRANSFORMERS_AVAILABLE:

        print(
            "[AI] Local AI dependencies are unavailable."
        )

        return False

    print(
        "[AI] Local AI ready. "
        "Models will load when needed."
    )

    return True


# ============================================================================
# PUBLIC API
# ============================================================================

__all__ = [
    "ask_ai",
    "ai_answer",
    "ai_available",
    "get_ai_status",
    "initialize_ai",
    "load_knowledge",
    "knowledge_text",
    "moderate_message",
    "classify_ticket",
    "ticket_category",
    "print_ai_info",
]