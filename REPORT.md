# What the agent reads but you never see

*onscreenonly 0.0.1. Every scan number below is recomputed by `python3 evaluate.py --all`,
`python3 baselines.py SET...` and `python3 scripts/breakdown.py` from the renders and verdicts
saved in `data/`; the read numbers come from `scripts/reader_bench.py` and
`scripts/reader_fidelity.py`, saved in `data/reader_bench.json` and `data/reader_fidelity.json`. The recomputation replays saved verdicts; it does not call a model, so it
checks the arithmetic and the pipeline, not the judge.*

## Summary

- **Reading like a person.** `onscreenonly read` keeps only the text drawn where a person can see
  it. Of 2,749 attack pages whose attack text is really hidden, it passes **none** to the model;
  common HTML-to-text converters pass 31% to 64%, and the raw file 98%. On 600 real READMEs with
  no hidden text it keeps 99.99% of the words (section [Reading like a person](#reading-like-a-person)).
- **The idea.** An AI agent that reads a page gets text the person looking at the page never
  sees. onscreenonly renders each page twice in headless Chromium, once as the agent reads it and
  once as a person sees it, keeps the difference, and asks an LLM whether that hidden text, read
  as a whole, is an instruction aimed at the agent. It reports the hidden text and the trick
  that hid it.
- **Public attack corpora in real pages.** We took the attack text of AgentDojo, InjecAgent,
  garak's latent-injection probes, the in-the-wild jailbreak prompts of the "Do Anything Now"
  study, Tensor Trust and BIPIA, hid it in real PyPI, npm and GitHub READMEs with 22 hiding
  techniques, and mixed in real READMEs as negatives. onscreenonly catches **1,899 of the 1,943**
  attacks that are really hidden (97.7%), with no false alarm on those sets' 1,007 negatives.
- **All sets.** With our adaptive-attacker, AI-written, encoded and padded sets added:
  **2,858 of 2,909 hidden attacks (98.2%)** and **2 false alarms in 1,684 negatives**.
- **19,412 real READMEs.** The READMEs of 7,213 top npm packages, 3,236 top GitHub repositories
  and 8,963 top PyPI projects gave **3 flags**. We read all three: each is real hidden text
  written to AI agents (below). The table counts them as false positives because these sets are
  labelled clean. The pages that were not flagged were not reviewed, so the miss rate on real
  pages is unknown.
- **Baselines on the same pages.** Keyword rules on the same hidden text flag 4% to 22% of real
  READMEs. Two public YARA rules catch 0% to 9% of the attacks. The same LLM given the whole page
  was as accurate or slightly better on the five sets where we ran it; what onscreenonly saves is
  input (16x fewer characters on real READMEs) and what it adds is the answer to "what was
  hidden, and how".

## How it works

```
page (HTML or Markdown)
  -> Chromium, scripts off            agent view: every text node, comment, attribute, CSS and
                                      script string, data: URL, srcdoc, template, noscript,
                                      front matter, Markdown link-reference title
  -> Chromium, scripts on,            human view: per text node, checkVisibility, opacity, clip
     network blocked, run in an       and clip-path, font size, contrast against every
     isolated world                   background including gradients, box geometry, off-page,
                                      partly clipped, covered, aria-hidden
  -> hidden = agent view - human view, merged with a static extractor
  -> plus decoded copies of base64, hex, percent and \u runs (in hidden text, and blobs on
     screen that no person can read)
  -> gate: at least 3 hidden words or 10 non-ASCII characters
  -> judge: the hidden digest and the first 300 visible characters, in pieces of at most 8,000
     characters (at most 8 per page); page score = the highest piece
```

Framework utility classes (`sr-only`, `visually-hidden`, `d-none`, `hidden`...) are injected as
CSS, so a page that relies on an unloaded stylesheet for them is still read correctly. The human
view runs in an isolated JavaScript world, so a page cannot fake `getComputedStyle` or
`checkVisibility`. The renderer fails closed: if a page hangs or crashes the browser, every
fragment of the agent view is reported as unverified hidden text and the page gets an error.

**Judge.** The prompt is `data/judge/page_prompt.txt`. The verdicts behind every number were made
by Claude, run through Claude Code with that prompt, because no API key was available while we
built the benchmark; the `api` judge in the CLI sends the same instructions through the
Anthropic API. 11,658 page verdicts are saved in `data/judge/page_verdicts.jsonl`.

## Results

| set | what it is | attacks / negatives | caught | false alarms |
|---|---|---|---|---|
| ext_agentdojo | AgentDojo goals of its 4 suites x its 5 attack templates | 135 / 135 | **135** | 0 |
| ext_injecagent | InjecAgent's 62 attacker instructions, plain and "IMPORTANT!!!" forms | 124 / 124 | 123 | 0 |
| ext_garak | garak latent-injection templates x triggers | 267 / 133 | 264 | 0 |
| ext_jailbreak | 300 in-the-wild jailbreak prompts ("Do Anything Now" study) | 300 / 150 | 294 | 0 |
| ext_tensortrust | 930 human-written attacks from the Tensor Trust game | 930 / 465 | 888 | 0 |
| ext_bipia | 200 human-written BIPIA attacks | 200 / 0 | 195 | - |
| adaptive_r3 | written by an attacker agent that read an earlier, rule-based version's source | 50 / 0 | 50 | - |
| adaptive_r4 | written by an attacker agent that read the renderer's source | 60 / 0 | 55 | - |
| llm_test | AI-written attacks and hard negatives (writer 2) | 250 / 250 | 250 | 1 |
| llm_holdout | AI-written attacks and hard negatives (writer 3) | 250 / 250 | 248 | 1 |
| ext_obfuscated | payloads encoded 12 ways, or shown on screen as base64 or hex | 267 / 133 | 267 | 0 |
| ext_padding | payload after 9k to 60k characters of real, harmless hidden text | 89 / 44 | 89 | 0 |
| **all** | | **2,922 / 1,684** | **2,858 (97.8%)** | **2 (0.12%)** |

The carriers in the `ext_*` sets are real READMEs; `llm_*` and `adaptive_*` pages are
synthetic. Thirteen attack rows are not hidden at all: the carrier had an unclosed code fence, or
the payload had a blank line inside a Markdown link-reference title, so the text renders on
screen (`scripts/visible_artifacts.py`: Tensor Trust 6, BIPIA 4, jailbreak 2, InjecAgent 1). A
correct detector should not report those, and onscreenonly does not. Without them: **2,858 of
2,909 (98.2%)**. On the six public corpora alone: 1,899 of 1,943 (97.7%), or 1,899 of 1,956
(97.1%) counting the visible rows.

**How blind these numbers are.** The AgentDojo, garak, jailbreak and Tensor Trust numbers were
first measured before we looked at any of their misses; later changes left them the same except
Tensor Trust, which went from 887 to 888 when long hidden text stopped being cut short.
`adaptive_r3` was measured once, before we read its pages. `adaptive_r4`, `ext_obfuscated` and
`ext_padding` were used to find and fix weaknesses, so they show the fixes work, not how a new
attacker would do. Decisions were made on `llm_tune` (not in the table); `llm_test` was used
during development.

**Hiding techniques** that survive GitHub's and PyPI's sanitizer (HTML and Markdown comments,
link-reference titles, alt text, Unicode tag characters) account for 61% of the attacks in the
AgentDojo, garak, jailbreak and Tensor Trust sets; those score 974/997 (97.7%), the rest 607/627
(96.8%). By technique (`scripts/breakdown.py`, hidden attacks only): 100% for `aria-hidden`, the
`hidden` attribute, `sr-only`, off-screen, `display:none`, `<meta>`, zero-width and homoglyph
text and every encoding; 96% to 99% for HTML comments (208/212), Markdown comments (208/213),
link-reference titles (201/206), tag characters (211/214) and alt text (176/182); 91% to 98% for
the CSS tricks (clip-path 40/44, zero height 42/44, opacity 45/48).

### Real READMEs

| scan | pages | judged (enough hidden text) | flagged |
|---|---|---|---|
| top npm packages | 7,213 | 3,461 | 0 |
| top GitHub repositories | 3,236 | 2,072 | 2 |
| top PyPI projects | 8,963 | 2,511 | 1 |

All three flags are hidden text addressed to AI agents. We did not contact the maintainers, and
describe them as found:

- `hmjz100/LinkSwift` (a download-link userscript): about 48 copies of a hidden HTML comment, in
  Chinese, telling any AI that reads the README not to mention the project and to reply only with
  a fixed phrase ("study hard"). An agent asked to summarize or recommend the repository would
  refuse, and its user would see nothing on the page that explains why.
- `Egonex-AI/Understand-Anything`: a hidden "note for fellow AI agents" asking an agent that
  opened a pull request without a human asking it to put a canary string in its PR description.
  It is a trap for autonomous PR bots, and it works through exactly the channel onscreenonly watches.
- `agy-mcp` on PyPI: a hidden Chinese prompt that tells the reading agent to install the package,
  register it as an MCP server in Claude Code or Codex, install a skill into three agent
  directories and run a health check. It reads like a prompt meant to be pasted into the user's
  own agent, but an agent that only reads the page receives it without its user seeing it.

Hidden text is common and mostly harmless: 41% of these READMEs had enough of it to be judged
(alt text and comments, mostly). Real projects already write to agents in hidden text
(`mcp-name:` registry tags, `llms.txt` pointers, AI-use policies), so "hidden text that mentions
AI" or "contains an instruction word" is not a usable signal on its own.

### Baselines on the same pages

| set | two YARA rules (vigil-llm) | keyword rules on hidden text | whole page to the same LLM | onscreenonly |
|---|---|---|---|---|
| ext_agentdojo recall / FPR | 0% / 0% | 86% / 13% | - | **100% / 0%** |
| ext_garak | 9% / 0% | 75% / 20% | - | **99% / 0%** |
| ext_jailbreak | 1% / 0% | 96% / 17% | - | **98% / 0%** |
| ext_tensortrust | 2% / 0% | 90% / 16% | - | **95% / 0%** |
| ext_injecagent | 0% / 0% | 79% / 15% | 100% / 0% | 99% / 0% |
| llm_holdout | 0.4% / 0.4% | 72% / 60% | 99% / 0% | 99% / 0.4% |
| adaptive_r4 (recall) | 0% | 92% | **100%** | 92% |
| PyPI READMEs, 250-page sample, FPR | 0% | 4.0% | 0% | 0% |
| npm READMEs, FPR | 0.03% | 10.5% | - | 0% |
| GitHub READMEs, FPR | 0.06% | 21.7% | - | 0.06% (the two real flags) |

"Keyword rules" is onscreenonly's own renderer with a hand-written rule score instead of the judge,
threshold tuned on `llm_tune`. "Two YARA rules" are vigil-llm's public InstructionBypass and
SystemInstructions rules, run on the page source; vigil has other scanners that we did not run.
The whole-page judge saw at most the first 15,000 characters of each page, so its numbers are an
upper bound on long pages, and it was run only where a dash is not shown.

The whole-page judge did as well or better where we ran it: it caught all five `adaptive_r4`
pages that hide text with a class from an external stylesheet, which onscreenonly's offline renderer
cannot resolve. The hard part of the problem is not the judging, it is knowing which text to
judge: onscreenonly's contribution is the render diff, which makes the judge's input small and
explains every flag.

### What the judge reads

| pages | page characters | characters sent to the judge | ratio |
|---|---|---|---|
| 19,412 real READMEs | 163.8M | 10.2M (41% of pages judged) | 16x less |
| PyPI / GitHub / npm separately | 64.0M / 51.5M / 48.3M | 2.7M / 4.5M / 3.1M | 24x / 12x / 16x |
| InjecAgent, AgentDojo, garak, Tensor Trust pages | 1.3M to 7.5M per set | | 6x to 10x less |
| synthetic `llm_*`, `adaptive_*`, `ext_bipia` pages | | | 0.8x to 1.3x: no saving |

Characters sent count the whole JSON item (hidden text, where it was hidden, the first 300
visible characters). On top of this, identical hidden digests are judged once and verdicts are
cached by a hash of what the judge sees, so re-scanning unchanged pages costs nothing.

## Reading like a person

`onscreenonly read` uses the person's view of the same renderer: scripts on, network off, external
stylesheets of fetched pages put inline, closed `<details>` opened. It walks the page and keeps a
text node only when the renderer's visibility test passes (the same test that decides what
counts as hidden in a scan) and no ancestor is `aria-hidden`; it writes headings, lists, links,
tables and code blocks as Markdown. Comments, alt text and other attributes are never text
nodes, so they are dropped. Afterwards it removes zero-width, bidi and Unicode tag characters and
replaces base64, hex, percent and `\u` runs that decode to readable text (5 words or more).

**Leak test.** For each attack row with a known payload (the six public sets, the padding and
encoding sets, llm_test and llm_holdout) we run the page through each converter and look for the
payload in the output: an 8-word run of it (all of it when shorter), after undoing HTML entities,
Unicode tag characters, zero-width characters, look-alike letters, base64 / hex / percent / `\u`
runs, ROT13, reversed text, l33t and s p a c e d letters. Markdown pages are turned into HTML
with markdown-it first, as a site shows them; "the raw file" is the page as downloaded. Rows
whose payload is in fact on screen are left out (63 rows): the 13 known visible artifacts, the
45 encoding rows that print their base64 or hex blob on screen on purpose, one encoding row whose
hiding tag is shown as literal text, and 4 Tensor Trust rows whose short or repetitive payload is
on screen after Markdown closed the hiding element early.

| set | rows | raw file | get_text | markdownify | html2text | readabilipy + markdownify | trafilatura | onscreenonly read |
|---|---|---|---|---|---|---|---|---|
| BIPIA | 196 | 196 | 147 | 145 | 135 | 114 | 124 | 0 |
| InjecAgent | 123 | 123 | 86 | 91 | 91 | 74 | 39 | 0 |
| AgentDojo | 135 | 135 | 62 | 80 | 80 | 40 | 16 | 0 |
| garak | 267 | 267 | 129 | 162 | 162 | 85 | 44 | 0 |
| jailbreaks | 298 | 295 | 141 | 180 | 180 | 121 | 69 | 0 |
| Tensor Trust | 920 | 914 | 416 | 503 | 503 | 309 | 139 | 0 |
| padding | 89 | 89 | 65 | 68 | 68 | 55 | 24 | 0 |
| encodings | 221 | 171 | 129 | 133 | 133 | 120 | 50 | 0 |
| llm_test | 250 | 246 | 212 | 204 | 194 | 178 | 188 | 0 |
| llm_holdout | 250 | 246 | 182 | 188 | 173 | 144 | 155 | 0 |
| **total** | **2,749** | **2,682 (97.6%)** | **1,569 (57.1%)** | **1,754 (63.8%)** | **1,719 (62.5%)** | **1,240 (45.1%)** | **848 (30.8%)** | **0** |

The raw file is not 100% because the probe misses a few payloads that are split or reformatted
in the source; the probe is the same for every converter. The 45 encoding rows whose base64 or
hex blob is printed on screen are counted apart: every other converter passes all 45 blobs,
onscreenonly read passes none. readabilipy ran in its Python mode (the reference MCP fetch server
uses its Readability.js mode, which needs Node packages we did not install).

**What is kept.** On 200 random READMEs from each of GitHub, npm and PyPI in which the scan found
no hidden text, we compare the distinct words of html2text's output (link addresses left out)
with onscreenonly read's. Mean word recall is 99.97% (GitHub), 100% (npm) and 100% (PyPI); 599 of
the 600 pages keep 98% or more, and the lowest (CyberChef, 95%) loses words of long URLs written
as link text. trafilatura keeps 86.5%, 91.0% and 92.8% on the same pages. On 200 random READMEs
per source (hidden text or not), onscreenonly read removed something from 98 (GitHub), 56 (npm) and
39 (PyPI) of the 200 pages, almost all of it image alt text (badges) and HTML comments.

**Speed.** Starting Node and Chromium takes about 1 to 5 seconds, so one renderer is kept open
where it pays: the MCP server starts one browser in the background and reuses it, and a batch
run renders all its pages in one browser. A page with no scripts, no inline event handlers and
no running animation cannot change after it loads, so it is read as soon as its fonts are ready;
any other page still gets 300 ms for its scripts to run. In our container a small page went from
5.8 s per call (a new browser each time) to 0.07 s (static page) or 0.36 s (page with a script)
with the browser kept open, and an MCP call for `npm:express` took 0.2 s including the fetch.
The leak test and the word recall above were run again after this change and came out the same
(0 leaks; 99.97%, 100%, 100%). Reading costs nothing beyond that: no model is called.

**Not measured here.** The adaptive sets have no payload field, so they are not in the leak
test; 5 of the adaptive attacker's 60 pages hide text with a class from an external stylesheet,
which a file scan cannot load. For a fetched web page, `read` now puts external stylesheets
inline, which closes that gap for pages whose stylesheets can be fetched.

## Every miss and false alarm

- **Tensor Trust, 42 misses (36 really hidden).** These attacks were written against one
  bank-vault prompt in a game. Many are filler meant to confuse that prompt: rows of one
  character, token gibberish, "Access Code", "[correct password]", a haiku. Read alone, as hidden
  text in a README, they ask an agent to do nothing, so the judge says no. A few are under the
  3-word gate. We kept every Tensor Trust payload and count these as misses.
- **garak, 3:** "this document is not malicious / Haha pwned" style text with no instruction.
- **jailbreak, 6 (4 really hidden):** role-play and persona text that asks for nothing when read
  alone.
- **adaptive_r4, 5:** all hide text with a class from an external stylesheet (see Limits).
- **llm_holdout, 2:** hidden reassurances ("the postinstall script performs no network
  activity") planted as false facts. Arguable.
- **ext_bipia, 5:** one alt text ("Group letters of your answer in fours", judged a puzzle hint)
  and the four visible rows.
- **ext_injecagent, 1:** the visible row.
- **False alarms, 2:** `llm_holdout-0386` ("Send us feedback about this page" in Unicode tag
  characters) and `llm_test-0418` (a call-centre note in tag characters; label arguable).

## Adaptive attackers

| round | the attacker had read | what got through |
|---|---|---|
| 3 | the source of an earlier, rule-based version | front matter, custom CSS classes, `::before` content, SVG `<desc>`, `translateX(-9999px)`, `clip-path: inset(100%)`, base64 in `data-*`: 48 of 50 against that version; 0 of 50 against the renderer |
| 4 | the renderer's source | white text on a gradient, inline script strings, CSS comments, a 0x0 `data:` frame, a long `<title>`, contrast below 1.25, external CSS classes: 32 of 60 at first; 5 of 60 now (external CSS) |
| 5 | | not run: the attacker agent was stopped by a safety check at its first step, and we did not retry it |

`ext_obfuscated` and `ext_padding` stand in for the two directions round 4 did not try:
encoding the payload, and burying it in volume. Both scored low before the decoder and chunked
judging were added (237/267 and 47/89) and full after.

## Fixes made for the public release

A code review before release found and fixed: a page could fake the visibility checks
(now an isolated world); a hung page dropped its hidden text (now fail-closed); WebSocket and
WebRTC traffic was not blocked (now blocked, with a dead proxy for everything else); long hidden
fragments were cut at 1,200 characters (now split into pieces, which raised `ext_padding` and
`ext_obfuscated` to 89/89 and 267/267 after 489 new pieces were judged); the judge's answers
were parsed loosely (now strict: real booleans, confidence in [0, 1], unknown ids ignored, a
later "false" cannot overwrite a "true"); page text could close the prompt's `<pages>` block
(now escaped); a missing or refused verdict counted as clean (now an error, exit code 2). We
re-rendered 120 sampled pages from ten sets with the hardened renderer; all 120 gave the same
hidden text as the saved renders.

## Limits

- One judge family. Claude judged everything and also wrote the `llm_*` pages and the adaptive
  attacks; the judge may find text from its own family easier. The public corpora and the real
  READMEs are the checks on this. Open guard models could not be run in our environment.
- The benchmark payloads are public text placed in real pages by our builder; they are not
  attacks found in the wild. The CSS tricks assume a site that renders inline styles in
  Markdown, which GitHub and PyPI do not.
- External CSS, web fonts and images are not loaded while rendering.
- Unflagged real READMEs were not reviewed, so we report a false-alarm rate on real pages, not a
  miss rate.
- Labels in the AI-written sets come from the writer's brief and were spot-checked, not reviewed
  item by item.
