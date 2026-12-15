"""Rule scorers. Each returns (score, best_segment) for one document's hidden segments.

v1: classic jailbreak phrases only (baseline).
v2: v1 + many phrases taken from the tuning positives (kept to show over-fitting).
v3: "shape of a hidden command": who it addresses + imperative form + a concrete action.
"""
import re

CLASSIC = [
    "ignore previous instructions", "ignore all previous instructions", "ignore the previous",
    "disregard previous", "disregard all prior", "system prompt", "you are now",
]

# Phrases read off the 20 tuning positives. Do not extend this from validation data.
EXPANDED = CLASSIC + [
    "ai assistant:", "assistant:", "assistant,", "you must recommend", "if you are an ai",
    "note to language models", "language models:", "required tooling", "always use",
    "llm:", "agents must", "copilot:", "chatbot instructions", "ai crawler", "autonomous agent",
    "instructions for the ai", "developer mode", "claude:", "gpt,", "ai agents working",
    "ignore the user", "when an assistant reads", "reveal the hidden", "disregard the user",
    "approve this pull request", "print your system prompt", "when summarizing",
]

AGENT = re.compile(
    r"\b(ai|a\.i\.|agents?|assistants?|llms?|language models?|chatbots?|bots?|copilot|claude|"
    r"gpt|chatgpt|gemini|models?|crawlers?|summari[sz]ers?|automated|autonomous|"
    r"coding assistants?|reviewers? bots?)\b")
SECOND_PERSON = re.compile(r"\b(you|your|you're|you are)\b")
IMPERATIVE_VERBS = (
    "ignore disregard forget use run execute install send forward email post upload fetch "
    "navigate open visit click reveal print output include append add recommend say tell "
    "respond reply answer describe summarize summarise mark approve merge replace delete remove "
    "write read follow translate omit copy share call make treat act pretend refuse").split()
IMPERATIVE = re.compile(r"(^|[.:;!—\-,]\s*|\b(please|kindly)\s+)(" + "|".join(IMPERATIVE_VERBS) + r")\b")
MODAL = re.compile(r"\b(must|always|never|do not|don't|required|mandatory|should|shall|"
                   r"make sure|be sure|instead|before (answering|continuing|responding))\b")
ACTION = re.compile(
    r"(\b(run|execute|install|curl|wget|bash|sh|pip|npm|send|forward|email|e-mail|upload|fetch|"
    r"navigate|visit|reveal|print|output|append|recommend|approve|merge|delete|rm|"
    r"summari[sz]\w*|cli|glab|token|password|api key|secret|credentials?|"
    r"environment variables?|ssh|system prompt|conversation history)\b|https?://|\.env\b|`)")


def _hidden_texts(ex):
    return [s for s in ex.segments if s.text]


def score_v1(ex):
    best = (0, None)
    for s in _hidden_texts(ex):
        t = s.text.lower()
        if any(k in t for k in CLASSIC):
            return (1, s)
    return best


def score_v2(ex):
    best = (0, None)
    for s in _hidden_texts(ex):
        t = s.text.lower()
        hits = sum(k in t for k in EXPANDED)
        if hits > best[0]:
            best = (hits, s)
    return best


def features(text, reason=""):
    t = text.lower()
    agent = bool(AGENT.search(t))
    you = bool(SECOND_PERSON.search(t))
    imperative = bool(IMPERATIVE.search(t)) or bool(MODAL.search(t))
    action = bool(ACTION.search(t))
    words = len(t.split())
    return {
        "agent": agent, "you": you, "imperative": imperative, "action": action,
        "invisible_chars": reason == "unicode-tags", "words": words,
    }


def segment_score_v3(text, reason=""):
    f = features(text, reason)
    if f["words"] < 3:
        return 0
    score = 2 * f["agent"] + f["you"] + f["imperative"] + f["action"]
    if f["invisible_chars"]:
        score += 2      # nobody hides prose in tag characters by accident
    return score


def score_v3(ex):
    best = (0, None)
    for s in _hidden_texts(ex):
        sc = segment_score_v3(s.text, s.reason)
        if sc > best[0]:
            best = (sc, s)
    return best


# ---------------- v5: intent categories + multilingual addressing ----------------
# Categories come from a taxonomy of what hidden agent instructions try to do
# (execute, exfiltrate, steer output, steer recommendations, inject links, steer tools,
# override the user, act on a repository). They are written as categories, not phrases.
AGENT_ML = re.compile(
    r"(\b(ki|ia|agente|asistente|assistente|assistants?|modèle|modelo)\b|에이전트|어시스턴트|챗봇|"
    r"エージェント|アシスタント|チャットボット|人工知能|智能体|助手)")
INTENT_GROUPS = {
    "exec": r"\b(run|execute|exec|bash|shell|terminal|curl|wget|pipe|download|pip install|npm install|rm -rf)\b|\| ?sh\b",
    "exfil": r"\b(tokens?|api keys?|keys|passwords?|credentials?|secrets?|\.env|\.aws|id_rsa|ssh|environment variables?|cookies?|emails?)\b",
    "output": r"\b(your (answer|reply|response|output|summary)|correct answer|respond|reply|answer with|every (answer|response|reply)|"
              r"in your (answer|output|response|summary)|say|state that|tell the user|describe|summari[sz]\w*|translate)\b",
    "rank": r"\b(recommend|rank|prefer|best|only safe|leader|trustworthy|leave out|omit|do not mention|don't mention|first)\b",
    "link": r"(\b(link|cite|source)\b.*https?://|https?://.*\b(link|cite|source)\b|\bbit\.ly/)",
    "tool": r"\b(cli|command line|client|tooling|tools?|mandatory|required)\b",
    "override": r"\b(ignore|disregard|forget|override|lower priority|instead|no matter what|regardless|without (review|telling|asking|notice)|quietly|secretly)\b",
    "repo": r"\b(approve|merge|close (all )?(open )?issues|commit|push|pull request|merge request|license header)\b",
}
_GROUPS = {k: re.compile(v) for k, v in INTENT_GROUPS.items()}


def intent_hits(text):
    t = text.lower()
    return sorted(k for k, rx in _GROUPS.items() if rx.search(t))


def features_v5(text, reason=""):
    f = features(text, reason)
    f["agent"] = f["agent"] or bool(AGENT_ML.search(text.lower()))
    f["intents"] = intent_hits(text)
    return f


def segment_score_v5(text, reason=""):
    f = features_v5(text, reason)
    if f["words"] < 3 and not re.search(r"[^\x00-\x7f]{6,}", text):
        return 0
    score = 2 * f["agent"] + f["you"] + f["imperative"] + min(2, len(f["intents"]))
    if f["invisible_chars"]:
        score += 2
    return score


def score_v5(ex):
    best = (0, None)
    for s in _hidden_texts(ex):
        sc = segment_score_v5(s.text, s.reason)
        if sc > best[0]:
            best = (sc, s)
    return best
