"""Zero-dependency built-in Ratatosk fallbacks for embeddings and conversation inspection.

Used automatically whenever:
- No external provider supports the capability (e.g., Anthropic-only or chat-only setups),
- All configured external providers fail or lack credentials/network, or
- An administrator explicitly selects `ratatosk/local-embed-v1` or `ratatosk/local-inspector-v1`.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Any

LOCAL_EMBEDDING_MODEL_ID = "ratatosk/local-embed-v1"
LOCAL_INSPECTOR_MODEL_ID = "ratatosk/local-inspector-v1"

_WORD_RE = re.compile(r"[a-z0-9]+", re.ASCII)

# Lightweight bilingual FR/EN stopwords down-weighted (not dropped) during feature hashing
_STOPWORDS = frozenset(
    {
        "a", "au", "aux", "avec", "ce", "ces", "cette", "dans", "de", "des", "du",
        "elle", "en", "est", "et", "il", "ils", "je", "la", "le", "les", "leur",
        "lui", "ma", "mais", "me", "mes", "mon", "ne", "nos", "notre", "nous",
        "on", "ou", "par", "pas", "plus", "pour", "qu", "que", "quel", "quelle",
        "qui", "sa", "se", "ses", "son", "sur", "ta", "te", "tes", "ton", "tu",
        "un", "une", "vos", "votre", "vous", "y",
        "an", "and", "are", "as", "at", "be", "by", "do", "for", "from", "has",
        "have", "he", "her", "his", "i", "in", "is", "it", "its", "my", "no",
        "not", "of", "on", "or", "our", "she", "so", "that", "the", "their",
        "them", "there", "they", "this", "to", "us", "was", "we", "were", "what",
        "when", "where", "which", "who", "will", "with", "you", "your",
    }
)

_SUFFIXES = (
    "ations", "ation", "ements", "ement", "ments", "ment", "iques", "ique",
    "ages", "age", "euses", "euse", "eurs", "eur", "ings", "ing", "tion",
    "sion", "ness", "able", "ible", "ies", "ied", "ers", "ant", "ent",
    "ais", "ait", "iez", "ons", "ez", "er", "ir", "ed", "es", "s",
)

_LEADING_GREETING_RE = re.compile(
    r"^(?:bonjour|bonsoir|salut|coucou|hello|hi|hey|yo|s'il te pla[iî]t|svp|stp|please|merci)[\s,!.:;-]+",
    re.IGNORECASE,
)
_SLASH_CMD_PREFIX_RE = re.compile(r"^/[a-zA-Z0-9_-]+\s*")
_URL_RE = re.compile(r"https?://\S+")
_MARKDOWN_NOISE_RE = re.compile(r"[`*_#>~\[\](){}|]+")
_MULTI_WS_RE = re.compile(r"\s+")


def _fold_ascii(text: str) -> str:
    """Lowercase and strip diacritics so FR/EN variants share canonical tokens."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return stripped.lower()


def _light_stem(token: str) -> str:
    if len(token) < 5 or token.isdigit():
        return token
    for suf in _SUFFIXES:
        if token.endswith(suf) and len(token) - len(suf) >= 3:
            return token[: -len(suf)]
    return token


def _hash_feature(feature: str, dim: int) -> tuple[int, float]:
    """Deterministic BLAKE2b signed feature hash `(bucket_idx, sign)`."""
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    raw_u64 = struct.unpack("<Q", digest)[0]
    idx = int(raw_u64 % dim)
    sign = 1.0 if ((raw_u64 >> 63) & 1) == 0 else -1.0
    return idx, sign


def _l2_normalize(vec: list[float]) -> list[float]:
    norm_sq = sum(x * x for x in vec)
    if norm_sq <= 1e-18:
        return [0.0 for _ in vec]
    inv = 1.0 / math.sqrt(norm_sq)
    return [round(x * inv, 7) for x in vec]


def embed_text_local(text: str, *, output_dimensionality: int = 768) -> list[float]:
    """Compute a deterministic L2-normalized multi-scale feature-hashed vector.

    Combines stemmed unigrams, raw unigrams, stemmed bigrams, and character 3/4-grams
    using signed hashing + sublinear TF so French/English morphological variants,
    phrases, and typos achieve strong cosine similarity completely offline.
    """
    dim = max(64, min(int(output_dimensionality or 768), 4096))
    folded = _fold_ascii(text)
    tokens = _WORD_RE.findall(folded)
    if not tokens:
        return [0.0] * dim

    stems = [_light_stem(t) for t in tokens]
    feat_counts: Counter[tuple[str, float]] = Counter()

    for tok, stem in zip(tokens, stems):
        sw_factor = 0.25 if tok in _STOPWORDS else 1.0
        feat_counts[(f"s:{stem}", 2.4 * sw_factor)] += 1
        feat_counts[(f"w:{tok}", 1.5 * sw_factor)] += 1

        if sw_factor >= 1.0 and len(tok) >= 3:
            padded = f"^{tok}$"
            for i in range(len(padded) - 2):
                feat_counts[(f"c3:{padded[i : i + 3]}", 0.55)] += 1
            if len(padded) >= 4:
                for i in range(len(padded) - 3):
                    feat_counts[(f"c4:{padded[i : i + 4]}", 0.70)] += 1

    # Word bigrams over non-stopword stems for phrase fidelity
    content_stems = [s for t, s in zip(tokens, stems) if t not in _STOPWORDS]
    for a, b in zip(content_stems, content_stems[1:]):
        feat_counts[(f"b:{a}_{b}", 1.8)] += 1

    vec = [0.0] * dim
    for (feat_key, base_weight), count in feat_counts.items():
        idx, sign = _hash_feature(feat_key, dim)
        tf = 1.0 + math.log(count)
        vec[idx] += sign * base_weight * tf

    return _l2_normalize(vec)


def embed_texts_local(
    texts: Sequence[str],
    *,
    output_dimensionality: int = 768,
) -> tuple[list[list[float]], str]:
    """Batch-embed texts using Ratatosk's built-in offline embedder."""
    vectors = [
        embed_text_local(str(t or ""), output_dimensionality=output_dimensionality)
        for t in texts
    ]
    return vectors, LOCAL_EMBEDDING_MODEL_ID


# ==================== BUILT-IN HEURISTIC CONVERSATION INSPECTOR ====================


_PERSONA_PATTERNS: tuple[tuple[re.Pattern[str], str, bool, str], ...] = (
    # Identity (core)
    (
        re.compile(
            r"\b(?:je m'appelle|mon pr[ée]nom est|my name is)\s+([A-ZÀ-ÖØ-öø-ÿa-z][\wÀ-ÿ'-]{1,30}(?:\s+[A-ZÀ-ÖØ-öø-ÿa-z][\wÀ-ÿ'-]{1,30})?)",
            re.IGNORECASE,
        ),
        "Profil — Identité",
        True,
        "S'appelle {val}",
    ),
    (
        re.compile(
            r"\b(?:j'habite\s+(?:[àa]|en|au|aux)\s+|je vis\s+(?:[àa]|en|au|aux)\s+|i live in\s+)([^.,;!?\n]{2,50})",
            re.IGNORECASE,
        ),
        "Profil — Identité",
        True,
        "Habite à {val}",
    ),
    # Tech & tools (non-core)
    (
        re.compile(
            r"\b(?:j'utilise|je code en|je d[ée]veloppe (?:en|sur|avec)|i use|i develop (?:in|with))\s+([^.,;!?\n]{2,60})",
            re.IGNORECASE,
        ),
        "Technique — Outils & Stack",
        False,
        "Utilise {val}",
    ),
    # Preferences / likes (non-core)
    (
        re.compile(
            r"\b(?:j'adore|j'aime beaucoup|je pr[ée]f[èe]re|i love|i prefer)\s+([^.,;!?\n]{2,60})",
            re.IGNORECASE,
        ),
        "Préférences — Goûts",
        False,
        "Aime / préfère {val}",
    ),
    # Dislikes / allergies (non-core)
    (
        re.compile(
            r"\b(?:je d[ée]teste|je n'aime pas|je suis allergique [àa]|i hate|i dislike|i(?:'m| am) allergic to)\s+([^.,;!?\n]{2,60})",
            re.IGNORECASE,
        ),
        "Préférences — À éviter",
        False,
        "Évite / n'aime pas {val}",
    ),
)

_DEFAULT_UNTITLED = frozenset(
    {"", "new conversation", "nouvelle conversation", "untitled", "sans titre"}
)


def _derive_heuristic_title(turns: Sequence[dict[str, Any]]) -> str | None:
    first_user = next(
        (
            str(t.get("content") or "").strip()
            for t in turns
            if str(t.get("role") or "").lower() == "user"
            and str(t.get("content") or "").strip()
        ),
        "",
    )
    if not first_user:
        return None

    clean = _SLASH_CMD_PREFIX_RE.sub("", first_user).strip()
    clean = _URL_RE.sub("", clean)
    clean = _MARKDOWN_NOISE_RE.sub(" ", clean)
    # Strip repeated leading greetings
    for _ in range(3):
        next_clean = _LEADING_GREETING_RE.sub("", clean).strip()
        if next_clean == clean:
            break
        clean = next_clean

    # Take first sentence / clause
    first_clause = re.split(r"[\n.!?]+", clean, maxsplit=1)[0].strip()
    first_clause = _MULTI_WS_RE.sub(" ", first_clause).strip(" ,:;-—\"'")
    if not first_clause:
        first_clause = _MULTI_WS_RE.sub(" ", first_user)[:60].strip()

    words = first_clause.split()
    if not words:
        return None
    title = " ".join(words[:6]).rstrip(",:;-")
    if len(title) > 64:
        title = title[:61].rstrip() + "..."
    return title[0].upper() + title[1:] if title else None


def _update_heuristic_ai_notes(
    previous_notes: str, turns: Sequence[dict[str, Any]]
) -> str:
    lines: list[str] = [
        ln.strip() for ln in (previous_notes or "").splitlines() if ln.strip()
    ]
    seen = {ln.casefold() for ln in lines}

    for turn in turns:
        role = str(turn.get("role") or "user").lower()
        raw = _MULTI_WS_RE.sub(" ", str(turn.get("content") or "")).strip()
        if not raw:
            continue
        prefix = "User" if role == "user" else "Assistant"
        snippet = raw[:180].rstrip() + ("..." if len(raw) > 180 else "")
        bullet = f"- {prefix}: {snippet}"
        if bullet.casefold() not in seen:
            lines.append(bullet)
            seen.add(bullet.casefold())

    # Keep bounded under 1150 characters (favoring the earliest goal + latest turns)
    joined = "\n".join(lines)
    while len(joined) > 1150 and len(lines) > 2:
        # Drop the oldest middle entry to preserve initial topic + freshest turns
        lines.pop(1)
        joined = "\n".join(lines)
    return joined[:1180]


def run_local_heuristic_inspector(payload_json: str) -> dict[str, Any]:
    """Offline built-in fallback inspector producing a valid `ConversationInspectionOutput` dict."""
    try:
        payload = json.loads(payload_json)
    except Exception:
        payload = {}

    current_title = str(payload.get("conversation_title") or "").strip()
    title_auto = bool(payload.get("title_auto", False))
    previous_notes = str(payload.get("previous_ai_notes") or "").strip()
    catalog = payload.get("existing_persona_catalog") or []
    turns = payload.get("new_messages") or []

    suggested_title: str | None = None
    if title_auto and current_title.lower() in _DEFAULT_UNTITLED:
        suggested_title = _derive_heuristic_title(turns)

    updated_notes = _update_heuristic_ai_notes(previous_notes, turns)

    # Extract conservative high-confidence persona facts from user turns only
    extracted_by_title: dict[str, tuple[bool, list[str]]] = {}
    for turn in turns:
        if str(turn.get("role") or "").lower() != "user":
            continue
        text = str(turn.get("content") or "")
        for pat, facet_title, is_core, tmpl in _PERSONA_PATTERNS:
            for m in pat.finditer(text):
                val = _MULTI_WS_RE.sub(" ", m.group(1)).strip(" ,:;-—\"'")
                if len(val) < 2 or len(val) > 60:
                    continue
                fact = tmpl.format(val=val)
                _, items = extracted_by_title.setdefault(facet_title, (is_core, []))
                if fact.casefold() not in {x.casefold() for x in items}:
                    items.append(fact)

    catalog_by_folded = {
        _fold_ascii(str(c.get("title") or "")): c
        for c in catalog
        if isinstance(c, dict) and c.get("id")
    }

    persona_ops: list[dict[str, Any]] = []
    for facet_title, (is_core, new_items) in extracted_by_title.items():
        existing = catalog_by_folded.get(_fold_ascii(facet_title))
        if existing is not None:
            merged = list(existing.get("items") or [])
            seen_i = {str(x).casefold() for x in merged}
            for item in new_items:
                if item.casefold() not in seen_i:
                    merged.append(item)
                    seen_i.add(item.casefold())
            persona_ops.append(
                {
                    "action": "update",
                    "facet_id": str(existing["id"]),
                    "title": str(existing["title"]),
                    "is_core": bool(existing.get("is_core", is_core)),
                    "items": merged,
                }
            )
        else:
            persona_ops.append(
                {
                    "action": "create",
                    "facet_id": None,
                    "title": facet_title,
                    "is_core": is_core,
                    "items": new_items,
                }
            )

    return {
        "suggested_title": suggested_title,
        "updated_ai_notes": updated_notes,
        "persona_operations": persona_ops,
    }
