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
