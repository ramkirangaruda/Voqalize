"""Builds the native-speaker wording review sheet (wording-review.xlsx) from the code.

    cd backend && PLACES_ONLINE=0 python ../docs/wording-review/make_sheet.py

It plays a test conversation through the co-pilot in English, Hindi, Tamil and Kannada
(text mode, the same code the voice call runs), collects every sentence pattern from
app/copilot.py, the word lists and the screen buttons, and writes one review tab per
language. Needs openpyxl (pip install openpyxl). Run it again after wording changes.
"""
import os, sys, json, tempfile
os.environ.setdefault("PLACES_ONLINE", "0")  # keep the test conversation offline and repeatable
os.environ.setdefault("ROADS_FILE", "demo")  # the sheet lists the demo map's places; real roads have no KUN, MAN...
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TMP = tempfile.mkdtemp()
OUT_XLSX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wording-review.xlsx")

# ── 1. test conversation ──
import json, sys
sys.path.insert(0, os.path.join(ROOT, "backend"))
from app.copilot import CoPilot
from app.store import Store

def drive(s, sec):
    for _ in range(int(sec / 0.5)):
        s.tick(0.5)

def run(L):
    out = []
    s = Store()
    def say(cp, who, text, scene):
        r = cp.handle(text, heard_lang=L)
        out.append(dict(scene=scene, who=who, said=text, intent=r.intent, lang=r.lang, reply=r.text))
        return r
    def sensor(cp, who, ev, scene):
        r = cp.handle("[sensor] " + ev)
        if r.text:
            out.append(dict(scene=scene, who=who, said="[" + ev.split()[0] + "]", intent=r.intent, lang=r.lang, reply=r.text))
        return r
    def alerts(tid, cp, who, scene, seen):
        for a in s.trucks[tid].alerts:
            if a.seq in seen: continue
            seen.add(a.seq)
            sensor(cp, who, f"alert {a.seq}", scene + f" ({a.type})")
    t2 = CoPilot(s, "driver", "T2", L); t3 = CoPilot(s, "driver", "T3", L); t1 = CoPilot(s, "driver", "T1", L)
    for cp, who in ((t2, "T2"),):
        g = cp.greet(); out.append(dict(scene="1 Greeting", who=who, said="(call opens)", intent=g.intent, lang=g.lang, reply=g.text))
    sc = "2 Small talk"
    for x in ["hello", "can you hear me", "who are you", "how are you", "tell me the weather", "I am feeling sleepy", "thank you", "where am I", "help"]:
        say(t2, "T2", x, sc)
    say(t2, "T2", "blorf wizzle", sc); say(t2, "T2", "blorf wizzle", sc)
    sc = "3 Trip start"
    say(t2, "T2", "start the trip", sc)
    say(t1, "T1", "start the trip", sc)
    drive(s, 50)
    say(t3, "T3", "start the trip", sc)
    drive(s, 15)
    sc = "4 On the road"
    for x in ["what is ahead", "how far is it", "what has been reported on my route", "any police checks reported?", "stop", "continue"]:
        say(t2, "T2", x, sc)
    sc = "5 Hazard report"
    say(t2, "T2", "low bridge here", sc)
    say(t2, "T2", "3.5 metres", sc)
    say(t2, "T2", "yes", sc)
    say(t2, "T2", "police check here", sc)
    say(t2, "T2", "no", sc)
    say(t2, "T2", "weight limit 20 tonnes here", sc)
    say(t2, "T2", "yes", sc)
    seen = {k: set() for k in ("T1", "T2", "T3")}
    sc = "6 Alerts and reroutes"
    drive(s, 1)
    alerts("T3", t3, "T3", sc, seen["T3"])
    sensor(t2, "T2", "lane_drift left", sc)
    sensor(t2, "T2", "lane_drift right", sc)
    say(t2, "T2", "why", sc)
    say(t3, "T3", "another route", sc)
    for _ in range(60):
        drive(s, 5)
        for tid, cp in (("T1", t1), ("T2", t2), ("T3", t3)):
            before = len(out)
            alerts(tid, cp, tid, sc, seen[tid])
            if any(o["intent"] == "approach" for o in out[before:]) and cp.last_approach:
                say(cp, tid, "it is still there", "7 Still there / gone")
    sc = "8 Destination change"
    say(t2, "T2", "take me to Dwarka", sc)
    say(t2, "T2", "take me to Jaipur", sc)
    say(t2, "T2", "take me to Gurugram", sc)
    sc = "9 Language switch"
    t9 = CoPilot(Store(), "driver", "T2", L)
    r = t9.handle("speak in " + {"en": "english", "hi": "hindi", "ta": "tamil", "kn": "kannada"}[L])
    out.append(dict(scene=sc, who="T2", said="speak in <language>", intent=r.intent, lang=r.lang, reply=r.text))
    sc = "11 Fleet desk"
    m = CoPilot(s, "manager", "T2", L)
    g = m.greet(); out.append(dict(scene=sc, who="Manager", said="(call opens)", intent=g.intent, lang=g.lang, reply=g.text))
    for x in ["give me today's summary", "which trucks had warnings", "how much diesel did we spend", "total distance this week", "what have drivers reported", "where is Murugan", "where are all trucks", "tell me about T1", "show all"]:
        r = m.handle(x, heard_lang=L); out.append(dict(scene=sc, who="Manager", said=x, intent=r.intent, lang=r.lang, reply=r.text))
    return out

res = {L: run(L) for L in ("en", "hi", "ta", "kn")}
json.dump(res, open(os.path.join(TMP, "transcripts.json"), "w"), ensure_ascii=False, indent=1)

# ── 2. sentence patterns ──
import ast, json, re, sys, collections
SRC = os.path.join(ROOT, "backend", "app", "copilot.py")
src = open(SRC, encoding="utf-8").read()
tree = ast.parse(src)
ph = collections.Counter()
def render(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.JoinedStr):
        out = ""
        for v in n.values:
            if isinstance(v, ast.Constant): out += v.value
            else:
                e = ast.unparse(v.value); ph[e] += 1; out += "{" + e + "}"
        return out
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return render(n.left) + render(n.right)
    if isinstance(n, ast.IfExp):
        return "⟨" + render(n.body) + " ‖ " + render(n.orelse) + "⟩"
    e = ast.unparse(n); ph[e] += 1
    return "{" + e + "}"
rows = []
class V(ast.NodeVisitor):
    fn = []
    def visit_FunctionDef(self, node):
        self.fn.append(node.name); self.generic_visit(node); self.fn.pop()
    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "_t":
            a = node.args
            r = dict(line=node.lineno, func=self.fn[-1] if self.fn else "", en=render(a[1]), hi=render(a[2]), ta=render(a[3]), kn=render(a[4]) if len(a) > 4 else None)
            rows.append(r)
        self.generic_visit(node)
V().visit(tree)
json.dump(rows, open(os.path.join(TMP, "templates.json"), "w"), ensure_ascii=False, indent=1)

# ── 3. workbook ──
import json, re, sys
sys.path.insert(0, os.path.join(ROOT, "backend"))
from app import copilot as C, places as P
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

OUT = OUT_XLSX
T = json.load(open(os.path.join(TMP, "transcripts.json")))
TPL = json.load(open(os.path.join(TMP, "templates.json")))
LN = {"hi": "Hindi", "ta": "Tamil", "kn": "Kannada"}
SCRIPT = {"hi": re.compile(r"[\u0900-\u097F]"), "ta": re.compile(r"[\u0B80-\u0BFF]"), "kn": re.compile(r"[\u0C80-\u0CFF]")}

def friendly(s):
    if s is None: return ""
    reps = [
        (r"\{self\._(hi|ta|kn)_name\(first\)\}|\{first\}|\{name\}", "{driver name}"),
        (r"\{self\._dest_name\(L\)\}|\{dest\}", "{destination}"),
        (r"\{self\._pending_label\(L\)(\.capitalize\(\))?\}|\{label\([^}]*\)(\.capitalize\(\))?\}|\{lbl\}", "{hazard}"),
        (r"\{self\._age\([^}]*\)\}", "{how long ago}"),
        (r"\{num\(round\(\w+\), L\)\}", "{number}"),
        (r"\{num\([^}]*\)\}", "{number}"),
        (r"\{rd\}", "{road}"), (r"\{via\}", "{roads}"), (r"\{who\}", "{who reported}"),
        (r"\{where\}", "{place}"), (r"\{dist\}", "{distance}"), (r"\{mins\}", "{minutes}"),
        (r"\{side_l\}", "{left/right}"), (r"\{window\}", "{time window}"),
        (r"\{'s' if [^}]*\}", "(s)"),
        (r"\{', '\.join\(parts\)\}", "{list}"),
    ]
    for a, b in reps: s = re.sub(a, b, s)
    s = re.sub(r"\{'([^']*)' if [^}]* else '([^']*)'\}", r"{\1 / \2}", s)
    s = re.sub(r"\{(round\()?(t|p|top)\['(\w+)'\]\)?\}", r"{\3}", s)
    return s.replace("⟨", "[").replace(" ‖ ", " | otherwise: ").replace("⟩", "]")

F = "Arial"
H = Font(name=F, bold=True, color="FFFFFF"); HF = PatternFill("solid", fgColor="1F4E79")
SEC = Font(name=F, bold=True, size=12, color="1F4E79"); SECF = PatternFill("solid", fgColor="DDEBF7")
INP = PatternFill("solid", fgColor="FFF2CC")  # reviewer fills these
EX = Font(name=F, italic=True, color="7F7F7F")
N = Font(name=F); B = Font(name=F, bold=True)
WR = Alignment(wrap_text=True, vertical="top")
thin = Side(style="thin", color="D9D9D9"); BOX = Border(left=thin, right=thin, top=thin, bottom=thin)

wb = Workbook()
# ── Start here ──
ws = wb.active; ws.title = "Start here"
lines = [
    ("Highway Saathi: wording review for Hindi, Tamil and Kannada", SEC),
    ("", N),
    ("What this is", B),
    ("Highway Saathi is a voice co-pilot for truck drivers. It speaks short lines out loud while the driver is driving: warnings about low bridges, weight limits and police checks, trip updates, and replies to questions. Every line below was written by a non-native speaker and has not been checked. We need a native speaker to tell us what sounds wrong, stiff or bookish to a truck driver.", N),
    ("", N),
    ("Who should review", B),
    ("One native speaker per language. Ideally someone who talks with drivers, mechanics or transport staff, because the goal is everyday spoken language on the highway, not textbook language. Open only your language's tab: 'Hindi review', 'Tamil review' or 'Kannada review'.", N),
    ("", N),
    ("How to fill it in (about 45 to 60 minutes)", B),
    ("1. Read each line in the 'Current line' column out loud, the way a phone voice would say it to a driver in a noisy cab.", N),
    ("2. In the yellow 'Verdict' column pick: OK / Small fix / Rewrite / Wrong meaning.", N),
    ("3. If it is not OK, write the line the way you would say it in the yellow 'Better wording' column. Keep it short: the driver hears it once, while driving.", N),
    ("4. Use 'Notes' for anything else: a word drivers would not know, a word that is too formal, a name said wrongly, or a better local word.", N),
    ("5. Yellow cells are the only cells to edit. Grey italic rows marked EXAMPLE show the expected format; leave them.", N),
    ("", N),
    ("What the parts of each tab are", B),
    ("Part A. A real conversation: the exact lines the app said during a test trip, in order. Start here; it is the fastest way to hear the voice in context.", N),
    ("Part B. Every sentence pattern: the same lines as templates. Text in {curly brackets} is filled in by the app, for example {number}, {road}, {place}, {destination}, {driver name}, {hazard}. Keep the brackets in your better wording; you may move them. [square brackets with 'otherwise'] mark a part said only in some cases.", N),
    ("Part C. Words and names: hazard names, road names and place names. If a name is in English letters, please write how it should be spelt in your script so the voice says it correctly.", N),
    ("Part D. What drivers say: the words the app listens for. Add the ways real drivers would say the same thing (slang, short forms, mixed English) in 'Other ways drivers say it'.", N),
    ("Part E. Buttons on the screen.", N),
    ("", N),
    ("Things to keep in mind", B),
    ("Numbers are written as words (for example साढ़े तीन, மூன்றரை, ಮೂರೂವರೆ) so the voice reads them naturally. Check that the number words are the ones people actually say.", N),
    ("Respect level: the co-pilot speaks politely but not formally, like a helpful colleague. Hindi uses आप; tell us if Tamil or Kannada should be more or less formal.", N),
    ("English words that drivers really use (route, police checking, toll, flyover, underpass) are fine and often better than a pure-language word. Tell us which ones to switch.", N),
    ("", N),
    ("After the review", B),
    ("Send the file back. The team copies 'Better wording' into the app's phrase tables (backend/app/copilot.py, at the line in 'Code ref') and re-runs the tests. The sheet was generated from the code on " + __import__("datetime").date.today().strftime("%d %b %Y") + ".", N),
    ("", N),
    ("Legend", B),
]
for i, (t, f) in enumerate(lines, 1):
    c = ws.cell(i, 1, t); c.font = f; c.alignment = Alignment(wrap_text=True, vertical="top")
r = len(lines) + 1
ws.cell(r, 1, "Yellow cell: fill this in").fill = INP; ws.cell(r, 1).font = N
ws.cell(r + 1, 1, "EXAMPLE row: shows the expected format, do not edit").font = EX
ws.column_dimensions["A"].width = 120

VERDICT = '"OK,Small fix,Rewrite,Wrong meaning"'

def header(ws, row, cols):
    for j, (name, w) in enumerate(cols, 1):
        c = ws.cell(row, j, name); c.font = H; c.fill = HF; c.alignment = WR; c.border = BOX
        ws.column_dimensions[get_column_letter(j)].width = w

def section(ws, row, text, ncol):
    ws.cell(row, 1, text).font = SEC
    for j in range(1, ncol + 1): ws.cell(row, j).fill = SECF
    return row + 1

def put(ws, row, vals, inputs=(), ex=False):
    for j, v in enumerate(vals, 1):
        c = ws.cell(row, j, v); c.alignment = WR; c.border = BOX
        c.font = EX if ex else N
        if j in inputs and not ex: c.fill = INP

COLS = [("ID", 8), ("Situation", 22), ("English meaning", 45), ("Current line", 55), ("Verdict", 13), ("Better wording", 50), ("Notes", 35), ("Code ref", 16)]
NC = len(COLS)
issues = []
SEEN_MIX = set()
for L, name in LN.items():
    ws = wb.create_sheet(f"{name} review")
    dv = DataValidation(type="list", formula1=VERDICT, allow_blank=True); ws.add_data_validation(dv)
    header(ws, 1, COLS); ws.freeze_panes = "D2"
    r = 2
    ex_line = {"hi": "आगे पाबंदी है: रोहतक रोड पर साढ़े तीन मीटर का नीचा पुल।", "ta": "முன்னால் கட்டுப்பாடு: ரோதக் ரோடு இல் மூன்றரை மீட்டர் தாழ்வான பாலம்.", "kn": "ಮುಂದೆ ನಿರ್ಬಂಧ ಇದೆ: ರಿಂಗ್ ರೋಡ್ ನಲ್ಲಿ ಮೂರೂವರೆ ಮೀಟರ್ ಕೆಳ ಸೇತುವೆ."}[L]
    ex_fix = {"hi": "आगे रोहतक रोड पर नीचा पुल है, साढ़े तीन मीटर।", "ta": "முன்னால் ரோதக் ரோட்டில் மூன்றரை மீட்டர் தாழ்வான பாலம் இருக்கு.", "kn": "ಮುಂದೆ ರಿಂಗ್ ರೋಡ್‌ನಲ್ಲಿ ಮೂರೂವರೆ ಮೀಟರ್ ಎತ್ತರದ ಕೆಳ ಸೇತುವೆ ಇದೆ."}[L]
    put(ws, r, ["EXAMPLE", "Alert", "Restriction ahead: a 3.5 metre low bridge on Rohtak Road.", ex_line, "Small fix", ex_fix, "Say the road first, it is what the driver listens for.", ""], ex=True); r += 1

    r = section(ws, r, "Part A. A real conversation (what the app actually said in a test trip)", NC)
    seen = set(); n = 0
    for e, l in zip(T["en"], T[L]):
        key = (e["intent"], l["reply"])
        if not l["reply"] or key in seen: continue
        seen.add(key); n += 1
        who = {"Manager": "Fleet manager"}.get(e["who"], f"Driver, truck {e['who']}")
        scene = e["scene"].split(" ", 1)[1]
        if e["said"].startswith("["):
            what = scene.split("(")[-1].rstrip(")") if "(" in scene else e["said"].strip("[]").replace("_", " ")
            sit = f"Spoken without being asked ({what}), to {who[0].lower() + who[1:]}"
        else:
            sit = f"{scene}. {who} said: {e['said']}"
        put(ws, r, [f"A{n}", sit, e["reply"], l["reply"], None, None, None, f"intent: {e['intent']}"], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1
        lat = re.findall(r"[A-Za-z][A-Za-z\-\. ]*[A-Za-z]", l["reply"])
        if lat: issues.append((name, f"A{n}", "English name left in Latin letters: " + ", ".join(dict.fromkeys(lat)), l["reply"]))

    r = section(ws, r, "Part B. Every sentence pattern ({...} is filled in by the app)", NC)
    i = 0
    for t in TPL:
        if len(t["en"].strip(" .")) < 2: continue
        i += 1
        put(ws, r, [f"B{i}", t["func"].strip("_").replace("_", " "), friendly(t["en"]), friendly(t[L]), None, None, None, f"copilot.py:{t['line']}"], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1

    r = section(ws, r, "Part C. Words and names (write the spelling in your script where it is in English letters)", NC)
    k = 0
    def word(sit, en, cur, ref):
        global r, k
        k += 1
        put(ws, r, [f"C{k}", sit, en, cur or "(none yet: falls back to English)", None, None, None, ref], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1
    for kind, d in C.KIND_LABEL.items(): word("Hazard name", d["en"], d.get(L), "KIND_LABEL")
    for rd, d in C.ROAD_SPOKEN.items(): word("Road name", rd, d.get(L), "ROAD_SPOKEN")
    for key, d in C.PLACE_SPOKEN.items(): word("Place on the demo map", C.NODES[key].name, d.get(L), "PLACE_SPOKEN")
    for p in P.GAZETTEER: word("Destination" + (f" ({p.detail})" if p.detail else ""), p.name, p.names.get(L), "places.py GAZETTEER")

    r = section(ws, r, "Part D. What drivers say (the app listens for these words; add other ways people say it)", NC)
    groups = [(f"Command: {k}", v) for k, v in C.W.items()] + [(f"Small talk: {k}", v) for k, v in C.SMALL.items()]
    groups += [(f"Hazard: {k}", v) for k, v in C.HAZARD_WORDS] + [("Asking what was reported", C.REPORTED_WORDS), ("Hazard still there", C.STILL_THERE), ("Hazard gone", C.GONE), ("Question words", C.QUESTION_WORDS)]
    groups += [(f"Switch language to {k}", v) for k, v in C.LANG_SWITCH.items()]
    m = 0
    for g, words in groups:
        mine = [w for w in words if SCRIPT[L].search(w)]
        other = [w for w in words if not re.search(r"[A-Za-z]", w) and not SCRIPT[L].search(w) and any(SCRIPT[x].search(w) for x in SCRIPT)]
        mixed = [w for w in mine if any(SCRIPT[x].search(w) for x in SCRIPT if x != L)]
        for w in mixed:
            if w in SEEN_MIX: continue
            SEEN_MIX.add(w); issues.append((name, g, "Listening word mixes Tamil and Devanagari letters, so it can never match what a driver says", w))
        eng = [w for w in words if re.search(r"[A-Za-z]", w)][:6]
        m += 1
        put(ws, r, [f"D{m}", g, ", ".join(eng), " · ".join(mine) or "(nothing in this language yet)", None, None, None, "copilot.py word lists"], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1
    r = section(ws, r, "Part E. Buttons on the screen", NC)
    q = 0
    js = open(os.path.join(ROOT, "frontend", "static", "driver.js"), encoding="utf-8").read()
    fl = open(os.path.join(ROOT, "frontend", "static", "fleet.js"), encoding="utf-8").read()
    def arr(src, lang):
        mm = re.search(rf"^\s*{lang}: \[(.*?)\],?$", src, re.M)
        return re.findall(r'"([^"]*)"', mm.group(1)) if mm else []
    for en, cur in zip(arr(js, "en"), arr(js, L)):
        q += 1; put(ws, r, [f"E{q}", "Driver button", en, cur, None, None, None, "driver.js CHIPS"], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1
    for mm in re.finditer(r'\["(\w+)", "([^"]+)", \{ en: "([^"]+)", hi: "([^"]+)", ta: "([^"]+)", kn: "([^"]+)" \}\]', js):
        cur = {"hi": mm.group(4), "ta": mm.group(5), "kn": mm.group(6)}[L]
        q += 1; put(ws, r, [f"E{q}", "Quick-report button (sent as if spoken)", mm.group(3), cur, None, None, None, "driver.js REPORTS"], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1
    for en, cur in zip(arr(fl, "en"), arr(fl, L)):
        q += 1; put(ws, r, [f"E{q}", "Fleet desk button", en, cur, None, None, None, "fleet.js"], inputs=(5, 6, 7)); dv.add(ws.cell(r, 5)); r += 1
    ws.auto_filter.ref = f"A1:{get_column_letter(NC)}{r-1}"

# ── Found by the generator ──
ws = wb.create_sheet("Found automatically")
header(ws, 1, [("Language", 12), ("Where", 14), ("Problem", 55), ("Text", 90)])
manual = [
    ("Kannada", "Part A", "Kannada case endings written as a separate word after a name, e.g. 'ಮಾನೇಸರ್ ಗೆ', 'ಜೈಪುರ ಗೆ', 'UER-II ನಲ್ಲಿ'. Native review should confirm the joined form (ಮಾನೇಸರ್‌ಗೆ).", "how far, destination and reroute lines"),
    ("Tamil", "Part B", "Tamil locative written apart after a road name: '{road} இல்'. Check whether '{road}-ல' / 'ரோட்டில்' reads better aloud.", "alert and reroute lines"),
    ("English", "A (reported)", "Sentence after a full stop starts in lower case: '2 reports on your route. low bridge 4 metres…'", "reported-on-route reply"),
    ("All", "A (fleet reports)", "Fleet desk says 'weight limit 20' with no unit (tonnes).", "fleet manager: what have drivers reported"),
]
rr = 2
for row in manual + issues:
    for j, v in enumerate(row, 1):
        c = ws.cell(rr, j, v); c.font = N; c.alignment = WR; c.border = BOX
    rr += 1
ws.freeze_panes = "A2"
wb.save(OUT)
print("saved", OUT, "issues", len(issues))
