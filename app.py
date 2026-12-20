import os, re, json, sqlite3, uuid, itertools
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, render_template_string, request, redirect, url_for, flash, send_file, jsonify, session, abort
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

BASE=os.path.dirname(os.path.abspath(__file__))
UPLOAD=os.path.join(BASE,"uploads")
os.makedirs(UPLOAD,exist_ok=True)
DB=os.environ.get("DATABASE_PATH",os.path.join(BASE,"proofpack.db"))
ALLOWED={"pdf","png","jpg","jpeg","txt"}

TEMPLATE_CANDIDATES = [
    os.path.join(BASE, "templates"),
    os.path.join(BASE, "proofpack_updated", "templates"),
]
TEMPLATE_DIR = next(
    (folder for folder in TEMPLATE_CANDIDATES if os.path.isdir(folder)),
    os.path.join(BASE, "templates")
)
STATIC_CANDIDATES = [
    os.path.join(BASE, "static"),
    os.path.join(BASE, "proofpack_updated", "static"),
]
STATIC_DIR = next(
    (folder for folder in STATIC_CANDIDATES if os.path.isdir(folder)),
    os.path.join(BASE, "static")
)
app=Flask(__name__, template_folder=TEMPLATE_DIR, static_folder=STATIC_DIR)
app.secret_key=os.environ.get("SECRET_KEY") or "development-only-change-this-secret"
app.config.update(MAX_CONTENT_LENGTH=15*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE","1") == "1", PERMANENT_SESSION_LIFETIME=timedelta(days=7))

DEFAULT_RULES=[
 {"key":"marks","label":"Minimum marks","operator":">=","value":60,"unit":"%","evidence":["marksheet","result"]},
 {"key":"attendance","label":"Minimum attendance","operator":">=","value":75,"unit":"%","evidence":["attendance"]},
 {"key":"income","label":"Maximum family income","operator":"<=","value":250000,"unit":"INR","evidence":["income"]},
 {"key":"enrollment","label":"Valid enrollment","operator":"==","value":True,"unit":"","evidence":["enrollment","admission"]}
]

def now(): return datetime.utcnow().isoformat(timespec="seconds")

def db():
    c=sqlite3.connect(DB,timeout=20)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c

def init_db():
    legacy_files=[]
    with db() as c:
        for table, required in (("documents", {"user_id", "workspace_id"}), ("rules", {"user_id", "workspace_id"}), ("decisions", {"user_id", "workspace_id"})):
            exists=c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
            if exists:
                columns={r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
                if not required.issubset(columns):
                    legacy="legacy_"+table
                    c.execute(f"DROP TABLE IF EXISTS {legacy}")
                    if table=="documents":
                        legacy_files=[r["filename"] for r in c.execute("SELECT filename FROM documents").fetchall() if r["filename"]]
                    c.execute(f"ALTER TABLE {table} RENAME TO {legacy}")
        c.execute("CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, username TEXT NOT NULL UNIQUE, phone TEXT, password_hash TEXT NOT NULL, created TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,created TEXT NOT NULL,closed INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)")
        c.execute("CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,workspace_id TEXT NOT NULL,filename TEXT NOT NULL,original_name TEXT NOT NULL,doc_type TEXT NOT NULL,extracted TEXT NOT NULL,status TEXT NOT NULL,created TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,FOREIGN KEY(workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE)")
        c.execute("CREATE TABLE IF NOT EXISTS rules(user_id TEXT NOT NULL,workspace_id TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(user_id,workspace_id),FOREIGN KEY(workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE)")
        c.execute("CREATE TABLE IF NOT EXISTS decisions(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,workspace_id TEXT NOT NULL,result TEXT NOT NULL,selected TEXT NOT NULL,explanation TEXT NOT NULL,created TEXT NOT NULL,FOREIGN KEY(workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_docs_owner ON documents(user_id,workspace_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ws_created ON workspaces(created,closed)")
        for legacy in ("legacy_documents", "legacy_rules", "legacy_decisions"):
            c.execute(f"DROP TABLE IF EXISTS {legacy}")
    for filename in legacy_files:
        try: os.remove(os.path.join(UPLOAD,filename))
        except (FileNotFoundError, OSError): pass

def cleanup_workspace(workspace_id,user_id):
    if not workspace_id or not user_id: return
    with db() as c:
        row=c.execute("SELECT id FROM workspaces WHERE id=? AND user_id=?",(workspace_id,user_id)).fetchone()
        if not row: return
        files=c.execute("SELECT filename FROM documents WHERE workspace_id=? AND user_id=?",(workspace_id,user_id)).fetchall()
        c.execute("DELETE FROM documents WHERE workspace_id=? AND user_id=?",(workspace_id,user_id))
        c.execute("DELETE FROM decisions WHERE workspace_id=? AND user_id=?",(workspace_id,user_id))
        c.execute("DELETE FROM rules WHERE workspace_id=? AND user_id=?",(workspace_id,user_id))
        c.execute("UPDATE workspaces SET closed=1 WHERE id=? AND user_id=?",(workspace_id,user_id))
    for row in files:
        try: os.remove(os.path.join(UPLOAD,row["filename"]))
        except FileNotFoundError: pass
        except OSError: app.logger.exception("Could not remove temporary upload")

def cleanup_expired():
    cutoff=(datetime.utcnow()-timedelta(hours=2)).isoformat(timespec="seconds")
    with db() as c: rows=c.execute("SELECT id,user_id FROM workspaces WHERE created<? AND closed=0",(cutoff,)).fetchall()
    for row in rows: cleanup_workspace(row["id"],row["user_id"])

def login_required(fn):
    @wraps(fn)
    def wrapped(*a,**kw):
        uid=session.get("user_id")
        if not uid:
            return redirect(url_for("login",next=request.path))
        # A browser may retain a session after its user record has been removed
        # or the database has been reset. Validate it before creating a workspace.
        try:
            with db() as c:
                user=c.execute("SELECT id,name FROM users WHERE id=?",(uid,)).fetchone()
        except sqlite3.Error:
            app.logger.exception("Could not validate login session")
            abort(500)
        if not user:
            session.clear()
            flash("Your session expired. Please log in again.","error")
            return redirect(url_for("login",next=request.path))
        session["user_name"]=user["name"]
        return fn(*a,**kw)
    return wrapped

def current_workspace():
    uid=session.get("user_id")
    if not uid:
        abort(401)
    with db() as c:
        # Defensive check: never insert a workspace for a nonexistent user.
        user=c.execute("SELECT id FROM users WHERE id=?",(uid,)).fetchone()
        if not user:
            session.clear()
            abort(401)
        wid=session.get("workspace_id")
        row=c.execute("SELECT id,closed FROM workspaces WHERE id=? AND user_id=?",(wid,uid)).fetchone() if wid else None
        if not row or row["closed"]:
            wid=str(uuid.uuid4())
            c.execute("INSERT INTO workspaces(id,user_id,created) VALUES(?,?,?)",(wid,uid,now()))
            c.execute("INSERT INTO rules(user_id,workspace_id,data) VALUES(?,?,?)",(uid,wid,json.dumps(DEFAULT_RULES)))
            session["workspace_id"]=wid
    return wid

def owned_workspace():
    wid=current_workspace()
    with db() as c: row=c.execute("SELECT id FROM workspaces WHERE id=? AND user_id=? AND closed=0",(wid,session["user_id"])).fetchone()
    if not row: abort(404)
    return wid

@app.before_request
def maintenance():
    if request.endpoint not in ("static",):
        try: cleanup_expired()
        except Exception: app.logger.exception("Expiry cleanup failed")

def render_auth_page(template_name, fallback_html, **context):
    try:
        return render_template(template_name, **context)
    except Exception as exc:
        from jinja2 import TemplateNotFound
        if isinstance(exc, TemplateNotFound):
            return render_template_string(fallback_html, **context)
        raise

LOGIN_FALLBACK = """
<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Login | ProofPack AI</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;
font-family:Arial,sans-serif;background:#edf3f0;color:#172b24;padding:20px}
.card{width:min(440px,100%);background:#fff;padding:38px;border-radius:18px;
box-shadow:0 15px 45px #12382a18}h1{margin:0 0 8px}p{color:#66736d}
label{display:block;margin:18px 0 7px;font-size:14px}input{width:100%;padding:13px;
border:1px solid #cbd6d0;border-radius:8px;font-size:16px}
button{width:100%;margin-top:24px;padding:14px;border:0;border-radius:9px;
background:#07543d;color:white;font-weight:bold;cursor:pointer}
a{color:#07543d}.msg{padding:10px;background:#fff2e9;border-radius:7px;margin:10px 0}
</style></head><body><main class="card"><h1>Welcome back</h1>
<p>Sign in to your ProofPack AI workspace.</p>
{% for category,message in get_flashed_messages(with_categories=true) %}
<div class="msg">{{ message }}</div>{% endfor %}
<form method="post" action="{{ url_for('login') }}">
<label for="identity">Email or User ID</label>
<input id="identity" name="identity" autocomplete="username" required>
<label for="password">Password</label>
<input id="password" name="password" type="password" autocomplete="current-password" required>
<button type="submit">Log in</button></form>
<p>Don't have an account? <a href="{{ url_for('signup') }}">Create account</a></p>
</main></body></html>
"""

SIGNUP_FALLBACK = """
<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Create Account | ProofPack AI</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;
font-family:Arial,sans-serif;background:#edf3f0;color:#172b24;padding:20px}
.card{width:min(460px,100%);background:#fff;padding:38px;border-radius:18px;
box-shadow:0 15px 45px #12382a18}h1{margin:0 0 8px}p{color:#66736d}
label{display:block;margin:15px 0 7px;font-size:14px}input{width:100%;padding:12px;
border:1px solid #cbd6d0;border-radius:8px;font-size:16px}
button{width:100%;margin-top:22px;padding:14px;border:0;border-radius:9px;
background:#07543d;color:white;font-weight:bold;cursor:pointer}
a{color:#07543d}.msg{padding:10px;background:#fff2e9;border-radius:7px;margin:10px 0}
</style></head><body><main class="card"><h1>Create Account</h1>
<p>Register your private ProofPack AI workspace.</p>
{% for category,message in get_flashed_messages(with_categories=true) %}
<div class="msg">{{ message }}</div>{% endfor %}
<form method="post" action="{{ url_for('signup') }}">
<label for="name">Full name</label><input id="name" name="name" autocomplete="name" required>
<label for="email">Email</label><input id="email" name="email" type="email" autocomplete="email" required>
<label for="username">User ID</label><input id="username" name="username" autocomplete="username" required>
<label for="phone">Phone number</label><input id="phone" name="phone" type="tel">
<label for="password">Password (at least 8 characters)</label>
<input id="password" name="password" type="password" autocomplete="new-password" minlength="8" required>
<label for="confirm_password">Confirm password</label>
<input id="confirm_password" name="confirm_password" type="password" autocomplete="new-password" minlength="8" required>
<button type="submit">Create account</button></form>
<p>Already registered? <a href="{{ url_for('login') }}">Log in</a></p>
</main></body></html>
"""

@app.route("/signup",methods=["GET","POST"])
def signup():
    if session.get("user_id"): return redirect(url_for("index"))
    if request.method=="POST":
        name=request.form.get("name","").strip()
        email=request.form.get("email","").strip().lower()
        username=request.form.get("username","").strip().lower()
        phone=request.form.get("phone","").strip()
        password=request.form.get("password","")
        confirm=request.form.get("confirm_password","")
        if not name or not email or not username or len(password)<8:
            flash("Please complete all required fields. Password must be at least 8 characters.","error")
        elif password!=confirm:
            flash("Passwords do not match.","error")
        else:
            try:
                with db() as c:
                    c.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?)",(str(uuid.uuid4()),name,email,username,phone,generate_password_hash(password),now()))
                flash("Account created. Please log in.","success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That email or User ID is already registered.","error")
    return render_auth_page("signup.html", SIGNUP_FALLBACK)

@app.route("/login",methods=["GET","POST"])
def login():
    if session.get("user_id"):
        with db() as c:
            existing=c.execute("SELECT id FROM users WHERE id=?",(session["user_id"],)).fetchone()
        if existing: return redirect(url_for("index"))
        session.clear()
    if request.method=="POST":
        identity=request.form.get("identity","").strip().lower()
        password=request.form.get("password","")
        with db() as c:
            user=c.execute("SELECT * FROM users WHERE email=? OR username=?",(identity,identity)).fetchone()
        if user and check_password_hash(user["password_hash"],password):
            session.clear()
            session.permanent=True
            session["user_id"]=user["id"]
            session["user_name"]=user["name"]
            return redirect(url_for("index"))
        flash("Invalid User ID/email or password.","error")
    return render_auth_page("login.html", LOGIN_FALLBACK)

@app.route("/logout",methods=["POST"])
@login_required
def logout():
    cleanup_workspace(session.get("workspace_id"),session["user_id"])
    session.clear()
    flash("You have been logged out. Temporary workspace data was deleted.","success")
    return redirect(url_for("login"))

@app.route("/cleanup",methods=["POST"])
@login_required
def cleanup():
    payload=request.get_json(silent=True) or request.form
    wid=payload.get("workspace_id")
    if wid: cleanup_workspace(wid,session["user_id"])
    if session.get("workspace_id")==wid: session["workspace_id"]=None
    return jsonify({"ok":True})

def _run_ocr_on_image(image):
    """OCR in English + Hindi when the Render image has the language packs."""
    try:
        import pytesseract
        try:
            return pytesseract.image_to_string(image, lang="eng+hin")
        except Exception:
            # Keep text extraction usable if the Hindi traineddata is not installed.
            return pytesseract.image_to_string(image, lang="eng")
    except Exception:
        return ""

def read_text(path,ext):
    """Extract selectable PDF text first, then OCR scanned/image-only pages."""
    try:
        if ext=="txt":
            with open(path,"r",encoding="utf-8-sig",errors="ignore") as f:
                return f.read()
        if ext=="pdf":
            from pypdf import PdfReader
            pages=PdfReader(path).pages
            extracted=[]
            for page in pages:
                extracted.append(page.extract_text() or "")
            text="\n".join(extracted).strip()
            # Scanned PDFs usually return no text (or only a few characters).
            if len(re.sub(r"\s+", "", text)) >= 35:
                return text
            try:
                import fitz
                from PIL import Image
                import io
                pdf=fitz.open(path)
                ocr_pages=[]
                for page in pdf:
                    pix=page.get_pixmap(matrix=fitz.Matrix(2,2), alpha=False)
                    image=Image.open(io.BytesIO(pix.tobytes("png")))
                    ocr_pages.append(_run_ocr_on_image(image))
                ocr_text="\n".join(ocr_pages).strip()
                return ocr_text if len(ocr_text)>len(text) else text
            except Exception:
                return text
        if ext in {"png","jpg","jpeg"}:
            from PIL import Image
            return _run_ocr_on_image(Image.open(path))
    except Exception as exc:
        app.logger.warning("Text extraction failed for %s: %s", os.path.basename(path), exc)
    return ""

def extract_fields(text,filename):
    """Conservative bilingual extraction: never infer eligibility from a course PDF."""
    text=text or ""
    t=text.lower()
    fn=filename.lower()

    def find(pattern,default=None):
        m=re.search(pattern,normalized,re.I|re.M)
        return m.group(1).strip() if m else default

    # Course/syllabus detection takes precedence over generic words such as marks,
    # result, student, semester or admission that may appear in teaching material.
    course_markers=("syllabus", "course outcomes", "course outcome", "unit-i", "unit ii",
                    "unit-1", "unit 1", "credits", "lecture hours", "b.tech", "btech",
                    "question paper", "subject code", "course code", "प्रश्न पत्र", "पाठ्यक्रम")
    certificate_markers=("marksheet", "mark sheet", "statement of marks", "grade card",
                         "transcript", "attendance certificate", "income certificate",
                         "bonafide", "enrollment certificate", "admission certificate",
                         "अंकपत्र", "अंक तालिका", "उपस्थिति प्रमाणपत्र", "आय प्रमाणपत्र")
    is_course=any(w in t or w in fn for w in course_markers) and not any(w in t or w in fn for w in certificate_markers)

    if is_course:
        typ="course_material"
    elif any(w in t or w in fn for w in ("attendance certificate", "attendance", "present days", "उपस्थिति", "हाजिरी")):
        typ="attendance"
    elif any(w in t or w in fn for w in ("income certificate", "annual income", "family income", "आय प्रमाणपत्र", "वार्षिक आय", "पारिवारिक आय")):
        typ="income"
    elif any(w in t or w in fn for w in ("enrollment certificate", "admission certificate", "bonafide", "enrollment no", "student status", "प्रवेश प्रमाणपत्र", "बोनाफाइड")):
        typ="enrollment"
    elif any(w in t or w in fn for w in ("marksheet", "mark sheet", "statement of marks", "grade card", "transcript", "percentage", "अंकपत्र", "अंक तालिका")):
        typ="marksheet"
    else:
        typ="other"

    # Normalize common Devanagari digits so bilingual labels can share patterns.
    digit_map=str.maketrans("०१२३४५६७८९", "0123456789")
    normalized=text.translate(digit_map)

    marks=find(r"(?:percentage|marks\s*percentage|aggregate\s*percentage|प्राप्तांक\s*प्रतिशत|प्रतिशत|कुल\s*प्रतिशत)\s*[:=\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%?")
    obtained=find(r"(?:marks\s*obtained|obtained\s*marks|total\s*obtained|प्राप्तांक|प्राप्त\s*अंक)\s*[:=\-]?\s*(\d+(?:\.\d+)?)")
    maximum=find(r"(?:maximum\s*marks|total\s*marks|max\.?\s*marks|पूर्णांक|कुल\s*अंक)\s*[:=\-]?\s*(\d+(?:\.\d+)?)")
    if marks is None and obtained and maximum and float(maximum)>0:
        marks=str(round(float(obtained)*100/float(maximum),2))

    attendance=find(r"(?:attendance|उपस्थिति|हाजिरी)\s*(?:percentage|प्रतिशत)?\s*[:=\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%")
    if attendance is None:
        present=find(r"(?:present\s*days|days\s*present|उपस्थित\s*दिन)\s*[:=\-]?\s*(\d+)")
        total=find(r"(?:total\s*working\s*days|total\s*days|कुल\s*कार्य\s*दिवस|कुल\s*दिन)\s*[:=\-]?\s*(\d+)")
        if present and total and int(total)>0 and int(present)<=int(total):
            attendance=str(round(int(present)*100/int(total),2))

    income=find(r"(?:annual\s*family\s*income|annual\s*income|family\s*income|वार्षिक\s*आय|पारिवारिक\s*आय|कुल\s*आय|आय)\s*[:=\-]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+)")
    if income is not None:
        income=re.sub(r"[^0-9]", "", income)

    # Explicit enrollment status only. A mere occurrence of 'admission' is not proof.
    enrollment_valid=None
    if re.search(r"\b(not\s+enrolled|enrollment\s+cancelled|admission\s+cancelled|inactive)\b|प्रवेश\s+निरस्त|नामांकन\s+रद्द", t, re.I):
        enrollment_valid=False
    elif re.search(r"\b(enrolled|currently\s+studying|admission\s+confirmed|active\s+student|bonafide\s+student)\b|नियमित\s+छात्र|प्रवेश\s+पुष्ट", t, re.I):
        enrollment_valid=True

    return {
        "student_name":find(r"(?:student\s*name|name|विद्यार्थी\s*का\s*नाम|छात्र\s*का\s*नाम)\s*[:=\-]\s*([A-Za-z .'-]+|[^\n]{2,40})"),
        "roll_number":find(r"(?:roll\s*(?:number|no\.?)|registration\s*no\.?|रोल\s*नंबर|अनुक्रमांक)\s*[:=\-]?\s*([A-Za-z0-9/-]+)"),
        "marks":float(marks) if marks else None,
        "marks_obtained":float(obtained) if obtained else None,
        "maximum_marks":float(maximum) if maximum else None,
        "attendance":float(attendance) if attendance else None,
        "income":int(income) if income else None,
        "enrollment_valid":enrollment_valid,
        "session":find(r"(?:academic\s*session|session|year|शैक्षणिक\s*सत्र|सत्र)\s*[:=\-]\s*([A-Za-z0-9\-/ ]+|[^\n]+)"),
        "document_type":typ,
        "extraction_language":"Hindi/English mixed or English",
        "raw_text":text[:20000]
    }

def load_docs(uid,wid):
    with db() as c:
        rows=c.execute("SELECT * FROM documents WHERE user_id=? AND workspace_id=? ORDER BY created DESC",(uid,wid)).fetchall()
    out=[]
    for r in rows:
        x=dict(r)
        x["extracted"]=json.loads(x["extracted"])
        out.append(x)
    return out

def get_rules(uid,wid):
    with db() as c:
        row=c.execute("SELECT data FROM rules WHERE user_id=? AND workspace_id=?",(uid,wid)).fetchone()
    return json.loads(row["data"]) if row else DEFAULT_RULES

def field_value(doc,key):
    e=doc["extracted"]
    if key in ("marks","attendance","income"):
        return e.get(key)
    if key=="enrollment":
        # Unknown is None, not False. False is reserved for an explicit negative status.
        return e.get("enrollment_valid")
    return e.get(key)

def matches_rule(doc, rule):
    # A course/syllabus file is never treated as eligibility proof just because it
    # contains generic words such as marks, student, admission or semester.
    if doc.get("doc_type")=="course_material":
        return False
    if doc.get("doc_type") in rule.get("evidence", []):
        return True
    return field_value(doc,rule["key"]) is not None

def evaluate(value,op,target):
    if value is None: return None
    try:
        if op==">=": return float(value)>=float(target)
        if op=="<=": return float(value)<=float(target)
        if op=="==": return value==target or str(value).lower()==str(target).lower()
    except (TypeError,ValueError): return None
    return None

def analyze(uid,wid):
    docs=load_docs(uid,wid)
    rules=get_rules(uid,wid)
    if not docs:
        return {"result":"Insufficient Evidence","selected":[],"checks":[],"conflicts":[],"message":"Upload eligibility records such as marksheets, attendance certificates, income certificates and enrollment proof."}
    selected=None
    for n in range(1,min(5,len(docs))+1):
        for combo in itertools.combinations(docs,n):
            if all(any(matches_rule(d,r) for d in combo) for r in rules):
                selected=list(combo)
                break
        if selected is not None: break
    if selected is None:
        relevant=[d for d in docs if any(matches_rule(d,r) for r in rules)]
        selected=sorted(relevant,key=lambda d:sum(matches_rule(d,r) for r in rules),reverse=True)[:5]
    checks=[]
    for r in rules:
        evidence=[d for d in docs if matches_rule(d,r)]
        values=[]
        for d in evidence:
            v=field_value(d,r["key"])
            if v is not None: values.append((d,v,evaluate(v,r["operator"],r["value"])))
        if not evidence or not values:
            status="Missing evidence"
            detail="No readable value found in a relevant record."
        else:
            distinct={str(v) for _,v,_ in values}
            if len(distinct)>1:
                status="Conflict"
                detail="Records disagree: "+", ".join(f"{d['original_name']} = {v}" for d,v,_ in values)
            elif any(x[2] is False for x in values):
                status="Not met"
                detail=f"Observed value {values[0][1]}; required {r['operator']} {r['value']}."
            elif all(x[2] is True for x in values):
                status="Supported"
                detail=f"Observed value {values[0][1]}; requirement {r['operator']} {r['value']}."
            else:
                status="Needs review"
                detail="The extracted value could not be evaluated."
        checks.append({"rule":r["label"],"key":r["key"],"status":status,"detail":detail,"evidence":[{"id":d["id"],"name":d["original_name"],"value":v} for d,v,_ in values]})
    conflicts=[x for x in checks if x["status"]=="Conflict"]
    if conflicts: result="Conflict Detected"
    elif any(x["status"] in ("Missing evidence","Needs review") for x in checks): result="Insufficient Evidence"
    elif any(x["status"]=="Not met" for x in checks): result="Not Eligible"
    else: result="Eligible"
    all_course=bool(docs) and all(d.get("doc_type")=="course_material" for d in docs)
    message=("The uploaded files appear to be course/subject material, not eligibility certificates. Upload the required student records to continue." if all_course else "Decision is evidence-assisted. Verify original documents and issuing authorities before any official action.")
    return {"result":result,"selected":selected,"checks":checks,"conflicts":conflicts,"message":message}

@app.route("/")
@login_required
def index():
    wid=owned_workspace()
    uid=session["user_id"]
    docs=load_docs(uid,wid)
    latest=analyze(uid,wid) if docs else None
    with db() as c:
        count=c.execute("SELECT COUNT(*) n FROM decisions WHERE user_id=? AND workspace_id=?",(uid,wid)).fetchone()["n"]
    return render_template("index.html",docs=docs,latest=latest,rules=get_rules(uid,wid),decision_count=count,workspace_id=wid,user_name=session.get("user_name","User"))

@app.route("/upload",methods=["POST"])
@login_required
def upload():
    wid=owned_workspace()
    uid=session["user_id"]
    files=request.files.getlist("files")
    if not files or not any(f.filename for f in files):
        flash("Please choose at least one file.","error")
        return redirect(url_for("index"))
    for f in files:
        if not f.filename: continue
        original=secure_filename(f.filename)
        ext=original.rsplit(".",1)[-1].lower() if "." in original else ""
        if ext not in ALLOWED:
            flash(f"Skipped {original}: unsupported format.","error")
            continue
        did=str(uuid.uuid4())
        path=os.path.join(UPLOAD,did+"_"+original)
        f.save(path)
        raw=read_text(path,ext)
        fields=extract_fields(raw,original)
        if fields["document_type"]=="course_material":
            status="Course material — not eligibility evidence"
        elif raw.strip():
            status="Text extracted — review values"
        else:
            status="No readable text — OCR/manual review needed"
        with db() as c:
            c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?)",(did,uid,wid,os.path.basename(path),original,fields["document_type"],json.dumps(fields),status,now()))
    flash("Upload complete. Review extracted values and run analysis.","success")
    return redirect(url_for("index"))

@app.route("/demo",methods=["POST"])
@login_required
def demo():
    wid=owned_workspace()
    uid=session["user_id"]
    samples=[("Rahul_Marksheet.txt","marksheet","Student Name: Rahul Kumar\nRoll Number: RK102\nPercentage: 78%\nAcademic Session: 2025"),("Rahul_Attendance_Current.txt","attendance","Student Name: Rahul Kumar\nAttendance: 82%\nAcademic Session: 2025"),("Rahul_Attendance_Old.txt","attendance","Student Name: Rahul Kumar\nAttendance: 68%\nAcademic Session: 2024"),("Rahul_Income_Certificate.txt","income","Student Name: Rahul Kumar\nAnnual Income: 200000\nAcademic Session: 2025"),("Rahul_Enrollment.txt","enrollment","Student Name: Rahul Kumar\nEnrollment: Valid\nAcademic Session: 2025"),("Rahul_Fee_Receipt.txt","other","Student Name: Rahul Kumar\nFee paid: 45000")]
    for fn,typ,txt in samples:
        did=str(uuid.uuid4())
        path=os.path.join(UPLOAD,did+"_"+fn)
        with open(path,"w",encoding="utf-8") as f: f.write(txt)
        fields=extract_fields(txt,fn)
        fields["document_type"]=typ
        with db() as c:
            c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?)",(did,uid,wid,os.path.basename(path),fn,typ,json.dumps(fields),"Demo data",now()))
    flash("Demo case loaded. It includes a deliberate attendance conflict.","success")
    return redirect(url_for("index"))

@app.route("/analyze",methods=["POST"])
@login_required
def run_analysis():
    wid=owned_workspace()
    uid=session["user_id"]
    result=analyze(uid,wid)
    did=str(uuid.uuid4())
    selected=[{"id":d["id"],"name":d["original_name"]} for d in result["selected"]]
    with db() as c:
        c.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?)",(did,uid,wid,result["result"],json.dumps(selected),json.dumps(result["checks"]),now()))
    report_data={"result":result["result"],"checks":result["checks"],"selected":selected,"notice":result["message"]}
    return render_template("report.html",result=result,report_data=report_data,workspace_id=wid)

@app.route("/rules",methods=["POST"])
@login_required
def save_rules():
    wid=owned_workspace()
    uid=session["user_id"]
    try:
        raw=json.loads(request.form.get("rules","[]"))
        if not isinstance(raw,list) or len(raw)>12 or any(not isinstance(r,dict) or r.get("operator") not in (">=","<=","==") for r in raw):
            raise ValueError()
        with db() as c:
            c.execute("UPDATE rules SET data=? WHERE user_id=? AND workspace_id=?",(json.dumps(raw),uid,wid))
        flash("Eligibility rules saved.","success")
    except Exception:
        flash("Rules could not be saved. Check the values.","error")
    return redirect(url_for("index"))

@app.route("/document/<docid>")
@login_required
def document(docid):
    wid=owned_workspace()
    with db() as c:
        row=c.execute("SELECT filename FROM documents WHERE id=? AND user_id=? AND workspace_id=?",(docid,session["user_id"],wid)).fetchone()
    if not row: abort(404)
    return send_file(os.path.join(UPLOAD,row["filename"]),as_attachment=False)

@app.route("/clear",methods=["POST"])
@login_required
def clear():
    cleanup_workspace(owned_workspace(),session["user_id"])
    session["workspace_id"]=None
    flash("Temporary workspace cleared.","success")
    return redirect(url_for("index"))

@app.route("/health")
def health():
    return jsonify({"status":"ok","app":"ProofPack AI"})

init_db()
if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT",5000)),debug=False)
