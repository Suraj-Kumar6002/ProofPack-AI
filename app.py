import os, re, json, sqlite3, uuid, itertools
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify
from werkzeug.utils import secure_filename

BASE=os.path.dirname(os.path.abspath(__file__))
UPLOAD=os.path.join(BASE,"uploads")
os.makedirs(UPLOAD,exist_ok=True)
DB=os.path.join(BASE,"proofpack.db")
ALLOWED={"pdf","png","jpg","jpeg","txt"}
app=Flask(__name__)
app.secret_key=os.environ.get("SECRET_KEY","change-this-secret")
app.config["MAX_CONTENT_LENGTH"]=15*1024*1024

DEFAULT_RULES=[
 {"key":"marks","label":"Minimum marks","operator":">=","value":60,"unit":"%","evidence":["marksheet","result"]},
 {"key":"attendance","label":"Minimum attendance","operator":">=","value":75,"unit":"%","evidence":["attendance"]},
 {"key":"income","label":"Maximum family income","operator":"<=","value":250000,"unit":"INR","evidence":["income"]},
 {"key":"enrollment","label":"Valid enrollment","operator":"==","value":True,"unit":"","evidence":["enrollment","admission"]}
]

def db():
 c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; return c
def init_db():
 with db() as c:
  c.execute("""CREATE TABLE IF NOT EXISTS documents(
   id TEXT PRIMARY KEY, filename TEXT, original_name TEXT, doc_type TEXT,
   extracted TEXT, status TEXT, created TEXT)""")
  c.execute("""CREATE TABLE IF NOT EXISTS rules(
   id INTEGER PRIMARY KEY CHECK(id=1), data TEXT)""")
  c.execute("INSERT OR IGNORE INTO rules(id,data) VALUES(1,?)",(json.dumps(DEFAULT_RULES),))
  c.execute("""CREATE TABLE IF NOT EXISTS decisions(
   id TEXT PRIMARY KEY, result TEXT, selected TEXT, explanation TEXT, created TEXT)""")
def read_text(path,ext):
 try:
  if ext=="txt":
   return open(path,"r",encoding="utf-8",errors="ignore").read()
  if ext=="pdf":
   from pypdf import PdfReader
   reader=PdfReader(path)
   return "\n".join((p.extract_text() or "") for p in reader.pages)
  if ext in {"png","jpg","jpeg"}:
   try:
    import pytesseract
    from PIL import Image
    return pytesseract.image_to_string(Image.open(path))
   except Exception:
    return ""
 except Exception:
  return ""
def extract_fields(text,filename):
 t=text.lower()
 def find(pattern,default=None,flags=re.I):
  m=re.search(pattern,text,flags); return m.group(1).strip() if m else default
 # Heuristic extraction for common demo documents. Review extracted values before relying on them.
 typ="other"
 for k,words in {
  "marksheet":["marksheet","percentage","result","marks"],
  "attendance":["attendance","present days"],
  "income":["income","annual income"],
  "enrollment":["enrollment","admission","student id"]
 }.items():
  if any(w in t or w in filename.lower() for w in words): typ=k; break
 name=find(r"(?:student name|name)\s*[:\-]\s*([A-Za-z .'-]+)")
 roll=find(r"(?:roll number|roll no|registration no)\s*[:\-]\s*([A-Za-z0-9/-]+)")
 marks=find(r"(?:percentage|marks percentage|aggregate)\s*[:\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%?")
 attendance=find(r"(?:attendance)\s*[:\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%?")
 income=find(r"(?:annual income|family income|income)\s*[:\-]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+)")
 session=find(r"(?:academic session|session|year)\s*[:\-]\s*([A-Za-z0-9\-\/ ]+)")
 fields={"student_name":name,"roll_number":roll,"marks":float(marks) if marks else None,
         "attendance":float(attendance) if attendance else None,
         "income":int(income.replace(",","")) if income else None,
         "session":session,"document_type":typ}
 return fields

def load_docs():
 with db() as c: rows=c.execute("SELECT * FROM documents ORDER BY created DESC").fetchall()
 out=[]
 for r in rows:
  x=dict(r); x["extracted"]=json.loads(x["extracted"]); out.append(x)
 return out

def get_rules():
 with db() as c: row=c.execute("SELECT data FROM rules WHERE id=1").fetchone()
 return json.loads(row["data"]) if row else DEFAULT_RULES

def field_value(doc,key):
 e=doc["extracted"]
 if key=="marks": return e.get("marks")
 if key=="attendance": return e.get("attendance")
 if key=="income": return e.get("income")
 if key=="enrollment": return doc["doc_type"] in ("enrollment","admission") or e.get("enrollment_valid") is True
 return e.get(key)

def matches_rule(doc,rule):
 typ=doc["doc_type"]
 return typ in rule.get("evidence",[]) or rule["key"] in json.dumps(doc["extracted"]).lower()

def evaluate(value,op,target):
 if value is None: return None
 try:
  if op==">=": return float(value)>=float(target)
  if op=="<=": return float(value)<=float(target)
  if op=="==": return value==target or str(value).lower()==str(target).lower()
 except: return None
 return None

def analyze():
 docs=load_docs(); rules=get_rules()
 if not docs: return {"result":"Insufficient Evidence","selected":[],"checks":[],"conflicts":[],"message":"Upload records or load the demo case to run an analysis."}
 candidates=[]
 for d in docs:
  score=0
  for r in rules:
   if matches_rule(d,r): score+=1
  candidates.append((score,d))
 # Exact minimum-cardinality cover, max 5. Exhaustive search is practical for typical small application batches.
 selected=None
 for n in range(1,min(5,len(docs))+1):
  for combo in itertools.combinations(docs,n):
   covered=set()
   for r in rules:
    if any(matches_rule(d,r) for d in combo): covered.add(r["key"])
   if len(covered)==len(rules):
    selected=list(combo); break
  if selected is not None: break
 if selected is None:
  selected=sorted(docs,key=lambda d:sum(matches_rule(d,r) for r in rules),reverse=True)[:5]
 checks=[]
 for r in rules:
  evidence=[d for d in docs if matches_rule(d,r)]
  values=[]
  for d in evidence:
   v=field_value(d,r["key"])
   if v is not None:
    res=evaluate(v,r["operator"],r["value"])
    values.append((d,v,res))
  if not evidence or not values:
   status="Missing evidence"; detail="No readable value found in a relevant record."
  else:
   # Prefer newest record only for display; conflicting values are flagged, not silently resolved.
   distinct={str(v) for _,v,_ in values}
   if len(distinct)>1:
    status="Conflict"; detail="Records disagree: "+", ".join(f"{d['original_name']} = {v}" for d,v,_ in values)
   elif any(x[2] is False for x in values):
    status="Not met"; detail=f"Observed value {values[0][1]}; required {r['operator']} {r['value']}."
   elif all(x[2] is True for x in values):
    status="Supported"; detail=f"Observed value {values[0][1]}; requirement {r['operator']} {r['value']}."
   else:
    status="Needs review"; detail="The extracted value could not be evaluated."
  checks.append({"rule":r["label"],"key":r["key"],"status":status,"detail":detail,
                 "evidence":[{"id":d["id"],"name":d["original_name"],"value":v} for d,v,_ in values]})
 conflicts=[c for c in checks if c["status"]=="Conflict"]
 if conflicts: result="Conflict Detected"
 elif any(c["status"]=="Missing evidence" or c["status"]=="Needs review" for c in checks): result="Insufficient Evidence"
 elif any(c["status"]=="Not met" for c in checks): result="Not Eligible"
 else: result="Eligible"
 selected=selected or []
 return {"result":result,"selected":selected,"checks":checks,"conflicts":conflicts,
         "message":"Decision is evidence-assisted. Verify original documents and issuing authorities before any official action."}

@app.route("/")
def index():
 docs=load_docs()
 with db() as c: count=c.execute("SELECT COUNT(*) n FROM decisions").fetchone()["n"]
 latest=analyze() if docs else None
 return render_template("index.html",docs=docs,latest=latest,rules=get_rules(),decision_count=count)
@app.route("/upload",methods=["POST"])
def upload():
 files=request.files.getlist("files")
 if not files or not any(f.filename for f in files):
  flash("Please choose at least one file.","error"); return redirect(url_for("index"))
 for f in files:
  if not f.filename: continue
  original=secure_filename(f.filename); ext=original.rsplit(".",1)[-1].lower() if "." in original else ""
  if ext not in ALLOWED:
   flash(f"Skipped {original}: unsupported format.","error"); continue
  did=str(uuid.uuid4())[:8]; path=os.path.join(UPLOAD,did+"_"+original); f.save(path)
  raw=read_text(path,ext); fields=extract_fields(raw,original)
  status="Text extracted" if raw.strip() else "Needs manual review"
  with db() as c:
   c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?)",
    (did,os.path.basename(path),original,fields["document_type"],json.dumps(fields),status,datetime.utcnow().isoformat()))
 flash("Upload complete. Review extracted values and run analysis.","success")
 return redirect(url_for("index"))
@app.route("/demo",methods=["POST"])
def demo():
 samples=[
 ("Rahul_Marksheet.txt","marksheet","Student Name: Rahul Kumar\nRoll Number: RK102\nPercentage: 78%\nAcademic Session: 2025"),
 ("Rahul_Attendance_Current.txt","attendance","Student Name: Rahul Kumar\nAttendance: 82%\nAcademic Session: 2025"),
 ("Rahul_Attendance_Old.txt","attendance","Student Name: Rahul Kumar\nAttendance: 68%\nAcademic Session: 2024"),
 ("Rahul_Income_Certificate.txt","income","Student Name: Rahul Kumar\nAnnual Income: 200000\nAcademic Session: 2025"),
 ("Rahul_Enrollment.txt","enrollment","Student Name: Rahul Kumar\nEnrollment: Valid\nAcademic Session: 2025"),
 ("Rahul_Fee_Receipt.txt","other","Student Name: Rahul Kumar\nFee paid: 45000")
 ]
 for fn,typ,txt in samples:
  did=str(uuid.uuid4())[:8]; path=os.path.join(UPLOAD,did+"_"+fn); open(path,"w").write(txt)
  fields=extract_fields(txt,fn)
  with db() as c:
   c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?)",(did,os.path.basename(path),fn,typ,json.dumps(fields),"Demo data",datetime.utcnow().isoformat()))
 flash("Demo case loaded. It includes a deliberate attendance conflict.","success")
 return redirect(url_for("index"))
@app.route("/analyze",methods=["POST"])
def run_analysis():
 result=analyze(); did=str(uuid.uuid4())[:8]
 selected=[{"id":d["id"],"name":d["original_name"]} for d in result["selected"]]
 with db() as c:
  c.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",(did,result["result"],json.dumps(selected),json.dumps(result["checks"]),datetime.utcnow().isoformat()))
 report_data={
  "result": result["result"],
  "checks": result["checks"],
  "selected": [
   {"id": d["id"], "name": d["original_name"]}
   for d in result["selected"]
  ],
  "notice": result["message"]
 }
 return render_template("report.html",result=result,report_data=report_data)
@app.route("/rules",methods=["POST"])
def save_rules():
 try:
  raw=json.loads(request.form.get("rules","[]"))
  if not isinstance(raw,list) or len(raw)>12: raise ValueError()
  for r in raw:
   if r.get("operator") not in (">=","<=","=="): raise ValueError()
  with db() as c: c.execute("UPDATE rules SET data=? WHERE id=1",(json.dumps(raw),))
  flash("Eligibility rules saved.","success")
 except Exception:
  flash("Rules could not be saved. Check the values.","error")
 return redirect(url_for("index"))
@app.route("/document/<docid>")
def document(docid):
 with db() as c: r=c.execute("SELECT * FROM documents WHERE id=?",(docid,)).fetchone()
 if not r: return "Not found",404
 return send_file(os.path.join(UPLOAD,r["filename"]),as_attachment=False)
@app.route("/clear",methods=["POST"])
def clear():
 with db() as c:
  rows=c.execute("SELECT filename FROM documents").fetchall()
  for r in rows:
   try: os.remove(os.path.join(UPLOAD,r["filename"]))
   except: pass
  c.execute("DELETE FROM documents"); c.execute("DELETE FROM decisions")
 flash("Workspace cleared.","success"); return redirect(url_for("index"))
@app.route("/health")
def health(): return jsonify({"status":"ok","app":"ProofPack AI"})
init_db()

if __name__=="__main__":
 app.run(host="0.0.0.0",port=int(os.environ.get("PORT",5000)),debug=False)
