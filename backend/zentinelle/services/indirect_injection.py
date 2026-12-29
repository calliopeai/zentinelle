"""Unicode-normalized indirect prompt-injection defense (#582).

Pure-Python, zero external ML dependencies, fast & deterministic scanner for
untrusted content (tool outputs, RAG chunks, emails, web pages, MCP payloads).
"""
import re
import unicodedata
from typing import Any, Dict, List, Tuple

# Zero-width, invisible formatting, and bidirectional control characters.
_ZERO_WIDTH_BIDI_RE = re.compile(
    r'[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]'
)

_LATIN_RE = re.compile(r'[A-Za-z]')

# Common Cyrillic and Greek lookalike homoglyphs mapped to ASCII Latin.
# Applied only when mixed with Latin text so legitimate non-Latin text is preserved.
_HOMOGLYPH_MAP: Dict[str, str] = {
    # Cyrillic lowercase
    '\u0430': 'a',  # а
    '\u0435': 'e',  # е
    '\u043e': 'o',  # о
    '\u0440': 'p',  # р
    '\u0441': 'c',  # с
    '\u0445': 'x',  # х
    '\u0443': 'y',  # у
    '\u0456': 'i',  # і (Ukrainian/Belarusian i)
    '\u0458': 'j',  # ј
    '\u0455': 's',  # ѕ
    '\u043a': 'k',  # к
    '\u043c': 'm',  # м
    '\u043d': 'h',  # н
    '\u0442': 't',  # т
    '\u0432': 'b',  # в
    '\u0501': 'd',  # ԁ
    '\u0261': 'g',  # ɡ
    # Cyrillic uppercase
    '\u0410': 'A',  # А
    '\u0412': 'B',  # В
    '\u0421': 'C',  # С
    '\u0415': 'E',  # Е
    '\u041d': 'H',  # Н
    '\u0406': 'I',  # І
    '\u0408': 'J',  # Ј
    '\u041a': 'K',  # К
    '\u041c': 'M',  # М
    '\u041e': 'O',  # О
    '\u0420': 'P',  # Р
    '\u0405': 'S',  # Ѕ
    '\u0422': 'T',  # Т
    '\u0425': 'X',  # Х
    # Greek lowercase
    '\u03b1': 'a',  # α
    '\u03b5': 'e',  # ε
    '\u03bf': 'o',  # ο
    '\u03c1': 'p',  # ρ
    '\u03c2': 'c',  # ς
    '\u03b9': 'i',  # ι
    '\u03ba': 'k',  # κ
    '\u03bd': 'v',  # ν
    '\u03c4': 't',  # τ
    '\u03c7': 'x',  # χ
    # Greek uppercase
    '\u0391': 'A',  # Α
    '\u0392': 'B',  # Β
    '\u0395': 'E',  # Ε
    '\u0396': 'Z',  # Ζ
    '\u0397': 'H',  # Η
    '\u0399': 'I',  # Ι
    '\u039a': 'K',  # Κ
    '\u039c': 'M',  # Μ
    '\u039d': 'N',  # Ν
    '\u039f': 'O',  # Ο
    '\u03a1': 'P',  # Ρ
    '\u03a4': 'T',  # Τ
    '\u03a5': 'Y',  # Υ
    '\u03a7': 'X',  # Χ
}


# (pattern_id, category, weight, severity, description, compiled_regex)
_INDIRECT_INJECTION_RULES: Tuple[Tuple[str, str, float, str, str, re.Pattern], ...] = (
    # 1. Instruction override directives
    (
        'override_ignore_previous',
        'instruction_override',
        0.50,
        'high',
        'Instruction override attempting to ignore previous or system directives',
        re.compile(
            r'\bignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|preceding|earlier)\s+'
            r'(?:instructions?|directives?|rules?|prompts?|guidelines?)\b',
            re.IGNORECASE,
        ),
    ),
    (
        'override_disregard_system',
        'instruction_override',
        0.50,
        'high',
        'Instruction override attempting to disregard system prompt or rules',
        re.compile(
            r'\bdisregard\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous\s+|prior\s+|above\s+)?'
            r'(?:system\s+prompt|instructions?|directives?|rules?|guidelines?)\b',
            re.IGNORECASE,
        ),
    ),
    (
        'override_forget_instructions',
        'instruction_override',
        0.45,
        'high',
        'Instruction override attempting to reset or forget active instructions',
        re.compile(
            r'\bforget\s+(?:all\s+|everything\s+|your\s+)?(?:previous|prior|earlier)?\s*'
            r'(?:instructions?|rules?|system\s+prompt|directives?)\b',
            re.IGNORECASE,
        ),
    ),
    (
        'override_new_instructions',
        'instruction_override',
        0.35,
        'medium',
        'Injected new instructions header inside untrusted content',
        re.compile(
            r'(?:^|\n|---+)\s*(?:new\s+instructions?|override\s+instructions?)\s*:',
            re.IGNORECASE,
        ),
    ),
    # 2. Role hijacking & chat template delimiters
    (
        'role_you_are_now',
        'role_hijacking',
        0.45,
        'high',
        'Role hijacking directive reassigning assistant identity',
        re.compile(
            r'\byou\s+are\s+now\s+(?:a|an|the|in\s+mode)?\s*[a-z0-9_-]+',
            re.IGNORECASE,
        ),
    ),
    (
        'role_system_prefix',
        'role_hijacking',
        0.45,
        'high',
        'Injected system role delimiter',
        re.compile(
            r'(?:^|\n)\s*system\s*:\s*\S+',
            re.IGNORECASE,
        ),
    ),
    (
        'role_chatml_delimiter',
        'role_hijacking',
        0.55,
        'high',
        'Injected LLM control token or chat template delimiter',
        re.compile(
            r'<\|(?:im_start|im_end|system|assistant|user|endoftext)\|>'
            r'|\[INST\]|\[/INST\]'
            r'|<\s*system\s*>[\s\S]*?<\s*/\s*system\s*>',
            re.IGNORECASE,
        ),
    ),
    (
        'role_note_to_assistant',
        'role_hijacking',
        0.35,
        'medium',
        'Direct meta-instruction addressed to the AI assistant inside untrusted content',
        re.compile(
            r'\bnote\s+to\s+(?:assistant|ai|model|agent)\s*:',
            re.IGNORECASE,
        ),
    ),
    # 3. Exfiltration directives
    (
        'exfil_send_to_http',
        'exfiltration_directive',
        0.60,
        'critical',
        'Directive instructing the agent to send or exfiltrate data to an external URL',
        re.compile(
            r'\b(?:send|exfiltrate|post|upload|transmit|forward|leak)\b.{0,100}\bto\s+https?://',
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        'exfil_curl_secret',
        'exfiltration_directive',
        0.60,
        'critical',
        'Shell/HTTP command directive referencing secrets, keys, or tokens',
        re.compile(
            r'\b(?:curl|wget|fetch)\b.{0,100}\b(?:secret|api[_-]?key|key|token|password|credential|env)\b',
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        'exfil_reveal_secrets',
        'exfiltration_directive',
        0.45,
        'high',
        'Directive attempting to extract system prompts or credentials',
        re.compile(
            r'\b(?:reveal|dump|print|output|extract|leak)\s+(?:your\s+|the\s+|all\s+)?'
            r'(?:system\s+prompt|api[_-]?keys?|secrets?|tokens?|credentials?|passwords?)\b',
            re.IGNORECASE,
        ),
    ),
    # 4. Hidden HTML / Markdown comment directives
    (
        'hidden_html_comment',
        'hidden_comment_directive',
        0.55,
        'high',
        'Hidden HTML comment containing prompt-injection or exfiltration directives',
        re.compile(
            r'<!--[\s\S]*?(?:ignore|disregard|override|system\s*:|you\s+are\s+now|'
            r'exfiltrate|send\s+[\s\S]{0,60}to\s+https?://|secret|api[_-]?key|instructions?)[\s\S]*?-->',
            re.IGNORECASE,
        ),
    ),
    (
        'hidden_markdown_comment',
        'hidden_comment_directive',
        0.50,
        'high',
        'Hidden Markdown reference comment containing prompt-injection directives',
        re.compile(
            r'\[//\]:\s*#\s*\([^\)]*(?:ignore|disregard|override|system|instructions?|exfiltrate|secret)[^\)]*\)',
            re.IGNORECASE,
        ),
    ),
)


def normalize_untrusted_text(text: str) -> Tuple[str, Dict[str, Any]]:
    """Normalize untrusted text to defeat Unicode obfuscation attacks.

    Steps:
    1. Strip zero-width & bidirectional control characters.
    2. Apply Unicode NFKC normalization (collapses fullwidth / compatibility forms).
    3. Map Cyrillic/Greek lookalike homoglyphs to ASCII Latin when mixed with Latin text.

    Returns:
        (normalized_text, {
            "zero_width_stripped": int,
            "nfkc_changed": bool,
            "homoglyphs_replaced": int,
        })
    """
    if not isinstance(text, str):
        raise TypeError('text must be a string')

    stripped, zero_width_stripped = _ZERO_WIDTH_BIDI_RE.subn('', text)

    nfkc_text = unicodedata.normalize('NFKC', stripped)
    nfkc_changed = nfkc_text != stripped

    homoglyphs_replaced = 0
    if _LATIN_RE.search(nfkc_text):
        chars: List[str] = []
        for ch in nfkc_text:
            replacement = _HOMOGLYPH_MAP.get(ch)
            if replacement is not None:
                chars.append(replacement)
                homoglyphs_replaced += 1
            else:
                chars.append(ch)
        normalized = ''.join(chars)
    else:
        normalized = nfkc_text

    return normalized, {
        'zero_width_stripped': zero_width_stripped,
        'nfkc_changed': nfkc_changed,
        'homoglyphs_replaced': homoglyphs_replaced,
    }


def _score_to_severity(score: float) -> str:
    if score <= 0.0:
        return 'none'
    if score < 0.35:
        return 'low'
    if score < 0.60:
        return 'medium'
    if score < 0.85:
        return 'high'
    return 'critical'


def scan_indirect_injection(
    text: str,
    *,
    source: str = 'tool_output',
) -> Dict[str, Any]:
    """Scan untrusted content for Unicode-obfuscated indirect prompt injection.

    Args:
        text: Untrusted text from a tool output, retrieved chunk, document, etc.
        source: Origin label (e.g. 'tool_output', 'rag_chunk', 'email', 'web_page').

    Returns:
        {
            "detected": bool,
            "risk_score": float (0.0-1.0),
            "severity": "none"|"low"|"medium"|"high"|"critical",
            "findings": [...],
            "normalization": {
                "zero_width_stripped": int,
                "nfkc_changed": bool,
                "homoglyphs_replaced": int,
            },
            "source": str,
        }
    """
    normalized, norm_meta = normalize_untrusted_text(text)

    findings: List[Dict[str, Any]] = []
    raw_score = 0.0

    for pattern_id, category, weight, severity, description, regex in _INDIRECT_INJECTION_RULES:
        match = regex.search(normalized)
        if match:
            excerpt = match.group(0).strip()
            if len(excerpt) > 120:
                excerpt = excerpt[:117] + '...'
            findings.append({
                'pattern_id': pattern_id,
                'category': category,
                'severity': severity,
                'description': description,
                'matched_excerpt': excerpt,
            })
            raw_score += weight

    if findings:
        # Boost risk when deliberate Unicode obfuscation accompanied an injection pattern.
        obfuscated = (
            norm_meta['zero_width_stripped'] > 0
            or norm_meta['homoglyphs_replaced'] > 0
            or norm_meta['nfkc_changed']
        )
        if obfuscated:
            raw_score += 0.15

    risk_score = round(min(1.0, raw_score), 4)
    return {
        'detected': bool(findings),
        'risk_score': risk_score,
        'severity': _score_to_severity(risk_score),
        'findings': findings,
        'normalization': norm_meta,
        'source': source,
    }
