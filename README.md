
# ProofPack AI

A runnable hackathon MVP for the "Context War" challenge: select five records or fewer to support an explainable student eligibility review.

## Features
- Responsive dashboard and multi-file upload (PDF, PNG, JPG, TXT).
- PDF text extraction using `pypdf`; optional image OCR using Tesseract.
- Editable eligibility rules.
- Rule-by-rule evidence review, conflict detection, and maximum-five evidence selection.
- Print-to-PDF and JSON report export.
- Local SQLite database and local uploads.

## Run locally (Windows / macOS / Linux)

1. Install Python 3.10+.
2. Open a terminal in this folder.
3. Create and activate a virtual environment:

   Windows:
   ```powershell
   py -m venv .venv
   .venv\\Scripts\\activate
   ```

   macOS/Linux:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

4. Install packages:
   ```bash
   pip install -r requirements.txt
   ```
5. Start:
   ```bash
   python app.py
   ```
6. Open http://127.0.0.1:5000

Click **Load interactive demo** to add fictional student records and see a deliberate attendance conflict.

## OCR note
For image OCR, install the Tesseract OCR engine separately and ensure it is on PATH. If it is not installed, image files upload but show "Needs manual review". PDFs with selectable text are extracted automatically. Scanned PDFs need OCR preprocessing in a future extension.

## Important prototype limitations
- This MVP uses transparent heuristic extraction, not a production Gemini integration. The code deliberately does not claim that uploaded documents are authentic.
- Extracted values must be reviewed. OCR can be incomplete or wrong.
- Eligibility rules are illustrative and must be configured against the real program policy.
- The demo records are fictional.
- This is not an official eligibility decision system. Human review and issuer verification are required.
- The five-record selection is an exact minimum-cardinality search over the uploaded batch; for large batches, replace exhaustive combinations with an ILP/CP-SAT solver.

## Before public deployment
Add authentication, per-user authorization, private object storage, CSRF protection, malware scanning, audit logs, retention/deletion controls, rate limiting, HTTPS, secure secret management, and a production WSGI server. Do not deploy sensitive student documents on the demo server as-is.
