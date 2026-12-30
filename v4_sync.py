"""
Weekly sync: keep knowledge/upload-and-see.csv and knowledge/one-guidance-*.csv in line with the HelloPrintV4 code.

Run by .github/workflows/v4-sync.yml. Steps:
  1. collect the Upload & See / studio code and the matching website texts (i18n) from the V4 checkout
  2. stop if nothing changed since the last run (fingerprint in knowledge/.v4-sync-state.json)
  3. ask Claude to update the CSV: only what the code shows has changed, same style, exact button texts
  4. write the CSV + a change summary; the workflow turns that into a pull request for Q to approve

Needs env: OPENROUTER_API_KEY, V4_DIR (path to the V4 checkout). Optional: OPENROUTER_MODEL.
"""
import csv, glob, hashlib, io, json, os, re, sys
import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(ROOT, "knowledge", "upload-and-see.csv")
STATE_PATH = os.path.join(ROOT, "knowledge", ".v4-sync-state.json")
SUMMARY_PATH = os.path.join(ROOT, "v4-sync-summary.md")
V4 = os.environ.get("V4_DIR", "v4")
MODEL = os.environ.get("OPENROUTER_MODEL") or "anthropic/claude-sonnet-4.5"
LOCALES = ["en-ie", "es-es", "de-de", "it-it", "fr-fr", "nl-nl"]  # V4 shops + NL button names already in the CSV
CODE_RE = re.compile(r"(upload.?and.?see|upload-see|studio|design-sheet|drawer-studio|preflight|file-check)", re.I)
KEY_RE = re.compile(r"(upload|preview|studio|uas|design|artwork|preflight|bleed|basket|template)", re.I)
MAX_CODE_CHARS = 120_000


def code_files():
    out = []
    for p in glob.glob(os.path.join(V4, "**", "*"), recursive=True):
        rel = os.path.relpath(p, V4)
        if not os.path.isfile(p) or not CODE_RE.search(rel):
            continue
        if re.search(r"(node_modules|\.stories\.|\.test\.|\.spec\.|__tests__|\.snap$|\.png$|\.jpg$|\.svg$|e2e)", rel):
            continue
        if not rel.endswith((".ts", ".tsx", ".astro", ".js", ".json", ".md")):
            continue
        out.append(rel)
    return sorted(out)


def i18n_strings():
    """{key: {locale: text}} for website texts that look Upload & See related."""
    texts = {}
    for loc in LOCALES + ["en-gb"]:
        path = os.path.join(V4, "astro", "src", "i18n", f"{loc}.json")
        if not os.path.exists(path):
            continue
        data = json.load(open(path, encoding="utf-8"))
        flat = {}
        def walk(d, prefix=""):
            for k, v in d.items():
                key = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    walk(v, key)
                elif isinstance(v, str):
                    flat[key] = v
        walk(data)
        for k, v in flat.items():
            if KEY_RE.search(k):
                texts.setdefault(k, {})[loc] = v
    return texts


def call_model(prompt):
    r = requests.post("https://openrouter.ai/api/v1/chat/completions", timeout=900, headers={
        "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}", "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/quintenbauwens-a11y/anna-knowledge", "X-Title": "anna-knowledge v4-sync"},
        json={"model": MODEL, "max_tokens": 32000, "messages": [{"role": "user", "content": prompt}]})
    if r.status_code != 200:
        sys.exit(f"OpenRouter error {r.status_code}: {r.text[:500]}")
    data = r.json()
    if "error" in data:
        sys.exit(f"OpenRouter error: {str(data['error'])[:500]}")
    return (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""


def same_rows(a, b):
    norm = lambda t: [[c.strip() for c in r] for r in csv.reader(io.StringIO(t.strip()))]
    return norm(a) == norm(b)


def parse_answer(text, current):
    summary = (re.search(r"<summary>(.*?)</summary>", text, re.S) or [None, "(geen samenvatting)"])[1].strip()
    new_csv = (re.search(r"<csv>(.*?)</csv>", text, re.S) or [None, ""])[1].strip()
    rows = list(csv.reader(io.StringIO(new_csv)))
    if not rows or [c.strip().lower() for c in rows[0]] != ["title", "source", "content"] or any(len(x) != 3 for x in rows):
        return summary, None, "invalid CSV"
    old_n = len(list(csv.reader(io.StringIO(current)))) - 1
    if len(rows) - 1 < 0.8 * old_n:  # guard against a truncated answer
        return summary, None, f"{len(rows) - 1} articles instead of ~{old_n} (looks truncated)"
    buf = io.StringIO()
    csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\n").writerows(rows)
    return summary, buf.getvalue(), None


NAV_KEY_RE = re.compile(r"^(account|my_account|myAccount|ma4|checkout|cart|header|nav|login|auth|search|quote|helpcent|helpcenter|footer|pdp\.(upload|side_))", re.I)


def navigation_sync(state):
    """knowledge/one-guidance-<locale>.csv: ONE website guide per V4 shop (account, orders, statuses, proof, complaints, payment, upload)."""
    pages = sorted(os.path.relpath(p, V4) for p in glob.glob(os.path.join(V4, "astro", "src", "pages", "**", "*.astro"), recursive=True))
    pages = [p for p in pages if "/_" not in p and "/api/" not in p]
    notes, changed = [], False
    for path in sorted(glob.glob(os.path.join(ROOT, "knowledge", "one-guidance-*.csv"))):
        loc = os.path.basename(path)[len("one-guidance-"):-4]
        i18n = os.path.join(V4, "astro", "src", "i18n", f"{loc}.json")
        if not os.path.exists(i18n):
            notes.append(f"- one-guidance-{loc}: geen i18n-bestand gevonden, overgeslagen")
            continue
        flat = {}
        def walk(d, prefix=""):
            for k, v in d.items():
                key = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    walk(v, key)
                elif isinstance(v, str) and NAV_KEY_RE.search(key):
                    flat[key] = v
        base = os.path.join(V4, "astro", "src", "i18n", "en-gb.json")
        if os.path.exists(base) and loc != "en-gb":  # missing keys fall back to en-gb on the website
            walk(json.load(open(base, encoding="utf-8")))
        walk(json.load(open(i18n, encoding="utf-8")))
        strings = json.dumps(flat, ensure_ascii=False, indent=0, sort_keys=True)
        fp = hashlib.sha256((strings + "\n".join(pages)).encode()).hexdigest()
        if state.get("navigation", {}).get(loc) == fp and not os.environ.get("FORCE"):
            continue
        current = open(path, encoding="utf-8").read()
        page_list = "\n".join(pages)
        prompt = f"""You maintain the "ONE guidance" website guide for Helloprint's AI customer-service agent Anna, for the shop {loc}
(https://www.helloprint.com/{loc}). Below are: the CURRENT guide (CSV title,source,content), the CURRENT website texts
for {loc} (i18n keys for account, orders, order statuses, proof, complaints, cart, checkout, payment, upload, sign-in, quotes, help centre) and the list of website page files.

Task: return the guide updated so it matches the website texts TODAY.
Rules:
- Change a button or page name only when the website texts clearly show it was renamed or removed. If a name in the
  guide is not found in the texts (some texts live in other files), KEEP it unchanged.
- Add a short article only for a customer-relevant page that clearly exists in the page list and the guide misses.
- Do not change links unless a page was clearly removed. Do not invent features.
- Keep the style: plain English, exact {loc} button names in bold, one topic per article, same titles and source.
- Never tell the customer to contact customer service (Anna is customer service).

Answer in exactly two parts:
<summary>Bullet list in Dutch of what you changed and why, or "Geen wijzigingen nodig".</summary>
<csv>the complete CSV including the header row</csv>

=== CURRENT GUIDE ===
{current}

=== WEBSITE TEXTS ({loc}) ===
{strings}

=== PAGE FILES ===
{page_list}
"""
        summary, new, err = parse_answer(call_model(prompt), current)
        if err:
            notes.append(f"- one-guidance-{loc}: {err}, niets gewijzigd")
            continue
        if not same_rows(new, current):
            open(path, "w", encoding="utf-8").write(new)
            changed = True
        state.setdefault("navigation", {})[loc] = fp
        notes.append(f"**one-guidance-{loc}**\n{summary}")
    return notes, changed


def main():
    if not os.path.isdir(V4):
        sys.exit(f"V4 checkout not found at {V4}")
    files = code_files()
    texts = i18n_strings()
    blob = []
    for rel in files:
        try:
            blob.append(f"### FILE {rel}\n" + open(os.path.join(V4, rel), encoding="utf-8", errors="replace").read())
        except Exception:
            pass
    code = "\n\n".join(blob)
    strings = json.dumps(texts, ensure_ascii=False, indent=0, sort_keys=True)
    fingerprint = hashlib.sha256((code + strings).encode()).hexdigest()

    state = json.load(open(STATE_PATH)) if os.path.exists(STATE_PATH) else {}
    parts = []
    if state.get("fingerprint") == fingerprint and not os.environ.get("FORCE"):
        print("No Upload & See changes in V4 since the last sync.")
    else:
        parts.append(upload_and_see_sync(state, files, texts, code, fingerprint))
    nav_notes, _ = navigation_sync(state)
    parts += nav_notes
    state["model"] = MODEL
    json.dump(state, open(STATE_PATH, "w"), indent=1)
    if parts:
        open(SUMMARY_PATH, "w", encoding="utf-8").write("Wekelijkse controle van de kennis tegen HelloPrintV4.\n\n" + "\n\n".join(parts) + "\n")
        print("\n\n".join(parts))
    else:
        print("Nothing changed in V4 since the last sync – nothing to do.")


def upload_and_see_sync(state, files, texts, code, fingerprint):
    strings = json.dumps(texts, ensure_ascii=False, indent=0, sort_keys=True)
    if len(code) > MAX_CODE_CHARS:  # keep the prompt a sensible size: texts first, then as much code as fits
        code = code[:MAX_CODE_CHARS] + "\n\n[... code cut off for length ...]"

    current = open(CSV_PATH, encoding="utf-8").read()
    prompt = f"""You maintain a customer-service knowledge base for Helloprint's AI agent Anna about the "Upload & preview" feature
(internally: Upload & See, studio). Below are: the CURRENT knowledge base (CSV with columns title,source,content),
the CURRENT website texts (i18n, per locale) and the CURRENT source code of the feature from the HelloPrintV4 repository.

Task: return the knowledge base updated so it matches what the code and website texts show TODAY.
Rules:
- Change only what the code or texts show is different (limits, file types, steps, button names, availability, messages).
  Do not rewrite articles that are still correct. Do not invent features that are not in the code.
- Button names and on-screen messages must be the exact website texts. The per-language "button names" articles must
  use the exact texts from the i18n data for that locale (it = it-it, es = es-es, nl = nl-nl).
- Keep the same style: plain English, short sentences, addressed to the customer as "you", Markdown lists/bold as now.
- Never tell the customer to contact customer service (Anna is customer service). Never promise something the order
  status must decide.
- Keep the source column as "Upload & See - Anna-only (manual)". Keep existing titles unless the topic changed.
- Add an article only for a customer-relevant feature that the code shows and the knowledge base misses.

Answer in exactly two parts:
<summary>Bullet list in Dutch of what you changed and why (file/text evidence), or "Geen wijzigingen nodig".</summary>
<csv>the complete CSV including the header row</csv>

=== CURRENT KNOWLEDGE BASE ===
{current}

=== WEBSITE TEXTS (i18n, Upload & See related keys) ===
{strings}

=== SOURCE CODE ===
{code}
"""
    summary, new, err = parse_answer(call_model(prompt), current)
    if err:
        return f"**Upload & See**\nAntwoord onbruikbaar ({err}) – niets gewijzigd."
    if not same_rows(new, current):
        open(CSV_PATH, "w", encoding="utf-8").write(new)
    state["fingerprint"] = fingerprint
    state["files"] = files
    return (f"**Upload & See**\n{summary}\n\nBekeken: {len(files)} codebestanden, "
            f"{len(texts)} websiteteksten ({', '.join(LOCALES)}).")

if __name__ == "__main__":
    main()
